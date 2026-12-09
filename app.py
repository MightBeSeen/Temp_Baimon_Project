"""
Body Temperature Monitor - local backend server.

What it does:
  1. Stores body-temperature readings from your ESP32 in Celsius in a local SQLite file.
  2. Serves the dashboard (index.html) and the data it needs.

Run it:   python app.py
Then open http://localhost:5000 in your browser.
"""

import getpass
import hashlib
import json
import math
import os
import sqlite3
import sys
import threading
import webbrowser
from contextlib import closing
from datetime import datetime, date, timedelta
from pathlib import Path

from flask import Flask, request, jsonify, send_from_directory

from ai_assessment import (
    AssessmentUnavailable,
    NOT_ENOUGH_DATA,
    classify_temperature_status,
    current_state_for,
    request_general_answer,
    request_temperature_assessment,
)

ASSESSMENT_FORMAT_VERSION = 3

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "body_temperature.db"
LEGACY_DB_PATH = BASE_DIR / "heartbeat.db"
ENV_PATH = BASE_DIR / ".env"


def load_local_env():
    """Load the two local OpenRouter settings without overriding shell values."""
    if not ENV_PATH.exists():
        return
    for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in {"OPENROUTER_API_KEY", "OPENROUTER_MODEL"}:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if value:
            os.environ.setdefault(key, value)


load_local_env()

DEFAULT_MODEL = "google/gemini-2.5-flash-lite"


def pick_option(title, options):
    """Arrow-key menu: Up/Down move, Enter select, hotkeys, Esc cancel.

    Returns the chosen option key, or None on cancel. Falls back to a numbered
    text prompt when input is not an interactive Windows console.
    """
    keys = [key for key, _ in options]
    try:
        import msvcrt
        interactive = sys.stdin.isatty()
    except ImportError:
        interactive = False

    if not interactive:
        print(title)
        for key, label in options:
            print(f"  {key}. {label}")
        print("  C. Cancel")
        while True:
            choice = input(f"Choose [{keys[0]}]: ").strip().upper() or keys[0]
            if choice == "C":
                return None
            if choice in keys:
                return choice
            print(f"Please choose one of: {', '.join(keys)}, C.")

    os.system("")  # turns on ANSI colors in the Windows console
    selected = 0
    print(f"\n  {title}\n")
    sys.stdout.write("\x1b[?25l")  # hide cursor while the menu is shown
    try:
        while True:
            for i, (key, label) in enumerate(options):
                if i == selected:
                    print(f"\x1b[2K\x1b[30;46m> {key}  {label}\x1b[0m")
                else:
                    print(f"\x1b[2K  {key}  {label}")
            print("\n  ↑↓ move · Enter select · Esc cancel")
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):  # arrow keys arrive as two characters
                arrow = msvcrt.getwch()
                if arrow == "H":
                    selected = (selected - 1) % len(options)
                elif arrow == "P":
                    selected = (selected + 1) % len(options)
            elif ch == "\r":
                return keys[selected]
            elif ch == "\x1b" or ch.upper() == "C":
                return None
            elif ch in keys:
                return ch
            # Move the cursor back up so the menu redraws in place.
            sys.stdout.write(f"\x1b[{len(options) + 2}F")
    finally:
        sys.stdout.write("\x1b[?25h")


def ask_for_api_key():
    """If no OpenRouter key is configured, offer to enter one or skip AI."""
    if os.environ.get("OPENROUTER_API_KEY", "").strip():
        return
    choice = pick_option(
        "No OpenRouter API key found. The AI features need one.",
        [("1", "Enter my OpenRouter API key"), ("2", "Don't have one (skip AI)")],
    )
    if choice != "1":
        print("Skipping AI. The dashboard still works; the AI buttons are unavailable.")
        return
    prompt = "Paste your API key (hidden), then press Enter: "
    # Windows getpass reads the console directly, so piped input needs input().
    read_key = getpass.getpass if sys.stdin.isatty() else input
    key = read_key(prompt).strip()
    if not key:
        print("No key entered. Skipping AI.")
        return
    model = os.environ.get("OPENROUTER_MODEL") or DEFAULT_MODEL
    ENV_PATH.write_text(
        f"OPENROUTER_API_KEY={key}\nOPENROUTER_MODEL={model}\n", encoding="utf-8"
    )
    os.environ["OPENROUTER_API_KEY"] = key
    os.environ["OPENROUTER_MODEL"] = model
    print(f"Saved key ...{key[-4:]} (model {model}) to .env.")

app = Flask(__name__)
# No CORS: the dashboard is served from this same server, and the USB bridge
# is not a browser, so other websites must not be allowed to call this API.


# ---------------------------------------------------------------------------
# Database setup
# ---------------------------------------------------------------------------
def get_db():
    # timeout=10 -> if the database is briefly locked, wait up to 10s for it
    # to free up instead of failing immediately.
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    # WAL mode lets readers and one writer work at the same time, which
    # greatly reduces "database is locked" errors.
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """Create the readings table and migrate the legacy heartbeat column if needed."""
    if LEGACY_DB_PATH.exists() and not DB_PATH.exists():
        # Copy the legacy database before opening the new path so existing Celsius
        # measurements are retained even if the old file is in use.
        with sqlite3.connect(LEGACY_DB_PATH) as legacy_conn, sqlite3.connect(DB_PATH) as new_conn:
            legacy_conn.backup(new_conn)

    with closing(get_db()) as conn, conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS readings (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                celsius     REAL    NOT NULL,
                recorded_at TEXT    NOT NULL   -- ISO timestamp, e.g. 2026-07-14T10:42:00
            )
            """
        )

        columns = {row["name"] for row in conn.execute("PRAGMA table_info(readings)")}
        if "bpm" in columns and "celsius" not in columns:
            conn.execute("ALTER TABLE readings RENAME COLUMN bpm TO celsius")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_assessment (
                singleton_id      INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                status            TEXT NOT NULL,
                why               TEXT NOT NULL,
                action             TEXT NOT NULL,
                created_at         TEXT NOT NULL,
                newest_reading_id  INTEGER NOT NULL,
                data_through       TEXT NOT NULL,
                format_version     INTEGER NOT NULL DEFAULT 3,
                data_signature     TEXT NOT NULL DEFAULT ''
            )
            """
        )
        assessment_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(ai_assessment)")
        }
        if "format_version" not in assessment_columns:
            # Older versions stored model-selected conclusions. Preserve them in
            # SQLite, but do not display them as deterministic status conclusions.
            conn.execute(
                "ALTER TABLE ai_assessment "
                "ADD COLUMN format_version INTEGER NOT NULL DEFAULT 1"
            )
        if "data_signature" not in assessment_columns:
            conn.execute(
                "ALTER TABLE ai_assessment "
                "ADD COLUMN data_signature TEXT NOT NULL DEFAULT ''"
            )

    # A previous attempted start may have created an empty new database before
    # this migration existed. Populate that empty database from the legacy data.
    if LEGACY_DB_PATH.exists():
        with closing(get_db()) as conn, conn:
            has_readings = conn.execute("SELECT EXISTS(SELECT 1 FROM readings)").fetchone()[0]
        if not has_readings:
            with sqlite3.connect(LEGACY_DB_PATH) as legacy_conn:
                legacy_columns = {row[1] for row in legacy_conn.execute("PRAGMA table_info(readings)")}
                value_column = "celsius" if "celsius" in legacy_columns else "bpm"
                legacy_readings = legacy_conn.execute(
                    f"SELECT {value_column}, recorded_at FROM readings ORDER BY id"
                ).fetchall()
            if legacy_readings:
                with closing(get_db()) as conn, conn:
                    conn.executemany(
                        "INSERT INTO readings (celsius, recorded_at) VALUES (?, ?)",
                        legacy_readings,
                    )


# ---------------------------------------------------------------------------
# API: the ESP32 sends readings here
# ---------------------------------------------------------------------------
@app.route("/api/reading", methods=["POST"])
def add_reading():
    """
    ESP32 posts JSON:  { "celsius": 36.7 }
    Optionally include a timestamp: { "celsius": 36.7, "recorded_at": "2026-07-14T10:42:00" }
    """
    payload = request.get_json(silent=True) or {}
    celsius = payload.get("celsius")

    if celsius is None:
        return jsonify({"error": "missing 'celsius' field"}), 400

    if isinstance(celsius, bool):
        return jsonify({"error": "'celsius' must be a number"}), 400
    try:
        celsius = float(celsius)
    except (TypeError, ValueError):
        return jsonify({"error": "'celsius' must be a number"}), 400
    # Rejects NaN/Infinity too, which would otherwise break the dashboard JSON.
    if not math.isfinite(celsius) or not 0.0 < celsius <= 50.0:
        return jsonify({"error": "'celsius' must be between 0 and 50"}), 400

    recorded_at = payload.get("recorded_at") or datetime.now().isoformat(timespec="seconds")
    try:
        datetime.fromisoformat(recorded_at)
    except (TypeError, ValueError):
        return jsonify({"error": "'recorded_at' must be an ISO timestamp"}), 400

    with closing(get_db()) as conn, conn:
        conn.execute(
            "INSERT INTO readings (celsius, recorded_at) VALUES (?, ?)",
            (celsius, recorded_at),
        )

    return jsonify({"status": "ok", "celsius": celsius, "recorded_at": recorded_at}), 201


# ---------------------------------------------------------------------------
# API: the dashboard reads its numbers from here
# ---------------------------------------------------------------------------
def build_assessment_summary(conn, today):
    """Return seven dated daily slots, including missing days and sample counts."""
    today_iso = today.isoformat()
    first_day = (today - timedelta(days=6)).isoformat()
    rows = conn.execute(
        """
        SELECT
            date(recorded_at) AS reading_date,
            AVG(celsius) AS average,
            COUNT(*) AS reading_count
        FROM readings
        WHERE date(recorded_at) BETWEEN ? AND ?
        GROUP BY date(recorded_at)
        ORDER BY date(recorded_at)
        """,
        (first_day, today_iso),
    ).fetchall()
    by_date = {row["reading_date"]: row for row in rows}
    daily_averages = []
    for offset in range(6, -1, -1):
        reading_date = today - timedelta(days=offset)
        reading_date_iso = reading_date.isoformat()
        row = by_date.get(reading_date_iso)
        label = "Today" if reading_date == today else reading_date.strftime("%A")
        daily_averages.append(
            {
                "date": reading_date_iso,
                "day": label,
                "celsius": round(row["average"], 1) if row else None,
                "reading_count": row["reading_count"] if row else 0,
            }
        )
    newest = conn.execute("SELECT id FROM readings ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "today_avg": daily_averages[-1]["celsius"],
        "daily_averages": daily_averages,
        "newest_reading_id": newest["id"] if newest else None,
    }


def assessment_data_signature(summary):
    """Fingerprint exactly the aggregate values that can influence the conclusion."""
    payload = {
        "today_avg": summary["today_avg"],
        "daily_averages": [
            {
                "date": item["date"],
                "day": item["day"],
                "celsius": item["celsius"],
                "reading_count": item["reading_count"],
            }
            for item in summary["daily_averages"]
        ],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def save_assessment(
    conn, assessment, created_at, newest_reading_id, data_through, data_signature
):
    """Replace the single saved assessment without modifying any readings."""
    conn.execute(
        """
        INSERT INTO ai_assessment (
            singleton_id, status, why, action, created_at,
            newest_reading_id, data_through, format_version, data_signature
        ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(singleton_id) DO UPDATE SET
            status = excluded.status,
            why = excluded.why,
            action = excluded.action,
            created_at = excluded.created_at,
            newest_reading_id = excluded.newest_reading_id,
            data_through = excluded.data_through,
            format_version = excluded.format_version,
            data_signature = excluded.data_signature
        WHERE excluded.newest_reading_id >= ai_assessment.newest_reading_id
        """,
        (
            assessment["trend"],
            assessment["current_state"],
            assessment["action"],
            created_at,
            newest_reading_id,
            data_through,
            ASSESSMENT_FORMAT_VERSION,
            data_signature,
        ),
    )


def load_saved_assessment(conn, summary=None):
    """Return the saved assessment with freshness derived from its aggregate input."""
    saved = conn.execute(
        """
        SELECT
            status, why, action, created_at, newest_reading_id,
            data_through, data_signature
        FROM ai_assessment
        WHERE singleton_id = 1 AND format_version = ?
        """,
        (ASSESSMENT_FORMAT_VERSION,),
    ).fetchone()
    if saved is None:
        return None

    if summary is None:
        summary = build_assessment_summary(conn, date.today())
    current_signature = assessment_data_signature(summary)
    return {
        "trend": saved["status"],
        "current_state": saved["why"],
        "action": saved["action"],
        "created_at": saved["created_at"],
        "data_through": saved["data_through"],
        "outdated": saved["data_signature"] != current_signature,
    }


@app.route("/api/assessment", methods=["POST"])
def create_assessment():
    """Build an assessment exclusively from readings stored by the server."""
    request_payload = request.get_json(silent=True) or {}
    with closing(get_db()) as conn:
        conn.execute("BEGIN")
        try:
            summary = build_assessment_summary(conn, date.today())
            newest = conn.execute(
                "SELECT id, recorded_at FROM readings ORDER BY id DESC LIMIT 1"
            ).fetchone()
            saved = load_saved_assessment(conn, summary)
        finally:
            conn.rollback()
    if (
        "newest_reading_id" in request_payload
        and request_payload["newest_reading_id"]
        != summary["newest_reading_id"]
    ):
        return (
            jsonify(
                {
                    "code": "DATA_CHANGED",
                    "error": "Temperature data changed — review the updated preview and confirm again.",
                }
            ),
            409,
        )
    summary_signature = assessment_data_signature(summary)
    if (
        "data_signature" in request_payload
        and request_payload["data_signature"] != summary_signature
    ):
        return (
            jsonify(
                {
                    "code": "DATA_CHANGED",
                    "error": "Temperature data changed — review the updated preview and confirm again.",
                }
            ),
            409,
        )
    locked_status = classify_temperature_status(summary)
    if locked_status == NOT_ENOUGH_DATA:
        return jsonify(
            {
                "trend": NOT_ENOUGH_DATA,
                "current_state": (
                    current_state_for(summary["today_avg"])
                    if summary["today_avg"] is not None
                    else "Today's average is not available."
                ),
                "action": (
                    "Collect a reading today before analyzing the status."
                    if summary["today_avg"] is None
                    else "Collect a reading on an earlier day before analyzing the status."
                ),
            }
        )

    if saved is not None and not saved["outdated"]:
        saved["reused"] = True
        return jsonify(saved)

    try:
        api_key = os.environ.get("OPENROUTER_API_KEY")
        model = os.environ.get("OPENROUTER_MODEL")
        if not api_key or not api_key.strip():
            raise AssessmentUnavailable("OPENROUTER_API_KEY is required")
        if not model or not model.strip():
            raise AssessmentUnavailable("OPENROUTER_MODEL is required")
        assessment = request_temperature_assessment(
            summary, locked_status, api_key, model
        )
        assessment["trend"] = locked_status
        assessment["current_state"] = current_state_for(summary["today_avg"])
    except AssessmentUnavailable as exc:
        app.logger.error("AI action generation failed: %s", exc)
        return (
            jsonify({"error": "AI unavailable — check server side"}),
            503,
        )

    created_at = datetime.now().isoformat(timespec="seconds")
    with closing(get_db()) as conn, conn:
        save_assessment(
            conn,
            assessment,
            created_at,
            newest["id"],
            newest["recorded_at"],
            summary_signature,
        )
        persisted = load_saved_assessment(conn)
    return jsonify(persisted)


@app.route("/api/data")
def get_data():
    """Returns everything the dashboard needs, computed from the database."""
    today = date.today()

    with closing(get_db()) as conn:
        # Average temperature today
        today_avg = conn.execute(
            "SELECT AVG(celsius) FROM readings WHERE date(recorded_at) = ?",
            (today.isoformat(),),
        ).fetchone()[0]

        # Weekly average (last 7 days including today)
        week_ago = (today - timedelta(days=6)).isoformat()
        weekly_avg = conn.execute(
            "SELECT AVG(celsius) FROM readings WHERE date(recorded_at) >= ?",
            (week_ago,),
        ).fetchone()[0]

        # Latest single measurement
        latest = conn.execute(
            "SELECT celsius, recorded_at FROM readings ORDER BY id DESC LIMIT 1"
        ).fetchone()

        # Per-day average for the last 7 days, in order
        weekly = []
        for i in range(6, -1, -1):
            day = today - timedelta(days=i)
            avg = conn.execute(
                "SELECT AVG(celsius) FROM readings WHERE date(recorded_at) = ?",
                (day.isoformat(),),
            ).fetchone()[0]
            label = "Today" if i == 0 else day.strftime("%a")
            weekly.append({"day": label, "celsius": round(avg, 1) if avg is not None else None})

        analysis_summary = build_assessment_summary(conn, today)
        assessment = load_saved_assessment(conn, analysis_summary)
        analysis_summary["data_signature"] = assessment_data_signature(
            analysis_summary
        )

    return jsonify(
        {
            "today_avg": round(today_avg, 1) if today_avg is not None else None,
            "weekly_avg": round(weekly_avg, 1) if weekly_avg is not None else None,
            "latest": {
                "celsius": round(latest["celsius"], 1) if latest else None,
                "recorded_at": latest["recorded_at"] if latest else None,
            },
            "weekly": weekly,
            "assessment": assessment,
            "analysis_summary": analysis_summary,
            "ai_model": os.environ.get("OPENROUTER_MODEL"),
        }
    )


@app.route("/api/ask", methods=["POST"])
def ask_ai():
    """Answer one ephemeral question using server-owned dashboard context."""
    if not request.is_json:
        return jsonify({"error": "A JSON request body is required."}), 400
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "A valid JSON object is required."}), 400
    question = payload.get("question")
    if not isinstance(question, str) or not question.strip():
        return jsonify({"error": "Question is required."}), 400
    question = question.strip()
    if len(question) > 500:
        return jsonify({"error": "Question must be 500 characters or fewer."}), 400

    with closing(get_db()) as conn:
        summary = build_assessment_summary(conn, date.today())
    locked_status = classify_temperature_status(summary)

    try:
        answer = request_general_answer(
            question,
            summary,
            locked_status,
            os.environ.get("OPENROUTER_API_KEY"),
            os.environ.get("OPENROUTER_MODEL"),
        )
    except AssessmentUnavailable as exc:
        app.logger.error("AI question answering failed: %s", exc)
        return jsonify({"error": "AI unavailable — check server side"}), 503
    return jsonify(answer)


# ---------------------------------------------------------------------------
# Serve the dashboard itself
# ---------------------------------------------------------------------------
@app.route("/")
def dashboard():
    return send_from_directory(BASE_DIR, "index.html")


if __name__ == "__main__":
    ask_for_api_key()
    init_db()
    # Open the dashboard once the server has had a moment to start.
    threading.Timer(1.5, webbrowser.open, ["http://localhost:5000"]).start()
    print("Body temperature server running at  http://localhost:5000")
    print("Database file:", DB_PATH)
    # host=0.0.0.0 so the ESP32 on your network can reach this PC
    # debug=False: the Flask debugger would let anyone on the network run code.
    app.run(host="0.0.0.0", port=5000, debug=False)
