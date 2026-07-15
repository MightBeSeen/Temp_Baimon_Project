# AI Temperature Assessment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an explicitly requested, persistent OpenRouter assessment of today's average and the available seven-day temperature trend below the dashboard chart.

**Architecture:** A deep `ai_assessment` module owns the OpenRouter seam: prompt construction, HTTP transport, response parsing, validation, sparse-history handling, and deterministic guardrails sit behind one `request_temperature_assessment(summary, api_key, model, transport)` interface. Flask owns SQLite aggregation and persistence, exposes the current assessment in `/api/data`, and accepts an empty `POST /api/assessment`; the browser owns only confirmation and rendering.

**Tech Stack:** Python 3 standard library (`json`, `urllib.request`, `unittest`), Flask 3.1, SQLite, HTML/CSS/vanilla JavaScript, OpenRouter Chat Completions.

## Global Constraints

- Keep the dashboard term **Body Temperature** even though the prototype currently uses a skin sensor.
- Send only today's average and available seven-day daily averages to OpenRouter; never send raw readings, identifiers, secrets, or client-supplied temperature data.
- Require `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`; do not select a default model.
- Use a 20-second OpenRouter timeout.
- Allow only the approved status enum and one sentence of at most 240 characters for each `why` and `action` field.
- Use 36.1–37.2 °C and a day-to-day change of at least 0.5 °C as non-clinical prototype guardrails.
- Do not add authentication, a rate limit, or an automatic AI request.
- Do not alter or delete existing readings.

---

### Task 1: OpenRouter Assessment Module

**Files:**
- Create: `ai_assessment.py`
- Create: `tests/__init__.py`
- Create: `tests/test_ai_assessment.py`

**Interfaces:**
- Consumes: `summary: {"today_avg": float, "daily_averages": [{"date": str, "day": str, "celsius": float}]}`, non-empty `api_key`, non-empty `model`, and optional transport callable `(url, headers, payload, timeout) -> dict`.
- Produces: `request_temperature_assessment(summary, api_key, model, transport=post_json) -> {"status": str, "why": str, "action": str}`.
- Raises: `AssessmentUnavailable` for configuration, transport, shape, JSON, or validation failures.

- [ ] **Step 1: Write failing validation and guardrail tests**

```python
class AssessmentTests(unittest.TestCase):
    def test_rejects_unapproved_status(self):
        with self.assertRaises(AssessmentUnavailable):
            validate_assessment({"status": "SAFE", "why": "Looks fine.", "action": "Continue."})

    def test_outside_project_range_overrides_model(self):
        result = apply_guardrails(
            {"status": NO_UNUSUAL, "why": "The trend is stable.", "action": "Continue monitoring."},
            {"today_avg": 38.0, "daily_averages": []},
        )
        self.assertEqual(result["status"], UNUSUAL)
        self.assertIn("outside the prototype range", result["why"])

    def test_large_change_from_most_recent_day_overrides_model(self):
        summary = {"today_avg": 36.8, "daily_averages": [
            {"date": "2026-07-14", "day": "Yesterday", "celsius": 37.4},
            {"date": "2026-07-15", "day": "Today", "celsius": 36.8},
        ]}
        result = apply_guardrails(
            {"status": NO_UNUSUAL, "why": "No unusual pattern is visible.", "action": "Continue monitoring."},
            summary,
        )
        self.assertEqual(result["status"], UNUSUAL)
        self.assertIn("0.6", result["why"])
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run: `python -m unittest tests.test_ai_assessment -v`

Expected: import failure because `ai_assessment` does not exist.

- [ ] **Step 3: Implement constants, strict validation, sparse-history handling, and guardrails**

```python
NO_UNUSUAL = "NO UNUSUAL TEMPERATURE PATTERN DETECTED"
UNUSUAL = "UNUSUAL TEMPERATURE PATTERN DETECTED"
ALLOWED_STATUSES = {NO_UNUSUAL, UNUSUAL}

class AssessmentUnavailable(RuntimeError):
    pass

def validate_assessment(value):
    if not isinstance(value, dict) or set(value) != {"status", "why", "action"}:
        raise AssessmentUnavailable("invalid assessment fields")
    if value["status"] not in ALLOWED_STATUSES:
        raise AssessmentUnavailable("invalid assessment status")
    for field in ("why", "action"):
        sentence = value[field]
        if not isinstance(sentence, str) or not sentence.strip() or len(sentence.strip()) > 240:
            raise AssessmentUnavailable(f"invalid {field}")
        if "\n" in sentence or sentence.strip()[-1] not in ".?!":
            raise AssessmentUnavailable(f"{field} must be one sentence")
    return {key: value[key].strip() for key in ("status", "why", "action")}
```

Implement `apply_guardrails()` to replace contradictory model text when today's average is outside 36.1–37.2 °C or differs by at least 0.5 °C from the most recent earlier daily average. Implement `ensure_sparse_history_disclosure()` to replace `action` with `Collect readings on at least two earlier days before relying on the seven-day trend.` when fewer than two prior days are present.

- [ ] **Step 4: Run focused tests and verify GREEN**

Run: `python -m unittest tests.test_ai_assessment -v`

Expected: validation and guardrail tests pass.

- [ ] **Step 5: Write failing OpenRouter request tests**

```python
def test_request_sends_only_aggregate_summary(self):
    captured = {}
    def transport(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload, timeout=timeout)
        return {"choices": [{"message": {"content": json.dumps({
            "status": NO_UNUSUAL,
            "why": "Today's average is within the prototype range.",
            "action": "Continue collecting consistent measurements.",
        })}}]}
    result = request_temperature_assessment(SUMMARY, "secret", "chosen/model", transport)
    self.assertEqual(captured["url"], "https://openrouter.ai/api/v1/chat/completions")
    self.assertEqual(captured["timeout"], 20)
    self.assertNotIn("secret", json.dumps(captured["payload"]))
    self.assertEqual(result["status"], NO_UNUSUAL)

def test_request_rejects_malformed_openrouter_content(self):
    transport = lambda *_: {"choices": [{"message": {"content": "not-json"}}]}
    with self.assertRaises(AssessmentUnavailable):
        request_temperature_assessment(SUMMARY, "secret", "chosen/model", transport)
```

- [ ] **Step 6: Run the request tests and verify RED**

Run: `python -m unittest tests.test_ai_assessment -v`

Expected: failure because the request interface is not implemented.

- [ ] **Step 7: Implement the OpenRouter seam**

Implement `post_json()` with `urllib.request.Request`, `Authorization: Bearer <key>`, `Content-Type: application/json`, and JSON decoding. Implement `request_temperature_assessment()` to require configuration, create a system instruction containing the exact schema and non-diagnostic rules, serialize only `summary` in the user message, request a JSON object, parse `choices[0].message.content`, validate it, disclose sparse history, and apply guardrails. Wrap transport and response-shape errors as `AssessmentUnavailable` without including the API key.

- [ ] **Step 8: Run module tests and commit**

Run: `python -m unittest tests.test_ai_assessment -v`

Expected: all module tests pass.

Commit: `git add ai_assessment.py tests && git commit -m "feat: add validated OpenRouter assessment module"`

---

### Task 2: Aggregation, Persistence, and Flask Endpoints

**Files:**
- Modify: `app.py`
- Create: `tests/test_app.py`

**Interfaces:**
- Consumes: the Task 1 `request_temperature_assessment()` interface and SQLite readings.
- Produces: `build_assessment_summary(conn, today) -> dict | None`, `load_saved_assessment(conn) -> dict | None`, `POST /api/assessment`, and an `assessment` member in `GET /api/data`.

- [ ] **Step 1: Write failing database and no-data endpoint tests**

```python
class AppAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        app_module.DB_PATH = Path(self.temp_dir.name) / "test.db"
        app_module.init_db()
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_no_reading_today_returns_insufficient_without_ai_call(self):
        with patch.object(app_module, "request_temperature_assessment") as request_ai:
            response = self.client.post("/api/assessment", json={"celsius": 99})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "INSUFFICIENT DATA")
        request_ai.assert_not_called()

    def test_summary_uses_database_and_not_request_body(self):
        self._insert(36.8, datetime.now().isoformat(timespec="seconds"))
        with patch.object(app_module, "request_temperature_assessment", return_value=VALID_RESULT) as request_ai:
            self.client.post("/api/assessment", json={"today_avg": 99})
        summary = request_ai.call_args.args[0]
        self.assertEqual(summary["today_avg"], 36.8)
        self.assertNotIn(99, [summary["today_avg"]])
```

- [ ] **Step 2: Run endpoint tests and verify RED**

Run: `python -m unittest tests.test_app -v`

Expected: failures because the table and endpoint do not exist.

- [ ] **Step 3: Add the singleton assessment table and aggregation helpers**

Extend `init_db()` with:

```sql
CREATE TABLE IF NOT EXISTS ai_assessment (
    singleton_id      INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    status            TEXT NOT NULL,
    why               TEXT NOT NULL,
    action             TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    newest_reading_id  INTEGER NOT NULL,
    data_through       TEXT NOT NULL
)
```

Implement `build_assessment_summary()` using today's average plus ordered averages for the seven calendar days including today. Return `None` when today has no readings. Implement `save_assessment()` as `INSERT ... ON CONFLICT(singleton_id) DO UPDATE` and `load_saved_assessment()` with an `outdated` boolean derived from the current newest reading ID.

- [ ] **Step 4: Implement `POST /api/assessment` and extend `/api/data`**

The endpoint ignores the request body, reads SQLite, returns a local **INSUFFICIENT DATA** object when appropriate, obtains mandatory environment configuration, calls Task 1's interface, saves only valid results, and returns them. Catch `AssessmentUnavailable`, log the detailed exception with `app.logger.exception`, and return `{"status": "AI UNAVAILABLE", "why": "The AI assessment could not be generated.", "action": "Check the server configuration or try again."}` with HTTP 503. Add the saved assessment or `null` to `/api/data`.

- [ ] **Step 5: Run endpoint tests and verify GREEN**

Run: `python -m unittest tests.test_app -v`

Expected: aggregation and no-data tests pass.

- [ ] **Step 6: Add failing persistence, error, and outdated tests**

Add tests that create an assessment, construct a fresh Flask test client using the same database, and verify the result remains available; insert a newer reading and verify `assessment.outdated is True`; omit environment variables and verify HTTP 503 plus public **AI UNAVAILABLE** without secret details.

- [ ] **Step 7: Run tests RED, complete persistence/error behavior, then run GREEN**

Run before implementation: `python -m unittest tests.test_app -v`

Expected: new persistence/error/outdated assertions fail.

Run after implementation: `python -m unittest tests.test_app -v`

Expected: all Flask tests pass.

- [ ] **Step 8: Commit**

Commit: `git add app.py tests/test_app.py && git commit -m "feat: persist and expose AI temperature assessments"`

---

### Task 3: Dashboard Card and Confirmation Flow

**Files:**
- Modify: `index.html`
- Create: `tests/test_dashboard.py`

**Interfaces:**
- Consumes: `assessment` from `GET /api/data` and empty `POST /api/assessment` responses.
- Produces: bottom assessment card, accessible confirmation modal, loading state, result rendering, freshness metadata, disclaimer, and retry behavior.

- [ ] **Step 1: Write failing static dashboard contract tests**

```python
class DashboardContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = Path("index.html").read_text(encoding="utf-8")

    def test_assessment_card_is_below_chart_and_above_footer(self):
        chart = self.html.index('aria-labelledby="weekly-title"')
        card = self.html.index('id="ai-assessment"')
        footer = self.html.index('id="footer-note"')
        self.assertLess(chart, card)
        self.assertLess(card, footer)

    def test_confirmation_and_disclaimer_are_present(self):
        self.assertIn('role="dialog"', self.html)
        self.assertIn("Send to AI", self.html)
        self.assertIn("uses skin-sensor data and is not a medical diagnosis", self.html)

    def test_ai_is_only_requested_from_confirm_handler(self):
        self.assertIn("fetch('/api/assessment', { method: 'POST' })", self.html)
        self.assertIn("Analyzing…", self.html)
```

- [ ] **Step 2: Run contract tests and verify RED**

Run: `python -m unittest tests.test_dashboard -v`

Expected: failures because the assessment markup and script are absent.

- [ ] **Step 3: Add the card and accessible styled modal**

Add the assessment card directly after the chart section. Give the modal `role="dialog"`, `aria-modal="true"`, a labeled heading, **Cancel**, and **Send to AI**. Add styles for neutral, unusual, unavailable, insufficient, loading, and outdated states while matching the existing monochrome dashboard.

- [ ] **Step 4: Add rendering and manual request JavaScript**

Implement `renderAssessment(assessment)`, modal open/close handlers, Escape and backdrop cancellation, and a confirmed submission handler. The handler disables the button and sets **Analyzing…**, sends an empty POST, renders success or **AI UNAVAILABLE**, restores the button, then relies on normal `/api/data` refreshes for persisted state. Do not call `/api/assessment` from `loadData()` or any timer.

- [ ] **Step 5: Run contract tests and commit**

Run: `python -m unittest tests.test_dashboard -v`

Expected: all dashboard contract tests pass.

Commit: `git add index.html tests/test_dashboard.py && git commit -m "feat: add confirmed AI assessment dashboard flow"`

---

### Task 4: Configuration Documentation and Full Verification

**Files:**
- Modify: `README.md`
- Modify: `requirements.txt` only if verification shows a missing runtime dependency; standard-library HTTP should require no change.

**Interfaces:**
- Consumes: completed backend and frontend behavior.
- Produces: operator instructions for mandatory server-only OpenRouter configuration and a verified feature.

- [ ] **Step 1: Add README configuration and usage**

Document PowerShell setup without a real key:

```powershell
$env:OPENROUTER_API_KEY = "your-openrouter-api-key"
$env:OPENROUTER_MODEL = "provider/model-id"
python app.py
```

Explain that clicking the bottom assessment button and confirming sends only aggregate averages, costs are not automatic, the result is persisted locally, and the prototype is not medical advice.

- [ ] **Step 2: Run the complete automated suite**

Run: `python -m unittest discover -s tests -v`

Expected: all tests pass with no errors or failures.

- [ ] **Step 3: Run syntax and whitespace verification**

Run: `python -m py_compile app.py ai_assessment.py`

Expected: exit code 0.

Run: `git diff --check`

Expected: no output.

- [ ] **Step 4: Run a controlled Flask smoke test**

Use Flask's test client with a temporary SQLite database and a patched `request_temperature_assessment` result to insert today's reading, call `POST /api/assessment`, then call `GET /api/data`. Verify HTTP 200, the saved result, timestamps, and `outdated: false`; insert another reading and verify `outdated: true` without a second mocked AI call.

- [ ] **Step 5: Commit documentation and any verification fixes**

Commit: `git add README.md requirements.txt app.py ai_assessment.py index.html tests && git commit -m "docs: explain AI assessment configuration"`
