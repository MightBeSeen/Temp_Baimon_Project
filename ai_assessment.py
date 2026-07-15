import json
import math
import socket
import urllib.error
import urllib.request


IMPROVING = "IMPROVING"
STABLE = "STABLE"
WORSENING = "WORSENING"
NORMAL = "NORMAL"
NORMAL_IMPROVED = "NORMAL_IMPROVED"
NOT_ENOUGH_DATA = "NOT ENOUGH DATA"
NORMAL_LOW = 36.0
NORMAL_HIGH = 37.0
CHANGE_TOLERANCE = 0.2


class AssessmentUnavailable(RuntimeError):
    """Raised when OpenRouter cannot produce a safe, usable action."""


def _validate_sentence(value, field, max_length=240):
    if not isinstance(value, str):
        raise AssessmentUnavailable(f"invalid {field}")
    sentence = value.strip()
    if not sentence or len(sentence) > max_length:
        raise AssessmentUnavailable(f"invalid {field}")
    if "\n" in sentence or "\r" in sentence or sentence[-1] not in ".?!":
        raise AssessmentUnavailable(f"{field} must be one sentence")
    return sentence


def validate_assessment(value):
    """Validate the small JSON object returned by OpenRouter."""
    if not isinstance(value, dict) or set(value) != {"action"}:
        raise AssessmentUnavailable("invalid analysis fields")
    return {"action": _validate_sentence(value["action"], "action")}


def validate_general_answer(value):
    """Validate the separate plain-text Ask AI response contract."""
    if not isinstance(value, dict) or set(value) != {"answer"}:
        raise AssessmentUnavailable("invalid answer fields")
    answer = value["answer"]
    if not isinstance(answer, str):
        raise AssessmentUnavailable("invalid answer")
    answer = answer.strip()
    if not answer or len(answer) > 1200:
        raise AssessmentUnavailable("invalid answer")
    return {"answer": answer}


def classify_temperature_status(summary):
    """Classify today's rounded daily average using server-owned rules."""
    today_average = summary.get("today_avg")
    if today_average is None:
        return NOT_ENOUGH_DATA

    today_average = round(float(today_average), 1)
    previous_average = next(
        (
            round(float(item["celsius"]), 1)
            for item in reversed(summary.get("daily_averages", [])[:-1])
            if item.get("celsius") is not None
        ),
        None,
    )
    today_is_normal = NORMAL_LOW <= today_average <= NORMAL_HIGH
    if today_is_normal:
        if previous_average is None or NORMAL_LOW <= previous_average <= NORMAL_HIGH:
            return NORMAL
        return NORMAL_IMPROVED

    if previous_average is None:
        return NOT_ENOUGH_DATA
    if NORMAL_LOW <= previous_average <= NORMAL_HIGH:
        return WORSENING
    if (previous_average < NORMAL_LOW < today_average) or (
        today_average < NORMAL_LOW < previous_average
    ):
        return WORSENING

    def distance_from_normal(value):
        boundary = NORMAL_LOW if value < NORMAL_LOW else NORMAL_HIGH
        return round(abs(value - boundary), 1)

    distance_change = round(
        distance_from_normal(today_average) - distance_from_normal(previous_average),
        1,
    )
    if distance_change < -CHANGE_TOLERANCE:
        return IMPROVING
    if distance_change > CHANGE_TOLERANCE:
        return WORSENING
    return STABLE


def current_state_for(today_average):
    """Return a direct, deterministic description of today's average."""
    if today_average > NORMAL_HIGH:
        return f"Today's {today_average:.1f} °C average remains above the prototype range."
    if today_average < NORMAL_LOW:
        return f"Today's {today_average:.1f} °C average is below the prototype range."
    return f"Today's {today_average:.1f} °C average is within the prototype range."


def post_json(url, headers, payload, timeout):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _aggregate_summary(summary):
    try:
        today_average = summary["today_avg"]
        daily_averages = summary["daily_averages"]
    except (KeyError, TypeError):
        raise AssessmentUnavailable("invalid aggregate summary") from None

    if (
        isinstance(today_average, bool)
        or not isinstance(today_average, (int, float))
        or not math.isfinite(today_average)
        or not isinstance(daily_averages, list)
        or len(daily_averages) != 7
    ):
        raise AssessmentUnavailable("invalid aggregate summary")

    aggregate_days = []
    for daily_average in daily_averages:
        try:
            reading_date = daily_average["date"]
            day = daily_average["day"]
            celsius = daily_average["celsius"]
            reading_count = daily_average["reading_count"]
        except (KeyError, TypeError):
            raise AssessmentUnavailable("invalid aggregate summary") from None
        if (
            not isinstance(reading_date, str)
            or not isinstance(day, str)
            or isinstance(reading_count, bool)
            or not isinstance(reading_count, int)
            or reading_count < 0
        ):
            raise AssessmentUnavailable("invalid aggregate summary")
        if celsius is not None and (
            isinstance(celsius, bool)
            or not isinstance(celsius, (int, float))
            or not math.isfinite(celsius)
        ):
            raise AssessmentUnavailable("invalid aggregate summary")
        if (celsius is None) != (reading_count == 0):
            raise AssessmentUnavailable("average and reading count do not match")
        aggregate_days.append(
            {
                "date": reading_date,
                "day": day,
                "celsius": float(celsius) if celsius is not None else None,
                "reading_count": reading_count,
            }
        )

    return {
        "today_avg": float(today_average),
        "daily_averages": aggregate_days,
    }


def request_temperature_assessment(
    summary, locked_status, api_key, model, transport=post_json
):
    if not isinstance(api_key, str) or not api_key.strip():
        raise AssessmentUnavailable("OPENROUTER_API_KEY is missing")
    if not isinstance(model, str) or not model.strip():
        raise AssessmentUnavailable("OPENROUTER_MODEL is missing")

    aggregate_summary = _aggregate_summary(summary)
    system_instruction = (
        "You are Abdul, a friendly body-temperature dashboard adviser. Write a short "
        "action for a body-temperature assessment. The server has locked "
        f'the status as "{locked_status}" using the inclusive 36.0-37.0 C range; do not '
        "change, reinterpret, or return the status. Missing days are null. Reading counts "
        "indicate the strength of each daily average. Return exactly one JSON object with "
        "this schema: "
        '{"action":"<one short sentence>"}. '
        "Use only the supplied aggregates and locked status. Keep the action calm, "
        "direct, non-diagnostic, "
        "and no more than 240 characters. Do not claim medical safety or replace "
        "qualified medical advice."
    )
    payload = {
        "model": model.strip(),
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": json.dumps(aggregate_summary)},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
    }
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
    }

    try:
        response = transport(
            "https://openrouter.ai/api/v1/chat/completions",
            headers,
            payload,
            20,
        )
    except urllib.error.HTTPError as exc:
        raise AssessmentUnavailable(
            f"OpenRouter returned HTTP {exc.code} ({exc.reason})"
        ) from None
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", "connection failed")
        raise AssessmentUnavailable(f"OpenRouter connection failed: {reason}") from None
    except (TimeoutError, socket.timeout):
        raise AssessmentUnavailable("OpenRouter request timed out") from None
    except AssessmentUnavailable:
        raise
    except Exception as exc:
        raise AssessmentUnavailable(
            f"OpenRouter request failed: {type(exc).__name__}"
        ) from None

    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AssessmentUnavailable(
            "OpenRouter returned an invalid response shape"
        ) from None
    if not isinstance(content, str):
        raise AssessmentUnavailable("OpenRouter returned non-text content")

    try:
        assessment = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        raise AssessmentUnavailable("OpenRouter returned invalid analysis JSON") from None

    return validate_assessment(assessment)


def request_general_answer(
    question, summary, locked_status, api_key, model, transport=post_json
):
    """Ask OpenRouter a general question with authoritative server context."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise AssessmentUnavailable("OPENROUTER_API_KEY is missing")
    if not isinstance(model, str) or not model.strip():
        raise AssessmentUnavailable("OPENROUTER_MODEL is missing")

    context = {
        "today_avg": summary.get("today_avg"),
        "daily_averages": summary.get("daily_averages", []),
        "locked_status": locked_status,
    }
    system_instruction = (
        "You are Abdul, a friendly and practical body-temperature dashboard adviser. "
        "Answer the user's question directly in the same language as the question. "
        "Return exactly one JSON object with this schema: "
        '{"answer":"<plain text>"}. The answer may contain line breaks but must be no '
        "more than 1200 characters. For questions about whether the temperature is "
        "concerning, use 3 to 5 short sentences: answer directly, point to the available "
        "reading or trend, and give a practical next step. Explain that these are "
        "skin-sensor averages rather than a diagnosis; recommend checking with a clinical "
        "thermometer when concern depends on the measured temperature. Do not say the user "
        "is medically safe. If the question reports severe symptoms such as trouble "
        "breathing, persistent chest pain, confusion, a seizure, fainting, or inability to "
        "wake or stay awake, advise urgent local medical help. Otherwise remain calm, warm, "
        "concise, and non-diagnostic. The supplied seven-day temperature aggregates may "
        "contain null values for missing readings, which you must never invent. The "
        "locked_status was determined by server rules and is authoritative: never override, "
        "reinterpret, or contradict it. You have no live web access; say so when the "
        "question requires current internet knowledge. Use the name Abdul naturally when "
        "relevant, but do not add a repetitive introduction or signature."
    )
    payload = {
        "model": model.strip(),
        "messages": [
            {"role": "system", "content": system_instruction},
            {
                "role": "user",
                "content": json.dumps(
                    {"question": question, "dashboard_context": context},
                    ensure_ascii=False,
                ),
            },
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
    }

    try:
        response = transport(
            "https://openrouter.ai/api/v1/chat/completions", headers, payload, 20
        )
    except urllib.error.HTTPError as exc:
        raise AssessmentUnavailable(
            f"OpenRouter returned HTTP {exc.code} ({exc.reason})"
        ) from None
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", "connection failed")
        raise AssessmentUnavailable(f"OpenRouter connection failed: {reason}") from None
    except (TimeoutError, socket.timeout):
        raise AssessmentUnavailable("OpenRouter request timed out") from None
    except AssessmentUnavailable:
        raise
    except Exception as exc:
        raise AssessmentUnavailable(
            f"OpenRouter request failed: {type(exc).__name__}"
        ) from None

    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AssessmentUnavailable("OpenRouter returned an invalid response shape") from None
    if not isinstance(content, str):
        raise AssessmentUnavailable("OpenRouter returned non-text content")
    try:
        answer = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        raise AssessmentUnavailable("OpenRouter returned invalid answer JSON") from None
    return validate_general_answer(answer)
