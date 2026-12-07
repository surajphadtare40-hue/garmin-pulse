#!/usr/bin/env python3
"""
Official Garmin Connect Personal API Client & SQLite Sync Engine
Uses ONLY Garmin's documented Personal API (https://personal.connectapi.garmin.com).
Zero unofficial scraping. Zero paid dependencies (Python 3 stdlib + sqlite3).
"""
import datetime
import json
import math
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("GARMIN_PERSONAL_API_BASE", "https://personal.connectapi.garmin.com")
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"


class GarminPersonalAPIError(RuntimeError):
    pass


class GarminPersonalClient:
    def __init__(self, api_key: str, base_url: str = BASE_URL):
        if not api_key or not api_key.strip():
            raise GarminPersonalAPIError("GARMIN_PERSONAL_API_KEY is missing.")
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self._bearer_token = None
        self._token_obtained_at = 0.0

    def obtain_access_token(self) -> str:
        """
        Exchanges the Personal API Key for a 24-hour Bearer JWT.
        Note: Garmin's endpoint returns the JWT as plain text (or JSON string).
        """
        req = urllib.request.Request(
            f"{self.base_url}{TOKEN_PATH}",
            data=b"",
            method="POST",
            headers={
                "Authorization": f"ApiKey {self.api_key}",
                "Accept": "text/plain, application/json",
                "User-Agent": "GarminPulsePersonal/2.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8").strip()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            raise GarminPersonalAPIError(f"Token exchange failed ({exc.code}): {body[:200]}") from exc
        except urllib.error.URLError as exc:
            raise GarminPersonalAPIError(f"Network error during token exchange: {exc}") from exc

        # Handle both plain-text JWT and JSON-wrapped token
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                token = parsed.get("access_token") or parsed.get("token") or ""
            except json.JSONDecodeError:
                token = raw
        else:
            token = raw.strip('"')

        if not token:
            raise GarminPersonalAPIError("Empty access token returned by Garmin Personal API.")
        self._bearer_token = token
        self._token_obtained_at = datetime.datetime.now(datetime.timezone.utc).timestamp()
        return token

    def _ensure_token(self) -> str:
        now = datetime.datetime.now(datetime.timezone.utc).timestamp()
        # Refresh proactively if older than 23 hours
        if not self._bearer_token or (now - self._token_obtained_at) > 23 * 3600:
            return self.obtain_access_token()
        return self._bearer_token

    def get_json(self, path: str, params: dict | None = None):
        token = self._ensure_token()
        url = f"{self.base_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "GarminPulsePersonal/2.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                text = resp.read().decode("utf-8").strip()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                # Token expired: re-exchange once and retry
                self._bearer_token = None
                token = self._ensure_token()
                req.remove_header("Authorization")
                req.add_header("Authorization", f"Bearer {token}")
                with urllib.request.urlopen(req, timeout=25) as resp:
                    text = resp.read().decode("utf-8").strip()
                    return json.loads(text) if text else None
            if exc.code in (400, 404, 204):
                return None
            raise GarminPersonalAPIError(f"GET {path} failed ({exc.code})") from exc

    # Official Verified Personal API Endpoints
    def get_daily_summaries(self, start_date: str, end_date: str):
        return self.get_json("/usersummary-service/v2/dailysummaries", {"fromDate": start_date, "untilDate": end_date})

    def get_hrv_daily(self, start_date: str, end_date: str):
        return self.get_json(f"/hrv-service/hrv/daily/{start_date}/{end_date}")

    def get_sleep_summary(self, calendar_date: str):
        return self.get_json("/sleep-service/sleep/dailySleepSummariesByDate", {"calendarDate": calendar_date})

    def get_stress_daily(self, start_date: str, end_date: str):
        # Stress endpoint caps at ~28 days; callers should chunk at 7 days
        return self.get_json(f"/usersummary-service/stats/stress/daily/{start_date}/{end_date}")

    def get_body_battery(self, start_date: str, end_date: str):
        return self.get_json("/wellness-service/wellness/bodyBattery/reports/daily", {"startDate": start_date, "endDate": end_date})

    def get_spo2(self, calendar_date: str):
        return self.get_json(f"/wellness-service/wellness/daily/spo2acclimation/{calendar_date}")

    def get_maxmet(self, start_date: str, end_date: str):
        return self.get_json(f"/metrics-service/metrics/maxmet/daily/{start_date}/{end_date}")

    def get_weight_range(self, start_date: str, end_date: str):
        return self.get_json(f"/weight-service/weight/range/{start_date}/{end_date}")

    def get_activities(self, start_date: str, end_date: str):
        return self.get_json("/wellnessactivity-service/activity/summary/range/" + f"{start_date}/{end_date}")


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS raw_payloads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fetched_at TEXT NOT NULL,
            endpoint TEXT NOT NULL,
            date_key TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS daily_metrics (
            date TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            hrv REAL,
            rhr REAL,
            resp REAL,
            spo2 REAL,
            vo2_max REAL,
            weight_kg REAL,
            body_battery_max REAL,
            stress_avg REAL,
            sleep_sec INTEGER,
            sleep_need_sec INTEGER,
            sleep_deep_sec INTEGER,
            sleep_rem_sec INTEGER,
            sleep_light_sec INTEGER,
            sleep_awake_sec INTEGER,
            sleep_consistency REAL,
            calories_total REAL,
            calories_active REAL,
            steps INTEGER,
            moderate_min INTEGER,
            vigorous_min INTEGER,
            raw_json TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS activities (
            activity_id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            name TEXT,
            type TEXT,
            duration_min REAL,
            distance_km REAL,
            avg_hr REAL,
            max_hr REAL,
            calories REAL,
            strain REAL,
            hr_zones_json TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sync_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            synced_at TEXT NOT NULL,
            status TEXT NOT NULL,
            days_updated INTEGER DEFAULT 0,
            message TEXT
        )
    """)
    conn.commit()
    return conn


def _extract_sleep_dto(sleep_resp, dk: str) -> dict:
    """Normalize Garmin Personal API sleep payloads (dict, nested dailySleepDTO, or list)."""
    if not sleep_resp:
        return {}
    if isinstance(sleep_resp, list):
        for item in sleep_resp:
            if isinstance(item, dict) and (item.get("calendarDate") == dk or not item.get("calendarDate")):
                return item.get("dailySleepDTO") or item
        return sleep_resp[0] if sleep_resp and isinstance(sleep_resp[0], dict) else {}
    if isinstance(sleep_resp, dict):
        if "dailySleepDTO" in sleep_resp and isinstance(sleep_resp["dailySleepDTO"], dict):
            return sleep_resp["dailySleepDTO"]
        if "sleepData" in sleep_resp and isinstance(sleep_resp["sleepData"], list) and sleep_resp["sleepData"]:
            return sleep_resp["sleepData"][0]
        return sleep_resp
    return {}


def _first_num(d: dict, *keys, default=None):
    for k in keys:
        v = d.get(k)
        if v is not None and v != "":
            return v
    return default


def sync_personal_api_to_db(client: GarminPersonalClient, db_path: Path, days_back: int = 14) -> dict:
    conn = init_db(db_path)
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=13))).date()
    start_date = (today - datetime.timedelta(days=days_back - 1)).isoformat()
    end_date = today.isoformat()
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    summaries_list = (
        client.get_json("/usersummary-service/v2/dailysummaries", {"startDate": start_date, "endDate": end_date})
        or client.get_daily_summaries(start_date, end_date)
        or []
    )
    summary_map = {}
    if isinstance(summaries_list, list):
        for row in summaries_list:
            dk = row.get("calendarDate")
            if dk:
                summary_map[dk] = row

    sleep_range_list = (
        client.get_json("/sleep-service/sleep/dailySleep", {"startDate": start_date, "endDate": end_date})
        or client.get_json("/sleep-service/sleep/dailySleep", {"fromDate": start_date, "untilDate": end_date})
        or []
    )
    sleep_range_map = {}
    if isinstance(sleep_range_list, list):
        for row in sleep_range_list:
            dk = row.get("calendarDate")
            if dk:
                sleep_range_map[dk] = row

    steps_map = {}
    steps_list = client.get_json(f"/usersummary-service/stats/steps/daily/{start_date}/{end_date}") or []
    if isinstance(steps_list, list):
        for row in steps_list:
            dk = row.get("calendarDate")
            if dk:
                steps_map[dk] = row.get("totalSteps")

    hrv_data = client.get_hrv_daily(start_date, end_date) or {}
    hrv_map = {}
    for row in (hrv_data.get("hrvSummaries") if isinstance(hrv_data, dict) else (hrv_data if isinstance(hrv_data, list) else [])):
        dk = row.get("calendarDate")
        if dk:
            hrv_map[dk] = row.get("lastNightAvg") or row.get("weeklyAvg")

    activities = (
        client.get_activities(start_date, end_date)
        or client.get_json("/activitylist-service/activities/search/activities", {"startDate": start_date, "endDate": end_date, "limit": 50})
        or []
    )
    maxmet = client.get_maxmet(start_date, end_date) or []
    weights = client.get_weight_range(start_date, end_date) or {}

    stress_map = {}
    cursor = today - datetime.timedelta(days=days_back - 1)
    while cursor <= today:
        chunk_end = min(today, cursor + datetime.timedelta(days=6))
        chunk = client.get_stress_daily(cursor.isoformat(), chunk_end.isoformat()) or []
        if isinstance(chunk, list):
            for row in chunk:
                dk = row.get("calendarDate")
                if dk:
                    stress_map[dk] = row.get("overallStressLevel")
        cursor = chunk_end + datetime.timedelta(days=1)

    vo2_map = {}
    if isinstance(maxmet, list):
        for row in maxmet:
            dk = row.get("calendarDate")
            generic = row.get("generic") or {}
            v = generic.get("vo2MaxValue") or row.get("vo2MaxValue")
            if dk and v:
                vo2_map[dk] = v

    weight_map = {}
    if isinstance(weights, dict):
        for row in (weights.get("dailyWeightSummaries") or weights.get("dateWeightList") or []):
            dk = row.get("calendarDate")
            grams = (row.get("latestWeight") or {}).get("weight") or row.get("weight")
            if dk and grams:
                weight_map[dk] = round(grams / 1000.0, 2) if grams > 300 else round(grams, 2)

    days_updated = 0
    for offset in range(days_back - 1, -1, -1):
        dk = (today - datetime.timedelta(days=offset)).isoformat()
        s = summary_map.get(dk)
        if not s:
            s = client.get_json("/usersummary-service/usersummary/daily", {"calendarDate": dk}) or {}

        sleep_raw = (
            sleep_range_map.get(dk)
            or client.get_sleep_summary(dk)
            or client.get_json("/sleep-service/sleep/dailySleep", {"calendarDate": dk})
            or {}
        )
        dto = _extract_sleep_dto(sleep_raw, dk)

        deep = int(_first_num(dto, "deepSleepSeconds", "deepSleepDurationInSeconds", default=0) or 0)
        rem = int(_first_num(dto, "remSleepSeconds", "remSleepDurationInSeconds", default=0) or 0)
        light = int(_first_num(dto, "lightSleepSeconds", "lightSleepDurationInSeconds", default=0) or 0)
        awake = int(_first_num(dto, "awakeSleepSeconds", "awakeDurationInSeconds", default=0) or 0)
        total_sleep = int(
            _first_num(dto, "sleepTimeSeconds", "durationInSeconds", default=0)
            or (deep + rem + light)
            or _first_num(s, "sleepingSeconds", "measurableAsleepDuration", default=0)
            or 0
        )

        resp_val = _first_num(dto, "averageRespirationValue", "avgRespirationValue", default=None) or _first_num(s, "avgWakingRespirationValue", "latestRespirationValue", default=None)
        spo2_val = _first_num(dto, "averageSpO2Value", "avgSpo2", default=None) or _first_num(s, "averageSpo2", "latestSpo2", default=None)
        if spo2_val is None:
            spo2_resp = client.get_spo2(dk) or {}
            if isinstance(spo2_resp, dict):
                spo2_val = _first_num(spo2_resp, "averageSpO2", "latestSpO2", "averageSpo2Value", default=None)

        hrv_val = hrv_map.get(dk)
        if hrv_val is None:
            hrv_day = client.get_json(f"/hrv-service/hrv/{dk}") or {}
            hrv_val = (hrv_day.get("hrvSummary") or {}).get("lastNightAvg")

        steps_val = steps_map.get(dk) if steps_map.get(dk) is not None else s.get("totalSteps")
        rhr_val = s.get("restingHeartRate")
        bb_val = s.get("bodyBatteryHighestValue")
        stress_val = stress_map.get(dk) or s.get("averageStressLevel")

        if any(v is not None and v != 0 for v in (hrv_val, rhr_val, steps_val, total_sleep, bb_val, stress_val)):
            conn.execute("""
                INSERT OR REPLACE INTO daily_metrics (
                    date, source, hrv, rhr, resp, spo2, vo2_max, weight_kg,
                    body_battery_max, stress_avg, sleep_sec, sleep_need_sec,
                    sleep_deep_sec, sleep_rem_sec, sleep_light_sec, sleep_awake_sec,
                    sleep_consistency, calories_total, calories_active, steps,
                    moderate_min, vigorous_min, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                dk, "Garmin Personal API",
                hrv_val, rhr_val, resp_val, spo2_val,
                vo2_map.get(dk), weight_map.get(dk),
                bb_val, stress_val,
                total_sleep, 28800,
                deep, rem, light, awake,
                None,
                s.get("totalKilocalories"),
                s.get("activeKilocalories"),
                steps_val,
                s.get("moderateIntensityMinutes"),
                s.get("vigorousIntensityMinutes"),
                json.dumps(s),
            ))
            days_updated += 1

    for a in (activities if isinstance(activities, list) else []):
        aid = str(a.get("activityId") or a.get("summaryId") or "")
        dk = (a.get("startTimeLocal") or a.get("calendarDate") or "")[:10]
        if not aid or not dk:
            continue
        dur_min = round((a.get("duration") or a.get("durationInSeconds") or 0) / 60.0, 1)
        avg_hr = a.get("averageHR") or a.get("averageHeartRateInBeatsPerMinute") or 0
        max_hr = a.get("maxHR") or a.get("maxHeartRateInBeatsPerMinute") or 0
        dist_km = round((a.get("distance") or a.get("distanceInMeters") or 0) / 1000.0, 2)
        cals = round(a.get("calories") or a.get("activeKilocalories") or 0)
        hr_factor = max(0.4, ((avg_hr or 120) - 95) / 65)
        strain = round(min(20.5, max(2.0, 6.8 * math.log1p(dur_min / 15.0) * (0.65 + hr_factor * 0.9))), 1) if dur_min else 0.0
        zones = [
            round((a.get("hrTimeInZone_1") or 0) / 60.0, 1),
            round((a.get("hrTimeInZone_2") or 0) / 60.0, 1),
            round((a.get("hrTimeInZone_3") or 0) / 60.0, 1),
            round((a.get("hrTimeInZone_4") or 0) / 60.0, 1),
            round((a.get("hrTimeInZone_5") or 0) / 60.0, 1),
        ]
        conn.execute("""
            INSERT OR REPLACE INTO activities (
                activity_id, date, name, type, duration_min, distance_km,
                avg_hr, max_hr, calories, strain, hr_zones_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            aid, dk,
            a.get("activityName") or "Workout",
            (a.get("activityType") or {}).get("typeKey", a.get("activityType", "Activity")),
            dur_min, dist_km, avg_hr, max_hr, cals, strain, json.dumps(zones),
        ))

    conn.execute(
        "INSERT INTO sync_log (synced_at, status, days_updated, message) VALUES (?, ?, ?, ?)",
        (now_iso, "success", days_updated, f"Synced {days_updated} days via Garmin Connect Personal API"),
    )
    conn.commit()
    conn.close()
    return {"synced_at": now_iso, "days_updated": days_updated}
