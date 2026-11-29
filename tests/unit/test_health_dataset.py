# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""The dataset on disk is what the generator produces, and has the shape the app expects."""

import itertools
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from app.health import dataset as ds

REPO = Path(__file__).resolve().parents[2]


def test_file_on_disk_matches_the_generator():
    result = subprocess.run(
        [sys.executable, str(REPO / "data" / "generate.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_generator_is_deterministic(tmp_path):
    out_a, out_b = tmp_path / "a.json", tmp_path / "b.json"
    for out in (out_a, out_b):
        subprocess.run(
            [sys.executable, str(REPO / "data" / "generate.py"), "--out", str(out)], check=True, capture_output=True
        )
    assert out_a.read_bytes() == out_b.read_bytes()


def test_ninety_consecutive_days_marked_synthetic():
    assert ds.meta()["synthetic"] is True
    days = ds.all_days()
    assert len(days) == 90 == ds.meta()["days"]
    assert ds.start_date() == date(2026, 8, 30)
    assert ds.end_date() == date(2026, 11, 27)
    for previous, current in itertools.pairwise(days):
        assert date.fromisoformat(current["date"]) == date.fromisoformat(previous["date"]) + timedelta(days=1)


def test_every_day_has_every_field_and_plausible_values():
    for day in ds.all_days():
        assert 2000 <= day["steps"] <= 14000
        assert 40 <= day["resting_hr"] <= 90
        assert 15 <= day["hrv_ms"] <= 90
        assert 90 <= day["spo2"] <= 100
        assert 1 <= day["mood"] <= 5 and 1 <= day["energy"] <= 5
        assert isinstance(day["medication_taken"], bool)
        sleep = day["sleep"]
        assert 4.5 <= sleep["hours"] <= 9
        assert abs(sleep["deep"] + sleep["rem"] + sleep["light"] - sleep["hours"]) < 0.11
        if day["bp"] is not None:
            assert 100 <= day["bp"]["systolic"] <= 160
            assert 60 <= day["bp"]["diastolic"] <= 100
            assert day["bp"]["systolic"] > day["bp"]["diastolic"]


def test_blood_pressure_is_measured_a_few_times_a_week():
    readings = sum(1 for day in ds.all_days() if day["bp"])
    assert 36 <= readings <= 56  # roughly 3 to 4 a week over 90 days


def test_metric_lookup_is_an_allow_list():
    assert ds.metric("sleep_hours").unit == "h"
    with pytest.raises(ValueError, match="Unknown metric"):
        ds.metric("../../etc/passwd")


def test_windows_are_clipped_to_the_data():
    assert len(ds.last_days(7)) == 7
    assert len(ds.last_days(10_000)) == 90
    assert len(ds.last_days(-5)) == 1
    rows = ds.between(date(2026, 1, 1), date(2026, 9, 2))
    assert [r["date"] for r in rows] == ["2026-08-30", "2026-08-31", "2026-09-01", "2026-09-02"]
    with pytest.raises(ValueError, match="No data in that range"):
        ds.between(date(2025, 1, 1), date(2025, 2, 1))
    with pytest.raises(ValueError, match="must not be before"):
        ds.between(date(2026, 11, 2), date(2026, 11, 1))
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        ds.parse_date("last tuesday")


def test_points_skip_days_without_a_reading():
    rows = ds.all_days()
    assert len(ds.points("steps", rows)) == 90
    assert len(ds.points("bp_systolic", rows)) == sum(1 for r in rows if r["bp"])
