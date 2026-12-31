"""M9 網頁介面的瀏覽器端對端測試（D31，architecture.md §11.5）。

以真實的 `fileatlas serve` 子行程 + Playwright（Chromium）操作 /ui：
- 登入後各頁都能正常顯示
- 整個操作過程沒有 CSP 違規、沒有 console error（未登入時 /ui/api/me 的 401 除外）
- masked 帳號的 DOM 中不出現任何真實檔名或路徑
- 頁面上沒有任何寫入操作的按鈕或表單（登入、登出除外）

需要 `playwright` 套件與 Chromium（`uv run playwright install chromium`）；沒有時整個模組略過。
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

sync_api = pytest.importorskip("playwright.sync_api", reason="未安裝 playwright")

PW = "e2e-password-1"
# 真實名稱：masked 帳號的畫面中一個都不能出現
SECRET_NAMES = ["機密專案", "薪資-王小明-2026.xlsx", "Q3-merger-plan.pdf", "客戶名單", "notes-alpha.txt",
                "z-cache", "z-new.txt"]
# 允許出現的按鈕文字（全部是瀏覽或登入相關，沒有寫入操作）
ALLOWED_BUTTONS = re.compile(r"^(登入|登入中…|登出|開啟選單|關閉選單|條件\d*|搜尋|清除條件|載入更多|載入中…|重試|複製|已複製)$")
STALE_NAME = "old-report-2000.pdf"  # t2 中唯一超過 365 天未修改的檔案
SUSPICIOUS_DELETES = 8  # t2 第二次掃描刪除 8 / 10 項，超過預設門檻 30%
PAGES = ["browse", "browse?view=map", "browse?path=機密專案", "search?run=1&sort=size&order=desc", "dups", "changes?days=30&first=1", "stats",
         "plans", "plan?id=1", "plan?id=2", "plan?id=3"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _cli(cfg: Path, *args: str, stdin: str | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("FILEATLAS_")}
    r = subprocess.run([sys.executable, "-c", "from fileatlas.cli import app; app()", "-c", str(cfg), *args],
                       input=stdin, capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def _http(method: str, url: str, body: dict | None = None, key: str | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, {}


@pytest.fixture(scope="module")
def browser() -> Iterator[object]:
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as exc:  # noqa: BLE001 — 沒裝瀏覽器
            pytest.skip(f"無法啟動 Chromium：{exc}")
        yield b
        b.close()


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    tmp = tmp_path_factory.mktemp("e2e")
    root = tmp / "root"
    (root / "機密專案" / "客戶名單").mkdir(parents=True)
    (root / "機密專案" / "薪資-王小明-2026.xlsx").write_bytes(b"x" * 2048)
    (root / "機密專案" / "Q3-merger-plan.pdf").write_bytes(b"%PDF-1.4\n" + b"y" * 4000)
    (root / "機密專案" / "客戶名單" / "notes-alpha.txt").write_bytes(b"hello\n")
    (root / "機密專案" / "客戶名單" / "copy.txt").write_bytes(b"hello\n")  # 與 notes-alpha 重複
    (root / ".env").write_bytes(b"TOKEN=abc\n")
    (root / "z-cache").mkdir()  # 永久刪除的 Plan：一個操作、兩個檔案
    (root / "z-cache" / "a.log").write_bytes(b"log a")
    (root / "z-cache" / "b.log").write_bytes(b"log b!")
    (root / "z-empty").mkdir()
    (root / "z-keep").mkdir()  # 取代既有檔案的 Plan：同名、內容不同
    (root / "z-keep" / "db.bak").write_bytes(b"older backup")
    (root / "db.bak").write_bytes(b"newer backup!")
    (root / "z-old.txt").write_bytes(b"renamed later")
    # 第二個 target：一個久未修改的檔案，以及一次超過安全閥門檻、被擋下的刪除（suspicious run）
    arch = tmp / "archive"
    (arch / "batch").mkdir(parents=True)
    for i in range(SUSPICIOUS_DELETES):
        (arch / "batch" / f"part-{i}.bin").write_bytes(b"z" * (100 + i))
    (arch / STALE_NAME).write_bytes(b"o" * 5000)
    os.utime(arch / STALE_NAME, (946684800, 946684800))  # 2000-01-01
    db = f"sqlite:///{(tmp / 'atlas.db').as_posix()}"
    cfg = tmp / "fa.yaml"
    cfg.write_text(f"database_url: {db}\ntargets:\n  - name: t\n    root: {root.as_posix()}\n    max_mode: full\n"
                   f"    max_remove: permanent\n    allow_permanent_remove: true\n    replaceable:\n      - ext: [bak]\n"
                   f"  - name: t2\n    root: {arch.as_posix()}\n    max_mode: full\n", encoding="utf-8")
    _cli(cfg, "db", "migrate")
    _cli(cfg, "scan", "t")
    (root / "z-old.txt").rename(root / "z-new.txt")
    _cli(cfg, "scan", "t")
    _cli(cfg, "scan", "t2")
    for i in range(SUSPICIOUS_DELETES):
        (arch / "batch" / f"part-{i}.bin").unlink()
    _cli(cfg, "scan", "t2")
    _cli(cfg, "user", "add", "clear", "--password-stdin", stdin=PW + "\n")
    _cli(cfg, "user", "add", "masked", "--display", "masked", "--password-stdin", stdin=PW + "\n")
    key = _cli(cfg, "apikey", "create", "--name", "agent", "--mode", "full").strip().splitlines()[-1].strip()
    deleter = _cli(cfg, "apikey", "create", "--name", "deleter", "--mode", "full", "--remove", "permanent"
                   ).strip().splitlines()[-1].strip()

    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("FILEATLAS_")}
    log = (tmp / "serve.log").open("wb")
    proc = subprocess.Popen(
        [sys.executable, "-c", "from fileatlas.cli import app; app()", "-c", str(cfg), "serve", "--only", "api",
         "--port", str(port)], stdout=log, stderr=subprocess.STDOUT, env=env,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 30
        while True:
            try:
                if _http("GET", f"{base}/healthz")[0] == 200:
                    break
            except OSError:
                pass
            assert proc.poll() is None, (tmp / "serve.log").read_text(encoding="utf-8")
            assert time.monotonic() < deadline, "serve 沒有在 30 秒內啟動"
            time.sleep(0.2)
        status, plan = _http("POST", f"{base}/targets/t/plans", key=key, body={
            "title": "整理機密專案", "rationale": "把薪資-王小明-2026.xlsx 移入客戶名單",
            "ops": [{"op": "move", "source": "機密專案/薪資-王小明-2026.xlsx", "dest_dir": "機密專案/客戶名單"},
                    {"op": "remove", "source": "機密專案/Q3-merger-plan.pdf"}],
        })
        assert status == 201 and plan["plan_id"] == 1, plan
        status, plan = _http("POST", f"{base}/targets/t/plans", key=deleter, body={
            "title": "清掉快取", "ops": [{"op": "remove", "source": "z-cache", "permanent": True}]})
        assert status == 201 and plan["plan_id"] == 2, plan
        status, plan = _http("POST", f"{base}/targets/t/plans", key=key, body={
            "title": "更新備份", "ops": [{"op": "move", "source": "db.bak", "dest_dir": "z-keep", "replace": True}]})
        assert status == 201 and plan["plan_id"] == 3, plan
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


class Session:
    def __init__(self, browser: object, base: str, user: str) -> None:
        self.base = base
        self.ctx = browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-TW")
        self.page = self.ctx.new_page()
        self.problems: list[str] = []
        self.page.on("console", self._console)
        self.page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        self.page.goto(f"{base}/ui/")
        self.page.fill("#username", user)
        self.page.fill("#password", PW)
        self.page.click("button[type=submit]")
        self.page.wait_for_selector(".topbar")

    def _console(self, msg) -> None:  # noqa: ANN001
        text = msg.text
        if msg.type == "error" and "401" in text and msg.location.get("url", "").endswith("/ui/api/me"):
            return  # 未登入時探測 session 的 401 是預期的
        if msg.type == "error" or "Content Security Policy" in text or "Refused to" in text:
            self.problems.append(f"{msg.type}: {text} @ {msg.location.get('url')}")

    def goto(self, route: str) -> None:
        """開啟頁面並等資料載入完（骨架畫面消失）。先清掉上一頁，否則載入慢時下面的等待會被上一頁滿足。"""
        self.page.goto("about:blank")
        self.page.goto(f"{self.base}/ui/#/{route}")
        self.page.wait_for_selector(".page h1, .page .crumbs")
        self.page.wait_for_selector(".page [aria-busy=true]", state="detached")
        self.page.wait_for_load_state("networkidle")

    def visit(self, route: str) -> None:
        self.goto(route)
        assert not self.page.query_selector(".page [role=alert]"), f"{route}: {self.page.inner_text('.page')}"

    def use_target(self, name: str) -> None:
        self.page.select_option("#target-select", name)
        self.page.wait_for_selector(".page [aria-busy=true]", state="detached")

    def close(self) -> None:
        self.ctx.close()


def test_all_pages_render_without_csp_or_console_errors(browser, server):
    s = Session(browser, server, "clear")
    try:
        for route in PAGES:
            s.visit(route)
        s.visit("browse?path=機密專案")
        s.page.click("text=薪資-王小明-2026.xlsx")
        s.page.wait_for_selector("h1:has-text('薪資-王小明')")
        assert "薪資-王小明-2026.xlsx" in s.page.inner_text("h1")
        s.visit("plan?id=1")
        assert "fileatlas plan approve 1" in s.page.inner_text(".page")
        assert "移除（入隔離區）" in s.page.inner_text(".page")
        s.visit("search")
        s.page.fill("#q-name_contains", "merger")
        s.page.click("form[role=search] button[type=submit]")
        s.page.wait_for_selector("text=共 1 筆")
        assert "Q3-merger-plan.pdf" in s.page.inner_text(".page")
        assert s.problems == []
    finally:
        s.close()


def test_permanent_delete_is_never_presented_as_quarantine(browser, server):
    """永久刪除無法復原：管理者核准前看的就是這一頁，不能寫成「移入隔離區、不會直接刪除」。"""
    s = Session(browser, server, "clear")
    try:
        s.visit("plan?id=2")
        text = s.page.inner_text(".page")
        assert "隔離區" not in text.replace("不經過隔離區", "")
        assert "永久刪除 2 個檔案" in text and "無法復原" in text  # 檔案數，不是操作數
        assert "DELETE 2" in text and "無（直接刪除）" in text
        assert "自訂權限" in text and "custom" not in text
        s.visit("plans")
        row = s.page.inner_text("tr:has-text('清掉快取')")
        assert "永久刪除（無法復原） 1" in row and "隔離區" not in row
        assert "移除（入隔離區） 1" in s.page.inner_text("tr:has-text('整理機密專案')")
        assert s.problems == []
    finally:
        s.close()


def test_replacing_an_existing_file_is_announced(browser, server):
    """搬移看起來無害，但帶 replace 時目的地的舊檔會被移走：核准前要看得到。"""
    s = Session(browser, server, "clear")
    try:
        s.visit("plan?id=3")
        assert "取代既有檔案" in s.page.inner_text("tr:has-text('z-keep/db.bak')")
        assert "目的地的舊檔會移入隔離區" in s.page.inner_text(".alert-danger")
        s.visit("plans")
        assert "取代既有檔案 1" in s.page.inner_text("tr:has-text('更新備份')")
        assert "取代" not in s.page.inner_text("tr:has-text('整理機密專案')")
    finally:
        s.close()


@pytest.mark.parametrize("route", ["plan?id=1", "plan?id=2", "plan?id=3"])
def test_the_removal_warning_comes_before_the_approve_command(browser, server, route):
    s = Session(browser, server, "clear")
    try:
        s.page.set_viewport_size({"width": 390, "height": 844})
        s.visit(route)
        warning = s.page.locator(".alert-danger").first.bounding_box()
        assert warning["y"] + warning["height"] <= 844, "手機上不用捲動就要看得到警告"
        cmds = s.page.locator(".cmd").all_inner_texts()
        assert "plan show" in cmds[0] and "plan approve" in cmds[1]
        assert warning["y"] < s.page.locator(".cmd").first.bounding_box()["y"]
    finally:
        s.close()


@pytest.mark.parametrize("width", [390, 1000, 1280])
def test_commands_are_fully_visible(browser, server, width):
    """核准與拒絕的指令只差最後幾個字，被截掉就分不出複製的是哪一個。"""
    s = Session(browser, server, "clear")
    try:
        s.page.set_viewport_size({"width": width, "height": 844})
        s.visit("plan?id=1")
        cut = s.page.eval_on_selector_all(".cmd code", "els => els.map(e => e.scrollWidth - e.clientWidth)")
        assert len(cut) == 3 and max(cut) <= 0, cut
    finally:
        s.close()


def test_changes_hide_the_first_scan_and_filter_by_type(browser, server):
    s = Session(browser, server, "clear")
    try:
        s.visit("changes?days=30")
        text = s.page.inner_text(".page")
        assert "已隱藏首次掃描建立的" in text and "notes-alpha.txt" not in text
        assert "改名" in s.page.inner_text("tr:has-text('z-new.txt')")  # 同資料夾內的搬移
        s.page.click("#first-scan")
        s.page.wait_for_selector("text=notes-alpha.txt")
        s.page.click("#type-moved")
        s.page.wait_for_function("() => !document.body.innerText.includes('notes-alpha.txt')")
        s.page.wait_for_selector("tr:has-text('z-new.txt')")
        assert "新增" in s.page.inner_text("nav[aria-label=依類型篩選]")  # 其他類型的數量還在
        s.page.wait_for_function("() => document.activeElement.id === 'type-moved'")  # 換條件不會弄丟鍵盤焦點
        assert s.problems == []
    finally:
        s.close()


def test_mobile_menu_keeps_the_keyboard_focus(browser, server):
    s = Session(browser, server, "clear")
    active = "document.activeElement.closest('#sidebar') ? 'menu' : document.activeElement.tagName + ':' + (document.activeElement.getAttribute('aria-label') || document.activeElement.innerText)"
    try:
        s.page.set_viewport_size({"width": 390, "height": 844})
        s.visit("stats")
        s.page.focus(".menu-btn")
        s.page.keyboard.press("Enter")
        s.page.wait_for_function("() => document.activeElement.innerText === '瀏覽'")
        for key in ["Tab"] * 12 + ["Shift+Tab"] * 12:
            s.page.keyboard.press(key)
            assert s.page.evaluate(active) == "menu"
        s.page.keyboard.press("Escape")
        s.page.wait_for_function("() => document.activeElement.classList.contains('menu-btn')")
        assert "open" not in s.page.get_attribute("#sidebar", "class")
        s.page.keyboard.press("Enter")
        s.page.focus(".nav a:has-text('Plan')")
        s.page.keyboard.press("Enter")
        s.page.wait_for_function("() => document.activeElement.tagName === 'H1'")
        assert s.page.evaluate(active) == "H1:Plan"
    finally:
        s.close()


def test_errors_say_what_happened_and_what_to_do(browser, server):
    s = Session(browser, server, "clear")
    try:
        s.visit("dups")  # 頁面程式是用到才下載，先載入過才測得到資料的斷線
        s.visit("browse?path=z-empty")
        assert "回上一層" in s.page.inner_text(".page")
        for route, back in [("plan?id=999", "返回 Plan 列表"), ("plan?id=abc", "返回 Plan 列表"), ("file?id=99999", "回到瀏覽"),
                            ("browse?path=沒有這個資料夾", "回到最上層")]:
            s.goto(route)
            s.page.wait_for_selector(f".page .empty >> text={back}")  # 換頁前舊頁面還在，等這一頁的內容
            text = s.page.inner_text(".page")
            assert "找不到" in text and back in text and "重試" not in text, f"{route}: {text}"
        s.ctx.set_offline(True)
        s.page.click(".nav a:has-text('重複檔')")
        s.page.wait_for_selector("text=連不上 FileAtlas")
        assert "重試" in s.page.inner_text(".page")
        s.ctx.set_offline(False)
        s.ctx.clear_cookies()  # session 的 cookie 到期後瀏覽器就不再送出
        s.page.click(".nav a:has-text('變更歷史')")
        s.page.wait_for_selector("#username")
        assert s.page.inner_text(".alert-neutral") == "登入已逾時，請重新登入"
        assert not s.page.query_selector(".alert-danger")
    finally:
        s.close()


def test_old_m8_bookmarks_still_work(browser, server):
    s = Session(browser, server, "clear")
    try:
        s.visit("changes?days=1")
        assert s.page.input_value("#days") == "1"
        s.visit("plans?status=pending_approval")
        assert s.page.input_value("#plan-status") == "pending_approval"
        assert "整理機密專案" in s.page.inner_text(".page")
        assert s.problems == []
    finally:
        s.close()


@pytest.mark.parametrize("route", ["file?id=2", "plan?id=1"])
def test_switching_target_on_a_detail_page_does_not_look_up_the_old_id(browser, server, route):
    # 編號只在原本的 target 有效；先換 target 才換頁，會拿舊編號去問新 target
    s = Session(browser, server, "clear")
    s.use_target("t")
    s.visit(route)
    asked: list[str] = []
    s.page.on("request", lambda r: asked.append(r.url.split("/ui/api", 1)[-1]))
    s.page.select_option("#target-select", "t2")
    s.page.wait_for_url("**/#/browse")
    s.page.wait_for_selector(f"text={STALE_NAME}")
    s.page.wait_for_load_state("networkidle")
    api = [u for u in asked if u.startswith("/targets/")]
    assert api and all(u.startswith("/targets/t2/") for u in api), api  # 也不會多載入一次舊 target 的瀏覽頁
    assert not [u for u in api if "/file" in u or "/plans" in u], api
    assert s.problems == []
    s.close()


def test_masked_dom_has_no_real_names(browser, server):
    s = Session(browser, server, "masked")
    try:
        assert s.page.is_visible(".badge-masked")
        for route in [p for p in PAGES if "path=" not in p] + ["file?id=3"]:
            s.goto(route)
            if route.startswith(("search", "browse", "dups")):
                # 結果列可能在 skeleton 消失後才渲染，先等假名出現再檢查；同時取得內容，檢查的才是同一個畫面
                html = s.page.wait_for_function(
                    r"() => { const h = document.documentElement.outerHTML; return /[df]_[A-Z0-9]{6,}/.test(h) && h }",
                    timeout=10_000).json_value()
            else:
                html = s.page.content()
            leaked = [n for n in SECRET_NAMES if n in html]
            assert not leaked, f"{route} 出現真實名稱：{leaked}"
            if route.startswith(("search", "browse", "dups")):
                assert re.search(r"[df]_[A-Z0-9]{6,}", html), f"{route} 沒有顯示假名（頁面可能沒載入完）"
        s.visit("search")
        assert s.page.is_disabled("#q-name_contains")
        s.page.click("text=條件")
        assert s.page.is_disabled("#q-text")
        sorts = s.page.eval_on_selector_all("#q-sort option", "els => els.map(e => e.value)")
        assert "name" not in sorts and "path" not in sorts
        assert s.problems == []
    finally:
        s.close()


def test_size_map_keeps_its_view_and_only_navigates(browser, server):
    """容量圖只是換一種方式看同一層：切換、往下、返回都留在同一個位置，方塊也真的畫得出來。"""
    s = Session(browser, server, "clear")
    try:
        s.visit("browse")
        s.page.click("#view-map")
        s.page.wait_for_selector(".tile")
        assert s.page.get_attribute("#view-map", "aria-current") == "true"
        size = s.page.eval_on_selector(".size-map-box", "b => [b.clientWidth, b.clientHeight]")
        area = s.page.eval_on_selector_all(".tile", "els => els.reduce((n, e) => n + e.offsetWidth * e.offsetHeight, 0)")
        assert area == pytest.approx(size[0] * size[1], rel=0.03)  # 方塊填滿整個區域
        s.page.click(".tile.dir[aria-label^='機密專案/']")
        s.page.wait_for_selector("h1:has-text('機密專案')")
        s.page.wait_for_selector(".tile")
        assert "view=map" in s.page.url
        s.page.click(".crumbs a >> nth=0")
        s.page.wait_for_selector(".tile.dir[aria-label^='機密專案/']")
        s.page.click("#view-list")
        s.page.wait_for_selector(".size-map", state="detached")
        assert "view=map" not in s.page.url
        s.page.set_viewport_size({"width": 390, "height": 844})
        s.visit("browse?view=map")
        assert s.page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "手機寬度不能左右捲動"
        assert s.problems == []
    finally:
        s.close()


def test_no_write_controls_on_any_page(browser, server):
    s = Session(browser, server, "clear")
    try:
        for route in PAGES + ["file?id=3"]:
            s.goto(route)
            labels = s.page.eval_on_selector_all(
                "button", "els => els.map(e => (e.getAttribute('aria-label') || e.innerText).trim())")
            bad = [x for x in labels if not ALLOWED_BUTTONS.match(re.sub(r"^複製指令：.*$", "複製", x))]
            assert not bad, f"{route} 有不在允許清單的按鈕：{bad}"
            # 唯一的表單是搜尋（GET，只改網址）；不得有 POST 表單或檔案上傳欄位
            forms = s.page.eval_on_selector_all("form", "els => els.map(e => e.getAttribute('role'))")
            assert all(f == "search" for f in forms), f"{route} 有非搜尋的表單：{forms}"
            assert not s.page.query_selector("input[type=file]")
            assert not s.page.query_selector("[contenteditable=true]")
    finally:
        s.close()


def test_suspicious_run_guides_to_cli_and_stale_files_are_listed(browser, server):
    """被安全閥擋下的刪除只能在 CLI 核准：網頁要指出是哪一筆 run 並給出指令，但不能有核准按鈕。"""
    s = Session(browser, server, "clear")
    try:
        s.visit("stats")
        assert "待人工確認" not in s.page.inner_text(".page"), "t 沒有 suspicious run，不應出現指令區塊"

        s.use_target("t2")
        s.visit("stats")
        card = s.page.inner_text("section[aria-labelledby=h-suspicious]")
        run_id = re.search(r"掃描 #(\d+) 待人工確認", card).group(1)
        # 指令必須針對這筆 run（approve 只接受最新一筆 suspicious run）
        for verb in ["show", "approve", "reject"]:
            assert f"fileatlas runs {verb} {run_id}" in card
        assert f"發現 {SUSPICIOUS_DELETES} 項刪除" in card
        runs = s.page.inner_text("section[aria-labelledby=h-runs]")
        assert f"#{run_id}" in runs and f"待確認刪除 {SUSPICIOUS_DELETES}" in runs
        labels = s.page.eval_on_selector_all(
            "button", "els => els.map(e => (e.getAttribute('aria-label') || e.innerText).trim())")
        assert not [x for x in labels if not ALLOWED_BUTTONS.match(re.sub(r"^複製指令：.*$", "複製", x))]

        stale = s.page.inner_text("section[aria-labelledby=h-stale]")
        assert STALE_NAME in stale and "2000-01-01" in stale
        assert "part-0.bin" not in stale, "剛建立的檔案不算久未修改"
        assert s.problems == []
    finally:
        s.close()


def test_masked_stale_and_suspicious_cards_use_pseudonyms(browser, server):
    s = Session(browser, server, "masked")
    try:
        s.use_target("t2")
        s.visit("stats")
        html = s.page.content()
        assert STALE_NAME not in html
        stale = s.page.inner_text("section[aria-labelledby=h-stale]")
        assert re.search(r"f_[A-Z0-9]{6,}", stale), "久未修改卡片應顯示假名"
        assert "fileatlas runs approve" in s.page.inner_text("section[aria-labelledby=h-suspicious]")
        assert s.problems == []
    finally:
        s.close()


def test_language_can_be_switched_and_is_remembered(browser, server):
    """文字在執行時載入（D49）：CSP 擋下編譯、漏載檔案或前後端語言不一致時，只有真的瀏覽器看得出來。"""
    ctx = browser.new_context(locale="ja-JP")
    page = ctx.new_page()
    problems: list[str] = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on("console", lambda m: problems.append(m.text) if "Content Security Policy" in m.text or "intlify" in m.text else None)
    try:
        page.goto(f"{server}/ui/")
        page.wait_for_selector("#username")
        assert page.get_attribute("html", "lang") == "ja"  # 沒選過：依瀏覽器
        page.select_option("#language", "en")
        page.wait_for_selector("h1:has-text('Sign in')")
        page.fill("#username", "clear")
        page.fill("#password", "wrong-password")
        page.click("button[type=submit]")
        assert not re.search(r"[\u3400-\u9fff]", page.inner_text("[role=alert]"))  # 後端的訊息也換了語言
        page.fill("#password", PW)
        page.click("button[type=submit]")
        page.wait_for_selector(".topbar")
        page.reload()
        page.wait_for_selector(".topbar")
        assert page.get_attribute("html", "lang") == "en"
        for route in ("browse", "search", "dups", "changes?days=0", "stats", "plans"):
            page.goto(f"{server}/ui/#/{route}")
            page.wait_for_selector(".page h1, .page .crumbs")
            page.wait_for_selector(".page [aria-busy=true]", state="detached")
            body = page.inner_text("body")
            assert not re.search(r"\b(common|ui|app|server)\.\w+\.\w+", body), route  # 找不到文字時會顯示 key
            page.set_viewport_size({"width": 390, "height": 844})  # 英文較長，手機寬度最容易被撐開
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), route
            page.set_viewport_size({"width": 1280, "height": 900})
        assert problems == []
    finally:
        ctx.close()
