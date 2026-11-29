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
"""Read access to the synthetic dataset written by data/generate.py."""

from __future__ import annotations

import functools
import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

_DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "health_90d.json"


@dataclass(frozen=True)
class Metric:
    """One chartable daily measurement."""

    key: str
    label: str
    unit: str
    getter: Callable[[dict], float | int | None]
    decimals: int = 0


def _bp(field: str) -> Callable[[dict], int | None]:
    return lambda day: (day.get("bp") or {}).get(field)


METRICS: dict[str, Metric] = {
    m.key: m
    for m in (
        Metric("steps", "Steps", "steps", lambda d: d["steps"]),
        Metric("active_minutes", "Active minutes", "min", lambda d: d["active_minutes"]),
        Metric("resting_hr", "Resting heart rate", "bpm", lambda d: d["resting_hr"]),
        Metric("hrv", "Heart rate variability", "ms", lambda d: d["hrv_ms"]),
        Metric("sleep_hours", "Sleep", "h", lambda d: d["sleep"]["hours"], 1),
        Metric("deep_sleep_hours", "Deep sleep", "h", lambda d: d["sleep"]["deep"], 1),
        Metric("rem_sleep_hours", "REM sleep", "h", lambda d: d["sleep"]["rem"], 1),
        Metric("spo2", "Blood oxygen (SpO2)", "%", lambda d: d["spo2"]),
        Metric("weight", "Weight", "kg", lambda d: d["weight_kg"], 1),
        Metric("bp_systolic", "Systolic blood pressure", "mmHg", _bp("systolic")),
        Metric("bp_diastolic", "Diastolic blood pressure", "mmHg", _bp("diastolic")),
        Metric("mood", "Mood", "1-5", lambda d: d["mood"]),
        Metric("energy", "Energy", "1-5", lambda d: d["energy"]),
    )
}


def metric(key: str) -> Metric:
    """Looks a metric up by key. Raises ValueError for anything not on the list."""
    try:
        return METRICS[key]
    except KeyError:
        raise ValueError(f"Unknown metric {key!r}. Choose one of: {', '.join(METRICS)}.") from None


def _path() -> Path:
    # Operator-controlled setting, not user input.
    return Path(os.environ.get("HEALTH_DATA_PATH") or _DEFAULT_PATH)


@functools.lru_cache(maxsize=1)
def load() -> dict:
    """Loads and sanity-checks the dataset once per process."""
    data = json.loads(_path().read_text())
    meta, days = data.get("meta"), data.get("days")
    if not isinstance(meta, dict) or not isinstance(days, list) or not days:
        raise ValueError("Dataset must have a 'meta' object and a non-empty 'days' list.")
    if meta.get("synthetic") is not True:
        raise ValueError("Refusing to load: this app only reads data marked synthetic.")
    previous = None
    for day in days:
        current = date.fromisoformat(day["date"])
        if previous is not None and current != previous + timedelta(days=1):
            raise ValueError(f"Days must be consecutive; gap before {day['date']}.")
        previous = current
    return data


def meta() -> dict:
    return load()["meta"]


def all_days() -> list[dict]:
    return load()["days"]


def start_date() -> date:
    return date.fromisoformat(all_days()[0]["date"])


def end_date() -> date:
    return date.fromisoformat(all_days()[-1]["date"])


def clamp_days(n: int) -> int:
    """Keeps a requested window length inside what the dataset has."""
    return max(1, min(int(n), len(all_days())))


def last_days(n: int) -> list[dict]:
    """The most recent n days, oldest first."""
    return all_days()[-clamp_days(n) :]


def parse_date(text: str) -> date:
    """Parses YYYY-MM-DD. Raises ValueError with a message the model can act on."""
    try:
        return date.fromisoformat(str(text))
    except ValueError:
        raise ValueError(f"Dates must look like YYYY-MM-DD; got {text!r}.") from None


def between(start: date, end: date) -> list[dict]:
    """Days from start to end inclusive, clipped to the dataset's range."""
    if end < start:
        raise ValueError("end_date must not be before start_date.")
    lo, hi = max(start, start_date()), min(end, end_date())
    if hi < lo:
        raise ValueError(f"No data in that range. Data covers {start_date()} to {end_date()}.")
    days = all_days()
    first = (lo - start_date()).days
    return days[first : first + (hi - lo).days + 1]


def points(key: str, rows: list[dict]) -> list[tuple[str, float]]:
    """(date, value) pairs for one metric, skipping days without a reading."""
    getter = metric(key).getter
    out = []
    for row in rows:
        value = getter(row)
        if value is not None:
            out.append((row["date"], value))
    return out
