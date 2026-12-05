#!/usr/bin/env python3
"""
Garmin Pulse — Local Auto-Sync Bridge
Pulls your last 7 days of Garmin Connect data automatically using python-garminconnect
and serves the WHOOP-style dashboard at http://localhost:8765 so you can bookmark it.
"""
import datetime
import getpass
import http.server
import json
import os
import socketserver
import time
from pathlib import Path

try:
    from garminconnect import Garmin
except ImportError:
    print("Missing dependency. Run: pip install garminconnect")
    raise SystemExit(1)

PORT = int(os.environ.get("GARMIN_PULSE_PORT", "8765"))
TOKEN_DIR = Path.home() / ".garminconnect"
HTML_PATH = Path(__file__).parent / "whoop_garmin_dashboard.html"
CACHE_TTL_SEC = 900  # 15 minutes

_cache = {"ts": 0.0, "payload": None}


def get_client():
    client = Garmin()
    if TOKEN_DIR.exists():
        try:
            client.login(str(TOKEN_DIR))
            return client
        except Exception:
            pass
    email = os.environ.get("GARMIN_EMAIL") or input("Garmin Connect Email: ").strip()
    password = os.environ.get("GARMIN_PASSWORD") or getpass.getpass("Garmin Connect Password: ")
    client = Garmin(email, password)
    client.login()
    client.garth.dump(str(TOKEN_DIR))
    print(f"Saved Garmin session tokens to {TOKEN_DIR}")
    return client


def estimate_strain(duration_min, avg_hr):
    if not duration_min:
        return 0.0
    hr_factor = max(0.4, ((avg_hr or 120) - 95) / 65)
    return round(min(20.5, max(2.0, (duration_min / 18.0) * hr_factor * 3.2)), 1)


def fetch_garmin_days(client, num_days=7):
    today = datetime.date.today()
    days = []
    start_str = (today - datetime.timedelta(days=num_days - 1)).isoformat()
    end_str = today.isoformat()

    activities_by_day = {}
    try:
        acts = client.get_activities_by_date(start_str, end_str) or []
        for a in acts:
            d = (a.get("startTimeLocal") or "")[:10]
            dur_min = round((a.get("duration") or 0) / 60)
            avg_hr = round(a.get("averageHR") or 0)
            max_hr = round(a.get("maxHR") or 0)
            cals = round(a.get("calories") or 0)
            activities_by_day.setdefault(d, []).append({
                "name": a.get("activityName") or "Workout",
                "type": (a.get("activityType") or {}).get("typeKey", "Activity").replace("_", " ").title(),
                "durationMin": dur_min,
                "avgHr": avg_hr,
                "maxHr": max_hr,
                "calories": cals,
                "strain": estimate_strain(dur_min, avg_hr),
            })
    except Exception as exc:
        print(f"Warning: could not fetch activities: {exc}")

    for offset in range(num_days - 1, -1, -1):
        d = today - datetime.timedelta(days=offset)
        ds = d.isoformat()
        label = "Today" if offset == 0 else ("Yesterday" if offset == 1 else d.strftime("%b %d"))

        stats = {}
        sleep = {}
        hrv_val = 60
        try:
            stats = client.get_stats(ds) or {}
        except Exception:
            pass
        try:
            sleep = client.get_sleep_data(ds) or {}
        except Exception:
            pass
        try:
            hrv_resp = client.get_hrv_data(ds) or {}
            hrv_summary = hrv_resp.get("hrvSummary") or {}
            hrv_val = round(hrv_summary.get("lastNightAvg") or hrv_summary.get("weeklyAvg") or 60)
        except Exception:
            pass

        daily_sleep = sleep.get("dailySleepDTO") or {}
        deep = daily_sleep.get("deepSleepSeconds") or 0
        rem = daily_sleep.get("remSleepSeconds") or 0
        light = daily_sleep.get("lightSleepSeconds") or 0
        awake = daily_sleep.get("awakeSleepSeconds") or 0
        total_sleep = daily_sleep.get("sleepTimeSeconds") or (deep + rem + light)

        days.append({
            "date": ds,
            "label": label,
            "hrv": hrv_val,
            "rhr": round(stats.get("restingHeartRate") or 52),
            "resp": round(daily_sleep.get("averageRespirationValue") or 14.5, 1),
            "spo2": round(daily_sleep.get("averageSpO2Value") or stats.get("averageSpo2") or 98),
            "vo2Max": round(stats.get("vo2MaxValue") or 52),
            "bodyBatteryMax": round(stats.get("bodyBatteryHighestValue") or 80),
            "stressAvg": round(stats.get("averageStressLevel") or 25),
            "sleepSec": total_sleep,
            "sleepNeedSec": 28800,
            "sleepDeepSec": deep,
            "sleepRemSec": rem,
            "sleepLightSec": light,
            "sleepAwakeSec": awake,
            "caloriesActive": round(stats.get("activeKilocalories") or 0),
            "steps": round(stats.get("totalSteps") or 0),
            "activities": activities_by_day.get(ds, []),
        })

    return {
        "source": f"Garmin Sync ({datetime.datetime.now().strftime('%H:%M')})",
        "device": "Garmin Connect",
        "days": days,
    }


def get_cached_payload(force=False):
    now = time.time()
    if force or _cache["payload"] is None or (now - _cache["ts"] > CACHE_TTL_SEC):
        client = get_client()
        _cache["payload"] = fetch_garmin_days(client)
        _cache["ts"] = now
    return _cache["payload"]


class DashboardHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ("/", "/index.html", "/?refresh=1"):
            self.send_error(404)
            return
        force = "refresh=1" in self.path
        payload = get_cached_payload(force=force)
        html = HTML_PATH.read_text(encoding="utf-8")
        inject = f"<script>window.__GARMIN_SYNC_DATA__ = {json.dumps(payload)};</script>"
        html = html.replace("</head>", f"  {inject}\n</head>", 1)

        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    print("Authenticating with Garmin Connect...")
    get_cached_payload(force=True)
    print(f"Garmin Pulse is live! Bookmark http://localhost:{PORT}")
    with socketserver.TCPServer(("127.0.0.1", PORT), DashboardHandler) as httpd:
        httpd.serve_forever()
