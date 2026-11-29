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
"""Shared setup for the live tests: the real server app, reached in-process, and the real model.

Nothing is stubbed. Without model credentials the tests are skipped and say why;
if the model call itself fails, the tests fail with the real error.
"""

import os

import httpx
import pytest

from app import security, server

HOST = "127.0.0.1"
TOKEN = security.new_token()
BACKEND = server.resolve_backend()


@pytest.fixture(scope="session", autouse=True)
def model_credentials():
    if os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY"):
        return
    import google.auth
    from google.auth.exceptions import DefaultCredentialsError

    try:
        google.auth.default()
    except DefaultCredentialsError as error:
        pytest.skip(f"No model credentials on this machine, so no real run is possible: {error}")


@pytest.fixture(scope="session")
async def app():
    application = server.create_app(token=TOKEN, allowed_hosts=[HOST], static_dir=None, backend=BACKEND)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
async def http(app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{HOST}") as client:
        yield client
