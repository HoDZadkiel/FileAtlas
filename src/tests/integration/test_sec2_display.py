"""CLI 清單中的外來文字（檔名、agent 送來的參數與錯誤訊息）：換行後的每一行都要看得出是接續的內容。

終端機自己折行時，下一行從最左邊開始：名稱只要用空白補到行尾，後面的文字就會像 FileAtlas 自己印的一筆紀錄。
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from fileatlas.cli import _describe_op, _Refused
from fileatlas.services.auth import create_key
from fileatlas.store.models import ApiKey, AuditLog, Plan, PlanOp, QuarantineItem, ScanError, ScanRun, utcnow
from tests.integration.test_executor import ws  # noqa: F401 — fixture
from tests.integration.test_executor_safety import cli  # noqa: F401 — fixture

PAD = " " * 90
COLUMNS = 100


def rows(text: str, start: str) -> list[str]:
    """每一筆的第一行。其他行都必須有「│」，而且沒有任何一行會被終端機再折一次。"""
    lines = [ln for ln in text.splitlines() if ln]
    assert all(len(ln.expandtabs(8)) < COLUMNS for ln in lines), text
    first = [ln for ln in lines if not ln.startswith("  │ ")]
    assert all(re.match(start, ln) for ln in first), text
    assert any("FAKE" in ln for ln in lines) or "FAKE" in "".join(lines).replace("  │ ", "")
    return first


@pytest.fixture
def show(cli, monkeypatch):  # noqa: F811
    monkeypatch.setenv("COLUMNS", str(COLUMNS))
    atlas, _, plan, ex, run = cli

    def output(*args: str, code: int = 0, **kw) -> str:
        r = run(*args, **kw)
        assert r.exit_code == code, r.output
        return r.stdout

    return atlas, plan, ex, output


def test_audit_list_marks_continued_rows(show):
    atlas, _, _, output = show
    fake = "x" + PAD + "2026-12-31 08:19:02\tFAKE\tplan.approve"
    with atlas.sf() as s:
        s.query(AuditLog).delete()
        s.add(AuditLog(interface="mcp-http", tool="get_tree", caller=fake[:100], params={"target": fake, "q": "A / B  C"},
                       duration_ms=1, status="not_found", error=f"找不到 target：{fake}"))
        s.commit()
    assert len(rows(output("audit", "list"), r"\d{4}-")) == 1
    text = output("audit", "list", "--params")
    assert [ln[:5] for ln in rows(text, r"\d{4}-|    \{")][-1] == "    {" and len(rows(text, r"\d{4}-|    \{")) == 2
    assert "A / B  C" in text.replace("\n  │ ", "")  # 參數在引號內，空白看得出來，不必寫成代碼


def test_audit_list_keeps_tab_separated_columns(show):
    """一般的紀錄仍以定位字元分欄，一筆一行。"""
    atlas, _, _, output = show
    with atlas.sf() as s:
        s.query(AuditLog).delete()
        s.add(AuditLog(interface="mcp-http", tool="get_tree", params={}, duration_ms=1, status="ok", result_count=5))
        s.commit()
    [line] = output("audit", "list").splitlines()
    assert line.split("\t")[1:] == ["mcp-http", "-", "-", "get_tree", "ok", "5 筆"]


def test_redirected_audit_list_keeps_one_record_per_line(show, monkeypatch):
    """導向檔案或管線的清單可能由其他程式逐行讀取，不能依預設的 80 欄折開。"""
    atlas, _, _, output = show
    monkeypatch.delenv("COLUMNS")
    with atlas.sf() as s:
        s.query(AuditLog).delete()
        s.add(AuditLog(interface="rest", tool="get_tree", params={}, duration_ms=1, status="error", error="x" * 150 + "\nFAKE"))
        s.commit()
    [line] = output("audit", "list").splitlines()
    assert line.split("\t")[5:] == ["error", "x" * 150 + "<U+000A>FAKE"]


def test_refusal_message_is_wrapped_only_for_a_given_width(monkeypatch, capsys):
    """錯誤訊息導向服務紀錄時維持一行；在有寬度的終端機上，接續的行要標示。"""
    name = "x" * 150
    monkeypatch.setenv("COLUMNS", str(COLUMNS))
    _Refused(f"找不到 {name}")
    wrapped = [re.sub(r"\x1b\[\d*m", "", row) for row in capsys.readouterr().err.splitlines()]
    assert len(wrapped) == 2 and wrapped[1].startswith("  │ x")
    monkeypatch.delenv("COLUMNS")
    _Refused(f"找不到 {name}")
    [line] = capsys.readouterr().err.splitlines()
    assert name in line


def test_runs_show_marks_continued_rows(show):
    atlas, _, _, output = show
    with atlas.sf() as s:
        run = s.scalar(select(ScanRun))
        run.notes = f"一{PAD}  [FAKE] 說明"
        s.add(ScanError(run_id=run.id, rel_path=f"a{PAD}  [FAKE] b", error_type="os", message=f"讀不到{PAD}FAKE"))
        s.commit()
        run_id = run.id
    first = rows(output("runs", "show", str(run_id)), r"run |檔案系統|錯誤（|  \[os\]|  一")
    assert sum(ln.startswith("  [") for ln in first) == 1


def test_oplog_and_quarantine_lists_mark_continued_rows(show):
    atlas, plan, ex, output = show
    pid = plan([{"op": "remove", "source": "inbox/a.txt"}])
    assert ex.execute(pid) == "succeeded"
    name = f"a{PAD}{PAD}#12 [已到期] t：FAKE.txt"
    with atlas.sf() as s:
        s.execute(update(PlanOp).values(src_rel_path=name, error=f"錯誤{PAD}FAKE"))
        s.execute(update(QuarantineItem).values(original_rel_path=name, expires_at=utcnow() - timedelta(days=1)))
        s.commit()
    assert len(rows(output("oplog"), r"\d{4}-")) == 1
    assert len(rows(output("quarantine", "list"), r"#\d+ \[已到期\]")) == 1


def test_purge_screen_shows_the_kind_and_marks_continued_rows(show):
    """這是真正刪除之前的最後一個畫面：名稱不能在下面加上「不會刪除」之類的說明。"""
    atlas, plan, ex, output = show
    pid = plan([{"op": "remove", "source": "inbox/sub"}])
    assert ex.execute(pid) == "succeeded"
    with atlas.sf() as s:
        s.execute(update(QuarantineItem).values(original_rel_path=f"a{PAD}說明：FAKE，不會刪除檔案"))
        s.commit()
        item = s.scalar(select(QuarantineItem.id))
    text = output("quarantine", "purge", str(item), code=1, input="取消\n").split("要刪除，請輸入")[0]
    first = rows(text, r"【|會永久刪除|  +\S+ (B|KiB)  資料夾｜")
    assert len(first) == 3 and "說明" not in "".join(first)


def test_api_key_scope_is_marked_and_each_name_is_neutralised(show):
    atlas, _, _, output = show
    with atlas.sf() as s:
        create_key(s, "k2", ["t"], "observe", "clear", False)
        s.execute(update(ApiKey).where(ApiKey.name == "k2").values(scope={"t": [f"a\x1b[2J{PAD}agent\tFAKE", "合約 "]}))
        s.commit()
    for text in (output("apikey", "list"), output("apikey", "edit", "k2", "--display", "clear")):
        assert "\x1b" not in text and "合約<U+0020>" in text.replace("\n  │ ", "")
        assert "k2" in "".join(rows(text, r"agent|k2"))


def test_a_blank_at_the_edge_of_a_name_is_shown_in_an_operation(show):
    """名稱要各自處理再組成一句：接上箭頭之後，名稱結尾的空白就不在結尾了。"""
    op = PlanOp(op="move", src_rel_path="a.pdf\u3000", dst_rel_path=" Reports/a.pdf")
    assert _describe_op(op) == "a.pdf<U+3000> → <U+0020>Reports/a.pdf"


def test_plan_screen_keeps_ordinary_prose(show):
    """說明的縮排與「A / B」不是要核准的名稱，照原樣顯示。"""
    atlas, plan, _, output = show
    pid = plan([{"op": "mkdir", "dest_dir": "", "name": "new"}], approve=False)
    with atlas.sf() as s:
        s.execute(update(Plan).values(title="照片 / 影片", rationale="步驟：\n  - 甲  乙"))
        s.commit()
    text = output("plan", "show", str(pid))
    assert "照片 / 影片" in text and "  │   - 甲  乙" in text
