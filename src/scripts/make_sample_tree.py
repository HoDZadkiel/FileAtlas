"""產生測試用的假資料夾結構（圖片、影音、文件、重複檔、敏感檔、特殊檔名）。

用法（在專案根目錄）：
    uv run python src/scripts/make_sample_tree.py             # 輸出到 src/examples/sample-tree
    uv run python src/scripts/make_sample_tree.py D:/tmp/atlas --seed 7 --force

同一個 seed 會產生內容完全相同的檔案（含 mtime），方便比對掃描結果。
影音檔只有正確的檔頭（讓 mime 偵測得到），內容是亂數，播放器打不開。
"""

from __future__ import annotations

import argparse
import io
import os
import random
import shutil
import struct
import sys
import wave
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from PIL import Image
from pypdf import PdfWriter

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "examples" / "sample-tree"  # src/examples/sample-tree
MARKER = ".fileatlas-sample"  # 只允許覆寫有這個標記的目錄，避免 --force 誤刪真實資料

PLACES = ["台北", "京都", "Lisbon", "Reykjavík", "花蓮"]
PEOPLE = ["王小明", "Alice Chen", "佐藤 花子", "Bob"]


class Gen:
    def __init__(self, root: Path, seed: int) -> None:
        self.root = root
        self.rnd = random.Random(seed)
        self.base = datetime(2024, 1, 1, tzinfo=UTC)
        self.count = 0

    # ── 共用 ─────────────────────────────────────────────
    def when(self) -> datetime:
        return self.base + timedelta(days=self.rnd.randint(0, 900), seconds=self.rnd.randint(0, 86399))

    def noise(self, n: int) -> bytes:
        return self.rnd.randbytes(n)

    def write(self, rel: str, data: bytes, when: datetime | None = None) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        t = (when or self.when()).timestamp()
        os.utime(p, (t, t))
        self.count += 1
        return p

    # ── 圖片（真的可開，帶 EXIF 拍攝時間）─────────────────
    def image(self, rel: str, fmt: str = "JPEG", size: tuple[int, int] | None = None) -> bytes:
        w, h = size or self.rnd.choice([(640, 480), (1024, 768), (800, 1200), (320, 320)])
        img = Image.new("RGB", (w, h), tuple(self.rnd.randrange(256) for _ in range(3)))
        # 加幾塊色塊讓每張圖內容不同
        for _ in range(6):
            x, y = self.rnd.randrange(w), self.rnd.randrange(h)
            box = Image.new("RGB", (max(1, w // 5), max(1, h // 5)), tuple(self.rnd.randrange(256) for _ in range(3)))
            img.paste(box, (x, y))
        taken = self.when()
        buf = io.BytesIO()
        if fmt == "JPEG":
            exif = Image.Exif()
            exif[0x0110] = self.rnd.choice(["FakeCam X100", "Pixel 9", "iPhone 16"])  # Model
            exif.get_ifd(0x8769)[0x9003] = taken.strftime("%Y:%m:%d %H:%M:%S")  # DateTimeOriginal
            img.save(buf, "JPEG", quality=70, exif=exif)
        else:
            img.save(buf, fmt)
        data = buf.getvalue()
        self.write(rel, data, taken + timedelta(minutes=5))
        return data

    # ── 影音（只有檔頭正確）──────────────────────────────
    def mp4(self, rel: str, kib: int) -> None:
        ftyp = struct.pack(">I4s4sI", 24, b"ftyp", b"isom", 512) + b"isomavc1"
        mdat = struct.pack(">I4s", 8 + kib * 1024, b"mdat") + self.noise(kib * 1024)
        self.write(rel, ftyp + mdat)

    def mov(self, rel: str, kib: int) -> None:
        ftyp = struct.pack(">I4s4sI", 20, b"ftyp", b"qt  ", 0) + b"qt  "
        self.write(rel, ftyp + struct.pack(">I4s", 8 + kib * 1024, b"mdat") + self.noise(kib * 1024))

    def mkv(self, rel: str, kib: int) -> None:
        ebml = bytes.fromhex("1A45DFA3 9F 4286 81 01 42F7 81 01 42F2 81 04 42F3 81 08 4282 88") + b"matroska"
        self.write(rel, ebml + bytes.fromhex("4287 81 04 4285 81 02") + self.noise(kib * 1024))

    def mp3(self, rel: str, kib: int) -> None:
        id3 = b"ID3\x03\x00\x00" + bytes([0, 0, 0, 0])
        frame = b"\xff\xfb\x90\x64"  # MPEG-1 Layer III 128kbps 44.1kHz
        self.write(rel, id3 + frame + self.noise(kib * 1024))

    def flac(self, rel: str, kib: int) -> None:
        self.write(rel, b"fLaC" + self.noise(kib * 1024))

    def wav(self, rel: str, seconds: float) -> None:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:  # 真的可播放：8 kHz 單聲道雜訊
            w.setnchannels(1)
            w.setsampwidth(1)
            w.setframerate(8000)
            w.writeframes(self.noise(int(8000 * seconds)))
        self.write(rel, buf.getvalue())

    # ── 文件 ─────────────────────────────────────────────
    def pdf(self, rel: str, title: str, author: str, pages: int) -> None:
        wr = PdfWriter()
        for _ in range(pages):
            wr.add_blank_page(width=595, height=842)
        wr.add_metadata({"/Title": title, "/Author": author})
        buf = io.BytesIO()
        wr.write(buf)
        self.write(rel, buf.getvalue())

    def ooxml(self, rel: str, title: str, author: str) -> None:
        kind = {"docx": "word", "xlsx": "xl", "pptx": "ppt"}[rel.rsplit(".", 1)[1]]
        main = {"word": "document.xml", "xl": "workbook.xml", "ppt": "presentation.xml"}[kind]
        core = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"'
            ' xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/"'
            ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f"<dc:title>{title}</dc:title><dc:creator>{author}</dc:creator>"
            f'<dcterms:created xsi:type="dcterms:W3CDTF">{self.when():%Y-%m-%dT%H:%M:%SZ}</dcterms:created>'
            "</cp:coreProperties>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            def put(name: str, body: str) -> None:  # 固定時間戳，同 seed 產生相同 bytes
                zf.writestr(zipfile.ZipInfo(name, (2024, 1, 1, 0, 0, 0)), body, zipfile.ZIP_DEFLATED)

            put("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns='
                       '"http://schemas.openxmlformats.org/package/2006/content-types"/>')
            put("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns='
                       '"http://schemas.openxmlformats.org/package/2006/relationships"/>')
            put("docProps/core.xml", core)
            put(f"{kind}/{main}", "<root/>")
        self.write(rel, buf.getvalue())

    def text(self, rel: str, body: str, encoding: str = "utf-8") -> bytes:
        data = body.encode(encoding)
        self.write(rel, data)
        return data


def build(root: Path, seed: int) -> int:
    g = Gen(root, seed)
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text(f"seed={seed}\n", encoding="utf-8")

    # 照片：依年份 / 地點分層；混入未整理的「相機匯出」
    shots = []
    for year in (2024, 2025):
        for place in g.rnd.sample(PLACES, 3):
            for i in range(g.rnd.randint(2, 4)):
                shots.append(g.image(f"Photos/{year}/{place}/IMG_{g.rnd.randint(1000, 9999)}_{i}.jpg"))
    for i in range(5):
        g.image(f"Photos/未整理/DSC{i:05d}.JPG")
    g.image("Photos/未整理/screenshot 2025-03-01 午後.png", "PNG", (1280, 720))
    g.image("Photos/Wallpapers/gradient.webp", "WEBP", (1920, 1080))
    g.image("Photos/Wallpapers/icon.gif", "GIF", (64, 64))
    g.write("Photos/2024/@eaDir/SYNOFILE_THUMB_M.jpg", g.noise(512))  # 預設 exclude
    g.write("Photos/Thumbs.db", g.noise(256))

    # 影片 / 音樂
    g.mp4("Videos/2024/生日派對.mp4", 300)
    g.mp4("Videos/2025/trip_lisbon_01.mp4", 200)
    g.mov("Videos/2025/IMG_0042.MOV", 150)
    g.mkv("Videos/Movies/Big Fake Movie (2023).mkv", 400)
    for i, artist in enumerate(["周杰倫", "The Fakes", "坂本龍一"]):
        g.mp3(f"Music/{artist}/Album {i + 1}/{i + 1:02d} - Track.mp3", 80)
    g.flac("Music/The Fakes/Album 2/01 - Lossless.flac", 120)
    g.wav("Music/Voice Memos/memo 2025-05-02.wav", 1.5)

    # 文件
    g.pdf("Documents/Reports/2025 Q1 業績報告.pdf", "2025 Q1 業績報告", PEOPLE[0], 3)
    g.pdf("Documents/Reports/annual-review.pdf", "Annual Review", PEOPLE[1], 12)
    g.pdf("Documents/Scans/scan_0001.pdf", "", "", 1)
    g.ooxml("Documents/Office/會議紀錄.docx", "週會紀錄", PEOPLE[2])
    g.ooxml("Documents/Office/budget.xlsx", "Budget 2025", PEOPLE[3])
    g.ooxml("Documents/Office/deck.pptx", "產品簡報", PEOPLE[0])
    g.text("Documents/Notes/todo.md", "# TODO\n\n- 整理照片\n- 備份 NAS\n")
    g.text("Documents/Notes/舊筆記-big5.txt", "這是用 Big5 編碼的舊筆記。\n" * 20, "big5")
    g.text("Documents/Notes/readme.txt", "plain ascii notes\n" * 10)
    g.write("Documents/Notes/empty.txt", b"")

    # 重複檔：同一張照片 / 同一份 PDF 出現在備份資料夾
    for i, data in enumerate(shots[:3]):
        g.write(f"Backup/old-phone/photo_{i}.jpg", data)
        g.write(f"Backup/old-phone/photo_{i} (1).jpg", data)
    shutil.copyfile(root / "Documents/Reports/annual-review.pdf", root / "Backup/annual-review-copy.pdf")
    g.count += 1

    # 敏感檔：FileAtlas 只能記錄存在，不得擷取任何特徵；內容全是假的
    g.text("Projects/webapp/.env", "DB_PASSWORD=not-a-real-password\nAPI_KEY=fake-0000\n")
    g.text("Projects/webapp/server.key", "-----BEGIN FAKE KEY-----\nAAAA\n-----END FAKE KEY-----\n")
    g.text("Projects/webapp/app.py", "print('hello')\n")
    g.text("Home/.ssh/id_rsa", "-----BEGIN FAKE OPENSSH KEY-----\nAAAA\n-----END FAKE OPENSSH KEY-----\n")

    # 邊界情況：深層巢狀、空資料夾、怪檔名、無副檔名、副檔名與內容不符
    g.text("Archive/a/b/c/d/e/f/g/deep.txt", "deep\n")
    (root / "Archive/空資料夾").mkdir(parents=True, exist_ok=True)
    g.text("Archive/名稱 有 空格 & 符號 (1).txt", "x\n")
    g.text("Archive/emoji_📷_name.txt", "emoji\n")
    g.write("Archive/NO_EXTENSION", g.noise(2048))
    g.mp4("Archive/actually_video.jpg", 50)
    g.write("Archive/blob.bin", g.noise(64 * 1024))
    return g.count


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", nargs="?", type=Path, default=DEFAULT_OUT, help=f"輸出目錄（預設 {DEFAULT_OUT}）")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--force", action="store_true", help="輸出目錄已存在時先刪除（只限本腳本產生過的目錄）")
    args = ap.parse_args()
    out: Path = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        if not args.force:
            sys.exit(f"{out} 已存在且非空；加 --force 重新產生")
        if not (out / MARKER).exists():
            sys.exit(f"{out} 不是本腳本產生的目錄（缺少 {MARKER}），拒絕刪除")
        shutil.rmtree(out)
    n = build(out, args.seed)
    print(f"已在 {out} 產生 {n} 個檔案（seed={args.seed}）")


if __name__ == "__main__":
    main()
