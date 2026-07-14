# Project: ESP32 Heartbeat Monitor

## Project Structure
- **Backend:** Python (`app.py`)
- **Database:** SQLite (`heartbeat.db`)
- **Frontend:** Vanilla HTML (`index.html`)
- **Hardware:** ESP32 (`esp32_heartbeat/`)

## Commands
- Run Server: `python app.py`

## Agent Rules (KEEP IT SIMPLE)
1. **Simplicity First:** Write the simplest code possible. Do not overengineer or unnecessarily future-proof. Focus purely on making the system stable and functional.
2. **Strict Boundaries:** 
   - Handle API and Web Logic strictly in `app.py`.
   - Handle the UI/Frontend strictly in `index.html`.
   - Handle microcontroller code strictly within the `esp32_heartbeat/` folder.
   - Do NOT modify or interact with the `.agents` and `.claude` directories.
3. **No Extra Dependencies:** For both Python and the Frontend, stick to the existing setup. Do not install new packages (`pip install`) or pull in external libraries unless explicitly authorized.
4. **Database Safety:** Do not delete or overwrite data in `heartbeat.db`. Always ask for permission and notify me before modifying the database schema.
5. **Communication:** Explain code, report status updates, and write code comments in English.