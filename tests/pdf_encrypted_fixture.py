"""生成一份**真加密**的最小 PDF（/V 4 /R 4，标准安全处理器，用户口令为空）。

为什么自己造：`pypdfium2` 的 `save()` 没有加密参数，装 `pypdf` 也不值得
（多一个依赖），而 Review Focus 第 1 条「加密 PDF + 空口令必须能打开」
不能只靠人工验证兜着 —— 用户的种子论文就是这种文件（/V 4 /R 4）。

实现的是 PDF 32000-1 的标准安全处理器（R=4，RC4 128 位）：
- 算法 3.2 算文件加密密钥（MD5 + 50 次迭代）
- 算法 3.3 算 /O、算法 3.5 算 /U
- 算法 3.1 算每个对象的密钥，内容流用 RC4 加密

用户口令为空 → 用空口令打开就能读；用别的口令打不开（测试会验这一点，
免得 fixture 其实是明文，测了个寂寞）。

用户真论文用的是 AESV2（同一套密钥推导，只是流密码换成 AES）——
密钥推导那一段两者完全相同。
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path

# 标准 32 字节填充串（算法 3.1 的 PAD）
_PAD = bytes([
    0x28, 0xBF, 0x4E, 0x5E, 0x4E, 0x75, 0x8A, 0x41,
    0x64, 0x00, 0x4E, 0x56, 0xFF, 0xFA, 0x01, 0x08,
    0x2E, 0x2E, 0x00, 0xB6, 0xD0, 0x68, 0x3E, 0x80,
    0x2F, 0x0C, 0xA9, 0xFE, 0x64, 0x53, 0x69, 0x7A,
])

# 权限标志：-3904（可打印、可修改，不允许复制内容）
_P = -3904
_KEY_LEN = 16          # /Length 128 → 128 位密钥
_FILE_ID = bytes(range(16))


def _rc4(key: bytes, data: bytes) -> bytes:
    """RC4 —— 标准安全处理器用的流密码。"""
    s = list(range(256))
    j = 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) & 0xFF
        s[i], s[j] = s[j], s[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) & 0xFF
        j = (j + s[i]) & 0xFF
        s[i], s[j] = s[j], s[i]
        out.append(byte ^ s[(s[i] + s[j]) & 0xFF])
    return bytes(out)


def _pad_password(password: bytes) -> bytes:
    return (password + _PAD)[:32]


def _compute_o() -> bytes:
    """算法 3.3 —— /O 的值。"""
    padded = _pad_password(b"")
    digest = hashlib.md5(
        padded + bytes(32) + struct.pack("<i", _P)
    ).digest()
    for _ in range(50):                       # R>=3：50 次 MD5 迭代
        digest = hashlib.md5(digest[:_KEY_LEN]).digest()
    return _rc4(digest[:_KEY_LEN], padded)


def _compute_key(o_value: bytes) -> bytes:
    """算法 3.2 —— 文件加密密钥。"""
    digest = hashlib.md5(
        _pad_password(b"") + o_value + struct.pack("<i", _P) + _FILE_ID
    ).digest()
    for _ in range(50):
        digest = hashlib.md5(digest[:_KEY_LEN]).digest()
    return digest[:_KEY_LEN]


def _compute_u(key: bytes) -> bytes:
    """算法 3.5 —— /U 的值（R>=4：19 次额外 RC4）。"""
    digest = hashlib.md5(_pad_password(b"") + _FILE_ID).digest()
    u = _rc4(key, digest)
    for i in range(1, 20):
        u = _rc4(bytes(b ^ i for b in key), u)
    return u + bytes(16)                     # 后 16 字节是任意的


def _object_key(key: bytes, num: int, gen: int = 0) -> bytes:
    """算法 3.1 —— 每个对象自己的密钥。"""
    digest = hashlib.md5(
        key + struct.pack("<i", num)[:3] + struct.pack("<i", gen)[:2]
    ).digest()
    return digest[:min(len(key) + 5, 16)]


def _escape(text: str) -> bytes:
    """PDF 字面串里的转义（括号与反斜杠）。"""
    out = text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    return out.encode("latin-1", errors="replace")


def make_encrypted_pdf(texts: list[str]) -> bytes:
    """返回一个 N 页加密 PDF 的字节（用户口令为空）。"""
    o_value = _compute_o()
    key = _compute_key(o_value)
    u_value = _compute_u(key)

    objs: list[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    add(b"<< /Type /Catalog /Pages 2 0 R >>")                     # 1
    kids = " ".join(f"{3 + i} 0 R" for i in range(len(texts)))
    add(f"<< /Type /Pages /Kids [{kids}] /Count {len(texts)} >>".encode("ascii"))   # 2

    font_obj = 3 + 2 * len(texts)
    # 对象编号：页是 3..2+n，内容流是 3+n..2+2n，字体是 3+2n。
    # **先建完所有页再建内容流** —— 对象号按创建顺序分配，创建顺序必须与
    # 编号一致，否则每个对象的密钥（算法 3.1 用对象号）就全错了。
    for i in range(len(texts)):
        add(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_obj} 0 R >> >> "
                f"/Contents {3 + len(texts) + i} 0 R >>"
            ).encode("ascii")
        )
    for i, text in enumerate(texts):
        content_obj = 3 + len(texts) + i
        stream = f"BT /F1 18 Tf 20 150 Td ({_escape(text).decode('latin-1')}) Tj ET"
        enc = _rc4(_object_key(key, content_obj), stream.encode("latin-1"))
        add(b"<< /Length " + str(len(enc)).encode("ascii") + b" >>\nstream\n" + enc + b"\nendstream")

    add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    # 加密字典本身**不加密**
    add(
        (
            f"<< /Filter /Standard /V 4 /R 4 /Length 128 "
            f"/CF << /StdCF << /CFM /V2 /Length 16 >> >> "
            f"/StmF /StdCF /StrF /StdCF "
            f"/O <{o_value.hex().upper()}> /U <{u_value.hex().upper()}> /P {_P} >>"
        ).encode("ascii")
    )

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
    id_hex = _FILE_ID.hex().upper()
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Encrypt {len(objs)} 0 R "
        f"/ID [<{id_hex}> <{id_hex}>] >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    return bytes(out)


def write_encrypted_pdf(path: Path, texts: list[str]) -> Path:
    path.write_bytes(make_encrypted_pdf(texts))
    return path
