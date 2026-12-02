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
"""Governed read-only FHIR R4-shaped SQLite store for synthetic health data.

Governance boundaries enforced inside the data layer (not by LLM prompts):
- Read-only SQLite URI (`?mode=ro`) plus `PRAGMA query_only = ON`.
- Subject (`patient_id`) is pinned at store construction and never accepted as
  an agent tool argument.
- Every query verifies `synthetic = 1` on `fhir_patients` and uses strictly
  parameterized SQL statements with allowlisted LOINC codes.
- Every read tracks exact rows scanned, SQL queries executed, FHIR resource
  types, and LOINC codes for wire-level AG-UI provenance reporting.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import statistics
import tempfile
import time
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..health import analysis
from ..health import dataset as ds
from . import DEFAULT_PATIENT_ID, MCP_SERVER_NAME

DEFAULT_SQLITE_PATH = Path(tempfile.gettempdir()) / "ag_ui_health_companion_fhir_synthetic.db"

# Standard LOINC codes for the synthetic FHIR R4 Observation rows.
METRIC_LOINC: dict[str, tuple[str, str]] = {
    "steps": ("55423-8", "Number of steps in 24 hour Measured"),
    "active_minutes": ("82290-8", "Frequency of moderate to vigorous aerobic physical activity"),
    "resting_hr": ("40443-4", "Heart rate -- resting"),
    "hrv": ("80404-7", "Heart rate variability (SDNN/rMSSD summary)"),
    "sleep_hours": ("93832-4", "Sleep duration"),
    "deep_sleep_hours": ("93832-4#deep", "Sleep duration - deep stage component"),
    "rem_sleep_hours": ("93832-4#rem", "Sleep duration - REM stage component"),
    "spo2": ("59408-5", "Oxygen saturation in Arterial blood by Pulse oximetry"),
    "weight": ("29463-7", "Body weight"),
    "bp_systolic": ("8480-6", "Systolic blood pressure"),
    "bp_diastolic": ("8462-4", "Diastolic blood pressure"),
    "mood": ("75258-4", "Mood self-report score"),
    "energy": ("75261-8", "Energy self-report score"),
}

_LOINC_TO_METRIC: dict[str, str] = {code: key for key, (code, _) in METRIC_LOINC.items()}

_SCHEMA_SQL = """
CREATE TABLE fhir_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE fhir_patients (
    patient_id TEXT PRIMARY KEY,
    given_name TEXT NOT NULL,
    age INTEGER NOT NULL,
    note TEXT NOT NULL,
    synthetic INTEGER NOT NULL CHECK (synthetic IN (0, 1)),
    notice TEXT NOT NULL,
    generated_by TEXT NOT NULL,
    seed INTEGER NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    days_count INTEGER NOT NULL,
    goals_json TEXT NOT NULL,
    medication_json TEXT NOT NULL,
    units_json TEXT NOT NULL,
    planted_patterns_json TEXT NOT NULL
);

CREATE TABLE fhir_observations (
    observation_id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    metric_key TEXT NOT NULL,
    loinc_code TEXT NOT NULL,
    loinc_display TEXT NOT NULL,
    value_quantity REAL NOT NULL,
    unit TEXT NOT NULL,
    FOREIGN KEY (patient_id) REFERENCES fhir_patients(patient_id)
);

CREATE INDEX idx_obs_patient_loinc_date
    ON fhir_observations (patient_id, loinc_code, effective_date);

CREATE INDEX idx_obs_patient_date
    ON fhir_observations (patient_id, effective_date);

CREATE TABLE fhir_sleep_nights (
    observation_id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    loinc_code TEXT NOT NULL,
    hours REAL NOT NULL,
    deep REAL NOT NULL,
    rem REAL NOT NULL,
    light REAL NOT NULL,
    awake REAL NOT NULL,
    bedtime TEXT NOT NULL,
    wake TEXT NOT NULL,
    FOREIGN KEY (patient_id) REFERENCES fhir_patients(patient_id)
);

CREATE INDEX idx_sleep_patient_date
    ON fhir_sleep_nights (patient_id, effective_date);

CREATE TABLE fhir_medication_statements (
    statement_id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    medication_id TEXT NOT NULL,
    medication_name TEXT NOT NULL,
    schedule TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('taken', 'not-taken')),
    FOREIGN KEY (patient_id) REFERENCES fhir_patients(patient_id)
);

CREATE INDEX idx_med_patient_date
    ON fhir_medication_statements (patient_id, effective_date);

CREATE TABLE fhir_workouts (
    workout_id TEXT PRIMARY KEY,
    patient_id TEXT NOT NULL,
    effective_date TEXT NOT NULL,
    workout_type TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    FOREIGN KEY (patient_id) REFERENCES fhir_patients(patient_id)
);

CREATE INDEX idx_workout_patient_date
    ON fhir_workouts (patient_id, effective_date);
"""


def _dataset_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_sqlite_path(path: Path | str | None = None) -> Path:
    """Resolves the SQLite database path from an argument or HEALTH_MCP_SQLITE_PATH."""
    raw = path or os.environ.get("HEALTH_MCP_SQLITE_PATH") or DEFAULT_SQLITE_PATH
    return Path(raw).expanduser().resolve()


def build_sqlite_from_json(
    db_path: Path,
    source_json_path: Path | None = None,
    *,
    patient_id: str = DEFAULT_PATIENT_ID,
) -> Path:
    """Materializes a deterministic FHIR R4-shaped SQLite DB from the synthetic JSON file."""
    src_path = Path(source_json_path) if source_json_path is not None else ds._path()
    raw = json.loads(src_path.read_text(encoding="utf-8"))
    meta, days = raw.get("meta"), raw.get("days")
    if not isinstance(meta, dict) or not isinstance(days, list) or not days:
        raise ValueError("Source dataset must have a 'meta' object and non-empty 'days' list.")
    if meta.get("synthetic") is not True:
        raise ValueError("Refusing to build FHIR store: source dataset is not marked synthetic.")

    digest = _dataset_sha256(src_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".fhir_build_", suffix=".db", dir=str(db_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        conn = sqlite3.connect(str(tmp_path))
        try:
            conn.executescript(_SCHEMA_SQL)
            conn.execute("INSERT INTO fhir_meta (key, value) VALUES (?, ?)", ("source_sha256", digest))
            conn.execute("INSERT INTO fhir_meta (key, value) VALUES (?, ?)", ("schema_version", "fhir-r4-sqlite-v1"))
            conn.execute("INSERT INTO fhir_meta (key, value) VALUES (?, ?)", ("patient_id", patient_id))

            persona = meta["persona"]
            med = meta["medication"]
            conn.execute(
                """
                INSERT INTO fhir_patients (
                    patient_id, given_name, age, note, synthetic, notice, generated_by,
                    seed, start_date, end_date, days_count, goals_json, medication_json,
                    units_json, planted_patterns_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    patient_id,
                    persona["name"],
                    int(persona["age"]),
                    persona["note"],
                    1,
                    meta["notice"],
                    meta["generated_by"],
                    int(meta["seed"]),
                    meta["start_date"],
                    meta["end_date"],
                    int(meta["days"]),
                    json.dumps(meta["goals"], separators=(",", ":")),
                    json.dumps(med, separators=(",", ":")),
                    json.dumps(meta["units"], separators=(",", ":")),
                    json.dumps(meta["planted_patterns"], separators=(",", ":")),
                ),
            )

            obs_rows = []
            sleep_rows = []
            med_rows = []
            workout_rows = []
            for day in days:
                day_iso = day["date"]
                for metric_key, metric_def in ds.METRICS.items():
                    value = metric_def.getter(day)
                    if value is None:
                        continue
                    loinc_code, loinc_display = METRIC_LOINC[metric_key]
                    obs_rows.append(
                        (
                            f"obs-{patient_id}-{metric_key}-{day_iso}",
                            patient_id,
                            day_iso,
                            metric_key,
                            loinc_code,
                            loinc_display,
                            float(value),
                            metric_def.unit,
                        )
                    )

                sleep = day["sleep"]
                sleep_rows.append(
                    (
                        f"sleep-{patient_id}-{day_iso}",
                        patient_id,
                        day_iso,
                        METRIC_LOINC["sleep_hours"][0],
                        float(sleep["hours"]),
                        float(sleep["deep"]),
                        float(sleep["rem"]),
                        float(sleep["light"]),
                        float(sleep["awake"]),
                        str(sleep["bedtime"]),
                        str(sleep["wake"]),
                    )
                )

                med_rows.append(
                    (
                        f"med-{patient_id}-{day_iso}",
                        patient_id,
                        day_iso,
                        med["id"],
                        med["name"],
                        med["schedule"],
                        "taken" if day["medication_taken"] else "not-taken",
                    )
                )

                workout = day.get("workout")
                if isinstance(workout, dict):
                    workout_rows.append(
                        (
                            f"wk-{patient_id}-{day_iso}",
                            patient_id,
                            day_iso,
                            str(workout["type"]),
                            int(workout["minutes"]),
                        )
                    )

            conn.executemany(
                """
                INSERT INTO fhir_observations (
                    observation_id, patient_id, effective_date, metric_key,
                    loinc_code, loinc_display, value_quantity, unit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                obs_rows,
            )
            conn.executemany(
                """
                INSERT INTO fhir_sleep_nights (
                    observation_id, patient_id, effective_date, loinc_code,
                    hours, deep, rem, light, awake, bedtime, wake
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                sleep_rows,
            )
            conn.executemany(
                """
                INSERT INTO fhir_medication_statements (
                    statement_id, patient_id, effective_date,
                    medication_id, medication_name, schedule, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                med_rows,
            )
            conn.executemany(
                """
                INSERT INTO fhir_workouts (
                    workout_id, patient_id, effective_date, workout_type, minutes
                ) VALUES (?, ?, ?, ?, ?)
                """,
                workout_rows,
            )
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp_path, db_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return db_path


def ensure_sqlite_db(
    db_path: Path | str | None = None,
    source_json_path: Path | None = None,
    *,
    patient_id: str = DEFAULT_PATIENT_ID,
) -> Path:
    """Ensures the FHIR SQLite DB exists and matches the current synthetic source JSON."""
    target = resolve_sqlite_path(db_path)
    src_path = Path(source_json_path) if source_json_path is not None else ds._path()
    expected_sha = _dataset_sha256(src_path)
    if target.is_file():
        try:
            uri = f"file:{quote(str(target))}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            try:
                rows = dict(conn.execute("SELECT key, value FROM fhir_meta").fetchall())
            finally:
                conn.close()
            if (
                rows.get("source_sha256") == expected_sha
                and rows.get("schema_version") == "fhir-r4-sqlite-v1"
                and rows.get("patient_id") == patient_id
            ):
                return target
        except sqlite3.Error:
            pass
    return build_sqlite_from_json(target, src_path, patient_id=patient_id)


@dataclass
class QueryAudit:
    """Empirical governance telemetry collected during one MCP store operation."""

    store_name: str
    patient_id: str
    fhir_resources: list[str]
    loinc_codes: list[str]
    rows_read: int = 0
    queries_executed: int = 0
    started_monotonic: float = 0.0

    def record(self, rows: int, *, resource: str | None = None, loinc_codes: list[str] | None = None) -> None:
        self.queries_executed += 1
        self.rows_read += rows
        if resource and resource not in self.fhir_resources:
            self.fhir_resources.append(resource)
        if loinc_codes:
            for code in loinc_codes:
                if code not in self.loinc_codes:
                    self.loinc_codes.append(code)

    def to_provenance(self) -> dict[str, Any]:
        elapsed_ms = round((time.perf_counter() - self.started_monotonic) * 1000.0, 2)
        return {
            "server": MCP_SERVER_NAME,
            "store": self.store_name,
            "patientScope": self.patient_id,
            "readOnly": True,
            "syntheticOnly": True,
            "fhirResources": list(self.fhir_resources),
            "loincCodes": list(self.loinc_codes),
            "rowsRead": self.rows_read,
            "queriesExecuted": self.queries_executed,
            "serverMs": elapsed_ms,
        }


def _r(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(float(value), digits)


def _mean(values: list[float]) -> float:
    return statistics.fmean(values)


def _int_or_float(metric_key: str, value: float) -> int | float:
    return round(value) if ds.metric(metric_key).decimals == 0 else round(float(value), ds.metric(metric_key).decimals)


def _typical_from_values(values: list[float]) -> dict[str, Any]:
    median = statistics.median(values)
    mad = statistics.median([abs(v - median) for v in values])
    return {"median": median, "spread": 1.4826 * mad, "n": len(values)}


def _window_from_dates(dates: list[str]) -> dict[str, Any]:
    return {"start_date": dates[0], "end_date": dates[-1], "days": len(dates)}


def _compute_domain_findings(
    domain: str,
    rows: list[dict],
    all_days: list[dict],
    meta: dict[str, Any],
    typicals: dict[str, dict[str, Any]],
) -> list[dict]:
    """Runs deterministic domain rules over FHIR-sourced rows (parity with app.health.analysis)."""
    if domain == "sleep":
        usual = typicals["sleep_hours"]["median"]
        cut = usual - analysis._SHORT_SLEEP_GAP_HOURS
        findings = []
        for run in analysis.find_runs(rows, lambda d: d["sleep"]["hours"] < cut, min_len=3):
            hours = [d["sleep"]["hours"] for d in run]
            shortest = min(run, key=lambda d: d["sleep"]["hours"])
            findings.append(
                analysis._finding(
                    "sleep",
                    "short_stretch",
                    "attention" if len(run) >= 5 else "watch",
                    f"{len(run)} short nights in a row",
                    f"Sleep averaged {_mean(hours):.1f} h a night over {len(run)} nights, against a usual {usual:.1f} h.",
                    run[0]["date"],
                    run[-1]["date"],
                    "sleep_hours",
                    {
                        "nights": len(run),
                        "average_hours": _r(_mean(hours)),
                        "usual_hours": _r(usual),
                        "shortest_night": {"date": shortest["date"], "hours": shortest["sleep"]["hours"]},
                        "resting_hr_change_bpm": _r(
                            _mean([d["resting_hr"] for d in run]) - typicals["resting_hr"]["median"]
                        ),
                        "hrv_change_ms": _r(_mean([d["hrv_ms"] for d in run]) - typicals["hrv"]["median"]),
                        "average_energy_1_to_5": _r(_mean([d["energy"] for d in run])),
                    },
                )
            )
        if not findings:
            hours = [d["sleep"]["hours"] for d in rows]
            findings.append(
                analysis._finding(
                    "sleep",
                    "in_range",
                    "info",
                    "Sleep is in the usual range",
                    f"Sleep averaged {_mean(hours):.1f} h a night, against a usual {usual:.1f} h.",
                    rows[0]["date"],
                    rows[-1]["date"],
                    "sleep_hours",
                    {"average_hours": _r(_mean(hours)), "usual_hours": _r(usual)},
                )
            )
        return findings

    if domain == "heart":
        rhr, hrv = typicals["resting_hr"], typicals["hrv"]
        spo2_med = typicals["spo2"]["median"]
        rhr_cut = rhr["median"] + max(4.0, 3 * rhr["spread"])
        hrv_cut = hrv["median"] - max(8.0, 2.5 * hrv["spread"])
        sleep_cut = typicals["sleep_hours"]["median"] - analysis._SHORT_SLEEP_GAP_HOURS
        findings, covered = [], set()
        for run in analysis.find_runs(rows, lambda d: d["resting_hr"] >= rhr_cut, min_len=2, max_gap=1):
            covered.update(d["date"] for d in run)
            peak = max(run, key=lambda d: d["resting_hr"])
            low_spo2 = [d for d in run if d["spo2"] <= analysis._LOW_SPO2]
            short_nights = sum(1 for d in run if d["sleep"]["hours"] < sleep_cut)
            average = _mean([d["resting_hr"] for d in run])
            findings.append(
                analysis._finding(
                    "heart",
                    "resting_hr_raised",
                    "attention" if len(run) >= 5 else "watch",
                    f"Resting heart rate raised for {len(run)} days",
                    f"Resting heart rate averaged {average:.0f} bpm over {len(run)} days, against a usual {rhr['median']:.0f} bpm.",
                    run[0]["date"],
                    run[-1]["date"],
                    "resting_hr",
                    {
                        "days": len(run),
                        "days_clearly_above_usual": sum(1 for d in run if d["resting_hr"] >= rhr_cut),
                        "average_bpm": _r(average),
                        "usual_bpm": _r(rhr["median"]),
                        "peak": {"date": peak["date"], "bpm": peak["resting_hr"]},
                        "hrv_change_ms": _r(_mean([d["hrv_ms"] for d in run]) - hrv["median"]),
                        "short_sleep_nights_in_same_days": short_nights,
                        "lowest_spo2_percent": min(d["spo2"] for d in run),
                        "days_with_low_spo2": len(low_spo2),
                    },
                )
            )
        for run in analysis.find_runs(rows, lambda d: d["spo2"] <= analysis._LOW_SPO2, min_len=2):
            if any(d["date"] in covered for d in run):
                continue
            findings.append(
                analysis._finding(
                    "heart",
                    "spo2_low",
                    "watch",
                    f"Blood oxygen lower for {len(run)} days",
                    f"SpO2 read {min(d['spo2'] for d in run)}% to {max(d['spo2'] for d in run)}% over {len(run)} days, against a usual {spo2_med:.0f}%.",
                    run[0]["date"],
                    run[-1]["date"],
                    "spo2",
                    {
                        "days": len(run),
                        "lowest_spo2_percent": min(d["spo2"] for d in run),
                        "usual_spo2_percent": _r(spo2_med, 0),
                    },
                )
            )
        for run in analysis.find_runs(rows, lambda d: d["hrv_ms"] <= hrv_cut, min_len=3):
            if any(d["date"] in covered for d in run):
                continue
            average = _mean([d["hrv_ms"] for d in run])
            findings.append(
                analysis._finding(
                    "heart",
                    "hrv_low",
                    "watch",
                    f"Heart rate variability lower for {len(run)} days",
                    f"HRV averaged {average:.0f} ms over {len(run)} days, against a usual {hrv['median']:.0f} ms.",
                    run[0]["date"],
                    run[-1]["date"],
                    "hrv",
                    {"days": len(run), "average_ms": _r(average), "usual_ms": _r(hrv["median"])},
                )
            )
        if not findings:
            average = _mean([d["resting_hr"] for d in rows])
            findings.append(
                analysis._finding(
                    "heart",
                    "in_range",
                    "info",
                    "Heart measures are in the usual range",
                    f"Resting heart rate averaged {average:.0f} bpm, against a usual {rhr['median']:.0f} bpm.",
                    rows[0]["date"],
                    rows[-1]["date"],
                    "resting_hr",
                    {"average_bpm": _r(average), "usual_bpm": _r(rhr["median"])},
                )
            )
        return sorted(findings, key=lambda f: f["start_date"])

    if domain == "activity":
        usual = typicals["steps"]["median"]
        goal = meta["goals"]["steps"]
        blocks = analysis._weekly_blocks(all_days)
        averages = [_mean([d["steps"] for d in block]) for block in blocks]
        findings = []
        if averages and averages[0] < 0.85 * usual:
            weeks_down = 0
            for average in averages:
                if average < 0.95 * usual:
                    weeks_down += 1
                else:
                    break
            start = blocks[weeks_down - 1][0]["date"]
            if start <= rows[-1]["date"]:
                recent21 = all_days[-21:]
                before21 = all_days[-42:-21]
                percent = 100 * (usual - averages[0]) / usual
                findings.append(
                    analysis._finding(
                        "activity",
                        "steps_falling",
                        "attention" if percent >= 25 else "watch",
                        f"Steps down for {weeks_down} weeks",
                        f"The last 7 days averaged {averages[0]:,.0f} steps a day, {percent:.0f}% under a usual {usual:,.0f}.",
                        max(start, rows[0]["date"]),
                        rows[-1]["date"],
                        "steps",
                        {
                            "weeks_below_usual": weeks_down,
                            "last_7_days_average": _r(averages[0], 0),
                            "usual_steps": _r(usual, 0),
                            "percent_below_usual": _r(percent, 0),
                            "weekly_averages_newest_first": [
                                {"week_start": block[0]["date"], "average_steps": _r(avg, 0)}
                                for block, avg in list(zip(blocks, averages, strict=True))[:5]
                            ],
                            "days_meeting_step_goal_last_14": sum(1 for d in all_days[-14:] if d["steps"] >= goal),
                            "step_goal": goal,
                            "workouts_last_21_days": sum(1 for d in recent21 if d["workout"]),
                            "workouts_previous_21_days": sum(1 for d in before21 if d["workout"]),
                        },
                    )
                )
        if not findings:
            average = _mean([d["steps"] for d in rows])
            findings.append(
                analysis._finding(
                    "activity",
                    "in_range",
                    "info",
                    "Activity is in the usual range",
                    f"Steps averaged {average:,.0f} a day, against a usual {usual:,.0f}.",
                    rows[0]["date"],
                    rows[-1]["date"],
                    "steps",
                    {
                        "average_steps": _r(average, 0),
                        "usual_steps": _r(usual, 0),
                        "days_meeting_step_goal": sum(1 for d in rows if d["steps"] >= goal),
                    },
                )
            )
        return findings

    if domain == "blood_pressure":
        usual_sys, usual_dia = typicals["bp_systolic"]["median"], typicals["bp_diastolic"]["median"]
        readings = [d for d in rows if d["bp"]]
        findings = []
        end = date.fromisoformat(rows[-1]["date"])
        recent = [d for d in readings if (end - date.fromisoformat(d["date"])).days < 14]
        if len(recent) >= 3:
            recent_sys = _mean([d["bp"]["systolic"] for d in recent])
            recent_dia = _mean([d["bp"]["diastolic"] for d in recent])
            change = recent_sys - usual_sys
            if change >= 8:
                start = recent[-1]["date"]
                for d in reversed(readings):
                    if d["bp"]["systolic"] >= usual_sys + 4:
                        start = d["date"]
                    else:
                        break
                span = [d for d in readings if d["date"] >= start]
                offsets = [float((date.fromisoformat(d["date"]) - date.fromisoformat(start)).days) for d in span]
                trend = analysis.linear_trend(offsets, [float(d["bp"]["systolic"]) for d in span])
                findings.append(
                    analysis._finding(
                        "blood_pressure",
                        "readings_higher",
                        "attention" if change >= 10 else "watch",
                        "Blood pressure readings are running higher",
                        f"The last 14 days averaged {recent_sys:.0f}/{recent_dia:.0f} mmHg, against a usual {usual_sys:.0f}/{usual_dia:.0f}.",
                        start,
                        rows[-1]["date"],
                        "bp_systolic",
                        {
                            "readings_last_14_days": len(recent),
                            "average_last_14_days": {"systolic": _r(recent_sys, 0), "diastolic": _r(recent_dia, 0)},
                            "usual": {"systolic": _r(usual_sys, 0), "diastolic": _r(usual_dia, 0)},
                            "systolic_change_mmhg": _r(change, 0),
                            "systolic_trend_mmhg_per_week": _r(trend["slope"] * 7, 1),
                            "latest_reading": {"date": readings[-1]["date"], **readings[-1]["bp"]},
                        },
                    )
                )
        last28, prior28 = all_days[-28:], all_days[-56:-28]
        missed_recent = [d["date"] for d in last28 if not d["medication_taken"]]
        missed_prior = [d["date"] for d in prior28 if not d["medication_taken"]]
        in_window = [m for m in missed_recent if m >= rows[0]["date"]]
        if len(missed_recent) >= 3 and len(missed_recent) > len(missed_prior) and in_window:
            missed_set = {d["date"] for d in all_days if not d["medication_taken"]}

            def after_miss(day: dict) -> bool:
                yesterday = (date.fromisoformat(day["date"]) - timedelta(days=1)).isoformat()
                return day["date"] in missed_set or yesterday in missed_set

            r28 = [d for d in last28 if d["bp"]]
            near = [d["bp"]["systolic"] for d in r28 if after_miss(d)]
            away = [d["bp"]["systolic"] for d in r28 if not after_miss(d)]
            findings.append(
                analysis._finding(
                    "blood_pressure",
                    "missed_doses",
                    "attention" if len(missed_recent) >= 6 else "watch",
                    f"{len(missed_recent)} missed doses in 4 weeks",
                    f"{len(missed_recent)} morning doses were missed in the last 28 days, against {len(missed_prior)} in the 28 days before.",
                    missed_recent[0],
                    missed_recent[-1],
                    "bp_systolic",
                    {
                        "missed_last_28_days": len(missed_recent),
                        "missed_previous_28_days": len(missed_prior),
                        "adherence_percent_last_28_days": _r(100 * (28 - len(missed_recent)) / 28, 0),
                        "missed_dates": missed_recent,
                        "average_systolic_on_or_after_a_missed_dose": _r(_mean(near), 0) if near else None,
                        "average_systolic_on_other_days": _r(_mean(away), 0) if away else None,
                        "readings_compared": {"on_or_after_a_missed_dose": len(near), "other_days": len(away)},
                        "note": "The two rose over the same weeks. That alone does not show one caused the other.",
                    },
                )
            )
        if not findings:
            if readings:
                avg_sys = _mean([d["bp"]["systolic"] for d in readings])
                avg_dia = _mean([d["bp"]["diastolic"] for d in readings])
                summary = (
                    f"Readings averaged {avg_sys:.0f}/{avg_dia:.0f} mmHg, against a usual {usual_sys:.0f}/{usual_dia:.0f}."
                )
                evidence = {"readings": len(readings), "average": {"systolic": _r(avg_sys, 0), "diastolic": _r(avg_dia, 0)}}
            else:
                summary, evidence = "No blood pressure readings in this period.", {"readings": 0}
            findings.append(
                analysis._finding(
                    "blood_pressure",
                    "in_range",
                    "info",
                    "Blood pressure is in the usual range",
                    summary,
                    rows[0]["date"],
                    rows[-1]["date"],
                    "bp_systolic",
                    evidence,
                )
            )
        return findings

    raise ValueError(f"Unknown domain {domain!r}. Choose one of: {', '.join(analysis.DOMAINS)}.")


class BaseFhirStore:
    """Shared analytical contract backed by parameterized FHIR queries (SQLite or BigQuery)."""

    store_name: str = "fhir"

    def __init__(self, *, patient_id: str = DEFAULT_PATIENT_ID) -> None:
        self.patient_id = patient_id

    def _new_audit(self) -> QueryAudit:
        return QueryAudit(
            store_name=self.store_name,
            patient_id=self.patient_id,
            fhir_resources=[],
            loinc_codes=[],
            started_monotonic=time.perf_counter(),
        )

    # Subclasses implement these 5 parameterized read primitives.
    def _fetch_patient_meta(self, audit: QueryAudit) -> dict[str, Any]:
        raise NotImplementedError

    def _fetch_observations(
        self,
        audit: QueryAudit,
        loinc_codes: list[str],
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[tuple[str, str, float]]:
        """Returns [(effective_date, loinc_code, value_quantity)] ordered by effective_date ASC."""
        raise NotImplementedError

    def _fetch_sleep_nights(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def _fetch_medications(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[tuple[str, str]]:
        """Returns [(effective_date, status)] ordered by effective_date ASC."""
        raise NotImplementedError

    def _fetch_workouts(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[tuple[str, str, int]]:
        """Returns [(effective_date, workout_type, minutes)] ordered by effective_date ASC."""
        raise NotImplementedError

    def _all_dates(self, meta: dict[str, Any]) -> list[str]:
        start = date.fromisoformat(meta["start_date"])
        end = date.fromisoformat(meta["end_date"])
        total = (end - start).days + 1
        return [(start + timedelta(days=offset)).isoformat() for offset in range(total)]

    def _clamp_window_dates(self, meta: dict[str, Any], days: int) -> list[str]:
        dates = self._all_dates(meta)
        clamped = max(1, min(int(days), len(dates)))
        return dates[-clamped:]

    def load_dataset(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """Reconstructs the full synthetic 90-day dataset from governed FHIR tables."""
        audit = self._new_audit()
        meta = self._fetch_patient_meta(audit)
        dates = self._all_dates(meta)
        all_loincs = [code for code, _ in METRIC_LOINC.values()]
        obs = self._fetch_observations(audit, all_loincs)
        sleeps = self._fetch_sleep_nights(audit)
        meds = self._fetch_medications(audit)
        workouts = self._fetch_workouts(audit)

        by_date: dict[str, dict[str, Any]] = {
            d: {
                "date": d,
                "steps": 0,
                "active_minutes": 0,
                "resting_hr": 0,
                "hrv_ms": 0,
                "sleep": None,
                "spo2": 0,
                "weight_kg": 0.0,
                "bp": None,
                "mood": 0,
                "energy": 0,
                "workout": None,
                "medication_taken": True,
            }
            for d in dates
        }
        bp_map: dict[str, dict[str, int]] = {}
        for day_iso, loinc_code, val in obs:
            row = by_date.get(day_iso)
            if row is None:
                continue
            metric_key = _LOINC_TO_METRIC.get(loinc_code)
            if metric_key == "steps":
                row["steps"] = round(val)
            elif metric_key == "active_minutes":
                row["active_minutes"] = round(val)
            elif metric_key == "resting_hr":
                row["resting_hr"] = round(val)
            elif metric_key == "hrv":
                row["hrv_ms"] = round(val)
            elif metric_key == "spo2":
                row["spo2"] = round(val)
            elif metric_key == "weight":
                row["weight_kg"] = round(float(val), 1)
            elif metric_key == "mood":
                row["mood"] = round(val)
            elif metric_key == "energy":
                row["energy"] = round(val)
            elif metric_key == "bp_systolic":
                bp_map.setdefault(day_iso, {})["systolic"] = round(val)
            elif metric_key == "bp_diastolic":
                bp_map.setdefault(day_iso, {})["diastolic"] = round(val)

        for day_iso, bp_val in bp_map.items():
            if "systolic" in bp_val and "diastolic" in bp_val:
                by_date[day_iso]["bp"] = {"systolic": bp_val["systolic"], "diastolic": bp_val["diastolic"]}

        for night in sleeps:
            row = by_date.get(night["date"])
            if row is not None:
                row["sleep"] = {
                    "hours": night["hours"],
                    "deep": night["deep"],
                    "rem": night["rem"],
                    "light": night["light"],
                    "awake": night["awake"],
                    "bedtime": night["bedtime"],
                    "wake": night["wake"],
                }

        for day_iso, status in meds:
            if day_iso in by_date:
                by_date[day_iso]["medication_taken"] = status == "taken"

        for day_iso, wtype, minutes in workouts:
            if day_iso in by_date:
                by_date[day_iso]["workout"] = {"type": wtype, "minutes": int(minutes)}

        return {"meta": meta, "days": [by_date[d] for d in dates]}, audit.to_provenance()

    def get_health_overview(self) -> tuple[dict[str, Any], dict[str, Any]]:
        audit = self._new_audit()
        meta = self._fetch_patient_meta(audit)
        week_dates = self._clamp_window_dates(meta, 7)
        week_set = set(week_dates)
        keys = (
            "sleep_hours",
            "resting_hr",
            "hrv",
            "steps",
            "active_minutes",
            "spo2",
            "bp_systolic",
            "bp_diastolic",
            "weight",
        )
        loincs = [METRIC_LOINC[k][0] for k in keys]
        obs = self._fetch_observations(audit, loincs)
        meds = self._fetch_medications(audit, start_date=week_dates[0], end_date=week_dates[-1])

        by_metric_all: dict[str, list[tuple[str, int | float]]] = {k: [] for k in keys}
        for day_iso, code, val in obs:
            mkey = _LOINC_TO_METRIC[code]
            by_metric_all[mkey].append((day_iso, _int_or_float(mkey, val)))

        rows = []
        for key in keys:
            m = ds.metric(key)
            all_pts = by_metric_all[key]
            week_pts = [(d, v) for d, v in all_pts if d in week_set]
            if not week_pts:
                continue
            usual = _typical_from_values([float(v) for _, v in all_pts])["median"]
            average = _mean([float(v) for _, v in week_pts])
            rows.append(
                {
                    "metric": key,
                    "label": m.label,
                    "unit": m.unit,
                    "last_7_days_average": _r(average, max(m.decimals, 1)),
                    "usual": _r(usual, max(m.decimals, 1)),
                    "difference_from_usual": _r(average - usual, max(m.decimals, 1)),
                    "latest": {"date": week_pts[-1][0], "value": week_pts[-1][1]},
                }
            )

        goals = meta["goals"]
        week_steps = {d: v for d, v in by_metric_all["steps"] if d in week_set}
        week_sleep = {d: v for d, v in by_metric_all["sleep_hours"] if d in week_set}
        week_active = {d: v for d, v in by_metric_all["active_minutes"] if d in week_set}
        result = {
            "as_of": meta["end_date"],
            "window": _window_from_dates(week_dates),
            "metrics": rows,
            "goals": {
                "steps": {
                    "target": goals["steps"],
                    "days_met_last_7": sum(1 for d in week_dates if week_steps.get(d, 0) >= goals["steps"]),
                },
                "sleep_hours": {
                    "target": goals["sleep_hours"],
                    "nights_met_last_7": sum(1 for d in week_dates if week_sleep.get(d, 0) >= goals["sleep_hours"]),
                },
                "active_minutes": {
                    "target": goals["active_minutes"],
                    "days_met_last_7": sum(1 for d in week_dates if week_active.get(d, 0) >= goals["active_minutes"]),
                },
            },
            "doses_taken_last_7": sum(1 for _, status in meds if status == "taken"),
        }
        return result, audit.to_provenance()

    def get_metric_series(self, metric: str, days: int) -> tuple[dict[str, Any], dict[str, Any]]:
        audit = self._new_audit()
        m = ds.metric(metric)
        meta = self._fetch_patient_meta(audit)
        win_dates = self._clamp_window_dates(meta, days)
        win_set = set(win_dates)
        code = METRIC_LOINC[m.key][0]
        obs = self._fetch_observations(audit, [code])
        all_vals = [float(val) for _, _, val in obs]
        usual = _typical_from_values(all_vals)["median"]
        goal_key = {"steps": "steps", "sleep_hours": "sleep_hours", "active_minutes": "active_minutes"}.get(m.key)
        result = {
            "metric": m.key,
            "label": m.label,
            "unit": m.unit,
            **_window_from_dates(win_dates),
            "usual": _r(usual, max(m.decimals, 1)),
            "goal": meta["goals"].get(goal_key) if goal_key else None,
            "points": [{"date": d, "value": _int_or_float(m.key, v)} for d, _, v in obs if d in win_set],
        }
        return result, audit.to_provenance()

    def get_sleep_nights(self, days: int) -> tuple[dict[str, Any], dict[str, Any]]:
        audit = self._new_audit()
        meta = self._fetch_patient_meta(audit)
        win_dates = self._clamp_window_dates(meta, days)
        sleeps = self._fetch_sleep_nights(audit, start_date=win_dates[0], end_date=win_dates[-1])
        obs_all = self._fetch_observations(audit, [METRIC_LOINC["sleep_hours"][0]])
        usual = _typical_from_values([float(v) for _, _, v in obs_all])["median"]
        result = {
            **_window_from_dates(win_dates),
            "unit": "h",
            "usual_hours": _r(usual),
            "goal_hours": meta["goals"]["sleep_hours"],
            "nights": sleeps,
        }
        return result, audit.to_provenance()

    def summarize_metric(self, metric: str, start_date: str, end_date: str) -> tuple[dict[str, Any], dict[str, Any]]:
        audit = self._new_audit()
        m = ds.metric(metric)
        start = ds.parse_date(start_date)
        end = ds.parse_date(end_date)
        if end < start:
            raise ValueError("end_date must not be before start_date.")
        meta = self._fetch_patient_meta(audit)
        ds_start = date.fromisoformat(meta["start_date"])
        ds_end = date.fromisoformat(meta["end_date"])
        lo, hi = max(start, ds_start), min(end, ds_end)
        if hi < lo:
            raise ValueError(f"No data in that range. Data covers {ds_start} to {ds_end}.")
        span_days = (hi - lo).days + 1
        win_dates = [(lo + timedelta(days=i)).isoformat() for i in range(span_days)]
        win_set = set(win_dates)

        code = METRIC_LOINC[m.key][0]
        obs = self._fetch_observations(audit, [code])
        pts = [(d, _int_or_float(m.key, v)) for d, _, v in obs if d in win_set]
        base = {"metric": m.key, "label": m.label, "unit": m.unit, **_window_from_dates(win_dates), "days_with_data": len(pts)}
        if not pts:
            return {**base, "note": "No readings in this range."}, audit.to_provenance()
        values = [float(v) for _, v in pts]
        usual = _typical_from_values([float(v) for _, _, v in obs])["median"]
        average = _mean(values)
        lo_pt, hi_pt = min(pts, key=lambda p: p[1]), max(pts, key=lambda p: p[1])
        result = {
            **base,
            "average": _r(average, max(m.decimals, 1)),
            "lowest": {"date": lo_pt[0], "value": lo_pt[1]},
            "highest": {"date": hi_pt[0], "value": hi_pt[1]},
            "latest": {"date": pts[-1][0], "value": pts[-1][1]},
            "usual": _r(usual, max(m.decimals, 1)),
            "difference_from_usual": _r(average - usual, max(m.decimals, 1)),
            "percent_difference_from_usual": _r(100 * (average - usual) / usual, 1) if usual else None,
        }
        return result, audit.to_provenance()

    def get_medication_log(self, days: int) -> tuple[dict[str, Any], dict[str, Any]]:
        audit = self._new_audit()
        meta = self._fetch_patient_meta(audit)
        win_dates = self._clamp_window_dates(meta, days)
        meds = self._fetch_medications(audit, start_date=win_dates[0], end_date=win_dates[-1])
        missed = [day_iso for day_iso, status in meds if status != "taken"]
        med = meta["medication"]
        result = {
            "medication": med["name"],
            "schedule": med["schedule"],
            **_window_from_dates(win_dates),
            "doses_expected": len(win_dates),
            "doses_taken": len(win_dates) - len(missed),
            "adherence_percent": _r(100 * (len(win_dates) - len(missed)) / len(win_dates), 0),
            "missed_dates": missed,
        }
        return result, audit.to_provenance()

    def compare_metrics(
        self, metric_a: str, metric_b: str, days: int, lag_days: int = 0
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        audit = self._new_audit()
        a, b = ds.metric(metric_a), ds.metric(metric_b)
        lag = max(0, min(int(lag_days), 7))
        meta = self._fetch_patient_meta(audit)
        win_dates = self._clamp_window_dates(meta, max(14, int(days)))
        loincs = list(dict.fromkeys([METRIC_LOINC[a.key][0], METRIC_LOINC[b.key][0]]))
        obs = self._fetch_observations(audit, loincs)

        vals_a: dict[str, float] = {}
        vals_b: dict[str, float] = {}
        code_a, code_b = METRIC_LOINC[a.key][0], METRIC_LOINC[b.key][0]
        for day_iso, code, val in obs:
            if code == code_a:
                vals_a[day_iso] = float(val)
            if code == code_b:
                vals_b[day_iso] = float(val)

        xs, ys = [], []
        for day_iso in win_dates:
            later_iso = (date.fromisoformat(day_iso) + timedelta(days=lag)).isoformat()
            x = vals_a.get(day_iso)
            y = vals_b.get(later_iso)
            if x is not None and y is not None:
                xs.append(x)
                ys.append(y)

        r = analysis.pearson(xs, ys) if len(xs) >= 8 else None
        result: dict[str, Any] = {
            "metric_a": a.key,
            "metric_b": b.key,
            "lag_days": lag,
            **_window_from_dates(win_dates),
            "paired_days": len(xs),
            "correlation": _r(r, 2),
            "note": "Correlation shows that two measures move together. It does not show that one causes the other.",
        }
        if r is None:
            result["strength"] = "not enough paired days to say"
        else:
            size = abs(r)
            result["strength"] = "strong" if size >= 0.6 else "moderate" if size >= 0.3 else "weak"
            result["direction"] = "move together" if r > 0 else "move in opposite directions"
        return result, audit.to_provenance()

    def check_health_domain(self, domain: str, days: int) -> tuple[dict[str, Any], dict[str, Any]]:
        if domain not in analysis.DOMAINS:
            raise ValueError(f"Unknown domain {domain!r}. Choose one of: {', '.join(analysis.DOMAINS)}.")
        audit = self._new_audit()
        meta = self._fetch_patient_meta(audit)
        all_dates = self._all_dates(meta)
        clamped = max(7, min(int(days), len(all_dates)))
        win_dates = all_dates[-clamped:]

        domain_metrics: dict[str, list[str]] = {
            "sleep": ["sleep_hours", "resting_hr", "hrv", "energy"],
            "heart": ["resting_hr", "hrv", "spo2", "sleep_hours"],
            "activity": ["steps"],
            "blood_pressure": ["bp_systolic", "bp_diastolic"],
        }
        needed = domain_metrics[domain]
        loincs = [METRIC_LOINC[k][0] for k in needed]
        obs = self._fetch_observations(audit, loincs)

        by_date: dict[str, dict[str, Any]] = {
            d: {
                "date": d,
                "steps": 0,
                "resting_hr": 0,
                "hrv_ms": 0,
                "spo2": 0,
                "energy": 0,
                "sleep": {"hours": 0.0},
                "bp": None,
                "workout": None,
                "medication_taken": True,
            }
            for d in all_dates
        }
        metric_values: dict[str, list[float]] = {k: [] for k in needed}
        bp_map: dict[str, dict[str, int]] = {}
        for day_iso, code, val in obs:
            mkey = _LOINC_TO_METRIC[code]
            metric_values[mkey].append(float(val))
            row = by_date[day_iso]
            if mkey == "sleep_hours":
                row["sleep"]["hours"] = round(float(val), 1)
            elif mkey == "resting_hr":
                row["resting_hr"] = round(val)
            elif mkey == "hrv":
                row["hrv_ms"] = round(val)
            elif mkey == "spo2":
                row["spo2"] = round(val)
            elif mkey == "energy":
                row["energy"] = round(val)
            elif mkey == "steps":
                row["steps"] = round(val)
            elif mkey == "bp_systolic":
                bp_map.setdefault(day_iso, {})["systolic"] = round(val)
            elif mkey == "bp_diastolic":
                bp_map.setdefault(day_iso, {})["diastolic"] = round(val)

        for day_iso, bp_val in bp_map.items():
            if "systolic" in bp_val and "diastolic" in bp_val:
                by_date[day_iso]["bp"] = {"systolic": bp_val["systolic"], "diastolic": bp_val["diastolic"]}

        if domain == "activity":
            for day_iso, wtype, minutes in self._fetch_workouts(audit):
                by_date[day_iso]["workout"] = {"type": wtype, "minutes": int(minutes)}
        elif domain == "blood_pressure":
            for day_iso, status in self._fetch_medications(audit):
                by_date[day_iso]["medication_taken"] = status == "taken"

        typicals = {k: _typical_from_values(vals) for k, vals in metric_values.items() if vals}
        all_rows = [by_date[d] for d in all_dates]
        win_rows = [by_date[d] for d in win_dates]
        findings = _compute_domain_findings(domain, win_rows, all_rows, meta, typicals)
        result = {
            "domain": domain,
            "label": analysis.DOMAIN_LABELS[domain],
            **_window_from_dates(win_dates),
            "findings": findings,
            "needs_attention": sum(1 for f in findings if f["severity"] != "info"),
        }
        return result, audit.to_provenance()


class SqliteFhirStore(BaseFhirStore):
    """Read-only SQLite FHIR R4 store backed by parameterized queries."""

    store_name = "sqlite-fhir"

    def __init__(self, db_path: Path, *, patient_id: str = DEFAULT_PATIENT_ID) -> None:
        super().__init__(patient_id=patient_id)
        self.db_path = Path(db_path).resolve()
        if not self.db_path.is_file():
            raise FileNotFoundError(f"FHIR SQLite store not found: {self.db_path}")

    def _connect_readonly(self) -> sqlite3.Connection:
        uri = f"file:{quote(str(self.db_path))}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.execute("PRAGMA query_only = ON")
        return conn

    def _fetch_patient_meta(self, audit: QueryAudit) -> dict[str, Any]:
        conn = self._connect_readonly()
        try:
            row = conn.execute(
                """
                SELECT given_name, age, note, synthetic, notice, generated_by, seed,
                       start_date, end_date, days_count, goals_json, medication_json,
                       units_json, planted_patterns_json
                FROM fhir_patients
                WHERE patient_id = ? AND synthetic = 1
                """,
                (self.patient_id,),
            ).fetchone()
        finally:
            conn.close()
        audit.record(1 if row else 0, resource="Patient")
        if row is None:
            raise ValueError(
                f"Refusing to serve: no synthetic Patient record found for patient_id={self.patient_id!r}."
            )
        return {
            "synthetic": bool(row[3]),
            "notice": row[4],
            "generated_by": row[5],
            "seed": int(row[6]),
            "start_date": row[7],
            "end_date": row[8],
            "days": int(row[9]),
            "persona": {"name": row[0], "age": int(row[1]), "note": row[2]},
            "goals": json.loads(row[10]),
            "medication": json.loads(row[11]),
            "units": json.loads(row[12]),
            "planted_patterns": json.loads(row[13]),
        }

    def _fetch_observations(
        self,
        audit: QueryAudit,
        loinc_codes: list[str],
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[tuple[str, str, float]]:
        placeholders = ",".join("?" for _ in loinc_codes)
        params: list[Any] = [self.patient_id, *loinc_codes]
        where = [f"patient_id = ? AND loinc_code IN ({placeholders})"]
        if start_date is not None:
            where.append("effective_date >= ?")
            params.append(start_date)
        if end_date is not None:
            where.append("effective_date <= ?")
            params.append(end_date)
        sql = (
            "SELECT effective_date, loinc_code, value_quantity "
            f"FROM fhir_observations WHERE {' AND '.join(where)} "
            "ORDER BY effective_date ASC, loinc_code ASC"
        )
        conn = self._connect_readonly()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        audit.record(len(rows), resource="Observation", loinc_codes=loinc_codes)
        return [(str(r[0]), str(r[1]), float(r[2])) for r in rows]

    def _fetch_sleep_nights(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[dict[str, Any]]:
        params: list[Any] = [self.patient_id]
        where = ["patient_id = ?"]
        if start_date is not None:
            where.append("effective_date >= ?")
            params.append(start_date)
        if end_date is not None:
            where.append("effective_date <= ?")
            params.append(end_date)
        sql = (
            "SELECT effective_date, hours, deep, rem, light, awake, bedtime, wake "
            f"FROM fhir_sleep_nights WHERE {' AND '.join(where)} "
            "ORDER BY effective_date ASC"
        )
        conn = self._connect_readonly()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        audit.record(len(rows), resource="Observation", loinc_codes=[METRIC_LOINC["sleep_hours"][0]])
        return [
            {
                "date": str(r[0]),
                "hours": float(r[1]),
                "deep": float(r[2]),
                "rem": float(r[3]),
                "light": float(r[4]),
                "awake": float(r[5]),
                "bedtime": str(r[6]),
                "wake": str(r[7]),
            }
            for r in rows
        ]

    def _fetch_medications(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[tuple[str, str]]:
        params: list[Any] = [self.patient_id]
        where = ["patient_id = ?"]
        if start_date is not None:
            where.append("effective_date >= ?")
            params.append(start_date)
        if end_date is not None:
            where.append("effective_date <= ?")
            params.append(end_date)
        sql = (
            "SELECT effective_date, status "
            f"FROM fhir_medication_statements WHERE {' AND '.join(where)} "
            "ORDER BY effective_date ASC"
        )
        conn = self._connect_readonly()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        audit.record(len(rows), resource="MedicationStatement")
        return [(str(r[0]), str(r[1])) for r in rows]

    def _fetch_workouts(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[tuple[str, str, int]]:
        params: list[Any] = [self.patient_id]
        where = ["patient_id = ?"]
        if start_date is not None:
            where.append("effective_date >= ?")
            params.append(start_date)
        if end_date is not None:
            where.append("effective_date <= ?")
            params.append(end_date)
        sql = (
            "SELECT effective_date, workout_type, minutes "
            f"FROM fhir_workouts WHERE {' AND '.join(where)} "
            "ORDER BY effective_date ASC"
        )
        conn = self._connect_readonly()
        try:
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
        audit.record(len(rows), resource="Observation")
        return [(str(r[0]), str(r[1]), int(r[2])) for r in rows]
