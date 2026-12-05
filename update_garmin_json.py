#!/usr/bin/env python3
"""
GitHub Actions / Scheduled Sync Script using Official Garmin Connect Personal API.
Falls back cleanly if GARMIN_PERSONAL_API_KEY is set.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "backend"))
from garmin_personal_api import GarminPersonalClient, sync_personal_api_to_db
from server import build_combined_payload

api_key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
if not api_key:
    raise SystemExit("GARMIN_PERSONAL_API_KEY secret is required.")

db_path = Path("garmin_pulse.db")
client = GarminPersonalClient(api_key)
res = sync_personal_api_to_db(client, db_path, days_back=14)
payload = build_combined_payload()
Path("garmin_data.json").write_text(json.dumps(payload), encoding="utf-8")
print("Official Personal API sync complete:", res)
