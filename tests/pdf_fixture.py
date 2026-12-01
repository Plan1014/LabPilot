"""生成最小的合法 PDF（纯字节，无第三方依赖）。

pdfium 能容错解析 xref 偏移不准的 PDF，但我们把 xref 算准，
免得测的是「pdfium 的容错」而不是「我们的提取逻辑」。

字体用 Type0 / Identity-H + ToUnicode CMap：这样中文（以及任何非 ASCII）
都能被文本提取正确还原 —— 简单的 WinAnsi 字体做不到这件事。
"""

from pathlib import Path


def _cid_map(pages: list[str]) -> dict[str, int]:
    """字符 → CID（Identity-H 编码下，CID 就是码位本身）。"""
    mapping: dict[str, int] = {}
    for text in pages:
        for ch in text:
            if ch not in mapping:
                mapping[ch] = len(mapping) + 1
    return mapping


def _to_unicode_cmap(mapping: dict[str, int]) -> bytes:
    """ToUnicode CMap：CID → Unicode。"""
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    items = sorted(mapping.items(), key=lambda kv: kv[1])
    for start in range(0, len(items), 100):
        block = items[start:start + 100]
        lines.append(f"{len(block)} beginbfchar")
        for ch, cid in block:
            unicode_hex = "".join(f"{unit:04X}" for unit in _utf16_units(ch))
            lines.append(f"<{cid:04X}> <{unicode_hex}>")
        lines.append("endbfchar")
    lines += [
        "endcmap",
        "CMapName currentdict /CMap defineresource pop",
        "end",
        "end",
    ]
    return ("\n".join(lines) + "\n").encode("ascii")


def _utf16_units(ch: str) -> list[int]:
    """字符 → UTF-16 码元序列（代理对处理）。"""
    cp = ord(ch)
    if cp < 0x10000:
        return [cp]
    cp -= 0x10000
    return [0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF)]


def _content_stream(text: str, mapping: dict[str, int]) -> bytes:
    """一页的内容流：`BT /F1 18 Tf 20 150 Td <hex> Tj ET`。"""
    if not text:
        return b"BT /F1 18 Tf 20 150 Td () Tj ET"
    hexed = "".join(f"{mapping[ch]:04X}" for ch in text)
    return f"BT /F1 18 Tf 20 150 Td <{hexed}> Tj ET".encode("ascii")


def make_minimal_pdf(pages: list[str]) -> bytes:
    """返回一个 N 页 PDF 的字节。每页用 Type0 字体写一行 `text`。

    对象编号：1=Catalog，2=Pages，第 i 页（0 起）的 Page 对象是 3+2i、
    内容流是 4+2i，字体对象是 3+2n，其后依次是 CIDFont、FontDescriptor、ToUnicode。
    """
    n = len(pages)
    mapping = _cid_map(pages)
    objs: list[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)  # 对象号 = 1 起

    add(b"<< /Type /Catalog /Pages 2 0 R >>")  # 1

    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    add(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode("ascii"))  # 2

    for i, text in enumerate(pages):
        page_obj = 3 + 2 * i
        content_obj = 4 + 2 * i
        add(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {3 + 2 * n} 0 R >> >> "
                f"/Contents {content_obj} 0 R >>"
            ).encode("ascii")
        )  # page_obj
        stream = _content_stream(text, mapping)
        add(b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream")

    font_obj = 3 + 2 * n
    desc_obj = 4 + 2 * n
    fdesc_obj = 5 + 2 * n
    tou_obj = 6 + 2 * n

    add(
        (
            f"<< /Type /Font /Subtype /Type0 /BaseFont /TestFont "
            f"/Encoding /Identity-H /DescendantFonts [{desc_obj} 0 R] "
            f"/ToUnicode {tou_obj} 0 R >>"
        ).encode("ascii")
    )
    add(
        (
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /TestFont "
            f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            f"/FontDescriptor {fdesc_obj} 0 R /DW 1000 >>"
        ).encode("ascii")
    )
    add(
        (
            "<< /Type /FontDescriptor /FontName /TestFont /Flags 32 "
            "/FontBBox [0 0 1000 1000] /ItalicAngle 0 /Ascent 900 "
            "/Descent -200 /CapHeight 700 /StemV 80 >>"
        ).encode("ascii")
    )
    cmap = _to_unicode_cmap(mapping)
    add(b"<< /Length " + str(len(cmap)).encode("ascii") + b" >>\nstream\n" + cmap + b"\nendstream")

    assert len(objs) == 6 + 2 * n, (len(objs), n)

    out = bytearray()
    out += b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    offsets: list[int] = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode("ascii") + body + b"\nendobj\n"

    xref_offset = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


def write_minimal_pdf(path: Path, pages: list[str]) -> Path:
    path.write_bytes(make_minimal_pdf(pages))
    return path
