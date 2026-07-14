"""
Body Temperature Monitor - local backend server.

What it does:
  1. Stores body-temperature readings from your ESP32 in Celsius in a local SQLite file.
  2. Serves the dashboard (index.html) and the data it needs.

Run it:   python app.py
Then open http://localhost:5000 in your browser.
"""

import sqlite3
from datetime import datetime, date, timedelta
from pathlib import Path

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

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

    with get_db() as conn:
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

    # A previous attempted start may have created an empty new database before
    # this migration existed. Populate that empty database from the legacy data.
    if LEGACY_DB_PATH.exists():
        with get_db() as conn:
            has_readings = conn.execute("SELECT EXISTS(SELECT 1 FROM readings)").fetchone()[0]
        if not has_readings:
            with sqlite3.connect(LEGACY_DB_PATH) as legacy_conn:
                legacy_columns = {row[1] for row in legacy_conn.execute("PRAGMA table_info(readings)")}
                value_column = "celsius" if "celsius" in legacy_columns else "bpm"
                legacy_readings = legacy_conn.execute(
                    f"SELECT {value_column}, recorded_at FROM readings ORDER BY id"
                ).fetchall()
            if legacy_readings:
                with get_db() as conn:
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

    with get_db() as conn:
        conn.execute(
            "INSERT INTO readings (celsius, recorded_at) VALUES (?, ?)",
            (celsius, recorded_at),
        )

    return jsonify({"status": "ok", "celsius": celsius, "recorded_at": recorded_at}), 201


# ---------------------------------------------------------------------------
# API: the dashboard reads its numbers from here
# ---------------------------------------------------------------------------
@app.route("/api/data")
def get_data():
    """Returns everything the dashboard needs, computed from the database."""
    today = date.today()

    with get_db() as conn:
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

    return jsonify(
        {
            "today_avg": round(today_avg, 1) if today_avg is not None else None,
            "weekly_avg": round(weekly_avg, 1) if weekly_avg is not None else None,
            "latest": {
                "celsius": round(latest["celsius"], 1) if latest else None,
                "recorded_at": latest["recorded_at"] if latest else None,
            },
            "weekly": weekly,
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
