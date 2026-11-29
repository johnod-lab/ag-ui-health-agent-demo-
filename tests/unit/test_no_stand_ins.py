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
"""Static guard: the code that runs the demo contains no stand-ins for real results.

Everything the app shows must come from the real model, the real tools and the
dataset. These checks fail the build if runtime code grows a hand-written model
response, a pretend fallback, or a test-double library. Test doubles belong
under tests/ only.
"""

import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
RUNTIME_PYTHON = sorted([*(REPO / "app").rglob("*.py"), REPO / "data" / "generate.py"])
WEB_SRC = REPO / "web" / "src"

FORBIDDEN_IMPORTS = {
    "unittest.mock",
    "mock",
    "pytest_mock",
    "faker",
    "responses",
    "respx",
    "vcr",
    "httpretty",
    "freezegun",
}
FORBIDDEN_NAME = re.compile(
    r"(^|_)(mock|mocked|fake|faked|stub|stubbed|dummy|canned|simulate|simulated|pretend)(_|$|s$)", re.IGNORECASE
)
# Building a model response by hand, or answering for the model in a callback, would be a canned reply.
FORBIDDEN_CALLS = {"LlmResponse"}
FORBIDDEN_KEYWORDS = {"before_model_callback"}
# A tool callback that returns a value answers in place of the tool. One that returns nothing only observes.
TOOL_CALLBACK_KEYWORDS = {"before_tool_callback", "after_tool_callback"}
WEB_FORBIDDEN = re.compile(r"\b(mock|fake|dummy|canned|stub)[A-Za-z_]*\b", re.IGNORECASE)


def _is_forbidden_module(name: str) -> bool:
    return any(name == banned or name.startswith(banned + ".") for banned in FORBIDDEN_IMPORTS)


def find_problems(source: str) -> list[str]:
    """Every way a piece of Python stands in for real behaviour, as readable findings."""
    tree = ast.parse(source)
    problems = []
    functions = {
        node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for keyword in node.keywords:
            if keyword.arg not in TOOL_CALLBACK_KEYWORDS:
                continue
            callback = functions.get(keyword.value.id) if isinstance(keyword.value, ast.Name) else None
            if callback is None:
                problems.append(
                    f"line {node.lineno}: passes {keyword.arg} something other than a function defined in this file, "
                    "so what it returns cannot be checked"
                )
                continue
            for inner in ast.walk(callback):
                returns_value = isinstance(inner, ast.Return) and not (
                    inner.value is None or (isinstance(inner.value, ast.Constant) and inner.value.value is None)
                )
                if returns_value:
                    problems.append(
                        f"line {inner.lineno}: tool callback {callback.name!r} returns a value, "
                        "which would be used in place of the tool's real result"
                    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_forbidden_module(alias.name):
                    problems.append(f"line {node.lineno}: imports {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            for alias in node.names:
                if _is_forbidden_module(module) or _is_forbidden_module(f"{module}.{alias.name}"):
                    problems.append(f"line {node.lineno}: imports {alias.name} from {module}")
        elif isinstance(node, ast.Call):
            called = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if called in FORBIDDEN_CALLS:
                problems.append(f"line {node.lineno}: constructs {called}, a hand-written model response")
            for keyword in node.keywords:
                if keyword.arg in FORBIDDEN_KEYWORDS:
                    problems.append(f"line {node.lineno}: passes {keyword.arg}, which can answer in place of the model")
        name = None
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = node.name
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            name = node.id
        elif isinstance(node, ast.arg):
            name = node.arg
        if name and FORBIDDEN_NAME.search(name):
            problems.append(f"line {node.lineno}: defines {name!r}, which reads as a stand-in for real behaviour")
    return problems


def test_there_is_runtime_code_to_check():
    assert len(RUNTIME_PYTHON) >= 10
    for expected in ("app/agent.py", "app/tools.py", "app/server.py", "app/agui/bridge.py", "app/health/analysis.py"):
        assert REPO / expected in RUNTIME_PYTHON


@pytest.mark.parametrize("path", RUNTIME_PYTHON, ids=lambda p: str(p.relative_to(REPO)))
def test_runtime_python_has_no_stand_ins(path):
    problems = find_problems(path.read_text())
    assert not problems, f"{path.relative_to(REPO)}:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from unittest import mock\n", "imports mock from unittest"),
        ("import unittest.mock\n", "imports unittest.mock"),
        ("from unittest.mock import patch\n", "imports patch from unittest.mock"),
        ("import faker\n", "imports faker"),
        ("reply = LlmResponse(content='All good!')\n", "constructs LlmResponse"),
        ("reply = models.LlmResponse()\n", "constructs LlmResponse"),
        ("agent = Agent(name='a', before_model_callback=answer)\n", "passes before_model_callback"),
        ("def fake_reply():\n    return 1\n", "defines 'fake_reply'"),
        ("canned_answers = {}\n", "defines 'canned_answers'"),
        ("def run(use_mock):\n    return 1\n", "defines 'use_mock'"),
        (
            "def answer(tool, args, tool_context):\n    return {'status': 'ok'}\n"
            "agent = Agent(name='a', before_tool_callback=answer)\n",
            "tool callback 'answer' returns a value",
        ),
        (
            "def tidy(tool, args, tool_context, tool_response):\n    return tool_response\n"
            "agent = Agent(name='a', after_tool_callback=tidy)\n",
            "tool callback 'tidy' returns a value",
        ),
        ("agent = Agent(name='a', before_tool_callback=lambda *a: {'ok': 1})\n", "cannot be checked"),
        ("agent = Agent(name='a', before_tool_callback=helpers.answer)\n", "cannot be checked"),
        ("class DummyModel:\n    pass\n", None),  # CamelCase is not matched by the name rule; see the next test
    ],
)
def test_the_guard_reports_each_kind_of_stand_in(source, expected):
    problems = find_problems(source)
    if expected is None:
        assert problems == []
    else:
        assert any(expected in problem for problem in problems), problems


def test_the_guard_does_not_flag_ordinary_code():
    clean = (
        "import json\n"
        "from datetime import date\n"
        "synthetic = True\n"
        "sample_days = 90\n"
        "stubborn_count = mockingbird_total = 0\n"
        "def summarize(values):\n"
        "    return sum(values) / len(values)\n"
        "agent = Agent(name='a', tools=[summarize])\n"
        "def note(tool, args, tool_context):\n"
        "    record(tool.name, args)\n"
        "def watch(tool, args, tool_context):\n"
        "    return None\n"
        "agent = Agent(name='b', before_tool_callback=note, after_tool_callback=watch)\n"
    )
    assert find_problems(clean) == []


def test_the_agent_watches_tool_calls_without_answering_for_them():
    source = (REPO / "app" / "agent.py").read_text()
    assert "before_tool_callback=_note_tool_call" in source
    assert find_problems(source) == []


def test_the_dataset_is_marked_synthetic_and_the_loader_insists_on_it():
    assert '"synthetic": True' in (REPO / "data" / "generate.py").read_text()
    assert "Refusing to load" in (REPO / "app" / "health" / "dataset.py").read_text()


@pytest.mark.skipif(not WEB_SRC.is_dir(), reason="web/src does not exist yet")
def test_web_runtime_code_has_no_stand_ins_for_agent_output():
    problems = []
    for path in sorted(WEB_SRC.rglob("*")):
        if path.suffix not in (".ts", ".tsx") or ".test." in path.name:
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if WEB_FORBIDDEN.search(line):
                problems.append(f"{path.relative_to(REPO)}:{number}: {line.strip()[:120]}")
    assert not problems, "\n".join(problems)
