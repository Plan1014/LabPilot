"""知识库层的错误类型。

`WikiError` 只表示**可预期**的失败（路径逃逸、slug 非法、etag 冲突、素材重名）。
server 侧把它翻译成 MCP 的 `ToolError` —— 消息原文会传回客户端，
agent 因此知道「换个写法重试」。非预期异常不捕获（SDK 会掩盖细节，traceback 进 stderr）。
"""


class WikiError(Exception):
    """知识库操作的可预期失败。"""
