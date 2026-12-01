"""LabPilot 侧的同步 stdio MCP 客户端（知识库专用）。

**不 import src.agent.tools** —— tools.py 要 import 本模块的工具包装，
反向 import 会形成循环。错误串前缀在这里手写 "Error: "。

协议要点（mcp 2.3.0 实测）：
- 第一个请求必须是**裸 initialize**（不带 params._meta 信封），protocolVersion 送 2025-11-25；
- stdio 是行分隔 JSON-RPC；
- 工具返回 dict → structured_content 为 None，整个 dict 在 content[0].text 里是 JSON 字符串；
- 工具抛 ToolError → content[0].text 是 "Error executing tool <name>: <消息原文>"，isError=true；
- 工具崩溃不会让 server 进程退出 → 自动重启只需处理进程死亡。
"""

from __future__ import annotations

import atexit
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from langchain_core.tools import tool

from src.agent.paths import repo_root

PROTOCOL_VERSION = "2025-11-25"
DEFAULT_TIMEOUT = 30.0
TOOL_TIMEOUTS = {"wiki_ingest_pdf": 600.0}

# 知识库根 —— 锚在**仓库根**，不是进程 cwd。
# 原来的 `WORKDIR / "knowledge"`（WORKDIR = Path.cwd()）会跟着启动目录漂；
# Claude Code 侧的 `--root knowledge` 又按 server 进程的 cwd 解析 ——
# 两边各靠各的 cwd 碰巧一致，换个目录就接上了不同的库。
KB_ROOT = repo_root() / "knowledge"


class McpStdioClient:
    """同步 stdio MCP 客户端。

    LabPilot 的 agent 循环是完全同步的，而官方 MCP 客户端 SDK 只有异步版 ——
    所以这里手写一个。Windows 上 `select()` 不能用于管道，读取只能靠后台线程。
    """

    def __init__(self, argv: list[str], cwd: Path, timeout: float = DEFAULT_TIMEOUT):
        self._argv = list(argv)
        self._cwd = Path(cwd)
        self._timeout = timeout
        self._proc: subprocess.Popen | None = None
        self._queue: queue.Queue = queue.Queue()
        self._next_id = 0
        # stdio 是一问一答：整个调用（发 + 收）必须串行。
        # 客户端是模块级单例，两个 websocket 会话可以同时调它 ——
        # 不加锁就会串包（A 拿到 B 的响应，B 一直等到超时）。
        self._lock = threading.Lock()

    # --- 进程生命周期 ---

    def _start(self) -> None:
        proc = subprocess.Popen(
            self._argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,   # stderr 不污染 stdout；要 traceback 时临时改写文件
            cwd=str(self._cwd),
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        q: queue.Queue = queue.Queue()
        self._proc = proc
        self._queue = q
        threading.Thread(target=self._read_loop, args=(proc, q), daemon=True).start()
        self._handshake()

    def _read_loop(self, proc, q: queue.Queue) -> None:
        # 逐行读 stdout 塞进 queue；读完塞一个 None 作 EOF 哨兵。
        # （Windows 上 select() 不能用于管道，只能这样。）
        # queue 与 proc 都按参数传进来 —— 进程重启后旧线程不能把 EOF 哨兵
        # 塞进新进程的队列里。
        try:
            for line in proc.stdout:
                q.put(line)
        except (ValueError, OSError):
            pass
        q.put(None)

    def _handshake(self) -> None:
        # 裸 initialize —— 不带 params._meta 信封，带了会被协议年代判定拒掉。
        self._send({"jsonrpc": "2.0", "id": self._id(), "method": "initialize",
                    "params": {"protocolVersion": PROTOCOL_VERSION,
                               "capabilities": {},
                               "clientInfo": {"name": "labpilot", "version": "0.1.0"}}})
        self._recv(self._timeout)                      # initialize 响应
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._send({"jsonrpc": "2.0", "id": self._id(), "method": "tools/list", "params": {}})
        self._recv(self._timeout)                      # tools/list 响应（运行时自检）

    # --- 收发 ---

    def _id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _send(self, obj: dict) -> None:
        self._proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

    def _recv(self, timeout: float, expect_id: int | None = None) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"MCP 响应超时（{timeout}s）")
            try:
                line = self._queue.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(f"MCP 响应超时（{timeout}s）")
            if line is None:
                raise RuntimeError("MCP server 进程已退出")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict) or "id" not in msg:   # 服务端通知，跳过
                continue
            if expect_id is not None and msg["id"] != expect_id:
                continue        # 不是这次请求的响应（旧包 / 别人的包）→ 跳过
            return msg

    # --- 对外 ---

    def call(self, name: str, arguments: dict, timeout: float | None = None) -> str:
        """调用一个工具。成功返回 JSON 文本；失败返回 'Error: ' 开头的可读串。"""
        t = timeout if timeout is not None else TOOL_TIMEOUTS.get(name, self._timeout)
        with self._lock:                       # 一问一答：整个调用串行
            try:
                if self._proc is None or self._proc.poll() is not None:
                    self._start()               # 首次调用或进程已死 → 重建
                rid = self._id()
                self._send({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                            "params": {"name": name, "arguments": arguments}})
                msg = self._recv(t, expect_id=rid)
            except TimeoutError as exc:
                self._kill()
                return f"Error: 知识库服务超时（{t}s）：{exc}"
            except Exception as exc:
                self._kill()
                return f"Error: 知识库服务不可用：{exc}"
        if "error" in msg:
            # 协议层错误（method 未知、年代不匹配、内部错误）—— 没有 result，
            # 不改写的话会当成「空字符串成功」返回给模型。
            return f"Error: 知识库服务协议错误：{msg['error']}"
        result = msg.get("result") or {}
        text = self._result_text(result)
        if result.get("isError"):
            # MCP 原生串是 "Error executing tool ..." —— 不以 "Error:" 开头，
            # is_failure_result 认不出来，必须在这里改写。
            return f"Error: {text}"
        return text

    @staticmethod
    def _result_text(result: dict) -> str:
        content = result.get("content") or []
        for block in content:
            if block.get("type") == "text":
                return block.get("text") or ""
        return ""

    def _kill(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
        except Exception:
            pass


_client: McpStdioClient | None = None
_client_lock = threading.Lock()


def _get_client() -> McpStdioClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = McpStdioClient(
                [sys.executable, "-m", "knowledge_server.server", "--root", str(KB_ROOT)],
                # cwd 用仓库根 —— `python -m knowledge_server.server` 要能 import
                # 到 knowledge_server 包（在仓库根，不在 src/ 里）。
                cwd=repo_root(),
            )
            atexit.register(_client.close)
        return _client


@tool
def wiki_search(domain: str = "", query: str = "", limit: int = 10) -> str:
    """检索原理知识库的页面。

    Args:
        domain: 领域名（留空表示唯一领域；多个领域时必须指定）。
        query: 检索词，大小写不敏感的子串匹配；留空表示列出全部页面。
        limit: 有检索词时最多返回几页（默认 10）；query 留空时忽略此参数。

    Returns:
        JSON 文本：{"domain": ..., "total": 命中总页数,
        "hits": [{"slug","title","topic","score","snippets"}]}
    """
    return _get_client().call("wiki_search", {"domain": domain, "query": query, "limit": limit})


@tool
def wiki_read(domain: str = "", slug: str = "") -> str:
    """读取知识库的一页全文。

    Args:
        domain: 领域名（留空表示唯一领域；多个领域时必须指定）。
        slug: 页面 slug（小写 kebab-case，来自 wiki_search 的结果）。

    Returns:
        JSON 文本：{"domain","slug","title","topic","type","body","frontmatter",
        "etag","links_out","links_in"}。etag 是后续更新该页时必须带上的令牌。
    """
    return _get_client().call("wiki_read", {"domain": domain, "slug": slug})


@tool
def wiki_write_page(domain: str = "", slug: str = "", body: str = "",
                    etag: str | None = None, allow_overwrite: bool = False) -> str:
    """创建或更新知识库的一页。

    Args:
        domain: 领域名（留空表示唯一领域；多个领域时必须指定）。
        slug: 页面 slug（小写 kebab-case）。
        body: 完整页面内容，**含 frontmatter**（title/topic/type/tags/sources/raw/updated）。
        etag: 更新已有页时必须带上 wiki_read 拿到的 etag；不对会报冲突（请重读后合并）。
        allow_overwrite: 确实要强制覆盖时置 true（会在知识库日志里留痕）。

    Returns:
        JSON 文本：{"domain","slug","etag"}。
    """
    return _get_client().call("wiki_write_page", {
        "domain": domain, "slug": slug, "body": body,
        "etag": etag, "allow_overwrite": allow_overwrite,
    })


@tool
def wiki_ingest_raw(domain: str = "", slug: str = "", content: str = "",
                    source: str | None = None, published: str | None = None) -> str:
    """把一份原始素材写进知识库的 raw/。

    Args:
        domain: 领域名（留空表示唯一领域；多个领域时必须指定）。
        slug: 素材 slug（小写 kebab-case）；同名素材已存在会报错（raw 是不可变的）。
        content: 素材正文。如果它已经以 `---` 开头，则原样存储（自带 frontmatter）。
        source: 来源（URL、文献出处等）。
        published: 发布日期。

    Returns:
        JSON 文本：{"domain","path"}。
    """
    return _get_client().call("wiki_ingest_raw", {
        "domain": domain, "slug": slug, "content": content,
        "source": source, "published": published,
    })


@tool
def wiki_ingest_pdf(domain: str = "", slug: str = "", path: str = "",
                    title: str | None = None, published: str | None = None) -> str:
    """读本地 PDF，提取文本，存成带页锚（## Page N）的 raw 素材。

    Args:
        domain: 领域名（留空表示唯一领域；多个领域时必须指定）。
        slug: 素材 slug（小写 kebab-case）；同名素材已存在会报错。
        path: 本地 PDF 的路径（需 .pdf 后缀；不做「禁止复制」口令的破解）。
        title: 素材标题（默认取 PDF 文件名）。
        published: 发布日期。

    Returns:
        JSON 文本：{"domain","path","pages","sha256"}。
    """
    return _get_client().call("wiki_ingest_pdf", {
        "domain": domain, "slug": slug, "path": path,
        "title": title, "published": published,
    })


@tool
def wiki_log_append(domain: str = "", operation: str = "", title: str = "",
                    extra_lines: list[str] | None = None) -> str:
    """往知识库日志追加一条语义记录。

    Args:
        domain: 领域名（留空表示唯一领域；多个领域时必须指定）。
        operation: 操作名（如 search / read / ingest / conflict）。
        title: 一句话说明这次做了什么。
        extra_lines: 追加的行（原样写入，自己带 `- ` 前缀）。

    Returns:
        JSON 文本：{"domain","entry"}。
    """
    return _get_client().call("wiki_log_append", {
        "domain": domain, "operation": operation, "title": title,
        "extra_lines": extra_lines,
    })


KNOWLEDGE_TOOLS: list[Callable] = [
    wiki_search, wiki_read, wiki_write_page,
    wiki_ingest_raw, wiki_ingest_pdf, wiki_log_append,
]
