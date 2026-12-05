#!/usr/bin/env python3
import json
import os
from pathlib import Path
from garmin_sync import fetch_garmin_days
from garminconnect import Garmin

email = os.environ["GARMIN_EMAIL"]
password = os.environ["GARMIN_PASSWORD"]
client = Garmin(email, password)
client.login()

payload = fetch_garmin_days(client, num_days=7)
Path("garmin_data.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
print("Wrote garmin_data.json successfully")
