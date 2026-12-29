"""測試用的真實格式文件（含內文）：docx / xlsx / pptx / 有文字的 PDF，以及舊版 Office（OLE）的摘要資訊。"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def docx(path: Path, *paragraphs: str) -> Path:
    body = "".join(f"<w:p><w:r><w:t>{_esc(p)}</w:t></w:r></w:p>" for p in paragraphs)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    return path


def xlsx(path: Path, *cells: str) -> Path:
    items = "".join(f"<si><t>{_esc(c)}</t></si>" for c in cells)
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{S}"/>')
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{S}">{items}</sst>')
    return path


def pptx(path: Path, *slides: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("ppt/presentation.xml", "<p:presentation xmlns:p='urn:p'/>")
        # 刻意讓 slide10 排在 slide2 之後，驗證依數字排序
        for i, text in enumerate(slides, start=1):
            n = 10 if i == len(slides) and i > 2 else i
            z.writestr(f"ppt/slides/slide{n}.xml",
                       f'<p:sld xmlns:p="urn:p" xmlns:a="{A}"><a:p><a:r><a:t>{_esc(text)}</a:t></a:r></a:p></p:sld>')
    return path


def pdf_with_text(path: Path, text: str) -> Path:
    """一頁、內建 Helvetica 字型的 PDF（只能放 ASCII）。"""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
         b"/Resources << /Font << /F1 5 0 R >> >> >>"),
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(out))
    return path


# ---- 舊版 Office（OLE / CFB v3）：olefile 只能讀不能寫，這裡直接組出最小的合法檔案 ----

_FREE, _END, _FAT, _NOSTREAM = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFF
_SECTOR = 512
# SummaryInformation 的 FMTID：F29F85E0-4FF9-1068-AB91-08002B27B3D9
_FMTID_SUMMARY = bytes.fromhex("E0859FF2F94F6810AB9108002B27B3D9")


def _summary_stream(title: str, author: str, pages: int | str, codepage: int) -> bytes:
    def lpstr(s: str) -> bytes:
        raw = s.encode(f"cp{codepage}") + b"\x00"
        raw += b"\x00" * (-len(raw) % 4)
        return struct.pack("<II", 0x1E, len(s.encode(f"cp{codepage}")) + 1) + raw

    props = [
        (1, struct.pack("<Ihh", 0x02, codepage, 0)),  # PIDSI_CODEPAGE，VT_I2
        (2, lpstr(title)),  # PIDSI_TITLE，VT_LPSTR
        (4, lpstr(author)),  # PIDSI_AUTHOR
        (14, lpstr(pages) if isinstance(pages, str) else struct.pack("<Ii", 0x03, pages)),  # PIDSI_PAGECOUNT，應為 VT_I4
    ]
    head = 8 + 8 * len(props)
    offsets, body = [], b""
    for _, value in props:
        offsets.append(head + len(body))
        body += value
    section = struct.pack("<II", head + len(body), len(props))
    section += b"".join(struct.pack("<II", pid, off) for (pid, _), off in zip(props, offsets, strict=True)) + body
    stream = struct.pack("<HHI16sI", 0xFFFE, 0, 0x00020006, b"\x00" * 16, 1) + _FMTID_SUMMARY + struct.pack("<I", 48)
    stream += section
    # 補到 4096 位元組：達到 mini stream 門檻，就能全部放在一般 sector，不必另建 mini FAT
    return stream + b"\x00" * (4096 - len(stream))


def _dir_entry(name: str, kind: int, child: int, start: int, size: int) -> bytes:
    raw = name.encode("utf-16-le") + b"\x00\x00" if name else b""
    return (raw.ljust(64, b"\x00") + struct.pack("<HBBIII", len(raw), kind, 1, _NOSTREAM, _NOSTREAM, child)
            + b"\x00" * 16 + struct.pack("<I", 0) + b"\x00" * 16 + struct.pack("<IQ", start, size))


def ole_doc(path: Path, title: str, author: str, pages: int | str, codepage: int = 950) -> Path:
    """最小的 OLE 檔：只有 SummaryInformation（標題、作者、頁數、codepage）。預設 Big5（cp950）。"""
    stream = _summary_stream(title, author, pages, codepage)
    n = len(stream) // _SECTOR  # sector 0 = FAT、1 = 目錄、2.. = 資料流
    fat = [_FAT, _END] + [3 + i for i in range(n - 1)] + [_END]
    fat_sector = struct.pack(f"<{_SECTOR // 4}I", *(fat + [_FREE] * (_SECTOR // 4 - len(fat))))
    directory = (_dir_entry("Root Entry", 5, 1, _END, 0) + _dir_entry("\x05SummaryInformation", 2, _NOSTREAM, 2, 4096)
                 + _dir_entry("", 0, _NOSTREAM, 0, 0) * 2)
    header = (bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 16
              + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\x00" * 6
              + struct.pack("<IIIIIIIII", 0, 1, 1, 0, 0x1000, _END, 0, _END, 0)
              + struct.pack("<109I", 0, *([_FREE] * 108)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + fat_sector + directory + stream)
    return path


def zip_bomb(path: Path, member: str, size: int, method: int) -> Path:
    """OOXML 外殼，member 解壓後有 size 位元組，但目錄自報只有 100 位元組。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", method) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(member, b"<a>" + b" " * size + b"</a>")
    raw = bytearray(path.read_bytes())
    at = raw.rindex(b"PK\x01\x02")  # 最後一筆中央目錄就是 member；位移 24 是解壓後大小
    raw[at + 24:at + 28] = struct.pack("<I", 100)
    path.write_bytes(bytes(raw))
    return path
