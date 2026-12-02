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
"""Governed Model Context Protocol (MCP) server for Health Companion.

Exposes the seven read-only health data tools and the synthetic dataset
resource over real MCP JSON-RPC 2.0 (`mcp` 2.x `MCPServer`, supporting `stdio`
and `streamable-http` transports).

Every tool is annotated read-only (`readOnlyHint=True, destructiveHint=False,
idempotentHint=True, openWorldHint=False`) and returns `{data, provenance}` so
the AG-UI bridge can pass the exact tool payload to the React charts while
emitting a typed `mcp.tool_provenance` custom event to the Protocol Inspector.

Usage:
    uv run python -m app.mcp.server                      # stdio + SQLite FHIR
    uv run python -m app.mcp.server --store bigquery     # stdio + BigQuery REST
    uv run python -m app.mcp.server --transport streamable-http --port 8765
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from mcp import types as mcp_types
from mcp.server.mcpserver import MCPServer

from . import (
    DATASET_RESOURCE_URI,
    DEFAULT_MCP_STORE,
    DEFAULT_PATIENT_ID,
    MCP_SERVER_NAME,
    MCP_STORES,
)
from .bigquery_store import DEFAULT_MAX_BYTES_BILLED, BigQueryFhirStore
from .fhir_store import BaseFhirStore, SqliteFhirStore, ensure_sqlite_db

logger = logging.getLogger("health_companion.mcp")

READ_ONLY_ANNOTATIONS = mcp_types.ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def resolve_mcp_store(value: str | None = None) -> str:
    """Returns which governed store the MCP server queries: 'sqlite' (default) or 'bigquery'."""
    chosen = (value if value is not None else os.environ.get("HEALTH_MCP_STORE") or DEFAULT_MCP_STORE).strip().lower()
    if chosen not in MCP_STORES:
        raise ValueError(f"Unknown MCP store {chosen!r}. Choose one of: {', '.join(MCP_STORES)}.")
    return chosen


def build_store(
    *,
    store_kind: str | None = None,
    sqlite_path: Path | str | None = None,
    source_json_path: Path | None = None,
    bq_project: str | None = None,
    bq_dataset: str | None = None,
    bq_max_bytes_billed: int | None = None,
    patient_id: str = DEFAULT_PATIENT_ID,
) -> BaseFhirStore:
    """Constructs the governed read-only FHIR store for the MCP server."""
    kind = resolve_mcp_store(store_kind)
    if kind == "sqlite":
        db_path = ensure_sqlite_db(sqlite_path, source_json_path, patient_id=patient_id)
        return SqliteFhirStore(db_path, patient_id=patient_id)

    project = bq_project or os.environ.get("HEALTH_MCP_BQ_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT") or ""
    dataset = bq_dataset or os.environ.get("HEALTH_MCP_BQ_DATASET") or "health_companion_synthetic_fhir"
    max_bytes = bq_max_bytes_billed or int(os.environ.get("HEALTH_MCP_BQ_MAX_BYTES_BILLED", DEFAULT_MAX_BYTES_BILLED))
    if not project.strip():
        raise ValueError(
            "BigQuery MCP store requires --bq-project or HEALTH_MCP_BQ_PROJECT / GOOGLE_CLOUD_PROJECT."
        )
    return BigQueryFhirStore(
        project=project,
        dataset=dataset,
        patient_id=patient_id,
        max_bytes_billed=max_bytes,
    )


def _envelope(data: dict[str, Any], provenance: dict[str, Any]) -> dict[str, Any]:
    return {"data": data, "provenance": provenance}


def _error_envelope(message: str, store: BaseFhirStore) -> dict[str, Any]:
    return {
        "data": {"status": "error", "error": message},
        "provenance": {
            "server": MCP_SERVER_NAME,
            "store": store.store_name,
            "patientScope": store.patient_id,
            "readOnly": True,
            "syntheticOnly": True,
            "fhirResources": [],
            "loincCodes": [],
            "rowsRead": 0,
            "queriesExecuted": 0,
            "serverMs": 0.0,
        },
    }


def create_mcp_server(store: BaseFhirStore) -> MCPServer:
    """Builds the MCPServer instance exposing the 7 governed read tools and FHIR dataset resource."""
    mcp = MCPServer(
        name=MCP_SERVER_NAME,
        title="Health Companion Synthetic FHIR MCP Server",
        instructions=(
            "Governed read-only MCP server over synthetic FHIR R4 tables "
            "(Patient, Observation with LOINC codes, MedicationStatement). "
            "No write tools are registered on this server."
        ),
    )

    @mcp.tool(
        name="get_health_overview",
        description=(
            "Returns where things stand now: the last 7 days of each main measure against "
            "the user's usual level, goal progress and doses taken."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_health_overview() -> dict[str, Any]:
        data, provenance = store.get_health_overview()
        return _envelope(data, provenance)

    @mcp.tool(
        name="get_metric_series",
        description="Returns daily values of one measure for the most recent days (1 to 90).",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_metric_series(metric: str, days: int) -> dict[str, Any]:
        try:
            data, provenance = store.get_metric_series(metric, days)
            return _envelope(data, provenance)
        except ValueError as error:
            return _error_envelope(str(error), store)

    @mcp.tool(
        name="get_sleep_nights",
        description="Returns night-by-night sleep stages and timing for the most recent nights (1 to 90).",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_sleep_nights(days: int) -> dict[str, Any]:
        data, provenance = store.get_sleep_nights(days)
        return _envelope(data, provenance)

    @mcp.tool(
        name="summarize_metric",
        description=(
            "Returns the average, lowest, highest and latest value of one measure between "
            "start_date and end_date (YYYY-MM-DD), compared with the user's usual level."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def summarize_metric(metric: str, start_date: str, end_date: str) -> dict[str, Any]:
        try:
            data, provenance = store.summarize_metric(metric, start_date, end_date)
            return _envelope(data, provenance)
        except ValueError as error:
            return _error_envelope(str(error), store)

    @mcp.tool(
        name="check_health_domain",
        description=(
            "Checks one health domain (sleep, heart, activity, blood_pressure) over the "
            "most recent days (7 to 90) and returns findings with dates and evidence."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def check_health_domain(domain: str, days: int) -> dict[str, Any]:
        try:
            data, provenance = store.check_health_domain(domain, days)
            return _envelope(data, provenance)
        except ValueError as error:
            return _error_envelope(str(error), store)

    @mcp.tool(
        name="compare_metrics",
        description=(
            "Measures how two measures move together over the most recent days (14 to 90), "
            "with optional lag_days (0 to 7)."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def compare_metrics(metric_a: str, metric_b: str, days: int, lag_days: int = 0) -> dict[str, Any]:
        try:
            data, provenance = store.compare_metrics(metric_a, metric_b, days, lag_days)
            return _envelope(data, provenance)
        except ValueError as error:
            return _error_envelope(str(error), store)

    @mcp.tool(
        name="get_medication_log",
        description="Returns doses taken and missed over the most recent days (1 to 90).",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_medication_log(days: int) -> dict[str, Any]:
        data, provenance = store.get_medication_log(days)
        return _envelope(data, provenance)

    @mcp.resource(
        DATASET_RESOURCE_URI,
        name="synthetic_health_dataset",
        title="Synthetic 90-Day FHIR Health Dataset",
        description="Read-only synthetic 90-day wearable and home BP dataset reconstructed from governed FHIR tables.",
        mime_type="application/json",
    )
    def read_synthetic_dataset() -> str:
        dataset, _ = store.load_dataset()
        return json.dumps(dataset, ensure_ascii=False)

    return mcp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Health Companion governed FHIR MCP server.")
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP transport: stdio (default) or streamable-http.",
    )
    parser.add_argument(
        "--store",
        default=None,
        help="Governed data store: sqlite (default) or bigquery. Also read from HEALTH_MCP_STORE.",
    )
    parser.add_argument("--sqlite-path", type=Path, default=None, help="Path to the synthetic FHIR SQLite DB.")
    parser.add_argument("--bq-project", default=None, help="Google Cloud project ID for --store bigquery.")
    parser.add_argument("--bq-dataset", default=None, help="BigQuery dataset name for --store bigquery.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for streamable-http transport.")
    parser.add_argument("--port", type=int, default=8765, help="Bind port for streamable-http transport.")
    args = parser.parse_args(argv)

    # On stdio transport, stdout is strictly reserved for JSON-RPC frames; log to stderr only.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")

    try:
        store = build_store(
            store_kind=args.store,
            sqlite_path=args.sqlite_path,
            bq_project=args.bq_project,
            bq_dataset=args.bq_dataset,
        )
    except ValueError as error:
        print(f"MCP server configuration error: {error}", file=sys.stderr)
        return 2

    server = create_mcp_server(store)
    if args.transport == "streamable-http":
        server.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
