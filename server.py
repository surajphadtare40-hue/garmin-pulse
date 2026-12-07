#!/usr/bin/env python3
"""
Local Windows/Mac/Linux Backend for Garmin Pulse PWA
- Keeps GARMIN_PERSONAL_API_KEY strictly on the backend (.env / env var).
- Stores data in local SQLite (garmin_pulse.db).
- Supports manual sync (POST /api/sync) and serves the installable iPhone PWA.
"""
import http.server
import json
import os
import socketserver
import sqlite3
from pathlib import Path
from garmin_personal_api import GarminPersonalClient, GarminPersonalAPIError, init_db, sync_personal_api_to_db

_HERE = Path(__file__).resolve().parent
ROOT_DIR = _HERE.parent if _HERE.name == 'backend' else _HERE
DB_PATH = ROOT_DIR / "garmin_pulse.db"
SEED_JSON = ROOT_DIR / "garmin_data.json"
PORT = int(os.environ.get("GARMIN_PULSE_PORT", "8765"))


def load_env_file():
    env_path = ROOT_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def build_combined_payload() -> dict:
    existing = {}
    if SEED_JSON.exists():
        try:
            existing = json.loads(SEED_JSON.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    merged = {d["date"]: d for d in existing.get("days", []) if d.get("date")}
    last_sync = existing.get("lastSyncedAt")

    if DB_PATH.exists():
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        acts_by_date = {}
        for a in conn.execute("SELECT * FROM activities"):
            acts_by_date.setdefault(a["date"], []).append({
                "name": a["name"],
                "type": a["type"],
                "durationMin": a["duration_min"],
                "distanceKm": a["distance_km"],
                "avgHr": a["avg_hr"],
                "maxHr": a["max_hr"],
                "calories": a["calories"],
                "strain": a["strain"],
                "hrZones": json.loads(a["hr_zones_json"] or "[20,30,30,15,5]"),
            })
        for row in conn.execute("SELECT * FROM daily_metrics ORDER BY date ASC"):
            dk = row["date"]
            merged[dk] = {
                "date": dk,
                "label": dk[5:],
                "source": row["source"],
                "hrv": row["hrv"],
                "rhr": row["rhr"],
                "resp": row["resp"],
                "spo2": row["spo2"],
                "vo2Max": row["vo2_max"],
                "weightKg": row["weight_kg"],
                "bodyBatteryMax": row["body_battery_max"],
                "stressAvg": row["stress_avg"],
                "sleepSec": row["sleep_sec"],
                "sleepNeedSec": row["sleep_need_sec"],
                "sleepDeepSec": row["sleep_deep_sec"],
                "sleepRemSec": row["sleep_rem_sec"],
                "sleepLightSec": row["sleep_light_sec"],
                "sleepAwakeSec": row["sleep_awake_sec"],
                "caloriesTotal": row["calories_total"],
                "caloriesActive": row["calories_active"],
                "steps": row["steps"],
                "moderateMin": row["moderate_min"],
                "vigorousMin": row["vigorous_min"],
                "activities": acts_by_date.get(dk, []),
            }
        log_row = conn.execute("SELECT synced_at FROM sync_log WHERE status='success' ORDER BY id DESC LIMIT 1").fetchone()
        if log_row:
            last_sync = log_row["synced_at"]
        conn.close()

    days = [merged[k] for k in sorted(merged.keys())]
    return {
        "source": "Garmin Personal API" if last_sync else existing.get("source", "Sample Data"),
        "device": "Garmin Forerunner 570",
        "lastSyncedAt": last_sync,
        "behaviorInsights": existing.get("behaviorInsights", []),
        "days": days,
    }


class GarminPulseHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT_DIR), **kwargs)

    def _send_json(self, code: int, obj: dict):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/data"):
            self._send_json(200, build_combined_payload())
            return
        if self.path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self):
        if self.path == "/api/sync":
            api_key = os.environ.get("GARMIN_PERSONAL_API_KEY", "")
            if not api_key:
                self._send_json(400, {"ok": False, "error": "Set GARMIN_PERSONAL_API_KEY in .env on your laptop."})
                return
            try:
                client = GarminPersonalClient(api_key)
                res = sync_personal_api_to_db(client, DB_PATH, days_back=14)
                payload = build_combined_payload()
                SEED_JSON.write_text(json.dumps(payload), encoding="utf-8")
                self._send_json(200, {"ok": True, **res})
            except GarminPersonalAPIError as exc:
                self._send_json(502, {"ok": False, "error": str(exc)})
            return
        self._send_json(404, {"ok": False, "error": "Not found"})


if __name__ == "__main__":
    load_env_file()
    init_db(DB_PATH).close()
    print(f"Garmin Pulse Local Server running at http://0.0.0.0:{PORT}")
    with socketserver.TCPServer(("0.0.0.0", PORT), GarminPulseHandler) as httpd:
        httpd.serve_forever()
