"""frontmatter 的生成规则。

单独成模块的理由：写页（storage）与写 raw（pdf_extract）都要生成 frontmatter，
放在一起才有一份实现 —— 规则改一处两边同时生效。
"""

# YAML 纯标量不能以这些字符开头（否则会被当成别名、锚点、序列等结构）。
_INDICATOR_HEAD = set("-?:,[]{}#&*!|>'\"%@`")

# 这些词在 YAML 里是 bool / null —— 不加引号会被解析成非字符串。
_RESERVED_WORDS = frozenset({
    "true", "false", "null", "yes", "no", "on", "off", "y", "n", "~", "",
})


def yaml_scalar(value: str) -> str:
    """把一个字符串渲染成 YAML 标量（含必要的引号）。

    只在「不加引号会改变语义」时才加引号：空串、含换行、含 `": "`、
    以 YAML 指示符开头、或者是 bool/null 关键字。
    """
    if value == "":
        return '""'
    if value in _RESERVED_WORDS:
        return f'"{value}"'
    if "\n" in value or "\r" in value:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        escaped = escaped.replace("\n", "\\n").replace("\r", "\\r")
        return f'"{escaped}"'
    if value[0] in _INDICATOR_HEAD:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if ": " in value or value.endswith(":"):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    if " #" in value:
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value
