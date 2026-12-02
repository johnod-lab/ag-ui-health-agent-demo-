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
"""Governed Model Context Protocol (MCP) server and client for Health Companion.

Separates read-only synthetic clinical/wearable data access (FHIR R4-shaped
SQLite by default, or parameterized BigQuery REST queries) behind a real MCP
server process while keeping the AG-UI protocol contract to the React app
unchanged.
"""

from __future__ import annotations

DATA_SOURCES = ("mcp", "local")
DEFAULT_DATA_SOURCE = "mcp"

MCP_STORES = ("sqlite", "bigquery")
DEFAULT_MCP_STORE = "sqlite"

MCP_SERVER_NAME = "health-fhir-mcp"
MCP_PROVENANCE_EVENT = "mcp.tool_provenance"
DEFAULT_PATIENT_ID = "synthetic-alex-001"
DATASET_RESOURCE_URI = f"fhir://patient/{DEFAULT_PATIENT_ID}/dataset"
