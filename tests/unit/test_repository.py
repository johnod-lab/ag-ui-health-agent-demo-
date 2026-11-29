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
"""Checks on the repository itself: what the lock files point at, and licence headers.

Both went wrong once while this demo was built, and both are easy to get wrong again:

- A lock file records the address of the package index it was made with. Made on a
  machine that installs through a company mirror, it carries the mirror's address into
  the repository, where nobody else can use it.
- A source file is added without the licence header.
"""

import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[2]

PUBLIC_PYTHON_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org"})
PUBLIC_NPM_HOSTS = frozenset({"registry.npmjs.org"})

SOURCE_SUFFIXES = frozenset({".py", ".ts", ".tsx", ".js", ".mjs", ".cjs", ".css", ".html"})
# Folders that hold installed packages, build output or test output: not this project's source.
SKIPPED_FOLDERS = frozenset(
    {"node_modules", "dist", "build", "test-results", "playwright-report", "artifacts", "__pycache__"}
)
HEADER_LINES = 25
LICENCE_LINE = "Licensed under the Apache License, Version 2.0"

_ADDRESS = re.compile(r"""["'](https?://[^"'\s]+)["']""")


def addresses_outside(text: str, public_hosts: frozenset[str]) -> list[str]:
    """Every address in a lock file that is not HTTPS on one of the public hosts, once each."""
    found = []
    for address in _ADDRESS.findall(text):
        parts = urlsplit(address)
        if parts.scheme != "https" or parts.hostname not in public_hosts:
            origin = f"{parts.scheme}://{parts.netloc}"
            if origin not in found:
                found.append(origin)
    return found


def lacks_header(text: str) -> bool:
    """True when the first lines of a source file do not carry a copyright line and the licence line."""
    head = "\n".join(text.split("\n")[:HEADER_LINES])
    return "Copyright" not in head or LICENCE_LINE not in head


def source_files() -> list[Path]:
    found = []
    for folder, subfolders, names in os.walk(REPO):
        subfolders[:] = [name for name in subfolders if name not in SKIPPED_FOLDERS and not name.startswith(".")]
        found.extend(Path(folder) / name for name in names if Path(name).suffix in SOURCE_SUFFIXES)
    return sorted(found)


LOCK_ADVICE = (
    "A lock file records the package index it was made with, so this one cannot be used outside "
    "the network it was made on. Restore the published file (git checkout {name}), and if your "
    "tool installs through a mirror, stop it rewriting the file: for uv, set UV_FROZEN=1 or pass --frozen."
)


def test_the_python_lock_file_points_only_at_the_public_index():
    outside = addresses_outside((REPO / "uv.lock").read_text(encoding="utf-8"), PUBLIC_PYTHON_HOSTS)
    assert not outside, f"uv.lock names {outside}. " + LOCK_ADVICE.format(name="uv.lock")


def test_the_web_lock_file_points_only_at_the_public_registry():
    lock = json.loads((REPO / "web" / "package-lock.json").read_text(encoding="utf-8"))
    resolved = [entry["resolved"] for entry in lock["packages"].values() if "resolved" in entry]
    assert len(resolved) > 50, "expected the lock file to list where each package comes from"
    outside = addresses_outside("\n".join(f'"{address}"' for address in resolved), PUBLIC_NPM_HOSTS)
    assert not outside, f"web/package-lock.json names {outside}. " + LOCK_ADVICE.format(name="web/package-lock.json")


def test_every_package_in_the_web_lock_file_has_an_integrity_hash():
    lock = json.loads((REPO / "web" / "package-lock.json").read_text(encoding="utf-8"))
    without = [name for name, entry in lock["packages"].items() if "resolved" in entry and "integrity" not in entry]
    assert not without, f"no integrity hash for: {without}"


def test_every_source_file_starts_with_the_licence_header():
    files = source_files()
    assert len(files) > 60, f"found only {len(files)} source files; the search is looking in the wrong place"
    without = [str(path.relative_to(REPO)) for path in files if lacks_header(path.read_text(encoding="utf-8"))]
    assert not without, f"no copyright and licence header in the first {HEADER_LINES} lines of: {without}"


def test_the_search_for_source_files_stays_out_of_installed_and_built_folders():
    parts = {part for path in source_files() for part in path.relative_to(REPO).parts[:-1]}
    assert not parts & SKIPPED_FOLDERS
    assert not [part for part in parts if part.startswith(".")]


# The checks above only help if they can fail. These run them on text that should not pass.


def test_an_address_on_a_private_mirror_is_reported():
    text = 'source = { registry = "http://mirror.internal.example:999/python/simple/" }\n'
    text += 'wheels = [{ url = "https://files.pythonhosted.org/packages/ab/cd/demo-1.0-py3-none-any.whl" }]\n'
    assert addresses_outside(text, PUBLIC_PYTHON_HOSTS) == ["http://mirror.internal.example:999"]


def test_the_public_index_over_plain_http_is_reported():
    assert addresses_outside('url = "http://pypi.org/simple/demo/"', PUBLIC_PYTHON_HOSTS) == ["http://pypi.org"]


def test_a_host_that_only_looks_like_the_public_index_is_reported():
    text = 'url = "https://pypi.org.example.net/simple/"\nurl = "https://files.pythonhosted.org@example.net/x.whl"'
    assert addresses_outside(text, PUBLIC_PYTHON_HOSTS) == [
        "https://pypi.org.example.net",
        "https://files.pythonhosted.org@example.net",
    ]


def test_addresses_on_the_public_hosts_pass():
    text = 'registry = "https://pypi.org/simple"\nurl = "https://files.pythonhosted.org/packages/a/b/demo-1.0.tar.gz"'
    assert addresses_outside(text, PUBLIC_PYTHON_HOSTS) == []


def test_a_file_without_the_header_is_reported():
    assert lacks_header('"""A module with a docstring and no header."""\n\nimport os\n')
    assert lacks_header("# Copyright 2026 Example\n\nimport os\n"), "a copyright line alone is not enough"
    assert lacks_header("\n" * HEADER_LINES + f"# Copyright 2026 Example\n# {LICENCE_LINE}\n"), (
        "a header far down is not a header"
    )


def test_a_file_with_the_header_passes():
    assert not lacks_header(f'# Copyright 2026 Example\n#\n# {LICENCE_LINE} (the "License");\n\nimport os\n')
    assert not lacks_header(
        f'<!doctype html>\n<!--\n  Copyright 2026 Example\n\n  {LICENCE_LINE} (the "License");\n-->\n'
    )
