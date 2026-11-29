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
"""How the app decides which way to reach the model."""

import os

import pytest

from app import config

MODEL_VARIABLES = (
    "GOOGLE_GENAI_USE_ENTERPRISE",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_CLOUD_PROJECT",
    "HEALTH_AGENT_MODEL",
)


@pytest.fixture
def clean_environment(monkeypatch, tmp_path):
    """No model settings in the environment, and no .env file to read them from."""
    for name in MODEL_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    return tmp_path


def test_defaults_to_google_cloud_in_the_global_location(clean_environment):
    config.configure_environment()
    assert os.environ["GOOGLE_GENAI_USE_ENTERPRISE"] == "True"
    assert os.environ["GOOGLE_CLOUD_LOCATION"] == "global"


def test_an_api_key_selects_the_gemini_api(clean_environment, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    config.configure_environment()
    assert os.environ["GOOGLE_GENAI_USE_ENTERPRISE"] == "False"
    assert "GOOGLE_CLOUD_LOCATION" not in os.environ


def test_settings_already_in_the_environment_win(clean_environment, monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "False")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "europe-west4")
    config.configure_environment()
    assert os.environ["GOOGLE_GENAI_USE_ENTERPRISE"] == "False"
    assert os.environ["GOOGLE_CLOUD_LOCATION"] == "europe-west4"


def test_the_earlier_name_of_the_switch_is_still_honoured(clean_environment, monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "False")
    config.configure_environment()
    assert os.environ["GOOGLE_GENAI_USE_ENTERPRISE"] == "False"


def test_settings_are_read_from_the_env_file(clean_environment):
    (clean_environment / ".env").write_text(
        "GOOGLE_CLOUD_PROJECT=example-project\nHEALTH_AGENT_MODEL=some-flash-model\n"
    )
    config.configure_environment()
    assert os.environ["GOOGLE_CLOUD_PROJECT"] == "example-project"
    assert config.model_name() == "some-flash-model"


def test_the_model_has_a_default(clean_environment):
    assert config.model_name() == config.DEFAULT_MODEL
