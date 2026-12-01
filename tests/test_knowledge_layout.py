"""知识库目录契约 —— 路径、命名、schema 必填项。

这里的路径就是 MCP 工具、将来的管理页面、git 路径三方的共同约定。
"""

from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
KB = REPO / "knowledge" / "pdh"


def test_skeleton_files_exist():
    for rel in ("SCHEMA.md", "wiki/index.md", "wiki/log.md"):
        assert (KB / rel).is_file(), f"缺少 {rel}"


def test_pages_and_raw_dirs_exist():
    assert (KB / "wiki" / "pages").is_dir()
    assert (KB / "raw").is_dir()


def test_no_claude_md_anywhere_under_knowledge():
    """CLAUDE.md 被 .gitignore 的裸规则忽略 —— 知识库里绝不能有同名文件。"""
    hits = list((REPO / "knowledge").rglob("CLAUDE.md"))
    assert hits == [], f"knowledge/ 下不能有 CLAUDE.md：{hits}"


def test_schema_declares_required_frontmatter_fields():
    text = (KB / "SCHEMA.md").read_text(encoding="utf-8")
    for field in ("title", "topic", "type", "tags", "sources", "raw", "updated"):
        assert field in text, f"SCHEMA.md 必须说明 frontmatter 字段 {field}"


def test_schema_declares_raw_link_convention():
    text = (KB / "SCHEMA.md").read_text(encoding="utf-8")
    assert "../../raw/" in text, "SCHEMA.md 必须写明 raw 链接的相对路径写法"


def test_index_and_log_start_with_heading():
    assert (KB / "wiki" / "index.md").read_text(encoding="utf-8").startswith("# ")
    assert (KB / "wiki" / "log.md").read_text(encoding="utf-8").startswith("# ")
