from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from config import LabConfig, load_config
from memory_store import PROFILE_FIELDS, estimate_tokens, extract_profile_updates
from model_provider import build_chat_model


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:

        if self.langchain_agent is not None and not self.force_offline:
            raise NotImplementedError("Live mode (bonus) is not wired for the baseline agent.")
        result = self._reply_offline(thread_id, message)
        result["user_id"] = user_id
        return result

    def token_usage(self, thread_id: str) -> int:
        # Tổng token user + assistant của thread, mỗi message chỉ tính một lần.
        session = self.sessions.get(thread_id)
        return session.token_usage if session else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        # Tổng context thực sự xử lý qua các lượt: lượt thứ n đọc lại toàn bộ n-1 lượt trước cộng message hiện tại, nên con số này tăng gần bậc hai theo độ dài thread.
        session = self.sessions.get(thread_id)
        return session.prompt_tokens_processed if session else 0

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:

        session = self.sessions.setdefault(thread_id, SessionState())
        history = [m["content"] for m in session.messages if m["role"] == "user"]
        session.messages.append({"role": "user", "content": message})
        prompt_tokens = sum(estimate_tokens(m["content"]) for m in session.messages)
        session.prompt_tokens_processed += prompt_tokens

        # Fact chỉ đến từ lịch sử của thread hiện tại (không có hồ sơ bền vững).
        known: dict[str, str] = {}
        for text in history:
            for key, value in extract_profile_updates(text).items():
                if key in ("interests", "response_style") and known.get(key):
                    sep = ", " if key == "interests" else " | "
                    items = [x for x in known[key].split(sep) if x.casefold() not in value.casefold()]
                    known[key] = sep.join(items + [value])
                else:
                    known[key] = value

        # Field được hỏi: từ khoá trong câu, theo thứ tự xuất hiện trong câu hỏi.
        keywords = {
            "name": r"\btên\b",
            "location": r"\bở đâu\b|\bnơi ở\b|\bđang sống\b|\bcòn ở\b|\bsống ở đâu\b",
            "profession": r"\bnghề\b|\blàm gì\b|\bcông việc\b",
            "response_style": r"\bstyle\b|\bkiểu trả lời\b|\bcách trả lời\b|\btrả lời như thế nào\b",
            "interests": r"\bquan tâm\b|\bsở thích\b",
            "favorite_drink": r"\bđồ uống\b|\buống gì\b",
            "favorite_food": r"\bmón ăn\b|\bmón\b.*\byêu thích\b|\băn gì\b",
            "pet": r"\bnuôi\b|\bthú cưng\b",
        }
        lowered = message.casefold()
        asks_question = (
            message.rstrip().endswith("?")
            or re.search(r"\b(?:gì|đâu|nào|không)\s*[.!]*$", lowered) is not None
            or re.match(r"^(?:bạn\s+)?(?:(?:hãy|thử|có thể)\s+)*(?:nhắc lại|nhắc|tóm tắt|nhớ lại)", lowered) is not None
        )
        positions = []
        if asks_question:
            for key, pattern in keywords.items():
                hit = re.search(pattern, lowered)
                if hit:
                    positions.append((hit.start(), key))
        asked = [key for _, key in sorted(positions)]

        if asked:
            parts = []
            for key in asked:
                label = PROFILE_FIELDS[key]
                if key in known:
                    parts.append(f"{label}: {known[key]}")
                else:
                    parts.append(f"{label}: mình chưa biết (chưa được nhắc trong cuộc trò chuyện này)")
            response = "Theo cuộc trò chuyện hiện tại — " + "; ".join(parts) + "."
        elif asks_question:
            response = "Mình chỉ nhớ những gì bạn nói trong cuộc trò chuyện này, nên chưa đủ thông tin để trả lời."
        else:
            response = "Mình đã ghi nhận trong cuộc trò chuyện này."

        session.messages.append({"role": "assistant", "content": response})
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": "offline"}

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Optionally wire `create_agent` + `InMemorySaver` here.

        Use `build_chat_model(self.config.model)` so the baseline can run with any supported provider.
        """

        raise NotImplementedError
