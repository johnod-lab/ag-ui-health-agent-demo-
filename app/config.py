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
"""Runtime configuration, read from the environment and from .env for local runs.

Nothing here makes a network call or needs credentials, so importing the app
package works on a machine with no Google Cloud setup. Credentials are only
needed when the agent first calls the model.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]

# Vertex AI needs a concrete model id. Set HEALTH_AGENT_MODEL to a Gemini Flash
# model your project can call; see .env.example.
DEFAULT_MODEL = "gemini-3.8-flash"


# "True": call Gemini through Google Cloud (Vertex AI) with your project's credentials.
# "False": call it with a Gemini API key.
USE_GOOGLE_CLOUD = "GOOGLE_GENAI_USE_ENTERPRISE"
_OLDER_NAME = "GOOGLE_GENAI_USE_VERTEXAI"  # the same switch under its earlier name


def configure_environment() -> None:
    """Loads .env and fills in defaults for the Gemini client. Existing variables win."""
    load_dotenv(REPO_ROOT / ".env", override=False)
    if _OLDER_NAME in os.environ:
        # The switch was renamed. Honour the earlier name so existing .env files keep working.
        os.environ.setdefault(USE_GOOGLE_CLOUD, os.environ[_OLDER_NAME])
    if os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY"):
        os.environ.setdefault(USE_GOOGLE_CLOUD, "False")
        return
    os.environ.setdefault(USE_GOOGLE_CLOUD, "True")
    os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "global")


def model_name() -> str:
    return os.environ.get("HEALTH_AGENT_MODEL") or DEFAULT_MODEL
