"""知识库 MCP server —— 6 个工具的薄适配层。

这一层只做三件事：把 MCP 参数转成 storage 调用、把 WikiError 翻译成 ToolError、
声明工具注解。**所有写约束都在 storage.py 里**，这里一条都不加
（这样将来的管理页面 HTTP 层可以直接复用 storage，不重写规则）。
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Callable

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from knowledge_server.errors import WikiError
from knowledge_server.storage import Store

SERVER_NAME = "knowledge"

# Claude Code 会把项目根放进被拉起的 MCP server 进程的环境里（CLAUDE_PROJECT_DIR）。
# 相对路径的知识库根按它解析 —— server 进程的 cwd 是没有文档保证的，
# 靠 cwd 定位库，从别的目录启动就会指向另一个（可能不存在的）库。
PROJECT_DIR_ENV = "CLAUDE_PROJECT_DIR"

# 但实测（`claude mcp list`，会话从 src/ 启动）：Claude Code 注入的
# CLAUDE_PROJECT_DIR 是**会话 cwd**，不是仓库根。所以启动引导会自己往上找
# `.mcp.json`（Claude Code 认的项目根，仓库根与它同目录），把结果写进这个
# 变量 —— 它的优先级高于 CLAUDE_PROJECT_DIR。
PROJECT_ROOT_ENV = "KNOWLEDGE_PROJECT_ROOT"

READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False,
                            idempotent_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True,
                        idempotent_hint=False, open_world_hint=False)
CREATE_ONLY = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                               idempotent_hint=False, open_world_hint=False)
APPEND = ToolAnnotations(read_only_hint=False, destructive_hint=False,
                         idempotent_hint=False, open_world_hint=False)


def _guard(fn, *args, **kwargs):
    """可预期失败 → ToolError（消息原文传给 agent）。"""
    try:
        return fn(*args, **kwargs)
    except WikiError as exc:
        raise ToolError(str(exc)) from exc


def tool_functions(store: Store) -> dict[str, Callable]:
    """构造 6 个工具函数。测试直接调它们 —— 不依赖 MCP 的内部 API。"""

    def wiki_search(domain: str = "", query: str = "", limit: int = 10) -> dict:
        return _guard(store.search, domain, query, limit)

    def wiki_read(domain: str = "", slug: str = "") -> dict:
        return _guard(store.read, domain, slug)

    def wiki_write_page(domain: str = "", slug: str = "", body: str = "",
                        etag: str | None = None, allow_overwrite: bool = False) -> dict:
        return _guard(store.write_page, domain, slug, body, etag, allow_overwrite)

    def wiki_ingest_raw(domain: str = "", slug: str = "", content: str = "",
                        source: str | None = None, published: str | None = None) -> dict:
        return _guard(store.ingest_raw, domain, slug, content, source, published)

    def wiki_ingest_pdf(domain: str = "", slug: str = "", path: str = "",
                        title: str | None = None, published: str | None = None) -> dict:
        return _guard(store.ingest_pdf, domain, slug, path, title, published)

    def wiki_log_append(domain: str = "", operation: str = "", title: str = "",
                        extra_lines: list[str] | None = None) -> dict:
        return _guard(store.log_append, domain, operation, title, extra_lines)

    return {
        "wiki_search": wiki_search,
        "wiki_read": wiki_read,
        "wiki_write_page": wiki_write_page,
        "wiki_ingest_raw": wiki_ingest_raw,
        "wiki_ingest_pdf": wiki_ingest_pdf,
        "wiki_log_append": wiki_log_append,
    }


# 工具元信息（名字 → 标题 / 描述 / 注解）。**描述是模型看的文案，是决策，照抄**。
TOOL_SPECS: dict[str, tuple[str, str, ToolAnnotations]] = {
    "wiki_search": ("检索知识库页面",
        "在知识库的 wiki/pages/ 里做全文检索（大小写不敏感子串匹配，标题加权）。"
        "query 传空串 = 列出该领域全部页面（此时 limit 不生效，最多 200 页）。"
        "limit 只在有检索词时生效，默认 10。"
        "返回 {domain, total, hits:[{slug,title,topic,score,snippets}]}；"
        "total 是命中的总页数，hits 里是被 limit 截断后的部分。", READ_ONLY),
    "wiki_read": ("读取知识库页面",
        "读取一页的完整内容（含 frontmatter）与它的 etag。"
        "返回 {domain,slug,title,topic,type,body,frontmatter,etag,links_out,links_in}。"
        "etag 是后续更新该页时必须带上的并发校验令牌。", READ_ONLY),
    "wiki_write_page": ("写入知识库页面",
        "创建或更新一页。更新已有页必须带上 wiki_read 拿到的 etag；"
        "etag 不对会报冲突（说明别人改过，请重读后合并）。"
        "确实要强制覆盖时显式传 allow_overwrite=true（会在日志里留痕）。"
        "返回 {domain,slug,etag}。", WRITE),
    "wiki_ingest_raw": ("摄入原始素材",
        "把一份原始素材（论文摘录、源码片段、实验记录）写进 raw/。"
        "只允许创建：同名素材已存在会报错（raw 是不可变的）。"
        "content 是正文；source/published 是来源与发布日期。返回 {domain,path}。", CREATE_ONLY),
    "wiki_ingest_pdf": ("摄入 PDF 素材",
        "读本地 PDF，提取文本，存成带页锚（## Page N）的 raw 素材。"
        "只允许创建。原始 PDF 不入库，只记路径与 sha256 —— "
        "源文件路径与 sha256 会写进知识库日志，摄入了什么查得到。"
        "返回 {domain,path,pages,sha256}。", CREATE_ONLY),
    "wiki_log_append": ("追加知识库日志",
        "往 wiki/log.md 追加一条语义记录（这次查了什么、发现了什么矛盾）。"
        "返回 {domain,entry}。", APPEND),
}


def build_server(roots: list[Path]) -> MCPServer:
    """组装 MCP server（含 6 个工具）。"""
    server = MCPServer(SERVER_NAME)
    for name, fn in tool_functions(Store(list(roots))).items():
        title, description, annotations = TOOL_SPECS[name]
        server.add_tool(fn, name=name, title=title, description=description,
                        annotations=annotations)
    return server


def resolve_root(raw: str, base: Path | None = None) -> Path:
    """把 `--root` 解析成绝对路径。

    绝对路径原样用；相对路径按 `base` 解析 —— base 默认依次取环境变量
    `KNOWLEDGE_PROJECT_ROOT`（启动引导认出的项目根）、`CLAUDE_PROJECT_DIR`
    （Claude Code 拉起 server 时注入，但它是**会话 cwd**，未必是仓库根），
    都没有就退回进程 cwd。**不靠 cwd 定位库**：换个目录启动，接上的就是
    另一个库了。
    """
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p.resolve()
    if base is None:
        for var in (PROJECT_ROOT_ENV, PROJECT_DIR_ENV):
            env = os.environ.get(var)
            if env:
                base = Path(env)
                break
        else:
            base = Path.cwd()
    return (base / p).resolve()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="通用知识库 MCP server")
    parser.add_argument("--root", action="append", required=True,
                        help="知识库根目录，可重复给多个；每个根下的一级子目录是一个领域")
    args = parser.parse_args(argv)
    roots = [resolve_root(r) for r in args.root]
    server = build_server(roots)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
