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
"""Governed read-only BigQuery REST adapter for synthetic FHIR R4 tables.

Calls the BigQuery REST API directly with `google.auth` ADC (read-only OAuth
scope) and `httpx` so this project does not need `google-adk[gcp]`, which
conflicts with `google-antigravity` on `protobuf` (see docs/gotchas.md).

Governance boundaries enforced on every query:
- Read-only OAuth scope (`https://www.googleapis.com/auth/bigquery.readonly`).
- Strict identifier allowlist (`^[A-Za-z0-9_-]{1,128}$`) on project/dataset.
- Standard SQL (`useLegacySql: false`) with named query parameters only.
- Hard `maximumBytesBilled` guardrail (default 10 MB) on every query.
- Server-pinned `patient_id` plus `synthetic = TRUE` filter in SQL.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import google.auth
import httpx
from google.auth.transport.requests import Request as GoogleAuthRequest

from . import DEFAULT_PATIENT_ID
from .fhir_store import METRIC_LOINC, BaseFhirStore, QueryAudit

BQ_READONLY_SCOPE = "https://www.googleapis.com/auth/bigquery.readonly"
DEFAULT_MAX_BYTES_BILLED = 10_000_000  # 10 MB per query guardrail
_IDENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def validate_bq_identifier(value: str, label: str) -> str:
    """Validates a BigQuery project or dataset identifier against a strict allowlist."""
    clean = (value or "").strip()
    if not _IDENT_RE.match(clean):
        raise ValueError(f"Invalid BigQuery {label} {value!r}. Expected 1-128 characters of [A-Za-z0-9_-].")
    return clean


class BigQueryFhirStore(BaseFhirStore):
    """Read-only BigQuery FHIR R4 store using parameterized REST API queries."""

    store_name = "bigquery-fhir"

    def __init__(
        self,
        *,
        project: str,
        dataset: str,
        patient_id: str = DEFAULT_PATIENT_ID,
        max_bytes_billed: int = DEFAULT_MAX_BYTES_BILLED,
        location: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        super().__init__(patient_id=patient_id)
        self.project = validate_bq_identifier(project, "project")
        self.dataset = validate_bq_identifier(dataset, "dataset")
        if max_bytes_billed <= 0:
            raise ValueError("max_bytes_billed must be positive.")
        self.max_bytes_billed = int(max_bytes_billed)
        self.location = (location or os.environ.get("HEALTH_MCP_BQ_LOCATION") or "").strip() or None
        self.timeout_seconds = float(timeout_seconds)

    def _table(self, name: str) -> str:
        # `name` is always a hardcoded table constant from this module.
        return f"`{self.project}.{self.dataset}.{name}`"

    def _access_token(self) -> str:
        credentials, _ = google.auth.default(scopes=[BQ_READONLY_SCOPE])
        if not credentials.valid or not credentials.token:
            credentials.refresh(GoogleAuthRequest())
        if not credentials.token:
            raise RuntimeError("Could not acquire a read-only BigQuery access token from ADC.")
        return str(credentials.token)

    def _build_query_body(self, sql: str, params: list[dict[str, Any]]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "query": sql,
            "useLegacySql": False,
            "parameterMode": "NAMED",
            "queryParameters": params,
            "maximumBytesBilled": str(self.max_bytes_billed),
            "timeoutMs": int(self.timeout_seconds * 1000),
        }
        if self.location:
            body["location"] = self.location
        return body

    def _run_query(self, sql: str, params: list[dict[str, Any]]) -> list[list[Any]]:
        url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{self.project}/queries"
        token = self._access_token()
        body = self._build_query_body(sql, params)
        with httpx.Client(timeout=self.timeout_seconds) as client:
            response = client.post(
                url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=body,
            )
            response.raise_for_status()
            payload = response.json()
        if not payload.get("jobComplete", False):
            raise TimeoutError("BigQuery query did not complete within timeout.")
        rows = payload.get("rows") or []
        return [[cell.get("v") for cell in row.get("f", [])] for row in rows]

    @staticmethod
    def _str_param(name: str, value: str) -> dict[str, Any]:
        return {"name": name, "parameterType": {"type": "STRING"}, "parameterValue": {"value": value}}

    @staticmethod
    def _str_array_param(name: str, values: list[str]) -> dict[str, Any]:
        return {
            "name": name,
            "parameterType": {"type": "ARRAY", "arrayType": {"type": "STRING"}},
            "parameterValue": {"arrayValues": [{"value": v} for v in values]},
        }

    def _fetch_patient_meta(self, audit: QueryAudit) -> dict[str, Any]:
        sql = f"""
            SELECT given_name, age, note, synthetic, notice, generated_by, seed,
                   CAST(start_date AS STRING), CAST(end_date AS STRING), days_count,
                   goals_json, medication_json, units_json, planted_patterns_json
            FROM {self._table("fhir_patients")}
            WHERE patient_id = @patient_id AND synthetic = TRUE
            LIMIT 1
        """
        rows = self._run_query(sql, [self._str_param("patient_id", self.patient_id)])
        audit.record(len(rows), resource="Patient")
        if not rows:
            raise ValueError(
                f"Refusing to serve: no synthetic Patient record found for patient_id={self.patient_id!r}."
            )
        row = rows[0]
        return {
            "synthetic": str(row[3]).lower() in ("true", "1"),
            "notice": str(row[4]),
            "generated_by": str(row[5]),
            "seed": int(row[6]),
            "start_date": str(row[7]),
            "end_date": str(row[8]),
            "days": int(row[9]),
            "persona": {"name": str(row[0]), "age": int(row[1]), "note": str(row[2])},
            "goals": json.loads(str(row[10])),
            "medication": json.loads(str(row[11])),
            "units": json.loads(str(row[12])),
            "planted_patterns": json.loads(str(row[13])),
        }

    def _fetch_observations(
        self,
        audit: QueryAudit,
        loinc_codes: list[str],
        *,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[tuple[str, str, float]]:
        params = [self._str_param("patient_id", self.patient_id), self._str_array_param("loinc_codes", loinc_codes)]
        where = ["patient_id = @patient_id", "loinc_code IN UNNEST(@loinc_codes)"]
        if start_date is not None:
            where.append("CAST(effective_date AS STRING) >= @start_date")
            params.append(self._str_param("start_date", start_date))
        if end_date is not None:
            where.append("CAST(effective_date AS STRING) <= @end_date")
            params.append(self._str_param("end_date", end_date))
        sql = (
            f"SELECT CAST(effective_date AS STRING), loinc_code, value_quantity "
            f"FROM {self._table('fhir_observations')} "
            f"WHERE {' AND '.join(where)} ORDER BY effective_date ASC, loinc_code ASC"
        )
        rows = self._run_query(sql, params)
        audit.record(len(rows), resource="Observation", loinc_codes=loinc_codes)
        return [(str(r[0]), str(r[1]), float(r[2])) for r in rows]

    def _fetch_sleep_nights(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[dict[str, Any]]:
        params = [self._str_param("patient_id", self.patient_id)]
        where = ["patient_id = @patient_id"]
        if start_date is not None:
            where.append("CAST(effective_date AS STRING) >= @start_date")
            params.append(self._str_param("start_date", start_date))
        if end_date is not None:
            where.append("CAST(effective_date AS STRING) <= @end_date")
            params.append(self._str_param("end_date", end_date))
        sql = (
            f"SELECT CAST(effective_date AS STRING), hours, deep, rem, light, awake, bedtime, wake "
            f"FROM {self._table('fhir_sleep_nights')} "
            f"WHERE {' AND '.join(where)} ORDER BY effective_date ASC"
        )
        rows = self._run_query(sql, params)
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
        params = [self._str_param("patient_id", self.patient_id)]
        where = ["patient_id = @patient_id"]
        if start_date is not None:
            where.append("CAST(effective_date AS STRING) >= @start_date")
            params.append(self._str_param("start_date", start_date))
        if end_date is not None:
            where.append("CAST(effective_date AS STRING) <= @end_date")
            params.append(self._str_param("end_date", end_date))
        sql = (
            f"SELECT CAST(effective_date AS STRING), status "
            f"FROM {self._table('fhir_medication_statements')} "
            f"WHERE {' AND '.join(where)} ORDER BY effective_date ASC"
        )
        rows = self._run_query(sql, params)
        audit.record(len(rows), resource="MedicationStatement")
        return [(str(r[0]), str(r[1])) for r in rows]

    def _fetch_workouts(
        self, audit: QueryAudit, *, start_date: str | None = None, end_date: str | None = None
    ) -> list[tuple[str, str, int]]:
        params = [self._str_param("patient_id", self.patient_id)]
        where = ["patient_id = @patient_id"]
        if start_date is not None:
            where.append("CAST(effective_date AS STRING) >= @start_date")
            params.append(self._str_param("start_date", start_date))
        if end_date is not None:
            where.append("CAST(effective_date AS STRING) <= @end_date")
            params.append(self._str_param("end_date", end_date))
        sql = (
            f"SELECT CAST(effective_date AS STRING), workout_type, minutes "
            f"FROM {self._table('fhir_workouts')} "
            f"WHERE {' AND '.join(where)} ORDER BY effective_date ASC"
        )
        rows = self._run_query(sql, params)
        audit.record(len(rows), resource="Observation")
        return [(str(r[0]), str(r[1]), int(r[2])) for r in rows]
