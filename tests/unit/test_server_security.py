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
"""The server's access control and hardening. No model calls are made here."""

import socket

import pytest
from fastapi.testclient import TestClient

from app import security, server

TOKEN = security.new_token()
HOST = "127.0.0.1"


@pytest.fixture(scope="module")
def static_dir(tmp_path_factory):
    path = tmp_path_factory.mktemp("web")
    (path / "index.html").write_text("<!doctype html><title>Health Companion</title>")
    return path


@pytest.fixture(scope="module")
def client(static_dir):
    app = server.create_app(token=TOKEN, allowed_hosts=[HOST, "localhost"], static_dir=static_dir)
    with TestClient(app, base_url=f"http://{HOST}") as test_client:
        yield test_client


def _auth(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


# --- Token -------------------------------------------------------------------


def test_new_tokens_are_long_and_different():
    first, second = security.new_token(), security.new_token()
    assert first != second and len(first) >= security.MIN_TOKEN_CHARS


def test_a_short_token_is_refused_at_startup():
    with pytest.raises(ValueError, match="at least 32"):
        security.require_token("short")


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token-wrong-token-wrong-token-wrong"},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": TOKEN},
        {"Authorization": "Bearer "},
        {"X-Health-Demo-Token": "wrong-token-wrong-token-wrong-token-wrong"},
        {"X-Health-Demo-Token": f"Bearer {TOKEN}"},
        {"X-Health-Demo-Token": ""},
        {"Cookie": f"token={TOKEN}"},
    ],
)
def test_api_routes_reject_requests_without_the_token(client, headers):
    response = client.get("/api/health", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "Missing or invalid access token."}
    assert response.headers["www-authenticate"] == "Bearer"


def test_the_token_is_not_accepted_in_the_url(client):
    assert client.get(f"/api/health?token={TOKEN}").status_code == 401
    assert client.get(f"/api/health?access_token={TOKEN}").status_code == 401


def test_the_agent_endpoint_needs_the_token_before_anything_else(client):
    response = client.post("/agent", json={"threadId": "t", "runId": "r", "messages": []})
    assert response.status_code == 401
    assert client.get("/agent/capabilities").status_code == 401
    assert client.post("/agents/state", json={"threadId": "t"}).status_code == 401


def test_the_token_is_also_accepted_in_its_own_header(client):
    # For a proxy in front of the server that keeps the Authorization header for itself.
    assert client.get("/api/health", headers={security.TOKEN_HEADER: TOKEN}).status_code == 200
    # A wrong bearer token does not spoil a right token in the other header, and the reverse.
    mixed = {"Authorization": "Bearer something-else-entirely-0123456789", security.TOKEN_HEADER: TOKEN}
    assert client.get("/api/health", headers=mixed).status_code == 200
    mixed = {"Authorization": f"Bearer {TOKEN}", security.TOKEN_HEADER: "something-else-entirely-0123456789"}
    assert client.get("/api/health", headers=mixed).status_code == 200


def test_health_data_is_served_with_the_token(client):
    response = client.get("/api/health", headers=_auth())
    assert response.status_code == 200
    body = response.json()
    assert body["meta"]["synthetic"] is True and len(body["days"]) == 90
    assert response.headers["cache-control"] == "no-store"


# --- Headers, hosts, methods, sizes -----------------------------------------


def test_every_response_carries_the_hardening_headers(client):
    for response in (
        client.get("/"),
        client.get("/api/health"),
        client.get("/api/health", headers=_auth()),
        client.get("/nope"),
    ):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "camera=()" in response.headers["permissions-policy"]
        csp = response.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "object-src 'none'" in csp


def test_the_opener_policy_is_sent_only_where_browsers_honour_it(static_dir):
    # Over plain HTTP a browser honours this header on loopback only. Under a host name it
    # ignores the header and reports an error in its console, so the server leaves it out.
    app = server.create_app(
        token=TOKEN, allowed_hosts=[HOST, "localhost", "workstation.example"], static_dir=static_dir
    )
    with TestClient(app, base_url=f"http://{HOST}") as local:
        assert local.get("/").headers["cross-origin-opener-policy"] == "same-origin"
        assert local.get("/", headers={"Host": "localhost:5173"}).headers["cross-origin-opener-policy"] == "same-origin"
        named = local.get("/", headers={"Host": "workstation.example:5173"})
        assert named.status_code == 200
        assert "cross-origin-opener-policy" not in named.headers
        assert named.headers["x-frame-options"] == "DENY"
        assert "default-src 'self'" in named.headers["content-security-policy"]


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", True),
        ("127.0.0.1:5173", True),
        ("localhost:5173", True),
        ("LOCALHOST", True),
        ("[::1]:5173", True),
        ("workstation.example:5173", False),
        ("127.0.0.1.example.com", False),
        ("localhost.example.com:80", False),
        ("", False),
    ],
)
def test_loopback_host_names_are_recognised(host, expected):
    assert security.is_loopback_host(host) is expected


def test_the_content_security_policy_allows_no_inline_or_eval_code():
    assert "unsafe-inline" not in security.CONTENT_SECURITY_POLICY
    assert "unsafe-eval" not in security.CONTENT_SECURITY_POLICY
    assert "*" not in security.CONTENT_SECURITY_POLICY


def test_requests_for_other_hosts_are_refused_and_told_how_to_be_allowed(client):
    response = client.get("/api/health", headers={**_auth(), "Host": "abc.preview.example:5173"})
    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/plain")
    assert "Invalid host header" in response.text
    assert '"abc.preview.example"' in response.text
    assert "--allow-host abc.preview.example\n" in response.text
    # The refusal carries the hardening headers too.
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in response.headers["content-security-policy"]


@pytest.mark.parametrize(
    "header",
    ["<script>alert(1)</script>", "exa mple.com", "example.com:port", "[::1", 'exam"ple.com', "a" * 300, ""],
)
def test_a_host_header_that_is_not_a_host_name_is_refused_and_not_repeated(client, header):
    response = client.get("/", headers={"Host": header})
    assert response.status_code == 400
    assert "Invalid host header" in response.text
    assert "--allow-host" not in response.text
    if header:
        assert header not in response.text


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Example.COM", "example.com"),
        ("example.com:5173", "example.com"),
        ("example.com.", "example.com"),
        ("example.com.:80", "example.com"),
        ("127.0.0.1:5173", "127.0.0.1"),
        ("[::1]:5173", "::1"),
        ("[0:0:0:0:0:0:0:1]", "::1"),
        ("my_host", "my_host"),
        ("", None),
        (".", None),
        ("a b", None),
        ("example.com:port", None),
        ("example.com:", None),
        ("[::1", None),
        ("[::1]x", None),
        ("[not-an-address]", None),
        ("exam<ple", None),
    ],
)
def test_the_host_is_read_from_the_host_header(header, expected):
    assert security.host_name(header) == expected


@pytest.mark.parametrize("entry", [".preview.example.com", "*.preview.example.com", ".Preview.Example.com."])
def test_allowing_a_domain_allows_the_names_under_it_and_nothing_else(static_dir, entry):
    app = server.create_app(token=TOKEN, allowed_hosts=[HOST, entry], static_dir=static_dir)
    with TestClient(app, base_url=f"http://{HOST}") as local:
        for host, expected in [
            ("abc.preview.example.com", 200),
            ("a.b.preview.example.com:443", 200),
            ("ABC.Preview.Example.com", 200),
            ("abc.preview.example.com.", 200),
            ("preview.example.com", 400),
            ("evilpreview.example.com", 400),
            ("abc.preview.example.com.evil.test", 400),
            ("example.com", 400),
        ]:
            assert local.get("/", headers={"Host": host}).status_code == expected, host


def test_names_and_addresses_can_be_allowed_exactly(static_dir):
    app = server.create_app(
        token=TOKEN, allowed_hosts=[HOST, "Workstation.Example", "192.0.2.10", "2001:db8::10"], static_dir=static_dir
    )
    with TestClient(app, base_url=f"http://{HOST}") as local:
        for host, expected in [
            ("workstation.example:5173", 200),
            ("192.0.2.10:5173", 200),
            ("[2001:db8::10]:5173", 200),
            ("[2001:0db8:0000:0000:0000:0000:0000:0010]", 200),
            ("192.0.2.11", 400),
            ("[2001:db8::11]", 400),
            ("sub.workstation.example", 400),
        ]:
            assert local.get("/", headers={"Host": host}).status_code == expected, host


@pytest.mark.parametrize(
    "entry", ["*", ".", "*.", ".com", "*.com", ".localhost", "http://example.com", "exa mple", "", ".2001:db8::1"]
)
def test_an_entry_that_would_switch_the_check_off_or_is_not_a_name_is_refused(entry):
    with pytest.raises(ValueError):
        security.allowed_host_rules([entry])


def test_a_refused_host_name_is_logged_once_and_the_log_cannot_be_filled(static_dir, caplog):
    app = server.create_app(token=TOKEN, allowed_hosts=[HOST], static_dir=static_dir)
    with TestClient(app, base_url=f"http://{HOST}") as local, caplog.at_level("WARNING", logger="app.security"):
        for _ in range(3):
            local.get("/", headers={"Host": "logged-once.example"})
        first = [record.getMessage() for record in caplog.records]
        assert len(first) == 1
        assert "--allow-host logged-once.example" in first[0]
        for n in range(60):
            local.get("/", headers={"Host": f"scanner-{n}.example"})
    assert len(caplog.records) == security.HostCheckMiddleware.MAX_LOGGED


def test_the_server_answers_to_its_own_names_its_addresses_and_what_was_allowed():
    names = server.hosts_to_answer("workstation.example", ["127.0.0.1", "192.0.2.10"], [".preview.example.com"])
    assert names == ["127.0.0.1", "localhost", "::1", "workstation.example", "192.0.2.10", ".preview.example.com"]
    assert server.hosts_to_answer(None, ["127.0.0.1"], []) == ["127.0.0.1", "localhost", "::1"]


@pytest.mark.parametrize("entry", ["*", ".com", "not a name"])
def test_a_bad_allow_host_stops_the_server_before_it_listens(entry, capsys):
    assert server.main(["--port", "0", "--allow-host", entry]) == 2
    assert "--allow-host:" in capsys.readouterr().err


def test_only_expected_methods_are_allowed(client):
    assert client.put("/agent", headers=_auth(), json={}).status_code == 405
    assert client.delete("/api/health", headers=_auth()).status_code == 405
    assert client.request("TRACE", "/api/health", headers=_auth()).status_code == 405


def test_oversized_request_bodies_are_refused_before_they_are_parsed(client):
    big = "x" * (server.MAX_REQUEST_BYTES + 1)
    response = client.post("/agent", headers={**_auth(), "Content-Type": "application/json"}, content=big)
    assert response.status_code == 413


def test_oversized_bodies_sent_without_a_declared_length_are_refused_too(client):
    def chunks():  # sent with chunked transfer encoding: no Content-Length header
        for _ in range(12):
            yield b"x" * 100_000

    response = client.post("/agent", headers={**_auth(), "Content-Type": "application/json"}, content=chunks())
    assert "content-length" not in response.request.headers
    assert response.status_code == 413


def test_a_body_within_the_limit_reaches_validation(client):
    response = client.post(
        "/agent", headers={**_auth(), "Content-Type": "application/json"}, content=b'{"x": "' + b"y" * 50_000 + b'"}'
    )
    assert response.status_code == 422  # read in full, then rejected as not a run input


def test_malformed_run_input_is_rejected_by_validation(client):
    response = client.post("/agent", headers=_auth(), json={"not": "a run input"})
    assert response.status_code == 422


def test_no_cross_origin_access_is_granted(client):
    response = client.get("/api/health", headers={**_auth(), "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers
    preflight = client.options(
        "/agent", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    )
    assert "access-control-allow-origin" not in preflight.headers


def test_api_docs_are_not_exposed(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_the_page_itself_needs_no_token_and_holds_no_secret(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Health Companion" in response.text and TOKEN not in response.text


def test_a_hint_is_shown_when_the_web_app_is_not_built(tmp_path):
    app = server.create_app(token=TOKEN, allowed_hosts=[HOST], static_dir=tmp_path)
    with TestClient(app, base_url=f"http://{HOST}") as bare:
        assert "not built yet" in bare.get("/").text


# --- Rate limit --------------------------------------------------------------


def test_rate_limiter_allows_up_to_the_limit_then_makes_the_client_wait():
    now = [0.0]
    limiter = security.RateLimiter(limit=3, window_seconds=60, clock=lambda: now[0])
    assert [limiter.allow("a") for _ in range(3)] == [0.0, 0.0, 0.0]
    assert limiter.allow("a") == pytest.approx(60.0)
    assert limiter.allow("b") == 0.0  # another client is unaffected
    now[0] = 61.0
    assert limiter.allow("a") == 0.0  # the window has moved on


def test_rate_limiter_forgets_old_clients_instead_of_growing_forever():
    limiter = security.RateLimiter(limit=1, max_clients=3)
    for name in ("a", "b", "c", "d"):
        limiter.allow(name)
    assert list(limiter._hits) == ["b", "c", "d"]


def test_too_many_api_calls_get_a_429(static_dir, monkeypatch):
    monkeypatch.setattr(server, "API_CALLS_PER_MINUTE", 2)
    app = server.create_app(token=TOKEN, allowed_hosts=[HOST], static_dir=static_dir)
    with TestClient(app, base_url=f"http://{HOST}") as limited:
        codes = [limited.get("/api/health", headers=_auth()).status_code for _ in range(3)]
        assert codes == [200, 200, 429]
        assert int(limited.get("/api/health", headers=_auth()).headers["retry-after"]) >= 1


# --- Listening addresses -----------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_the_server_listens_on_loopback_only_by_default():
    sockets, bound = server.bind_sockets(_free_port(), None)
    try:
        assert bound == ["127.0.0.1"]
        assert [s.getsockname()[0] for s in sockets] == ["127.0.0.1"]
    finally:
        for sock in sockets:
            sock.close()


@pytest.mark.parametrize("wildcard", ["0.0.0.0", "::"])
def test_the_server_refuses_to_listen_on_all_interfaces(wildcard):
    with pytest.raises(SystemExit, match="Refusing to listen on all interfaces"):
        server.bind_sockets(_free_port(), wildcard)
