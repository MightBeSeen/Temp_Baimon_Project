import json
import math
import urllib.request


NO_UNUSUAL = "NO UNUSUAL TEMPERATURE PATTERN DETECTED"
UNUSUAL = "UNUSUAL TEMPERATURE PATTERN DETECTED"
ALLOWED_STATUSES = {NO_UNUSUAL, UNUSUAL}


class AssessmentUnavailable(RuntimeError):
    pass


def validate_assessment(value):
    if not isinstance(value, dict) or set(value) != {"status", "why", "action"}:
        raise AssessmentUnavailable("invalid assessment fields")
    if not isinstance(value["status"], str) or value["status"] not in ALLOWED_STATUSES:
        raise AssessmentUnavailable("invalid assessment status")

    result = {"status": value["status"]}
    for field in ("why", "action"):
        sentence = value[field]
        if not isinstance(sentence, str):
            raise AssessmentUnavailable(f"invalid {field}")
        sentence = sentence.strip()
        if not sentence or len(sentence) > 240:
            raise AssessmentUnavailable(f"invalid {field}")
        if "\n" in sentence or "\r" in sentence or sentence[-1] not in ".?!":
            raise AssessmentUnavailable(f"{field} must be one sentence")
        for index, character in enumerate(sentence[:-1]):
            if character in "?!":
                raise AssessmentUnavailable(f"{field} must be one sentence")
            if character == "." and not (
                index > 0
                and index + 1 < len(sentence)
                and sentence[index - 1].isdigit()
                and sentence[index + 1].isdigit()
            ):
                raise AssessmentUnavailable(f"{field} must be one sentence")
        result[field] = sentence
    return result


def ensure_sparse_history_disclosure(assessment, summary):
    result = dict(assessment)
    prior_day_count = max(0, len(summary["daily_averages"]) - 1)
    if prior_day_count < 2:
        result["action"] = (
            "Collect readings on at least two earlier days before relying on the "
            "seven-day trend."
        )
    return result


def apply_guardrails(assessment, summary):
    today_average = summary["today_avg"]
    daily_averages = summary["daily_averages"]

    if today_average < 36.1 or today_average > 37.2:
        return {
            "status": UNUSUAL,
            "why": (
                "Today's average is outside the prototype range of 36.1-37.2 C, "
                "so this non-clinical project guardrail flags the pattern."
            ),
            "action": "Collect another consistent reading and review the pattern if it continues.",
        }

    if len(daily_averages) >= 2:
        previous_average = daily_averages[-2]["celsius"]
        difference = abs(today_average - previous_average)
        if difference >= 0.5:
            return {
                "status": UNUSUAL,
                "why": (
                    f"The {difference:.1f} C day-to-day change reaches the non-clinical "
                    "prototype guardrail."
                ),
                "action": "Collect another consistent reading and review the pattern if it continues.",
            }

    return dict(assessment)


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
    ):
        raise AssessmentUnavailable("invalid aggregate summary")

    aggregate_days = []
    for daily_average in daily_averages:
        try:
            date = daily_average["date"]
            day = daily_average["day"]
            celsius = daily_average["celsius"]
        except (KeyError, TypeError):
            raise AssessmentUnavailable("invalid aggregate summary") from None
        if (
            not isinstance(date, str)
            or not isinstance(day, str)
            or isinstance(celsius, bool)
            or not isinstance(celsius, (int, float))
            or not math.isfinite(celsius)
        ):
            raise AssessmentUnavailable("invalid aggregate summary")
        aggregate_days.append(
            {"date": date, "day": day, "celsius": float(celsius)}
        )

    return {
        "today_avg": float(today_average),
        "daily_averages": aggregate_days,
    }


def request_temperature_assessment(summary, api_key, model, transport=post_json):
    if not isinstance(api_key, str) or not api_key.strip():
        raise AssessmentUnavailable("OpenRouter API key is required")
    if not isinstance(model, str) or not model.strip():
        raise AssessmentUnavailable("OpenRouter model is required")

    aggregate_summary = _aggregate_summary(summary)
    system_instruction = (
        "Return exactly one JSON object with this schema: "
        '{"status":"<status>","why":"<one sentence>","action":"<one sentence>"}. '
        f'The status value must be exactly either "{NO_UNUSUAL}" or "{UNUSUAL}". '
        "Use only the supplied aggregate temperature summary. Keep why and action calm, "
        "plain, non-diagnostic, no more than 240 characters each, and exactly one sentence. "
        "These are non-clinical prototype observations, so do not diagnose disease, claim "
        "medical safety, or replace qualified medical advice."
    )
    payload = {
        "model": model.strip(),
        "messages": [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": json.dumps(aggregate_summary)},
        ],
        "response_format": {"type": "json_object"},
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        response = transport(
            "https://openrouter.ai/api/v1/chat/completions",
            headers,
            payload,
            20,
        )
    except Exception:
        raise AssessmentUnavailable("OpenRouter request failed") from None

    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise AssessmentUnavailable("invalid OpenRouter response") from None
    if not isinstance(content, str):
        raise AssessmentUnavailable("invalid OpenRouter response")

    try:
        assessment = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        raise AssessmentUnavailable("invalid OpenRouter assessment JSON") from None

    assessment = validate_assessment(assessment)
    assessment = apply_guardrails(assessment, aggregate_summary)
    return ensure_sparse_history_disclosure(assessment, aggregate_summary)
