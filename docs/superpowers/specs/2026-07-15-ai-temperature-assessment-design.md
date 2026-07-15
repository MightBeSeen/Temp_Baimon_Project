# AI Temperature Assessment Design

## Purpose

Add a prototype AI assessment at the bottom of the body-temperature dashboard. The feature gives a short, cautious interpretation of today's average and the available seven-day trend. It does not diagnose illness or establish that a person is medically safe.

## Approved User Experience

The page gains a full-width **AI Temperature Assessment** card below the seven-day chart and above the footer. The card contains:

- one of these statuses: **NO UNUSUAL TEMPERATURE PATTERN DETECTED**, **UNUSUAL TEMPERATURE PATTERN DETECTED**, **INSUFFICIENT DATA**, or **AI UNAVAILABLE**;
- a one-sentence reason;
- a one-sentence suggested action;
- the assessment creation time and the latest reading time covered by it;
- a permanent disclaimer: **Prototype only — uses skin-sensor data and is not a medical diagnosis. If you feel unwell or have severe symptoms, use a clinical thermometer and seek appropriate medical care.**;
- a button that opens a styled confirmation dialog before any OpenRouter request is made.

The confirmation dialog explains that today's average and available seven-day daily averages will be shared with OpenRouter and that the request may incur a small API cost. It offers **Cancel** and **Send to AI** actions.

During a request, the button reads **Analyzing…** and is disabled. The previous conclusion remains visible until a new valid result arrives. A new temperature reading does not trigger OpenRouter automatically. Instead, it marks the saved result **OUTDATED — new data is available** and enables a new manual assessment.

The dashboard continues to use the term **Body Temperature** because this is a prototype, even though the current sensor measures skin temperature.

## Data and Request Flow

The browser sends an empty `POST` request to a new Flask assessment endpoint only after the user confirms. It never supplies temperature values and never receives the OpenRouter API key.

`app.py` reads the current data directly from SQLite and constructs a summary containing only:

- today's average temperature;
- daily average temperatures for the last seven days where readings exist;
- relative day/date labels needed to interpret the trend.

Raw readings, exact individual measurement times, device identifiers, and personal information are not sent to OpenRouter. Existing database readings are not modified or deleted by this feature.

If there is no reading today, the server does not call OpenRouter. It returns **INSUFFICIENT DATA** locally. If fewer than two earlier days contain readings, OpenRouter may assess today's average, but its reason or action must state that there is not enough history for a reliable trend.

The server calls OpenRouter using mandatory `OPENROUTER_API_KEY` and `OPENROUTER_MODEL` environment variables. There is no automatically selected default model. Missing configuration is logged on the server and returns an unavailable result.

## Output Contract and Safety Boundaries

OpenRouter is instructed to return exactly three fields:

```json
{
  "status": "NO UNUSUAL TEMPERATURE PATTERN DETECTED",
  "why": "One short sentence explaining the observed pattern.",
  "action": "One short sentence describing an appropriate next step."
}
```

`status` may only be **NO UNUSUAL TEMPERATURE PATTERN DETECTED** or **UNUSUAL TEMPERATURE PATTERN DETECTED** for an AI-generated assessment. The server validates the structure, field types, status enum, and a maximum length of 240 characters for each sentence before storing or displaying it. Arbitrary model output is rejected.

The language must be calm, plain, and non-diagnostic. The model may recommend checking sensor contact or placement, measuring again, using a clinical thermometer, or seeking medical help when symptoms are concerning. It must not diagnose a disease or claim that the user is medically safe.

Deterministic prototype guardrails use the dashboard's existing 36.1–37.2 °C project range and a day-to-day change of at least 0.5 °C between today's average and the most recent earlier daily average. They are project thresholds, not clinical fever thresholds. A guardrail upgrades an AI result to **UNUSUAL TEMPERATURE PATTERN DETECTED** when today's average is outside the project range or the day-to-day change reaches the prototype threshold; the AI may not override that warning.

## Persistence and Freshness

SQLite stores the latest validated assessment, including:

- status, reason, and action;
- assessment creation timestamp;
- the newest reading ID and timestamp covered by the assessment.

Only the latest assessment needs to be retained. It survives browser refreshes and server restarts. On each dashboard data refresh, the server compares the saved newest reading ID with the current newest reading ID. A mismatch marks the saved assessment as outdated without making an OpenRouter request.

## Error Handling

OpenRouter requests use a 20-second timeout. Timeouts, HTTP failures, missing configuration, malformed JSON, invalid fields, and unexpected exceptions are logged with useful detail by `app.py`. The public response and webpage expose only **AI UNAVAILABLE** and a short retry suggestion. A deterministic warning may still be shown, but it must not be presented as an AI-authored conclusion.

The prototype intentionally has no authentication, rate limit, or cooldown because it will be operated only by its owner during demonstrations. Concurrent duplicate submissions are prevented in the browser by disabling the button while a request is active.

## Alternatives Considered

1. **Automatic assessment after every reading:** rejected because it spends OpenRouter credit without an explicit user action.
2. **Calling OpenRouter from the browser:** rejected because it would expose the API key and allow client-supplied data.
3. **Letting the model return free-form text or make the entire safety decision:** rejected because output would be inconsistent and could contradict deterministic safeguards.
4. **Assessing only the latest reading:** rejected because the requested behavior depends on whether today's temperature improved or worsened relative to prior days.
5. **Not persisting conclusions:** rejected because refreshes and restarts would erase the assessment or encourage unnecessary repeat requests.

## Testing Strategy

Backend tests will cover aggregation, no-data behavior, request payload privacy, mandatory configuration, OpenRouter success and failure paths, strict response validation, guardrail overrides, persistence, restart survival, and outdated detection. External HTTP calls will be replaced with a controlled test transport.

Endpoint tests will verify that assessment requests use database data rather than browser input and that API responses never expose secrets or detailed upstream errors.

Frontend behavior will be verified for placement below the chart, confirmation before submission, loading/disabled state, successful rendering, unavailable and insufficient-data states, persistent disclaimer, timestamps, and outdated display. A final manual smoke test will exercise the Flask page with a controlled fake OpenRouter response.

## Success Criteria

- OpenRouter is never contacted during normal five-second dashboard refreshes.
- One confirmed button action produces at most one OpenRouter request.
- Only aggregate temperature data leaves the Flask server.
- Missing or invalid AI output never appears as a valid conclusion.
- A saved conclusion survives refresh and restart and becomes visibly outdated after a new reading.
- The interface never represents skin-sensor output as a diagnosis or proof of medical safety.
