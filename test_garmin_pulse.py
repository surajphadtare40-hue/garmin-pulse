#!/usr/bin/env python3
import http.server
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from garmin_personal_api import GarminPersonalClient, sync_personal_api_to_db


class MockGarminHandler(http.server.BaseHTTPRequestHandler):
    token_calls = 0

    def do_POST(self):
        if self.path.endswith("/token"):
            MockGarminHandler.token_calls += 1
            jwt = "eyJhbGciOiJIUzI1NiJ9.mock_token_" + str(MockGarminHandler.token_calls)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(jwt.encode("utf-8"))
            return
        self.send_error(404)

    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            self.send_error(401)
            return
        if "/v2/dailysummaries" in self.path:
            data = [{"calendarDate": "2026-12-05", "restingHeartRate": 48, "bodyBatteryHighestValue": 92, "averageStressLevel": 19, "totalKilocalories": 2250, "activeKilocalories": 750, "totalSteps": 11400, "moderateIntensityMinutes": 35, "vigorousIntensityMinutes": 25}]
        elif "/hrv/daily/" in self.path:
            data = {"hrvSummaries": [{"calendarDate": "2026-12-05", "lastNightAvg": 68}]}
        elif "/sleep/dailySleepSummariesByDate" in self.path:
            data = {"dailySleepDTO": {"deepSleepSeconds": 5400, "remSleepSeconds": 6300, "lightSleepSeconds": 15000, "awakeSleepSeconds": 900, "sleepTimeSeconds": 26700, "averageRespirationValue": 14.3, "averageSpO2Value": 98}}
        elif "/stats/stress/daily/" in self.path:
            data = [{"calendarDate": "2026-12-05", "overallStressLevel": 19}]
        elif "/metrics/maxmet/daily/" in self.path:
            data = [{"calendarDate": "2026-12-05", "generic": {"vo2MaxValue": 55}}]
        elif "/weight/range/" in self.path:
            data = {"dailyWeightSummaries": [{"calendarDate": "2026-12-05", "latestWeight": {"weight": 65400}}]}
        elif "/wellnessactivity-service/activity/summary/range/" in self.path:
            data = [{"activityId": "999111", "startTimeLocal": "2026-12-05T07:00:00", "activityName": "Forerunner 570 Tempo", "activityType": {"typeKey": "running"}, "duration": 2700, "distance": 9000, "averageHR": 158, "maxHR": 180, "calories": 580, "hrTimeInZone_1": 120, "hrTimeInZone_2": 480, "hrTimeInZone_3": 900, "hrTimeInZone_4": 960, "hrTimeInZone_5": 240}]
        else:
            data = {}
        body = json.dumps(data).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestGarminPersonalAPI(unittest.TestCase):
    def test_token_exchange_and_sqlite_sync(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockGarminHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                db_path = Path(td) / "test.db"
                client = GarminPersonalClient("test_api_key_123", base_url=f"http://127.0.0.1:{port}")
                res = sync_personal_api_to_db(client, db_path, days_back=2)
                self.assertEqual(res["days_updated"], 1)

                conn = sqlite3.connect(str(db_path))
                row = conn.execute("SELECT hrv, rhr, vo2_max, weight_kg, spo2, steps FROM daily_metrics WHERE date='2026-12-05'").fetchone()
                self.assertEqual(row, (68.0, 48.0, 55.0, 65.4, 98.0, 11400))
                act = conn.execute("SELECT name, distance_km, strain FROM activities WHERE activity_id='999111'").fetchone()
                self.assertEqual(act[0], "Forerunner 570 Tempo")
                self.assertEqual(act[1], 9.0)
                self.assertGreater(act[2], 10.0)
                conn.close()
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
