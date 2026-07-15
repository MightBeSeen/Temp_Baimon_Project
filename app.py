"""
Body Temperature Monitor - local backend server.

What it does:
  1. Stores body-temperature readings from your ESP32 in Celsius in a local SQLite file.
  2. Serves the dashboard (index.html) and the data it needs.

Run it:   python app.py
Then open http://localhost:5000 in your browser.
"""

import os
import sqlite3
from contextlib import closing
from datetime import datetime, date, timedelta
from pathlib import Path

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

from ai_assessment import (
    AssessmentUnavailable,
    request_temperature_assessment,
    validate_assessment,
)

BASE_DIR = Path(__file__).parent
DB_PATH = BASE_DIR / "body_temperature.db"
LEGACY_DB_PATH = BASE_DIR / "heartbeat.db"

app = Flask(__name__)
CORS(app)  # lets the ESP32 (a different device) post to this server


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
                data_through       TEXT NOT NULL
            )
            """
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

    try:
        celsius = float(celsius)
    except (TypeError, ValueError):
        return jsonify({"error": "'celsius' must be a number"}), 400

    recorded_at = payload.get("recorded_at") or datetime.now().isoformat(timespec="seconds")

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
    """Return today's average and available daily averages from the last week."""
    today_iso = today.isoformat()
    first_day = (today - timedelta(days=6)).isoformat()
    rows = conn.execute(
        """
        SELECT date(recorded_at) AS reading_date, AVG(celsius) AS average
        FROM readings
        WHERE date(recorded_at) BETWEEN ? AND ?
        GROUP BY date(recorded_at)
        ORDER BY date(recorded_at)
        """,
        (first_day, today_iso),
    ).fetchall()
    if not rows or rows[-1]["reading_date"] != today_iso:
        return None

    daily_averages = []
    for row in rows:
        reading_date = date.fromisoformat(row["reading_date"])
        label = "Today" if reading_date == today else reading_date.strftime("%A")
        daily_averages.append(
            {
                "date": row["reading_date"],
                "day": label,
                "celsius": round(row["average"], 1),
            }
        )
    return {
        "today_avg": daily_averages[-1]["celsius"],
        "daily_averages": daily_averages,
    }


def save_assessment(
    conn, assessment, created_at, newest_reading_id, data_through
):
    """Replace the single saved assessment without modifying any readings."""
    conn.execute(
        """
        INSERT INTO ai_assessment (
            singleton_id, status, why, action, created_at,
            newest_reading_id, data_through
        ) VALUES (1, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(singleton_id) DO UPDATE SET
            status = excluded.status,
            why = excluded.why,
            action = excluded.action,
            created_at = excluded.created_at,
            newest_reading_id = excluded.newest_reading_id,
            data_through = excluded.data_through
        WHERE excluded.newest_reading_id >= ai_assessment.newest_reading_id
        """,
        (
            assessment["status"],
            assessment["why"],
            assessment["action"],
            created_at,
            newest_reading_id,
            data_through,
        ),
    )


def load_saved_assessment(conn):
    """Return the public saved assessment with freshness derived from reading IDs."""
    saved = conn.execute(
        """
        SELECT status, why, action, created_at, newest_reading_id, data_through
        FROM ai_assessment
        WHERE singleton_id = 1
        """
    ).fetchone()
    if saved is None:
        return None

    newest = conn.execute("SELECT id FROM readings ORDER BY id DESC LIMIT 1").fetchone()
    current_newest_id = newest["id"] if newest else None
    return {
        "status": saved["status"],
        "why": saved["why"],
        "action": saved["action"],
        "created_at": saved["created_at"],
        "data_through": saved["data_through"],
        "outdated": saved["newest_reading_id"] != current_newest_id,
    }


@app.route("/api/assessment", methods=["POST"])
def create_assessment():
    """Build an assessment exclusively from readings stored by the server."""
    with closing(get_db()) as conn:
        conn.execute("BEGIN")
        try:
            summary = build_assessment_summary(conn, date.today())
            newest = conn.execute(
                "SELECT id, recorded_at FROM readings ORDER BY id DESC LIMIT 1"
            ).fetchone()
        finally:
            conn.rollback()
    if summary is None:
        return jsonify(
            {
                "status": "INSUFFICIENT DATA",
                "why": "No body temperature readings are available for today.",
                "action": "Collect a reading before requesting an AI assessment.",
            }
        )

    try:
        api_key = os.environ.get("OPENROUTER_API_KEY")
        model = os.environ.get("OPENROUTER_MODEL")
        if not api_key or not api_key.strip():
            raise AssessmentUnavailable("OPENROUTER_API_KEY is required")
        if not model or not model.strip():
            raise AssessmentUnavailable("OPENROUTER_MODEL is required")
        assessment = validate_assessment(
            request_temperature_assessment(summary, api_key, model)
        )
    except AssessmentUnavailable:
        app.logger.exception("Temperature assessment generation failed")
        return (
            jsonify(
                {
                    "status": "AI UNAVAILABLE",
                    "why": "The AI assessment could not be generated.",
                    "action": "Check the server configuration or try again.",
                }
            ),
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

        assessment = load_saved_assessment(conn)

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
        }
    )


# ---------------------------------------------------------------------------
# Serve the dashboard itself
# ---------------------------------------------------------------------------
@app.route("/")
def dashboard():
    return send_from_directory(BASE_DIR, "index.html")


if __name__ == "__main__":
    init_db()
    print("Body temperature server running at  http://localhost:5000")
    print("Database file:", DB_PATH)
    # host=0.0.0.0 so the ESP32 on your network can reach this PC
    app.run(host="0.0.0.0", port=5000, debug=True)
