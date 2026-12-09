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
"""Governed MCP FHIR store, BigQuery REST governance, and live stdio MCP round-trip tests. No model calls."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import security, server, tools
from app.agui import side_channel
from app.health import analysis
from app.health import dataset as ds
from app.mcp import DEFAULT_PATIENT_ID, MCP_PROVENANCE_EVENT, MCP_SERVER_NAME
from app.mcp import client as mcp_client
from app.mcp.bigquery_store import BQ_READONLY_SCOPE, BigQueryFhirStore, validate_bq_identifier
from app.mcp.fhir_store import METRIC_LOINC, SqliteFhirStore, build_sqlite_from_json, ensure_sqlite_db
from app.mcp.server import create_mcp_server


@pytest.fixture(scope="module")
def fhir_db(tmp_path_factory) -> Path:
    db_path = tmp_path_factory.mktemp("fhir") / "synthetic.db"
    return build_sqlite_from_json(db_path)


@pytest.fixture(scope="module")
def store(fhir_db) -> SqliteFhirStore:
    return SqliteFhirStore(fhir_db)


# --- Exact numeric parity with local analysis -------------------------------


def test_sqlite_fhir_store_matches_local_dataset_exactly(store):
    reconstructed, prov = store.load_dataset()
    assert reconstructed == ds.load()
    assert prov["server"] == MCP_SERVER_NAME
    assert prov["store"] == "sqlite-fhir"
    assert prov["readOnly"] is True
    assert prov["syntheticOnly"] is True
    assert set(prov["fhirResources"]) >= {"Patient", "Observation", "MedicationStatement"}
    assert prov["rowsRead"] > 1000


def test_sqlite_fhir_store_matches_overview_sleep_and_medication_exactly(store):
    overview, prov_ov = store.get_health_overview()
    assert overview == analysis.overview()
    assert "Observation" in prov_ov["fhirResources"]
    assert "MedicationStatement" in prov_ov["fhirResources"]

    for days in (1, 7, 30, 90):
        sleep, prov_sl = store.get_sleep_nights(days)
        assert sleep == analysis.sleep_nights(days)
        assert prov_sl["loincCodes"] == [METRIC_LOINC["sleep_hours"][0]]

        meds, prov_md = store.get_medication_log(days)
        assert meds == analysis.medication_log(days)
        assert prov_md["fhirResources"] == ["Patient", "MedicationStatement"]
        assert prov_md["loincCodes"] == []


@pytest.mark.parametrize("metric_key", list(ds.METRICS))
def test_sqlite_fhir_store_matches_metric_series_and_summary_for_every_metric(store, metric_key):
    series_data, prov = store.get_metric_series(metric_key, 30)
    assert series_data == analysis.series(metric_key, 30)
    assert prov["loincCodes"] == [METRIC_LOINC[metric_key][0]]

    summary_data, _ = store.summarize_metric(metric_key, "2026-11-01", "2026-11-27")
    assert summary_data == analysis.summarize_metric(
        metric_key, ds.parse_date("2026-11-01"), ds.parse_date("2026-11-27")
    )


@pytest.mark.parametrize("domain", analysis.DOMAINS)
@pytest.mark.parametrize("days", [7, 30, 90])
def test_sqlite_fhir_store_matches_check_domain_exactly(store, domain, days):
    result, prov = store.check_health_domain(domain, days)
    assert result == analysis.check_domain(domain, days)
    assert prov["readOnly"] is True
    assert prov["queriesExecuted"] >= 2


@pytest.mark.parametrize(
    ("metric_a", "metric_b", "days", "lag"),
    [
        ("sleep_hours", "resting_hr", 90, 0),
        ("sleep_hours", "energy", 30, 1),
        ("steps", "bp_systolic", 60, 0),
    ],
)
def test_sqlite_fhir_store_matches_correlate_exactly(store, metric_a, metric_b, days, lag):
    result, prov = store.compare_metrics(metric_a, metric_b, days, lag)
    assert result == analysis.correlate(metric_a, metric_b, days, lag)
    assert set(prov["loincCodes"]) == {METRIC_LOINC[metric_a][0], METRIC_LOINC[metric_b][0]}


# --- Governance boundaries --------------------------------------------------


def test_sqlite_store_enforces_read_only_connection(store):
    conn = store._connect_readonly()
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM fhir_patients")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute(
                "INSERT INTO fhir_meta (key, value) VALUES (?, ?)",
                ("unauthorized", "write"),
            )
    finally:
        conn.close()


def test_sqlite_store_refuses_non_synthetic_patient_and_source(tmp_path):
    bad_json = tmp_path / "real_patient.json"
    bad_json.write_text(json.dumps({"meta": {"synthetic": False}, "days": [{"date": "2026-11-27"}]}))
    with pytest.raises(ValueError, match="Refusing to build"):
        build_sqlite_from_json(tmp_path / "bad.db", bad_json)

    db_path = build_sqlite_from_json(tmp_path / "flagged.db")
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("UPDATE fhir_patients SET synthetic = 0 WHERE patient_id = ?", (DEFAULT_PATIENT_ID,))
        conn.commit()
    finally:
        conn.close()

    flagged_store = SqliteFhirStore(db_path)
    with pytest.raises(ValueError, match="Refusing to serve"):
        flagged_store.get_health_overview()


def test_ensure_sqlite_db_reuses_up_to_date_file(tmp_path):
    target = tmp_path / "cached.db"
    first = ensure_sqlite_db(target)
    mtime_before = first.stat().st_mtime_ns
    second = ensure_sqlite_db(target)
    assert first == second
    assert second.stat().st_mtime_ns == mtime_before


def test_mcp_server_registers_only_read_only_tools_without_patient_id_arg(store):
    mcp = create_mcp_server(store)
    import asyncio

    listed = asyncio.run(mcp.list_tools())
    names = [t.name for t in listed]
    assert names == [
        "get_health_overview",
        "get_metric_series",
        "get_sleep_nights",
        "summarize_metric",
        "check_health_domain",
        "compare_metrics",
        "get_medication_log",
    ]
    for tool in listed:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
        props = schema.get("properties", {})
        assert "patient_id" not in props, f"{tool.name} must not let the model pick patient_id"
        assert "sql" not in props, f"{tool.name} must not accept raw SQL"


# --- BigQuery REST governance -----------------------------------------------


@pytest.mark.parametrize("bad", ["", "proj; DROP TABLE x", "my.proj", "a/b", "x" * 200, "has space"])
def test_bigquery_identifier_validation_rejects_injection_and_malformed_names(bad):
    with pytest.raises(ValueError, match="Invalid BigQuery"):
        validate_bq_identifier(bad, "project")


def test_bigquery_store_builds_parameterized_capped_readonly_query_payload():
    bq = BigQueryFhirStore(project="my-gcp-project_1", dataset="health_synthetic_fhir", max_bytes_billed=5_000_000)
    body = bq._build_query_body(
        "SELECT 1 FROM `my-gcp-project_1.health_synthetic_fhir.fhir_patients` WHERE patient_id = @patient_id",
        [bq._str_param("patient_id", DEFAULT_PATIENT_ID)],
    )
    assert BQ_READONLY_SCOPE == "https://www.googleapis.com/auth/bigquery.readonly"
    assert body["useLegacySql"] is False
    assert body["parameterMode"] == "NAMED"
    assert body["maximumBytesBilled"] == "5000000"
    assert body["queryParameters"][0]["name"] == "patient_id"


# --- Live stdio MCP client subprocess round-trip ----------------------------


async def test_live_stdio_mcp_client_discovers_calls_and_closes_cleanly(fhir_db):
    client = mcp_client.HealthMcpClient(store="sqlite", sqlite_path=fhir_db)
    try:
        await client.start()
        assert len(client.discovered_tools) == 7
        assert "get_sleep_nights" in client.discovered_tools

        res = await client.call_tool("get_sleep_nights", {"days": 7})
        assert res.data == analysis.sleep_nights(7)
        assert res.provenance["transport"] == "stdio"
        assert res.provenance["store"] == "sqlite-fhir"
        assert res.provenance["readOnly"] is True
        assert res.provenance["syntheticOnly"] is True
        assert res.provenance["rowsRead"] == 98
        assert res.provenance["latencyMs"] > 0

        err = await client.call_tool("get_metric_series", {"metric": "unknown_metric", "days": 7})
        assert err.data["status"] == "error"

        with pytest.raises(RuntimeError, match="returned an error"):
            await client.call_tool("nonexistent_tool", {})

        dataset = await client.read_dataset()
        assert dataset == ds.load()
    finally:
        await client.close()


async def test_read_tool_emits_mcp_provenance_on_adk_side_channel_and_skips_in_local_mode(fhir_db):
    import asyncio

    out: asyncio.Queue = asyncio.Queue()
    channel = side_channel.SideChannel(out)
    side_channel.bind(channel)
    prev_source = mcp_client.active_data_source()
    prev_client = mcp_client.active_client()
    client = mcp_client.HealthMcpClient(store="sqlite", sqlite_path=fhir_db)
    try:
        mcp_client.configure_runtime(data_source="mcp", client=client)
        side_channel.note_call("call-sleep-mcp", "get_sleep_nights", {"days": 7})
        data_mcp = await tools.get_sleep_nights(7)
        channel.release("call-sleep-mcp")
        assert data_mcp == analysis.sleep_nights(7)

        mcp_events = []
        while not out.empty():
            mcp_events.append(out.get_nowait())
        prov_events = [e for e in mcp_events if e.name == MCP_PROVENANCE_EVENT]
        assert len(prov_events) == 1
        assert prov_events[0].value["toolCallId"] == "call-sleep-mcp"
        assert prov_events[0].value["store"] == "sqlite-fhir"

        # Switching to local mode bypasses MCP and emits no mcp.tool_provenance.
        mcp_client.configure_runtime(data_source="local", client=None)
        side_channel.note_call("call-sleep-local", "get_sleep_nights", {"days": 7})
        data_local = await tools.get_sleep_nights(7)
        channel.release("call-sleep-local")
        assert data_local == data_mcp
        local_events = []
        while not out.empty():
            local_events.append(out.get_nowait())
        assert [e for e in local_events if e.name == MCP_PROVENANCE_EVENT] == []
    finally:
        await client.close()
        mcp_client.configure_runtime(data_source=prev_source, client=prev_client)
        side_channel.bind(None)


# --- Server CLI & wiring ----------------------------------------------------


def test_server_cli_rejects_bad_data_source_and_mcp_store(capsys):
    assert server.main(["--port", "0", "--data-source", "ftp"]) == 2
    assert "--data-source:" in capsys.readouterr().err
    assert server.main(["--port", "0", "--mcp-store", "oracle"]) == 2
    assert "--mcp-store:" in capsys.readouterr().err


def test_server_serves_api_health_in_both_mcp_and_local_modes(tmp_path, fhir_db):
    token = security.new_token()
    (tmp_path / "index.html").write_text("<!doctype html><title>Health Companion</title>")
    for mode in ("mcp", "local"):
        app = server.create_app(
            token=token,
            allowed_hosts=["127.0.0.1"],
            static_dir=tmp_path,
            data_source=mode,
            sqlite_path=fhir_db,
        )
        with TestClient(app, base_url="http://127.0.0.1") as test_client:
            assert app.state.data_source == mode
            resp = test_client.get("/api/health", headers={"Authorization": f"Bearer {token}"})
            assert resp.status_code == 200
            body = resp.json()
            assert body == ds.load()
