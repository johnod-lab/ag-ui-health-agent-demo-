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
"""Closes any lazily-started MCP stdio or A2A clients cleanly at the end of unit test sessions."""

import pytest

from app.a2a import client as a2a_client
from app.mcp import client as mcp_client


@pytest.fixture(scope="session", autouse=True)
async def _cleanup_protocol_clients():
    yield
    await a2a_client.close_active_client()
    await mcp_client.close_active_client()
