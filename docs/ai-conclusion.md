# Abdul's Temperature Insight

The dashboard's optional Abdul insight uses server-controlled rules to classify daily
body-temperature averages as **Normal**, **Normal — Improved**, **Improving**,
**Stable**, **Worsening**, or **Not enough data**. It is a non-clinical prototype
observation, not a diagnosis.

## Agreed behavior

- Analysis starts only after the user selects **Analyze trend**, reviews a compact
  preview, and selects **Confirm analysis**.
- If a sensor reading changes the averages after the preview opens, the server refuses
  the request and asks the user to review the refreshed preview before confirming again.
- The server sends exactly seven dated slots containing daily averages, missing-day
  markers, and reading counts. It never sends individual readings or identifying data.
- A reading today is required. A normal today can be classified without an earlier
  day; an outside-range today requires an earlier available daily average.
- The result contains three short lines: status, current state, and action.
- Status and current state are calculated by the server against the inclusive
  prototype range of 36.0-37.0 °C.
- OpenRouter receives the locked status as context and returns only one short action.
  It cannot select or override the status.
- The latest successful result is saved. New readings mark it outdated, while an
  unchanged dataset reuses it without another paid request.
- The browser uses an Abdul-friendly unavailable message; the API keeps the generic
  `AI unavailable — check server side` response. Sanitized details are logged by Flask
  without questions, secrets, or authorization headers.

## Classification rules

The server uses rounded daily averages and compares today with the most recent earlier
available day, even when calendar days are missing:

1. No reading today is **Not enough data**.
2. Today in the inclusive 36.0-37.0 °C range is **Normal**. If the earlier value was
   outside the range, it is **Normal — Improved**.
3. Today outside the range with no earlier value is **Not enough data**.
4. Leaving the normal range or crossing from below it to above it (or vice versa) is
   **Worsening**.
5. Otherwise, the server compares distance from the nearest normal-range boundary.
   A decrease greater than 0.2 °C is **Improving**, an increase greater than 0.2 °C is
   **Worsening**, and a change within 0.2 °C is **Stable**.

Improving, Stable, and Worsening therefore apply only while today's average is outside
the normal range. Current-state text continues to say whether today remains above or
below that range.

## Local configuration

`setup.ps1` stores `OPENROUTER_API_KEY` and `OPENROUTER_MODEL` in the local `.env`
file, validates them with a tiny real request, and starts the Flask server. `.env` is
ignored by Git and must never be committed or shared.

## Ask Abdul boundary

The separate Ask Abdul card uses the same configured model but does not alter the
action-only conclusion contract. `POST /api/ask` accepts only a required plain-text `question` of
at most 500 characters. It ignores any browser-supplied temperature fields and reads
the current seven-day aggregates from SQLite before calculating the locked status with
the same deterministic classifier.

OpenRouter receives the question, seven dated aggregate slots, and authoritative locked
status. Its separate response contract is exactly `{ "answer": "<plain text>" }`, with
a non-empty answer capped at 1,200 characters. The prompt identifies the assistant as
Abdul and requires the question's language, no invented readings, no reinterpretation
of the locked status, and disclosure when a request would need unavailable live web
access. Temperature-concern answers use a short direct-answer, evidence, and next-step
structure. They distinguish skin-sensor averages from clinical measurements, recommend
clinical confirmation when appropriate, and only escalate urgently for severe symptoms
reported in the question.

The browser permits one request at a time, displays one answer with line breaks
preserved, and stores no question or answer. UI labels change between English and Thai,
but a generated answer remains in its original language. A permanent note discloses
the OpenRouter data transfer and possible API cost.
