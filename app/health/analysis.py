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
"""Plain statistics over the synthetic dataset.

Everything here is deterministic arithmetic: medians, runs of consecutive days,
least-squares trends and correlations. The agent's tools call these functions
and the model explains the results; the model never computes the numbers.

Severity labels ("info", "watch", "attention") rank findings for the UI. They
describe how far a value sits from this person's own usual level. They are not
clinical thresholds and not a diagnosis.
"""

from __future__ import annotations

import functools
import statistics
from collections.abc import Callable
from datetime import date, timedelta

from . import dataset as ds

DOMAINS = ("sleep", "heart", "activity", "blood_pressure")

_SHORT_SLEEP_GAP_HOURS = 1.0  # a night this far under the usual counts as short
_LOW_SPO2 = 94  # readings at or under this are called out, relative to a usual 97


def _r(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(float(value), digits)


def _mean(values: list[float]) -> float:
    return statistics.fmean(values)


@functools.cache
def typical(key: str) -> dict:
    """This person's usual level for a metric: the median of all their readings.

    The spread is the scaled median absolute deviation, which a week or two of
    unusual values barely moves.
    """
    values = [v for _, v in ds.points(key, ds.all_days())]
    median = statistics.median(values)
    mad = statistics.median([abs(v - median) for v in values])
    return {"median": median, "spread": 1.4826 * mad, "n": len(values)}


def linear_trend(xs: list[float], ys: list[float]) -> dict:
    """Least-squares line through (x, y) points: slope per unit of x, and r squared."""
    n = len(ys)
    if n < 3 or len(xs) != n:
        return {"slope": 0.0, "r2": 0.0, "n": n}
    mx, my = _mean(xs), _mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    if sxx == 0:
        return {"slope": 0.0, "r2": 0.0, "n": n}
    return {"slope": sxy / sxx, "r2": (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0, "n": n}


def pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson correlation, or None when it is undefined."""
    n = len(xs)
    if n < 3 or len(ys) != n:
        return None
    mx, my = _mean(xs), _mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx == 0 or syy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / (sxx * syy) ** 0.5


def find_runs(rows: list[dict], predicate: Callable[[dict], bool], min_len: int, max_gap: int = 0) -> list[list[dict]]:
    """Stretches of consecutive days where predicate holds, at least min_len days long.

    With max_gap, up to that many days in a row may miss the predicate without
    ending the stretch, so one ordinary day does not split a sustained change in
    two. A stretch always starts and ends on a day that meets the predicate, and
    min_len counts only the days that meet it.
    """
    runs: list[list[dict]] = []
    current: list[dict] = []
    gap: list[dict] = []
    hits = 0

    def close() -> None:
        nonlocal current, gap, hits
        if hits >= min_len:
            runs.append(current)
        current, gap, hits = [], [], 0

    for row in rows:
        if predicate(row):
            current.extend(gap)
            gap = []
            current.append(row)
            hits += 1
        elif current and len(gap) < max_gap:
            gap.append(row)
        else:
            close()
    close()
    return runs


def _window(rows: list[dict]) -> dict:
    return {"start_date": rows[0]["date"], "end_date": rows[-1]["date"], "days": len(rows)}


def _finding(
    domain: str, kind: str, severity: str, title: str, summary: str, start: str, end: str, metric: str, evidence: dict
) -> dict:
    return {
        "id": f"{domain}.{kind}.{start}",
        "domain": domain,
        "severity": severity,
        "title": title,
        "summary": summary,
        "start_date": start,
        "end_date": end,
        "metric": metric,
        "evidence": evidence,
    }


# --- Summaries ---------------------------------------------------------------


def summarize_metric(key: str, start: date, end: date) -> dict:
    """Average, range and latest value of one metric over a date range."""
    m = ds.metric(key)
    rows = ds.between(start, end)
    pts = ds.points(key, rows)
    base = {"metric": m.key, "label": m.label, "unit": m.unit, **_window(rows), "days_with_data": len(pts)}
    if not pts:
        return {**base, "note": "No readings in this range."}
    values = [v for _, v in pts]
    usual = typical(key)["median"]
    average = _mean(values)
    lo, hi = min(pts, key=lambda p: p[1]), max(pts, key=lambda p: p[1])
    return {
        **base,
        "average": _r(average, max(m.decimals, 1)),
        "lowest": {"date": lo[0], "value": lo[1]},
        "highest": {"date": hi[0], "value": hi[1]},
        "latest": {"date": pts[-1][0], "value": pts[-1][1]},
        "usual": _r(usual, max(m.decimals, 1)),
        "difference_from_usual": _r(average - usual, max(m.decimals, 1)),
        "percent_difference_from_usual": _r(100 * (average - usual) / usual, 1) if usual else None,
    }


def series(key: str, days: int) -> dict:
    """Daily values for charting, plus the usual level and the goal if there is one."""
    m = ds.metric(key)
    rows = ds.last_days(days)
    goal_key = {"steps": "steps", "sleep_hours": "sleep_hours", "active_minutes": "active_minutes"}.get(key)
    return {
        "metric": m.key,
        "label": m.label,
        "unit": m.unit,
        **_window(rows),
        "usual": _r(typical(key)["median"], max(m.decimals, 1)),
        "goal": ds.meta()["goals"].get(goal_key) if goal_key else None,
        "points": [{"date": d, "value": v} for d, v in ds.points(key, rows)],
    }


def sleep_nights(days: int) -> dict:
    """Night-by-night sleep stages and timing."""
    rows = ds.last_days(days)
    return {
        **_window(rows),
        "unit": "h",
        "usual_hours": _r(typical("sleep_hours")["median"]),
        "goal_hours": ds.meta()["goals"]["sleep_hours"],
        "nights": [
            {
                "date": r["date"],
                "hours": r["sleep"]["hours"],
                "deep": r["sleep"]["deep"],
                "rem": r["sleep"]["rem"],
                "light": r["sleep"]["light"],
                "awake": r["sleep"]["awake"],
                "bedtime": r["sleep"]["bedtime"],
                "wake": r["sleep"]["wake"],
            }
            for r in rows
        ],
    }


def overview() -> dict:
    """Where things stand: the last 7 days against this person's usual levels."""
    week = ds.last_days(7)
    goals = ds.meta()["goals"]
    rows = []
    for key in (
        "sleep_hours",
        "resting_hr",
        "hrv",
        "steps",
        "active_minutes",
        "spo2",
        "bp_systolic",
        "bp_diastolic",
        "weight",
    ):
        m = ds.metric(key)
        pts = ds.points(key, week)
        if not pts:
            continue
        usual = typical(key)["median"]
        average = _mean([v for _, v in pts])
        rows.append(
            {
                "metric": key,
                "label": m.label,
                "unit": m.unit,
                "last_7_days_average": _r(average, max(m.decimals, 1)),
                "usual": _r(usual, max(m.decimals, 1)),
                "difference_from_usual": _r(average - usual, max(m.decimals, 1)),
                "latest": {"date": pts[-1][0], "value": pts[-1][1]},
            }
        )
    return {
        "as_of": ds.end_date().isoformat(),
        "window": _window(week),
        "metrics": rows,
        "goals": {
            "steps": {
                "target": goals["steps"],
                "days_met_last_7": sum(1 for r in week if r["steps"] >= goals["steps"]),
            },
            "sleep_hours": {
                "target": goals["sleep_hours"],
                "nights_met_last_7": sum(1 for r in week if r["sleep"]["hours"] >= goals["sleep_hours"]),
            },
            "active_minutes": {
                "target": goals["active_minutes"],
                "days_met_last_7": sum(1 for r in week if r["active_minutes"] >= goals["active_minutes"]),
            },
        },
        "doses_taken_last_7": sum(1 for r in week if r["medication_taken"]),
    }


def medication_log(days: int) -> dict:
    """Doses taken and missed over the most recent days."""
    rows = ds.last_days(days)
    missed = [r["date"] for r in rows if not r["medication_taken"]]
    med = ds.meta()["medication"]
    return {
        "medication": med["name"],
        "schedule": med["schedule"],
        **_window(rows),
        "doses_expected": len(rows),
        "doses_taken": len(rows) - len(missed),
        "adherence_percent": _r(100 * (len(rows) - len(missed)) / len(rows), 0),
        "missed_dates": missed,
    }


def correlate(key_a: str, key_b: str, days: int, lag_days: int = 0) -> dict:
    """How two metrics move together. With a lag, metric_b is read lag_days later."""
    a, b = ds.metric(key_a), ds.metric(key_b)
    lag = max(0, min(int(lag_days), 7))
    rows = ds.last_days(days)
    by_date = {r["date"]: r for r in ds.all_days()}
    xs, ys = [], []
    for row in rows:
        later = by_date.get((date.fromisoformat(row["date"]) + timedelta(days=lag)).isoformat())
        if later is None:
            continue
        x, y = a.getter(row), b.getter(later)
        if x is not None and y is not None:
            xs.append(float(x))
            ys.append(float(y))
    r = pearson(xs, ys) if len(xs) >= 8 else None
    result = {
        "metric_a": a.key,
        "metric_b": b.key,
        "lag_days": lag,
        **_window(rows),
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
    return result


# --- Domain checks -----------------------------------------------------------


def _short_sleep_cut() -> float:
    return typical("sleep_hours")["median"] - _SHORT_SLEEP_GAP_HOURS


def check_sleep(rows: list[dict]) -> list[dict]:
    usual = typical("sleep_hours")["median"]
    cut = _short_sleep_cut()
    findings = []
    for run in find_runs(rows, lambda d: d["sleep"]["hours"] < cut, min_len=3):
        hours = [d["sleep"]["hours"] for d in run]
        shortest = min(run, key=lambda d: d["sleep"]["hours"])
        findings.append(
            _finding(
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
                        _mean([d["resting_hr"] for d in run]) - typical("resting_hr")["median"]
                    ),
                    "hrv_change_ms": _r(_mean([d["hrv_ms"] for d in run]) - typical("hrv")["median"]),
                    "average_energy_1_to_5": _r(_mean([d["energy"] for d in run])),
                },
            )
        )
    if not findings:
        hours = [d["sleep"]["hours"] for d in rows]
        findings.append(
            _finding(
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


def check_heart(rows: list[dict]) -> list[dict]:
    rhr, hrv = typical("resting_hr"), typical("hrv")
    rhr_cut = rhr["median"] + max(4.0, 3 * rhr["spread"])
    hrv_cut = hrv["median"] - max(8.0, 2.5 * hrv["spread"])
    sleep_cut = _short_sleep_cut()
    findings, covered = [], set()

    # One ordinary day in the middle does not end a raised stretch.
    for run in find_runs(rows, lambda d: d["resting_hr"] >= rhr_cut, min_len=2, max_gap=1):
        covered.update(d["date"] for d in run)
        peak = max(run, key=lambda d: d["resting_hr"])
        low_spo2 = [d for d in run if d["spo2"] <= _LOW_SPO2]
        short_nights = sum(1 for d in run if d["sleep"]["hours"] < sleep_cut)
        average = _mean([d["resting_hr"] for d in run])
        findings.append(
            _finding(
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

    for run in find_runs(rows, lambda d: d["spo2"] <= _LOW_SPO2, min_len=2):
        if any(d["date"] in covered for d in run):
            continue  # already reported with the heart-rate finding above
        findings.append(
            _finding(
                "heart",
                "spo2_low",
                "watch",
                f"Blood oxygen lower for {len(run)} days",
                f"SpO2 read {min(d['spo2'] for d in run)}% to {max(d['spo2'] for d in run)}% over {len(run)} days, against a usual {typical('spo2')['median']:.0f}%.",
                run[0]["date"],
                run[-1]["date"],
                "spo2",
                {
                    "days": len(run),
                    "lowest_spo2_percent": min(d["spo2"] for d in run),
                    "usual_spo2_percent": _r(typical("spo2")["median"], 0),
                },
            )
        )

    for run in find_runs(rows, lambda d: d["hrv_ms"] <= hrv_cut, min_len=3):
        if any(d["date"] in covered for d in run):
            continue
        average = _mean([d["hrv_ms"] for d in run])
        findings.append(
            _finding(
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
            _finding(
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


def _weekly_blocks(rows: list[dict]) -> list[list[dict]]:
    """Seven-day blocks counted back from the most recent day; newest block first."""
    blocks = []
    end = len(rows)
    while end - 7 >= 0:
        blocks.append(rows[end - 7 : end])
        end -= 7
    return blocks


def check_activity(rows: list[dict]) -> list[dict]:
    usual = typical("steps")["median"]
    goal = ds.meta()["goals"]["steps"]
    # Look at the whole history so a slide that began before the window is still measured in full.
    blocks = _weekly_blocks(ds.all_days())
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
            recent21 = ds.all_days()[-21:]
            before21 = ds.all_days()[-42:-21]
            percent = 100 * (usual - averages[0]) / usual
            findings.append(
                _finding(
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
                        "days_meeting_step_goal_last_14": sum(1 for d in ds.all_days()[-14:] if d["steps"] >= goal),
                        "step_goal": goal,
                        "workouts_last_21_days": sum(1 for d in recent21 if d["workout"]),
                        "workouts_previous_21_days": sum(1 for d in before21 if d["workout"]),
                    },
                )
            )

    if not findings:
        average = _mean([d["steps"] for d in rows])
        findings.append(
            _finding(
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


def check_blood_pressure(rows: list[dict]) -> list[dict]:
    usual_sys, usual_dia = typical("bp_systolic")["median"], typical("bp_diastolic")["median"]
    readings = [d for d in rows if d["bp"]]
    findings = []
    end = date.fromisoformat(rows[-1]["date"])
    recent = [d for d in readings if (end - date.fromisoformat(d["date"])).days < 14]

    if len(recent) >= 3:
        recent_sys = _mean([d["bp"]["systolic"] for d in recent])
        recent_dia = _mean([d["bp"]["diastolic"] for d in recent])
        change = recent_sys - usual_sys
        if change >= 8:
            # Walk back from the newest reading while readings stay clearly above the usual level.
            start = recent[-1]["date"]
            for d in reversed(readings):
                if d["bp"]["systolic"] >= usual_sys + 4:
                    start = d["date"]
                else:
                    break
            span = [d for d in readings if d["date"] >= start]
            offsets = [float((date.fromisoformat(d["date"]) - date.fromisoformat(start)).days) for d in span]
            trend = linear_trend(offsets, [float(d["bp"]["systolic"]) for d in span])
            findings.append(
                _finding(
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

    all_days = ds.all_days()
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
            _finding(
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
            _finding(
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


_CHECKS: dict[str, Callable[[list[dict]], list[dict]]] = {
    "sleep": check_sleep,
    "heart": check_heart,
    "activity": check_activity,
    "blood_pressure": check_blood_pressure,
}

DOMAIN_LABELS = {"sleep": "Sleep", "heart": "Heart", "activity": "Activity", "blood_pressure": "Blood pressure"}


def check_domain(domain: str, days: int) -> dict:
    """Runs one domain's checks over the most recent days."""
    if domain not in _CHECKS:
        raise ValueError(f"Unknown domain {domain!r}. Choose one of: {', '.join(DOMAINS)}.")
    rows = ds.last_days(days)
    findings = _CHECKS[domain](rows)
    return {
        "domain": domain,
        "label": DOMAIN_LABELS[domain],
        **_window(rows),
        "findings": findings,
        "needs_attention": sum(1 for f in findings if f["severity"] != "info"),
    }
