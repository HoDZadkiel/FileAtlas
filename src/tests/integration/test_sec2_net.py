"""HTTP 入口：驗證 key 的時機、內容與連線的上限、Host 檢查、監聽的埠、/metrics 的成本。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import sys
import threading
import time

import anyio
import pytest
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError
from sqlalchemy import event
from starlette.testclient import TestClient

from fileatlas import listen, metrics
from fileatlas import web as web_module
from fileatlas.config import WebConfig
from fileatlas.mcp.server import create_mcp
from fileatlas.services import calls
from fileatlas.services.auth import revoke_key, set_key_disabled
from fileatlas.store.models import QuarantineItem, utcnow
from fileatlas.web import build_api_app, build_mcp_app, build_metrics_app, build_web_app
from tests.integration.test_service import audits, env  # noqa: F401 — env 是 fixture

PLAN = {"title": "x", "ops": [{"op": "mkdir", "dest_dir": "", "name": "n"}]}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def ask(app, path: str, headers: dict[str, str], chunks=()) -> tuple[int, int]:
    """直接呼叫 ASGI app，回傳 (狀態碼, 讀了幾次請求內容)。chunks 用完後就不再送，連線也不關閉。"""
    seen, status, left = [], [], list(chunks)

    async def receive():
        seen.append(1)
        if left:
            return {"type": "http.request", "body": left.pop(0), "more_body": True}
        await asyncio.sleep(60)

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])

    raw = [(k.lower().encode(), v.encode()) for k, v in {"Host": "127.0.0.1", "Transfer-Encoding": "chunked", **headers}.items()]
    asyncio.run(asyncio.wait_for(app({
        "type": "http", "method": "POST", "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "scheme": "http", "http_version": "1.1", "headers": raw, "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8765),
    }, receive, send), 20))
    return status[0], len(seen)


# ---- 先驗證 key，再讀內容 ---------------------------------------------------------


@pytest.mark.parametrize(("build", "path"), [
    (build_web_app, "/mcp"), (build_web_app, "/targets/t/plans"), (build_api_app, "/targets/t/plans"), (build_mcp_app, "/mcp")])
def test_a_request_without_a_valid_key_is_refused_before_its_content_is_read(env, build, path):  # noqa: F811
    """任何連得到這個埠的程式都能送請求：沒有 key 就不該占用記憶體或解析的時間。"""
    atlas, svc, key = env
    old = key("old")
    with atlas.sf() as s:
        revoke_key(s, "old")
    app = build(svc)
    for headers in ({}, bearer("fa_wrong"), bearer(old)):
        assert ask(app, path, headers) == (401, 0)
    a = audits(atlas)[-1]  # 拒絕的請求照常留下紀錄；已撤銷的 key 認得出是哪一把
    assert (a.status, a.caller) == ("unauthorized", "old")
    assert (a.interface, a.tool) == (("mcp-http", "whoami") if path == "/mcp" else ("rest", "propose_plan"))


def test_a_paused_key_still_connects_and_is_told_why(env):  # noqa: F811
    """停用是暫時的：agent 要留在連線中並看到原因，重新啟用後不用重新設定。"""
    atlas, svc, key = env
    k = key("paused")
    with atlas.sf() as s:
        set_key_disabled(s, "paused", True)
    with serving(build_web_app(svc)) as port:
        with pytest.raises(ToolError, match="停用"):
            mcp_call(port, k, "list_targets")
        with atlas.sf() as s:
            set_key_disabled(s, "paused", False)
        assert mcp_call(port, k, "list_targets")["count"] == 1


@pytest.mark.parametrize("build", [build_web_app, build_api_app])
def test_content_size_is_limited_on_every_entry_point(env, build):  # noqa: F811
    _, svc, key = env
    c = TestClient(build(svc), headers=bearer(key("big")))
    big = b"x" * (web_module.MAX_BODY + 1)
    assert c.post("/targets/t/plans", content=big).status_code == 413
    assert c.post("/targets/t/plans", content=iter([big])).status_code == 413
    assert c.post("/targets/t/plans", json=PLAN).status_code == 201
    # GET 不需要內容，而且之後才驗證 key
    assert c.request("GET", "/targets", content=b"x" * (web_module.MAX_OPEN_BODY + 1)).status_code == 413


def test_login_accepts_only_small_content(env):  # noqa: F811
    """登入不需要 key，內容只有帳號與密碼。"""
    _, svc, _ = env
    c = TestClient(build_web_app(svc, mcp=False), headers={"X-FileAtlas": "1"})
    longest = {"username": "名" * 100, "password": "\U0001f600" * 1024}
    assert c.post("/ui/api/login", content=json.dumps(longest)).status_code in (401, 422)
    assert c.post("/ui/api/login", json={"username": "a", "password": "b" * web_module.MAX_OPEN_BODY}).status_code == 413


def test_content_that_never_arrives_is_given_up(env, monkeypatch):  # noqa: F811
    _, svc, key = env
    monkeypatch.setattr(web_module, "BODY_SECONDS", 0.2)
    assert ask(build_web_app(svc, mcp=False), "/targets/t/plans", bearer(key("slow")), [b"{"])[0] == 408


def test_content_held_at_the_same_time_is_limited_per_key_and_in_total(env, monkeypatch):  # noqa: F811
    """每個請求都沒有超過上限，合起來仍可能用完記憶體；一把 key 也不能用掉全部的額度。"""
    from starlette.responses import PlainTextResponse

    inside = release = None  # 要在事件迴圈裡建立

    async def inner(scope, receive, send):
        await receive()
        inside.set()
        await release.wait()
        await PlainTextResponse("ok")(scope, receive, send)

    monkeypatch.setattr(web_module, "MAX_BODY_PER_KEY", 10)
    monkeypatch.setattr(web_module, "MAX_BODIES", 15)
    limit = web_module.BodyLimit(inner)

    async def post(key: str, size: int) -> int:
        status = []

        async def receive():
            return {"type": "http.request", "body": b"x" * size, "more_body": False}

        async def send(message):
            status.append(message.get("status"))

        await limit({"type": "http", "path": "/mcp", "method": "POST", "headers": [
            (b"content-length", str(size).encode()), (b"authorization", f"Bearer {key}".encode())]}, receive, send)
        return status[0]

    async def go():
        nonlocal inside, release
        inside, release = asyncio.Event(), asyncio.Event()
        first = asyncio.create_task(post("a", 8))
        await inside.wait()
        assert await post("a", 5) == 503 and await post("b", 8) == 503
        release.set()
        assert await post("b", 5) == 200 and await first == 200
        assert await post("a", 8) == 200 and not limit.held  # 做完就釋出
    asyncio.run(go())


# ---- 錯誤訊息的大小 --------------------------------------------------------------


def test_validation_errors_do_not_repeat_the_request(env):  # noqa: F811
    _, svc, key = env
    c = TestClient(build_web_app(svc, mcp=False), headers=bearer(key("k")))
    r = c.post("/targets/t/plans", json={"x": ["內容"] * 1000})
    assert r.status_code == 422 and "內容" not in r.text
    assert {tuple(e["loc"]) for e in r.json()["detail"]} == {("body", "title"), ("body", "ops")}  # 仍看得出缺了什麼
    r = c.post("/targets/t/plans", json={"title": "x", "ops": [{f"k{i}" * 100: 0 for i in range(500)}]})
    assert r.status_code == 422 and len(r.content) < 5000


def test_mcp_errors_stay_short_for_calls_with_many_arguments(env, monkeypatch, capfd):  # noqa: F811
    """每個不認得的欄位在錯誤訊息裡約占 200 個字；回覆與日誌不能比請求大很多倍。"""
    _, svc, key = env
    monkeypatch.setenv("FILEATLAS_API_KEY", key("k"))
    many = {f"a{i}": 0 for i in range(5000)}

    async def go(args: dict) -> str:
        async with Client(create_mcp(svc)) as c:
            with pytest.raises(ToolError) as e:
                await c.call_tool("fileatlas_query" if args.get("action") != "propose_plan" else "fileatlas_request", args)
            return str(e.value)

    for args in (many, {"action": "list_targets", "params": many},
                 {"action": "propose_plan", "params": {"target": "t", "title": "x", "rationale": "x", "ops": [many]}}):
        assert "欄位太多" in asyncio.run(go(args))
    ops = [{"op": "mkdir", **{f"a{i}": 0 for i in range(10)}}] * 1000
    text = asyncio.run(go({"action": "propose_plan", "params": {"target": "t", "title": "x", "rationale": "x", "ops": ops}}))
    assert "a0" in text and "dest_dir" in text and len(text) < 10_000  # 前幾個錯誤與用法仍在
    text = asyncio.run(go({"action": "get_changes", "params": {"target": "t", "change_types": ["x"] * 100_000}}))
    assert "change_types" in text and len(text) < 10_000
    assert len(asyncio.run(go({f"a{i}": "x" * 500 for i in range(15)}))) < 3000
    assert len(asyncio.run(go({"action": "get_tree", "params": {"target": "t", "depth": "x" * 1_000_000}}))) < 10_000
    assert len(capfd.readouterr().err) < 100_000


# ---- 同時執行的數量 --------------------------------------------------------------


def test_one_key_cannot_occupy_every_thread(env, monkeypatch):  # noqa: F811
    """一個 agent 同時送出很多耗時的呼叫時，其他 agent 與網頁仍要能用。"""
    _, svc, _ = env
    release, running, lock = threading.Event(), [], threading.Lock()

    def slow(tool, key, interface, **_):
        with lock:
            running.append(key)
        release.wait(10)
        return {}

    monkeypatch.setattr(svc, "invoke", slow)

    async def until(done) -> None:
        with anyio.fail_after(10):
            while not done():
                await asyncio.sleep(0.02)

    async def go():
        def start(key: str, n: int) -> list[asyncio.Task]:
            return [asyncio.create_task(calls.invoke(svc, "x", key, "rest")) for _ in range(n)]

        tasks = start("busy", 60)
        await until(lambda: len(running) == calls.PER_KEY)
        tasks += start("other", 1)
        await until(lambda: "other" in running)
        assert running.count("busy") == calls.PER_KEY
        tasks += [t for i in range(5) for t in start(f"more-{i}", 20)]
        await until(lambda: len(running) == calls.MAX_THREADS)
        with anyio.fail_after(10):  # 網頁與 /healthz 使用預設的執行緒
            await anyio.to_thread.run_sync(lambda: None)
        assert len(running) == calls.MAX_THREADS
        release.set()
        await asyncio.gather(*tasks)

    asyncio.run(go())
    assert running.count("busy") == 60  # 排隊的都會執行


# ---- Host 檢查 -----------------------------------------------------------------


def test_an_invalid_key_does_not_replace_the_host_check(env):  # noqa: F811
    """網頁程式可以自己加上任何 Authorization 標頭：只有真的 key 才能證明請求不是來自網站。"""
    _, svc, key = env
    k = key("monitor")
    c = TestClient(build_web_app(svc))
    m = TestClient(build_metrics_app(svc))
    for host in ("evil.example:8765", "attacker.local:8765", "atlas.lan", "web:9108", "x.internal", "x.home.arpa"):
        for client, paths in ((c, ("/metrics", "/healthz", "/openapi.json", "/ui/")), (m, ("/metrics",))):
            for path in paths:
                assert client.get(path, headers={"Host": host}).status_code == 403, (host, path)
                assert client.get(path, headers={"Host": host, **bearer("fa_x")}).status_code in (401, 403), (host, path)
        assert c.get("/metrics", headers={"Host": host, **bearer(k)}).status_code == 200  # 經過反向代理的監控
        assert m.get("/metrics", headers={"Host": host, **bearer(k)}).status_code == 200


def test_names_in_the_configuration_are_accepted(env):  # noqa: F811
    _, svc, _ = env
    svc.web = WebConfig(allowed_hosts=["web", "NAS.lan"])
    c = TestClient(build_web_app(svc))
    assert c.get("/healthz", headers={"Host": "web:8765"}).status_code == 200
    assert c.get("/healthz", headers={"Host": "nas.lan."}).status_code == 200


def test_the_docker_configuration_names_its_services():
    """同一個 Docker 網路的監控程式以服務名稱連線。"""
    from pathlib import Path

    import yaml

    deploy = Path(__file__).parents[3] / "deploy"
    compose = yaml.safe_load((deploy / "docker-compose.yml").read_text(encoding="utf-8"))
    hosts = yaml.safe_load((deploy / "fileatlas.docker.yaml").read_text(encoding="utf-8"))["web"]["allowed_hosts"]
    assert set(hosts) == {n for n, s in compose["services"].items() if s.get("command", [""])[0] == "serve"}


# ---- /metrics 的成本 -------------------------------------------------------------


def test_metrics_without_a_key_cost_a_few_counts(env, monkeypatch):  # noqa: F811
    """不用 key 就能要求 /metrics：不逐筆載入隔離區、不查各 target，短時間內重複要求不再查詢。"""
    from datetime import timedelta

    atlas, svc, _ = env
    now = utcnow()
    with atlas.sf() as s:
        for i, (days, restored) in enumerate([(5, None), (5, None), (-1, None), (-1, now)]):
            s.add(QuarantineItem(target_id=1, plan_id=1, plan_op_id=i, kind="file", original_rel_path=f"{i}",
                                 quarantine_rel_path=f"q/{i}", expires_at=now + timedelta(days=days), restored_at=restored))
        s.commit()
    monkeypatch.setattr(metrics, "_db", {})
    metrics.register_db_collector(atlas.sf)
    c, sql = TestClient(build_metrics_app(svc)), []
    event.listen(atlas.engine, "before_cursor_execute", lambda *a: sql.append(a[2].lower()))
    text = c.get("/metrics").text
    assert 'fileatlas_quarantine_items{state="active"} 2.0' in text
    assert 'fileatlas_quarantine_items{state="expired"} 1.0' in text
    assert len(sql) == 2 and all("count(" in q for q in sql)
    assert c.get("/metrics").text and len(sql) == 2


# ---- 真的監聽 ------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def serving(app, port: int | None = None):
    port = port or free_port()
    socks = listen.bind("127.0.0.1", port)
    srv = listen.server(app, "127.0.0.1", port, log_level="warning")
    t = threading.Thread(target=srv.run, args=(socks,), daemon=True)
    t.start()
    while not srv.started:
        assert t.is_alive()
        time.sleep(0.02)
    try:
        yield port
    finally:
        srv.should_exit = True
        t.join(10)
        assert not t.is_alive()  # 不能因為 agent 還連著就停不下來


def client(port: int, key: str) -> Client:
    return Client(StreamableHttpTransport(f"http://127.0.0.1:{port}/mcp", headers=bearer(key)))


def mcp_call(port: int, key: str, action: str, params: dict | None = None) -> dict:
    async def go():
        async with client(port, key) as c:
            return (await c.call_tool("fileatlas_query", {"action": action, "params": params or {}})).structured_content

    return asyncio.run(go())


def test_an_agent_keeps_working_after_the_service_restarts(env):  # noqa: F811
    """服務會因改設定或升級而重新啟動；agent 不會自己重新連線。"""
    atlas, svc, key = env
    k, port = key("agent"), free_port()

    async def go():
        async with client(port, k) as c:
            assert len(await c.list_tools()) == 2
            assert "list_targets" in (await c.call_tool("fileatlas_query", {})).content[0].text
            await asyncio.to_thread(first.__exit__, None, None, None)
            with serving(build_web_app(svc), port):
                got = await c.call_tool("fileatlas_query", {"action": "list_targets"})
                assert got.structured_content["count"] == 1

    first = serving(build_web_app(svc), port)
    first.__enter__()
    asyncio.run(go())
    assert audits(atlas)[-1].interface == "mcp-http"


def test_mcp_keeps_nothing_after_a_request(env):  # noqa: F811
    """每個連線都保留狀態的話，反覆連線就會用完記憶體。"""
    _, svc, key = env
    with TestClient(build_web_app(svc), headers={**bearer(key("k")), **ACCEPT}) as c:
        r = c.post("/mcp", json=LIST)
        assert r.status_code == 200 and "fileatlas_query" in r.text and "mcp-session-id" not in r.headers
        # 升級前已連線的 agent 仍帶著舊的連線編號
        assert c.post("/mcp", json=LIST, headers={"Mcp-Session-Id": "0" * 32}).status_code == 200


def test_a_port_already_in_use_is_never_shared():
    port = free_port()
    with contextlib.closing(listen.bind("127.0.0.1", port)[0]) as held:
        held.listen()
        for host in ("127.0.0.1", "0.0.0.0"):
            with pytest.raises(OSError):
                listen.bind(host, port)
    for s in listen.bind("0.0.0.0", port):  # 前一個服務結束後立刻可用
        s.close()


@pytest.mark.skipif(sys.platform != "win32", reason="只有 Windows 能分別監聽同一個埠的兩個位址")
def test_no_other_program_can_take_this_computers_connections():
    port = free_port()
    with contextlib.closing(socket.socket()) as other:
        other.bind(("127.0.0.1", port))
        other.listen()
        with pytest.raises(OSError):
            listen.bind("0.0.0.0", port)
    with contextlib.closing(listen.bind("0.0.0.0", port)[0]), contextlib.closing(socket.socket()) as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError):
            other.bind(("127.0.0.1", port))


@pytest.mark.parametrize("args", [["api"], ["mcp", "--transport", "http"], ["serve", "--only", "api,mcp"],
                                  ["serve", "--only", "worker"]])
def test_commands_stop_when_their_port_is_taken(env, tmp_path, args, caplog, restore_logging):  # noqa: F811
    from typer.testing import CliRunner

    from fileatlas.cli import app

    atlas, _, _ = env
    cfg = tmp_path / "fa.yaml"
    cfg.write_text(f"database_url: {atlas.db_url}\ntargets: []\n", encoding="utf-8")
    port = free_port()
    option = "--metrics-port" if args[-1] == "worker" else "--port"
    with contextlib.closing(socket.socket()) as other:
        other.bind(("127.0.0.1", port))
        other.listen()
        r = CliRunner().invoke(app, ["-c", str(cfg), *args, option, str(port)])
    assert r.exit_code == 1, r.output


def test_connections_that_send_nothing_are_closed(env, monkeypatch):  # noqa: F811
    _, svc, _ = env
    monkeypatch.setattr(listen, "HEADER_SECONDS", 0.3)
    with serving(build_web_app(svc, mcp=False)) as port:
        for sent in (b"", b"GET /healthz HTTP/1.1\r\nHost: 127", b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\nGET"):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                s.sendall(sent)
                with contextlib.suppress(ConnectionError):
                    while s.recv(1000):
                        pass


def test_connections_from_one_source_are_limited(env, monkeypatch):  # noqa: F811
    _, svc, _ = env
    monkeypatch.setattr(listen, "MAX_PER_SOURCE", 3)
    with serving(build_web_app(svc, mcp=False)) as port:
        held = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(3)]
        time.sleep(0.2)
        with socket.create_connection(("127.0.0.1", port), timeout=5) as extra:
            with contextlib.suppress(ConnectionError):
                extra.sendall(b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                assert extra.recv(1000) == b""
        held.pop().close()
        time.sleep(0.2)
        held[0].sendall(b"GET /healthz HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        assert b"200 OK" in held[0].recv(1000)
        for s in held:
            s.close()
