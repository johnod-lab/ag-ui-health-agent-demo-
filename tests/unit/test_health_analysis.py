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
"""The analysis finds the four patterns planted by data/generate.py, and nothing it should not."""

from datetime import date

import pytest

from app.health import analysis as an
from app.health import dataset as ds


def _by_kind(result: dict) -> dict:
    return {f["id"].split(".")[1]: f for f in result["findings"]}


# --- Arithmetic --------------------------------------------------------------


def test_linear_trend_recovers_a_known_line():
    trend = an.linear_trend([0, 1, 2, 3, 4], [10, 12, 14, 16, 18])
    assert trend["slope"] == pytest.approx(2.0)
    assert trend["r2"] == pytest.approx(1.0)
    assert an.linear_trend([0, 1], [1, 2])["n"] == 2  # too short to fit
    assert an.linear_trend([0, 1, 2], [5, 5, 5])["slope"] == 0.0  # flat


def test_pearson_on_known_inputs():
    assert an.pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert an.pearson([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)
    assert an.pearson([1, 2, 3], [5, 5, 5]) is None  # no variation
    assert an.pearson([1, 2], [1, 2]) is None  # too short


def test_find_runs_needs_consecutive_days_of_minimum_length():
    rows = [{"v": v} for v in [1, 9, 9, 1, 9, 9, 9, 1, 9]]
    runs = an.find_runs(rows, lambda r: r["v"] > 5, min_len=3)
    assert [len(r) for r in runs] == [3]
    assert [len(r) for r in an.find_runs(rows, lambda r: r["v"] > 5, min_len=1)] == [2, 3, 1]


def test_find_runs_can_bridge_a_single_ordinary_day():
    high = lambda r: r["v"] > 5  # noqa: E731
    rows = [{"v": v} for v in [1, 9, 9, 1, 9, 9, 9, 1, 1, 9, 1]]
    bridged = an.find_runs(rows, high, min_len=2, max_gap=1)
    # 9 9 _ 9 9 9 becomes one stretch that includes the ordinary day in the middle...
    assert [[r["v"] for r in run] for run in bridged] == [[9, 9, 1, 9, 9, 9]]
    # ...two ordinary days in a row still end it, and a stretch never ends on an ordinary day.
    assert all(high(run[0]) and high(run[-1]) for run in bridged)
    # The minimum length counts only the days that meet the condition.
    assert an.find_runs([{"v": v} for v in [9, 1, 9]], high, min_len=3, max_gap=1) == []


def test_typical_is_the_median_and_ignores_the_unusual_weeks():
    assert an.typical("sleep_hours")["median"] == pytest.approx(7.4, abs=0.25)
    assert an.typical("resting_hr")["median"] == pytest.approx(61, abs=1.5)
    assert an.typical("steps")["median"] == pytest.approx(8400, abs=500)


# --- Planted pattern 1: nine short nights -----------------------------------


def test_sleep_check_finds_the_nine_short_nights():
    found = _by_kind(an.check_domain("sleep", 90))["short_stretch"]
    assert (found["start_date"], found["end_date"]) == ("2026-11-09", "2026-11-17")
    assert found["severity"] == "attention"
    evidence = found["evidence"]
    assert evidence["nights"] == 9
    assert evidence["average_hours"] < 6
    assert evidence["resting_hr_change_bpm"] >= 4  # heart rate up over the same nights
    assert evidence["hrv_change_ms"] <= -8  # HRV down over the same nights


def test_sleep_check_reports_in_range_when_nothing_is_short():
    result = an.check_domain("sleep", 5)  # Nov 23 to 27: after the stretch and recovery
    assert [f["severity"] for f in result["findings"]] == ["info"]
    assert result["needs_attention"] == 0


# --- Planted pattern 4: the two-day blip, and the heart side of pattern 1 ---


def test_heart_check_finds_both_raised_stretches_over_90_days():
    findings = [f for f in an.check_domain("heart", 90)["findings"] if f["id"].startswith("heart.resting_hr_raised")]
    assert len(findings) == 2
    blip, stretch = findings
    assert (blip["start_date"], blip["end_date"]) == ("2026-10-14", "2026-10-15")
    assert blip["evidence"]["lowest_spo2_percent"] == 93
    assert blip["evidence"]["days_with_low_spo2"] == 2
    assert blip["evidence"]["short_sleep_nights_in_same_days"] == 0
    # One stretch, not two: Nov 12 dipped to an ordinary reading in the middle of it.
    assert (stretch["start_date"], stretch["end_date"]) == ("2026-11-10", "2026-11-17")
    assert stretch["evidence"]["days"] == 8
    assert stretch["evidence"]["days_clearly_above_usual"] == 7
    assert stretch["evidence"]["short_sleep_nights_in_same_days"] == 8
    assert stretch["evidence"]["days_with_low_spo2"] == 0


def test_a_30_day_window_does_not_reach_back_to_the_october_blip():
    findings = an.check_domain("heart", 30)["findings"]
    assert all(f["start_date"] >= "2026-10-29" for f in findings)
    assert not any(f["evidence"].get("days_with_low_spo2") for f in findings)


# --- Planted pattern 2: three weeks of falling steps ------------------------


def test_activity_check_finds_the_slide_in_steps():
    found = _by_kind(an.check_domain("activity", 30))["steps_falling"]
    assert found["severity"] == "attention"
    evidence = found["evidence"]
    assert evidence["percent_below_usual"] >= 25
    assert evidence["weeks_below_usual"] == 3
    assert "2026-11-03" <= found["start_date"] <= "2026-11-10"
    weekly = [w["average_steps"] for w in evidence["weekly_averages_newest_first"]]
    assert weekly[0] < weekly[1] < weekly[2] < weekly[3]  # each week lower than the one before it
    assert evidence["workouts_last_21_days"] < evidence["workouts_previous_21_days"]


# --- Planted pattern 3: blood pressure drifting up with missed doses --------


def test_blood_pressure_check_finds_higher_readings_and_missed_doses():
    found = _by_kind(an.check_domain("blood_pressure", 30))
    higher, missed = found["readings_higher"], found["missed_doses"]

    assert higher["evidence"]["systolic_change_mmhg"] >= 8
    assert higher["evidence"]["systolic_trend_mmhg_per_week"] > 0
    assert higher["evidence"]["average_last_14_days"]["systolic"] > higher["evidence"]["usual"]["systolic"]

    assert missed["evidence"]["missed_last_28_days"] == 10
    assert missed["evidence"]["missed_previous_28_days"] <= 1
    assert missed["evidence"]["missed_dates"][0] == "2026-11-01"
    assert missed["evidence"]["adherence_percent_last_28_days"] == 64
    assert "does not show" in missed["evidence"]["note"]  # the tool itself flags that this is not causation


# --- Summaries and helpers ---------------------------------------------------


def test_all_four_domains_run_and_unknown_domain_is_rejected():
    for domain in an.DOMAINS:
        result = an.check_domain(domain, 30)
        assert result["domain"] == domain and result["days"] == 30 and result["findings"]
    with pytest.raises(ValueError, match="Unknown domain"):
        an.check_domain("horoscope", 30)


def test_summarize_metric_compares_a_range_with_the_usual_level():
    summary = an.summarize_metric("sleep_hours", date(2026, 11, 9), date(2026, 11, 17))
    assert summary["days_with_data"] == 9
    assert summary["average"] < 6
    assert summary["difference_from_usual"] < -1.5
    assert summary["lowest"]["value"] <= summary["average"] <= summary["highest"]["value"]


def test_series_carries_goal_and_usual_for_charting():
    series = an.series("steps", 14)
    assert len(series["points"]) == 14
    assert series["goal"] == 8000
    assert series["points"][-1]["date"] == "2026-11-27"
    assert an.series("resting_hr", 7)["goal"] is None
    assert len(an.series("bp_systolic", 14)["points"]) < 14  # only measured days


def test_sleep_nights_have_stages_and_times():
    nights = an.sleep_nights(7)["nights"]
    assert len(nights) == 7
    assert set(nights[0]) == {"date", "hours", "deep", "rem", "light", "awake", "bedtime", "wake"}


def test_overview_covers_the_last_week():
    overview = an.overview()
    assert overview["as_of"] == "2026-11-27"
    by_metric = {m["metric"]: m for m in overview["metrics"]}
    assert by_metric["steps"]["difference_from_usual"] < -2000  # the slide shows up here too
    assert 0 <= overview["doses_taken_last_7"] <= 7


def test_medication_log_counts_missed_doses():
    log = an.medication_log(28)
    assert log["doses_expected"] == 28
    assert log["doses_taken"] == 18
    assert len(log["missed_dates"]) == 10
    assert an.medication_log(90)["doses_taken"] == 78


def test_correlate_sleep_and_resting_heart_rate():
    result = an.correlate("sleep_hours", "resting_hr", 90)
    assert result["paired_days"] == 90
    assert result["correlation"] < -0.3  # shorter sleep goes with a higher resting heart rate
    assert result["direction"] == "move in opposite directions"
    assert "does not show" in result["note"]


def test_correlate_says_so_when_there_is_too_little_data():
    result = an.correlate("sleep_hours", "bp_systolic", 7)
    assert result["correlation"] is None
    assert result["strength"].startswith("not enough")


def test_correlate_rejects_unknown_metrics():
    with pytest.raises(ValueError, match="Unknown metric"):
        an.correlate("sleep_hours", "vibes", 30)


def test_results_are_json_serialisable():
    import json

    for payload in (
        an.overview(),
        an.series("hrv", 30),
        an.sleep_nights(14),
        an.medication_log(30),
        an.correlate("steps", "energy", 60, 1),
    ):
        json.dumps(payload)
    for domain in an.DOMAINS:
        json.dumps(an.check_domain(domain, 90))
    assert ds.meta()["goals"]["steps"] == 8000
