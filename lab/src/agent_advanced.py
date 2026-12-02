from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from config import LabConfig, load_config
from memory_store import PROFILE_FIELDS, CompactMemoryManager, UserProfileStore, estimate_tokens, extract_profile_updates
from model_provider import build_chat_model


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        if self.langchain_agent is not None and not self.force_offline:
            raise NotImplementedError("Live mode (bonus) is not wired for the advanced agent.")
        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        # Tổng token user + assistant của thread, mỗi message chỉ tính một lần.
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        # Tổng context thực sự dùng qua các lượt: profile + summary + recent (gồm user hiện tại).
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        # Lịch sử compact được khoá theo `user_id + thread_id` (xem `_reply_offline`) để hai user
        # dùng trùng tên thread không chia sẻ lịch sử; counter theo thread cộng qua các user đó.
        return sum(
            self.compact_memory.compaction_count(key)
            for key in self.compact_memory.state
            if key.split("\x1f", 1)[-1] == thread_id
        )

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        # 1-2. Trích fact và cập nhật hồ sơ bền vững.
        updates = extract_profile_updates(message)
        if updates:
            content = self.profile_store.read_text(user_id)
            current: dict[str, str] = {}
            for line in content.splitlines():
                for key, label in PROFILE_FIELDS.items():
                    if line.startswith(f"- {label}: "):
                        current[key] = line[len(label) + 4:]
            new_lines: list[str] = []
            for key, value in updates.items():
                old = current.get(key)
                merged = value
                if old and key in ("interests", "response_style"):
                    sep, limit = (", ", 8) if key == "interests" else (" | ", 3)
                    new_items = value.split(sep)
                    keep = [x for x in old.split(sep) if x.casefold() not in {n.casefold() for n in new_items}]
                    merged = sep.join((keep + new_items)[-limit:])
                if old == merged:
                    continue
                label = PROFILE_FIELDS[key]
                if old is not None:
                    self.profile_store.edit_text(user_id, f"- {label}: {old}", f"- {label}: {merged}")
                else:
                    new_lines.append(f"- {label}: {merged}")
            if new_lines:
                content = self.profile_store.read_text(user_id)
                if not content.strip():
                    content = f"# User Profile: {user_id}\n\n"
                elif not content.endswith("\n"):
                    content += "\n"
                self.profile_store.write_text(user_id, content + "\n".join(new_lines) + "\n")

        # 3. Append user vào compact memory (khoá theo user + thread để không lẫn người dùng).
        memory_key = f"{user_id}\x1f{thread_id}"
        self.compact_memory.append(memory_key, "user", message)

        # 4. Prompt của lượt: profile + summary + recent. Message hiện tại thường đã nằm trong recent; nếu `keep_messages=0` đã nén nó vào summary thì cộng riêng đúng một lần.
        prompt_tokens = self._estimate_prompt_context_tokens(user_id, thread_id)
        recent = self.compact_memory.context(memory_key)["messages"]
        if not recent or recent[-1] != {"role": "user", "content": message}:  # type: ignore[index]
            prompt_tokens += estimate_tokens(message)
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt_tokens

        # 5-6. Sinh response, append assistant, cộng token hội thoại.
        response = self._offline_response(user_id, thread_id, message)
        self.compact_memory.append(memory_key, "assistant", response)
        self.thread_tokens[thread_id] = (
            self.thread_tokens.get(thread_id, 0) + estimate_tokens(message) + estimate_tokens(response)
        )
        return {
            "response": response,
            "prompt_tokens": prompt_tokens,
            "profile_updates": updates,
            "memory_path": str(self.profile_store.path_for(user_id)),
            "mode": "offline",
        }

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """Context mang vào một lượt, cùng estimator với Baseline:
        `User.md` + summary của thread + các recent message còn giữ nguyên văn.
        Không có system prompt (Baseline cũng không có) để hai bên so sánh công bằng.
        """

        ctx = self.compact_memory.context(f"{user_id}\x1f{thread_id}")
        return (
            estimate_tokens(self.profile_store.read_text(user_id))
            + estimate_tokens(str(ctx["summary"]))
            + sum(estimate_tokens(m["content"]) for m in ctx["messages"])  # type: ignore[union-attr]
        )

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        facts: dict[str, str] = {}
        for line in self.profile_store.read_text(user_id).splitlines():
            for key, label in PROFILE_FIELDS.items():
                if line.startswith(f"- {label}: "):
                    facts[key] = line[len(label) + 4:]

        keywords = {
            "name": r"\btên\b",
            "location": r"\bở đâu\b|\bnơi ở\b|\bđang sống\b|\bcòn ở\b|\bsống ở\b",
            "profession": r"\bnghề\b|\blàm gì\b|\bcông việc\b",
            "response_style": r"\bstyle\b|\bkiểu trả lời\b|\bcách trả lời\b|\btrả lời như thế nào\b",
            "interests": r"\bquan tâm\b|\bsở thích\b",
            "favorite_drink": r"\bđồ uống\b|\buống gì\b",
            "favorite_food": r"\bmón ăn\b|\băn gì\b",
            "pet": r"\bnuôi\b|\bthú cưng\b",
        }
        lowered = message.casefold()
        asks_question = (
            "?" in message
            or re.search(r"\b(?:gì|đâu|nào|không)\s*[.!]*$", lowered) is not None
            or re.search(r"\b(?:nhắc lại|tóm tắt|nhớ lại)\b", lowered) is not None
        )
        asked: list[str] = []
        if asks_question:
            hits = [(m.start(), key) for key, pattern in keywords.items() if (m := re.search(pattern, lowered))]
            asked = [key for _, key in sorted(hits)]

        if asked:
            parts = [
                f"{PROFILE_FIELDS[key]}: {facts[key]}" if key in facts
                else f"{PROFILE_FIELDS[key]}: mình chưa có thông tin này trong hồ sơ"
                for key in asked
            ]
            return "Theo hồ sơ của bạn — " + "; ".join(parts) + "."
        if asks_question:
            return "Mình chưa thấy thông tin phù hợp trong hồ sơ để trả lời câu này."

        updates = extract_profile_updates(message)
        if updates:
            noted = "; ".join(f"{PROFILE_FIELDS[key]}: {value}" for key, value in updates.items())
            return f"Đã cập nhật hồ sơ — {noted}."
        return "Mình đã ghi nhận."

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Wire a live agent with tools and compact middleware.

        High-level design:
        - `build_chat_model(self.config.model)` for the selected provider
        - `InMemorySaver` for short-term thread state
        - tool to read `User.md`
        - tool to write/edit `User.md`
        - dynamic prompt that injects profile memory
        - summarization middleware for long threads
        """

        raise NotImplementedError
