"""量測掃描耗時（M12）：對一個資料夾跑首次掃描、無變更的增量掃描、全量掃描，印出耗時與每秒項目數。

索引寫到暫存資料夾的 SQLite（不會碰到正式的 DB）；掃描本身只讀，不會改動被量測的資料夾。

用法（在專案根目錄）：
    uv run python src/scripts/bench_scan.py /mnt/nas/photos
    uv run python src/scripts/bench_scan.py /mnt/nas/bench --generate 5000   # 先產生 5000 個小檔再量測
    uv run python src/scripts/bench_scan.py Z:/share --read-limit 20 --skip-full

--generate 只會寫入空的或不存在的資料夾，避免弄亂真實資料。
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

from sqlalchemy import func, select

from fileatlas.config import Settings, TargetConfig
from fileatlas.store.db import create_db_engine, session_factory, upgrade
from fileatlas.store.models import Entry, ScanRun
from fileatlas.store.targets import sync_targets
from fileatlas.surveyor.runner import ScanRunner

PER_DIR = 100
OLD_NS = 1_600_000_000 * 1_000_000_000  # 固定在過去，避免被當成剛修改而觸發重新檢查


def generate(root: Path, count: int) -> None:
    if root.exists() and any(root.iterdir()):
        sys.exit(f"{root} 不是空的，--generate 只寫入空資料夾")
    for i in range(count):
        path = root / f"d{i // PER_DIR:04d}" / f"f{i:06d}.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f"file {i}\n".encode() * 8)
        os.utime(path, ns=(OLD_NS, OLD_NS))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", type=Path, help="要量測的資料夾（例如掛載好的 NAS 共享）")
    ap.add_argument("--generate", type=int, metavar="N", help="先在空資料夾產生 N 個小檔")
    ap.add_argument("--read-limit", type=float, metavar="MIB_S", help="讀取節流（read_limit_mib_s）")
    ap.add_argument("--skip-full", action="store_true", help="不跑全量掃描（會重讀所有內容）")
    args = ap.parse_args()

    if args.generate:
        t0 = time.perf_counter()
        generate(args.root, args.generate)
        print(f"產生 {args.generate} 個檔案：{time.perf_counter() - t0:.1f} 秒")

    with tempfile.TemporaryDirectory(prefix="fileatlas-bench-") as tmp:
        url = f"sqlite:///{(Path(tmp) / 'bench.db').as_posix()}"
        upgrade(url)
        engine = create_db_engine(url)
        sf = session_factory(engine)
        settings = Settings(database_url=url, targets=[
            TargetConfig(name="bench", root=args.root, read_limit_mib_s=args.read_limit)])
        with sf() as s:
            sync_targets(s, settings)

        runs = [("首次掃描", False), ("增量（無變更）", False)] + ([] if args.skip_full else [("全量", True)])
        print(f"{'掃描':<14}{'狀態':<10}{'秒':>8}{'項目':>10}{'項目/秒':>10}  檔案系統")
        failed = False
        for label, full in runs:
            t0 = time.perf_counter()
            run_id = ScanRunner(sf, settings).run("bench", full=full)
            secs = time.perf_counter() - t0
            with sf() as s:
                run = s.get(ScanRun, run_id)
                n = s.scalar(select(func.count()).select_from(Entry).where(Entry.rel_path != ""))
                print(f"{label:<14}{run.status:<10}{secs:>8.2f}{n:>10}{n / secs if secs else 0:>10.0f}  "
                      f"{run.fs_type or '?'}{'（網路）' if run.fs_network else ''}")
                failed |= run.status != "succeeded"
                if run.notes:
                    print(f"  {run.notes}")
        engine.dispose()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
