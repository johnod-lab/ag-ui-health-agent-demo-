#!/usr/bin/env python3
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
"""Generates 90 days of synthetic wearable and home-vitals data for one fictional adult.

Everything here is made up. No real health data is used anywhere in this project.

The output is deterministic: the seed and the end date are fixed, so charts,
tests and screenshots are reproducible. Four patterns are planted on purpose
for the agent's analysis tools to find (see PLANTED below).

Usage:
    python3 data/generate.py            # writes data/health_90d.json
    python3 data/generate.py --check    # exits non-zero if the file is stale
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

SEED = 20261128
END_DATE = date(2026, 11, 27)
DAYS = 90
START_DATE = END_DATE - timedelta(days=DAYS - 1)
OUT_PATH = Path(__file__).resolve().parent / "health_90d.json"

# --- Planted patterns (all date ranges inclusive) ---------------------------
SHORT_SLEEP = (date(2026, 11, 9), date(2026, 11, 17))  # 9 short nights
STEP_DECLINE = (date(2026, 11, 3), date(2026, 11, 23))  # 3-week slide in steps
BP_DRIFT_START = date(2026, 10, 30)  # blood pressure drifts up from here on
ILLNESS_BLIP = (date(2026, 10, 14), date(2026, 10, 15))  # 2 off days

# Days on which the morning blood pressure pill was not taken. Two isolated
# misses early on, then a cluster while blood pressure drifts up.
MISSED_DOSES = frozenset(
    date.fromisoformat(d)
    for d in (
        "2026-09-12",
        "2026-10-04",
        "2026-11-01",
        "2026-11-07",
        "2026-11-08",
        "2026-11-11",
        "2026-11-13",
        "2026-11-14",
        "2026-11-16",
        "2026-11-21",
        "2026-11-22",
        "2026-11-26",
    )
)

PLANTED = [
    {
        "id": "short_sleep_stretch",
        "start_date": SHORT_SLEEP[0].isoformat(),
        "end_date": SHORT_SLEEP[1].isoformat(),
        "description": "Nine nights of short sleep, with resting heart rate up and HRV down.",
    },
    {
        "id": "step_decline",
        "start_date": STEP_DECLINE[0].isoformat(),
        "end_date": STEP_DECLINE[1].isoformat(),
        "description": "Daily steps slide for three weeks and stay low afterwards.",
    },
    {
        "id": "bp_drift_with_missed_doses",
        "start_date": BP_DRIFT_START.isoformat(),
        "end_date": END_DATE.isoformat(),
        "description": "Blood pressure drifts up over four weeks alongside a cluster of missed doses.",
    },
    {
        "id": "two_day_blip",
        "start_date": ILLNESS_BLIP[0].isoformat(),
        "end_date": ILLNESS_BLIP[1].isoformat(),
        "description": "Two days of raised resting heart rate and lower SpO2.",
    },
]

# Offsets applied night by night during the short-sleep stretch, then while recovering.
_RHR_SHORT = [3, 4, 5, 6, 6, 7, 7, 6, 6]
_RHR_RECOVER = [4, 2, 1]
_HRV_SHORT = [-8, -10, -12, -14, -14, -16, -15, -14, -13]
_HRV_RECOVER = [-8, -4, -2]
_SLEEP_RECOVER = [6.6, 7.0, 7.2]


def _rng(name: str) -> random.Random:
    """One independent stream per metric, so changing one metric leaves the others alone."""
    return random.Random(f"{SEED}:{name}")


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _in(d: date, span: tuple[date, date]) -> bool:
    return span[0] <= d <= span[1]


def _hhmm(minutes_after_midnight: float) -> str:
    m = round(minutes_after_midnight) % (24 * 60)
    return f"{m // 60:02d}:{m % 60:02d}"


def _sleep(d: date, rng: random.Random) -> dict:
    weekend_morning = d.weekday() in (5, 6)  # waking up on Sat or Sun
    if _in(d, SHORT_SLEEP):
        hours = _clip(rng.gauss(5.5, 0.28), 4.9, 5.9)
        deep_f, rem_f, awake_f = rng.gauss(0.13, 0.015), rng.gauss(0.18, 0.015), rng.gauss(0.09, 0.012)
    elif _in(d, ILLNESS_BLIP):
        hours = 8.4 if d == ILLNESS_BLIP[0] else 8.1
        deep_f, rem_f, awake_f = rng.gauss(0.15, 0.01), rng.gauss(0.20, 0.01), rng.gauss(0.10, 0.01)
    else:
        k = (d - SHORT_SLEEP[1]).days
        if 1 <= k <= len(_SLEEP_RECOVER):
            hours = _clip(_SLEEP_RECOVER[k - 1] + rng.gauss(0, 0.15), 6.2, 7.6)
        else:
            hours = _clip(rng.gauss(7.3 + (0.3 if weekend_morning else 0.0), 0.42), 6.3, 8.6)
        deep_f, rem_f, awake_f = rng.gauss(0.17, 0.018), rng.gauss(0.22, 0.02), rng.gauss(0.06, 0.012)
    deep_f, rem_f, awake_f = _clip(deep_f, 0.09, 0.24), _clip(rem_f, 0.13, 0.28), _clip(awake_f, 0.03, 0.13)
    hours = round(hours, 1)
    deep = round(hours * deep_f, 1)
    rem = round(hours * rem_f, 1)
    light = round(hours - deep - rem, 1)
    awake = round(hours * awake_f, 1)
    wake_min = (7 * 60 + 35 if weekend_morning else 6 * 60 + 30) + rng.gauss(0, 14)
    bed_min = wake_min - (hours + awake) * 60
    return {
        "hours": hours,
        "deep": deep,
        "rem": rem,
        "light": light,
        "awake": awake,
        "bedtime": _hhmm(bed_min),
        "wake": _hhmm(wake_min),
    }


def _offset(d: date, during: list[int], after: list[int], blip: tuple[int, int], blip_after: int) -> int:
    if _in(d, SHORT_SLEEP):
        return during[(d - SHORT_SLEEP[0]).days]
    k = (d - SHORT_SLEEP[1]).days
    if 1 <= k <= len(after):
        return after[k - 1]
    if d == ILLNESS_BLIP[0]:
        return blip[0]
    if d == ILLNESS_BLIP[1]:
        return blip[1]
    if d == ILLNESS_BLIP[1] + timedelta(days=1):
        return blip_after
    return 0


def _steps(d: date, rng: random.Random) -> int:
    if d == ILLNESS_BLIP[0]:
        return 2900 + rng.randint(-150, 150)
    if d == ILLNESS_BLIP[1]:
        return 3600 + rng.randint(-150, 150)
    weekday_bump = {5: 900, 6: -600}.get(d.weekday(), 0)
    if _in(d, STEP_DECLINE):
        frac = (d - STEP_DECLINE[0]).days / (STEP_DECLINE[1] - STEP_DECLINE[0]).days
        mean = 8500 - frac * (8500 - 5200) + weekday_bump * (1 - frac) * 0.5
        return round(_clip(rng.gauss(mean, 520), 2500, 12500))
    if d > STEP_DECLINE[1]:
        return round(_clip(rng.gauss(5400, 450), 2500, 12500))
    return round(_clip(rng.gauss(8600 + weekday_bump, 1050), 4800, 13500))


def _workout(d: date, rng: random.Random) -> dict | None:
    if _in(d, ILLNESS_BLIP) or d > STEP_DECLINE[1]:
        return None
    plan = {1: ("run", 30, 40), 3: ("strength", 40, 50), 5: ("run", 45, 60)}.get(d.weekday())
    roll = rng.random()  # always draw, so the stream stays aligned across branches
    if plan is None:
        return None
    if _in(d, STEP_DECLINE):
        week = (d - STEP_DECLINE[0]).days // 7  # 0, 1, 2
        keep = {0: d.weekday() in (1, 5), 1: d.weekday() == 1, 2: False}[week]
        if not keep:
            return None
    elif roll < 0.15:
        return None
    kind, lo, hi = plan
    return {"type": kind, "minutes": rng.randint(lo, hi)}


def _blood_pressure(d: date, missed_recently: bool, rng: random.Random) -> dict | None:
    measured = d.weekday() in (0, 2, 4, 6) and rng.random() > 0.08
    systolic, diastolic = rng.gauss(123.0, 3.2), rng.gauss(79.0, 2.3)
    if d >= BP_DRIFT_START:
        k = (d - BP_DRIFT_START).days
        systolic += 0.45 * k
        diastolic += 0.27 * k
    if missed_recently:
        systolic += 2.5
        diastolic += 1.2
    if not measured:
        return None
    return {"systolic": round(systolic), "diastolic": round(diastolic)}


def build() -> dict:
    r_sleep, r_rhr, r_hrv, r_spo2 = _rng("sleep"), _rng("resting_hr"), _rng("hrv"), _rng("spo2")
    r_steps, r_active, r_workout, r_bp = _rng("steps"), _rng("active"), _rng("workout"), _rng("bp")
    r_weight, r_mood, r_energy = _rng("weight"), _rng("mood"), _rng("energy")

    days = []
    weight = 78.6
    for i in range(DAYS):
        d = START_DATE + timedelta(days=i)
        sleep = _sleep(d, r_sleep)
        ill = _in(d, ILLNESS_BLIP)

        resting_hr = round(r_rhr.gauss(60.5, 1.2)) + _offset(d, _RHR_SHORT, _RHR_RECOVER, (9, 8), 3)
        hrv = round(r_hrv.gauss(50, 3.6)) + _offset(d, _HRV_SHORT, _HRV_RECOVER, (-15, -13), -5)

        spo2_draw = round(_clip(r_spo2.gauss(97.2, 0.6), 96, 99))
        if d == ILLNESS_BLIP[0]:
            spo2 = 93
        elif d == ILLNESS_BLIP[1]:
            spo2 = 94
        elif d == ILLNESS_BLIP[1] + timedelta(days=1):
            spo2 = 95
        else:
            spo2 = spo2_draw

        steps = _steps(d, r_steps)
        active = round(_clip(steps / 1000 * 4.2 + r_active.gauss(0, 3.5), 5, 75))
        workout = _workout(d, r_workout)

        taken = d not in MISSED_DOSES
        missed_recently = (not taken) or ((d - timedelta(days=1)) in MISSED_DOSES)
        bp = _blood_pressure(d, missed_recently, r_bp)

        drift = 0.032 if d >= STEP_DECLINE[0] else 0.0
        weight = (
            weight
            + drift
            + r_weight.gauss(0, 0.11)
            - 0.04 * (weight - (78.6 + drift * max(0, (d - STEP_DECLINE[0]).days)))
        )
        mood_noise, energy_noise = r_mood.gauss(0, 0.55), r_energy.gauss(0, 0.5)
        if ill:
            mood, energy = 2, 2
        else:
            mood = round(_clip(3.9 + 0.55 * (sleep["hours"] - 7.3) + mood_noise, 1, 5))
            energy = round(_clip(3.8 + 0.9 * (sleep["hours"] - 7.3) + energy_noise, 1, 5))

        days.append(
            {
                "date": d.isoformat(),
                "steps": steps,
                "active_minutes": active,
                "resting_hr": resting_hr,
                "hrv_ms": hrv,
                "sleep": sleep,
                "spo2": spo2,
                "weight_kg": round(weight, 1),
                "bp": bp,
                "mood": mood,
                "energy": energy,
                "workout": workout,
                "medication_taken": taken,
            }
        )

    return {
        "meta": {
            "synthetic": True,
            "notice": "Synthetic data for a fictional person. Not real health data. Not medical advice.",
            "generated_by": "data/generate.py",
            "seed": SEED,
            "start_date": START_DATE.isoformat(),
            "end_date": END_DATE.isoformat(),
            "days": DAYS,
            "persona": {
                "name": "Alex",
                "age": 42,
                "note": "Fictional adult who wears a fitness band and checks blood pressure at home.",
            },
            "goals": {"steps": 8000, "sleep_hours": 7.5, "active_minutes": 30},
            "medication": {"id": "bp-morning", "name": "Blood pressure pill", "schedule": "Every morning at 08:00"},
            "units": {
                "steps": "steps",
                "active_minutes": "min",
                "resting_hr": "bpm",
                "hrv_ms": "ms",
                "sleep": "hours",
                "spo2": "%",
                "weight_kg": "kg",
                "bp": "mmHg",
                "mood": "1-5",
                "energy": "1-5",
            },
            "planted_patterns": PLANTED,
        },
        "days": days,
    }


def render(data: dict) -> str:
    """Meta block indented; one day per line so diffs stay readable."""
    meta = json.dumps(data["meta"], indent=2)
    rows = ",\n".join("    " + json.dumps(day, separators=(", ", ": ")) for day in data["days"])
    meta_indented = meta.replace("\n", "\n  ")
    return f'{{\n  "meta": {meta_indented},\n  "days": [\n{rows}\n  ]\n}}\n'


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    ap.add_argument("--check", action="store_true", help="verify the file on disk matches; write nothing")
    args = ap.parse_args()

    text = render(build())
    json.loads(text)  # the hand-assembled layout must still be valid JSON
    if args.check:
        current = args.out.read_text() if args.out.exists() else ""
        if current != text:
            print(f"{args.out} is stale; run: python3 data/generate.py", file=sys.stderr)
            return 1
        print(f"{args.out} is up to date")
        return 0
    args.out.write_text(text)
    print(f"wrote {args.out} ({len(text)} bytes, {DAYS} days, {START_DATE} to {END_DATE})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
