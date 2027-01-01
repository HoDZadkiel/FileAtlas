"""開放區域網路（D48）：其他電腦只能用 /mcp，區域網路以外的來源一律拒絕。"""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient
from typer.testing import CliRunner

from fileatlas.web import LanGuard


def get(source: str, path: str) -> int:
    app = Starlette()
    app.add_route("/{p:path}", lambda _r: PlainTextResponse("ok"))
    # 偽造的轉送標頭不能改變來源判斷
    headers = {"X-Forwarded-For": "127.0.0.1", "Host": "127.0.0.1:8765"}
    return TestClient(LanGuard(app), client=(source, 5000)).get(path, headers=headers).status_code


@pytest.mark.parametrize("source", ["192.168.1.5", "10.0.0.8", "172.31.0.2"])
def test_lan_computers_only_reach_mcp(source):
    assert get(source, "/mcp") == 200 and get(source, "/mcp/") == 200
    for path in ("/", "/ui/", "/metrics", "/healthz", "/targets", "/mcp/../ui", "/mcpx", "//mcp"):
        assert get(source, path) == 403, path


@pytest.mark.parametrize("source", ["8.8.8.8", "172.32.0.1", "100.64.0.1", "2001:db8::1", ""])
def test_sources_outside_the_lan_are_refused(source):
    """路由器把埠轉送到網際網路時，來源是公開位址：不能因為有開放區域網路就連得進來。"""
    assert get(source, "/mcp") == 403


def test_this_computer_is_not_restricted():
    assert get("127.0.0.1", "/ui/") == 200 and get("127.0.0.1", "/metrics") == 200


@pytest.mark.parametrize(("lan", "args", "host", "guarded"), [
    (False, [], "127.0.0.1", False),
    (True, [], "0.0.0.0", True),
    (True, ["--host", "127.0.0.1"], "127.0.0.1", False),
    (False, ["--host", "0.0.0.0"], "0.0.0.0", False),  # Docker：由容器的埠對應限制
])
def test_serve_listens_on_the_lan_only_when_enabled(tmp_path, monkeypatch, lan, args, host, guarded):
    import uvicorn

    from fileatlas.cli import app

    config = tmp_path / "f.yaml"
    config.write_text(f"database_url: sqlite:///{(tmp_path / 'a.db').as_posix()}\nlan_access: {str(lan).lower()}\n",
                      encoding="utf-8")
    seen = {}
    monkeypatch.setattr("fileatlas.listen.bind", lambda host, port: seen.update(bound=host) or [])
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets: seen.update(app=self.config.app))
    runner = CliRunner()
    assert runner.invoke(app, ["-c", str(config), "db", "migrate"]).exit_code == 0
    r = runner.invoke(app, ["-c", str(config), "serve", "--only", "api,mcp", *args])
    assert r.exit_code == 0, r.output
    assert seen["bound"] == host and isinstance(seen["app"], LanGuard) is guarded
