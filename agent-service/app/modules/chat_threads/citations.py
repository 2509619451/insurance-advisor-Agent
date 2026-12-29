import re
from collections.abc import Iterable

from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage
from pydantic import TypeAdapter, ValidationError

from .schemas import ClauseSource


_sources = TypeAdapter(dict[str, ClauseSource])
_stable_id = re.compile(r"ref-[0-9a-f]{12}")
_reference = re.compile(r"(?<![\w-])ref-[\w-]+", re.ASCII)


class ClauseIndex:
    """只索引当前会话已执行的条款工具结果，不把模型或用户生成的编号当成来源。"""

    def __init__(self):
        self.stable: dict[str, ClauseSource] = {}
        self.legacy: dict[str, ClauseSource] = {}

    def observe(self, message: BaseMessage) -> None:
        if isinstance(message, HumanMessage):
            # 旧版 ref-001 会在不同轮次重复使用，不能跨轮匹配。
            self.legacy.clear()
        elif isinstance(message, ToolMessage) and message.name == "query_product_clause":
            try:
                sources = _sources.validate_json(message.text)
            except ValidationError:
                # 未命中时工具会返回纯文本。
                return
            for ref, source in sources.items():
                if _stable_id.fullmatch(ref):
                    self.stable[ref] = source
                elif re.fullmatch(r"ref-[0-9]{3}", ref):
                    self.legacy[ref] = source

    @classmethod
    def from_history(cls, messages: Iterable[BaseMessage]) -> "ClauseIndex":
        index = cls()
        for message in messages:
            index.observe(message)
        index.legacy.clear()
        return index

    def cited(self, text: str) -> dict[str, ClauseSource]:
        cited = {}
        for ref in _reference.findall(text):
            source = self.stable.get(ref) or self.legacy.get(ref)
            if source is not None:
                cited[ref] = source
        return cited
