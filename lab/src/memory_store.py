from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import hashlib
import math
import re
import unicodedata

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}


def estimate_tokens(text: str) -> int:
    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(len(stripped.split()), math.ceil(len(stripped) / 4))


@dataclass
class UserProfileStore:
    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("user_id must be a non-empty string")
        if re.search(r"[/\\:\x00-\x1f]", user_id):
            raise ValueError(f"unsafe user_id: {user_id!r}")

        reserved = {"con", "prn", "aux", "nul"} | {f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10)}
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", user_id) and user_id not in reserved:
            dirname = user_id
        else:
            ascii_id = unicodedata.normalize("NFKD", user_id).encode("ascii", "ignore").decode("ascii")
            slug = re.sub(r"[^a-z0-9]+", "-", ascii_id.lower()).strip("-")[:40] or "user"
            digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:12]
            dirname = f"{slug}~{digest}"  # `~` không có trong ID gọn -> không thể trùng

        root = Path(self.root_dir)
        path = root / dirname / "User.md"
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"user_id escapes profile root: {user_id!r}")
        return path

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        if not path.is_file():
            return ""
        # newline="" để đọc đúng nội dung đã ghi, khớp với file_size.
        with open(path, "r", encoding="utf-8", newline="") as handle:
            return handle.read()

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        if not search_text:
            return False
        content = self.read_text(user_id)
        if search_text not in content:
            return False
        self.write_text(user_id, content.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.is_file() else 0


def extract_profile_updates(message: str) -> dict[str, str]:
    question_end = re.compile(
        r"(?:\b(?:gì|đâu|nào|sao|bao nhiêu)|phải không|hay không|đúng không|thế nào)"
        r"(?:\s+(?:nhỉ|vậy|ạ|thế|nhé))?\s*[.!…]*$",
        re.IGNORECASE,
    )  # không dùng "ai" vì đụng với "AI" cuối câu khẳng định
    request_start = re.compile(
        r"^(?:bạn\s+)?(?:(?:hãy|thử|có thể|giúp mình)\s+)*(?:nhắc lại|nhắc giúp|tóm tắt|nhớ lại xem|có biết)",
        re.IGNORECASE,
    )
    hypothetical = re.compile(r"^(?:nếu|giả sử|lỡ như)\b", re.IGNORECASE)
    clause_split = re.compile(r"\s*[,;:]\s*|\s+(?:chứ|nhưng|dù|mặc dù)\s+", re.IGNORECASE)
    negation = re.compile(
        r"\b(?:không còn|không phải|không sống|không ở|không làm|đừng|lúc đầu|ban đầu|"
        r"trước đây|trước đó|thông tin cũ|nghề cũ)\b",
        re.IGNORECASE,
    )
    joke = re.compile(r"\b(?:đùa|giỡn)\b", re.IGNORECASE)
    visit = re.compile(r"\b(?:đi họp|ra họp|bay ra|công tác|du lịch)\b", re.IGNORECASE)
    strong = re.compile(r"\b(?:vẫn|hiện tại|thực ra|thật ra)\b", re.IGNORECASE)
    value_stop = re.compile(r"\s+(?:và|nhưng|vì|để|nhé|như|mỗi|mà)\b|[,.;!?]", re.IGNORECASE)

    name_re = re.compile(
        r"^(?:(?:à|thì|giờ|chào bạn)\s+)*(?:(?:mình|tôi|em)\s+tên(?:\s+là)?|tên\s+(?:mình|tôi|em)\s+là)\s+(?P<rest>.+)$",
        re.IGNORECASE,
    )
    loc_prefix = re.compile(
        r"(?:\b(?:ở|tại|sang)|\bnơi ở(?:\s+hiện tại)?(?:\s+của mình)?\s+là)\s*$", re.IGNORECASE
    )
    role = (r"(?:(?:[A-Za-z][A-Za-z0-9+#./-]*\s+){0,3}?(?:engineer|developer|manager|scientist|designer"
            r"|analyst|researcher|architect)\b|kỹ sư(?:\s+phần mềm)?|lập trình viên|giáo viên|sinh viên)")
    profession_re = re.compile(rf"\b(?:làm|là|sang|thành)\s+(?:một\s+)?(?P<role>{role})", re.IGNORECASE)
    drink_words = r"(?:cà phê|cafe|trà|matcha|sinh tố|nước ép|sữa|ca cao|bia)"
    drink_re = re.compile(
        r"\bđồ uống\s+(?:yêu thích|ruột)(?:\s+của mình)?\s+(?:vẫn\s+)?là\s+(?P<v>.+)$"
        rf"|\b(?:vẫn|hay|thường)\s+uống\s+(?P<h>{drink_words}.*)$",
        re.IGNORECASE,
    )
    food_re = re.compile(
        r"\bmón\s+(?:ăn\s+)?(?:yêu thích|ruột)(?:\s+của mình)?\s+(?:vẫn\s+)?là\s+(?P<v>.+)$"
        r"|\băn\s+(?P<h>[^,.;!?]+?)\s+(?:và\s+)?(?:thấy\s+)?(?:đúng\s+)?là\s+món\s+(?:ruột|yêu thích)",
        re.IGNORECASE,
    )
    pet_re = re.compile(r"\bnuôi\s+(?:một\s+)?(?:(?:bé|con|chú)\s+)?(?P<v>.+)$", re.IGNORECASE)
    like_re = re.compile(
        r"(?<!giải )(?<!yêu )(?<!không )\bthích\s+|\bquan tâm(?:\s+nhiều)?\s+(?:đến|tới)\s+", re.IGNORECASE
    )
    like_stop = re.compile(r"\s+(?:vì|để|hơn|nhưng|khi|nếu|mà|lúc)\s+|[.;:!?]", re.IGNORECASE)
    style_like = re.compile(r"^(?:các\s+|những\s+)?(?:cách|câu trả lời|kiểu|style|so sánh|ví dụ|trình bày)\b", re.IGNORECASE)
    tech_word = re.compile(
        r"\b(?:python|java|javascript|sql|ai|ml|mlops|llm|rag|agent|benchmark|memory|data|devops"
        r"|cloud|backend|frontend|markdown|evaluation|pipeline)\b",
        re.IGNORECASE,
    )
    style_anchor = re.compile(r"trả lời|giải thích|trình bày", re.IGNORECASE)
    style_verb = re.compile(r"\b(?:muốn|(?<!giải )(?<!yêu )thích|hãy|nên|ưu tiên|giữ)\b", re.IGNORECASE)
    style_desc = re.compile(r"ngắn|gọn|bullet|ví dụ|rõ ý|cấu trúc|trade-off|định lượng|chi tiết", re.IGNORECASE)
    trailing = re.compile(r"(?:\s+(?:nhé|nha|giúp mình|kiểu thế này))*\s*[.!…]*$", re.IGNORECASE)

    found: list[tuple[str, str]] = []  # (field, value) theo thứ tự xuất hiện
    for sentence in split_sentences(message):
        if sentence.endswith("?") or question_end.search(sentence) or request_start.match(sentence):
            continue

        # Style trả lời: cần anchor (trả lời/giải thích/trình bày) + động từ mong muốn + mô tả.
        anchors = list(style_anchor.finditer(sentence))
        if anchors and style_verb.search(sentence) and style_desc.search(sentence):
            rest = sentence[anchors[-1].end():]
            if ":" in rest and style_desc.search(rest.rsplit(":", 1)[1]):
                rest = rest.rsplit(":", 1)[1]
            rest = re.sub(r"^[\s,:-]*(?:(?:thành|theo dạng|là|cũng|vẫn)\s+)*", "", rest, flags=re.IGNORECASE)
            style = trailing.sub("", rest).strip()
            if not style_desc.search(style):
                style = trailing.sub("", sentence).strip()
            found.append(("response_style", style))

        if hypothetical.match(sentence):
            continue
        noisy_job = bool(joke.search(sentence))
        noisy_loc = noisy_job or bool(visit.search(sentence))

        for clause in clause_split.split(sentence):
            clause = clause.strip()
            if not clause or negation.search(clause):
                continue

            match = name_re.match(clause)
            if match:
                words = []
                for token in match.group("rest").split()[:4]:
                    word = token.strip(",.;:!?\"'()")
                    if not word or not word[0].isupper():
                        break
                    words.append(word)
                    if word != token:
                        break
                if words:
                    found.append(("name", " ".join(words)))

            if not noisy_loc or strong.search(clause):
                location = None
                for place, position in find_known_locations(clause):
                    if loc_prefix.search(clause[:position]):
                        location = place  # nhiều nơi hợp lệ -> nơi nói sau cùng
                if location:
                    found.append(("location", location))

            if not noisy_job or strong.search(clause):
                roles = list(profession_re.finditer(clause))
                if roles:
                    found.append(("profession", roles[-1].group("role").strip()))

            for key, pattern in (("favorite_drink", drink_re), ("favorite_food", food_re), ("pet", pet_re)):
                match = pattern.search(clause)
                if match:
                    raw = match.groupdict().get("v") or match.groupdict().get("h") or ""
                    value = value_stop.split(raw, maxsplit=1)[0].strip(" \"'")
                    if value:
                        found.append((key, value))

        # "thích X, Y và Z" / "quan tâm đến ...": đồ uống hoặc mối quan tâm kỹ thuật.
        for trigger in like_re.finditer(sentence):
            items = like_stop.split(" " + sentence[trigger.end():], maxsplit=1)[0]
            for item in re.split(r"\s*,\s*|\s+(?:và|hoặc)\s+", items):
                item = item.strip()
                if not item or len(item.split()) > 5 or style_like.match(item) or re.search(r"\b(?:này|đó)\b", item):
                    continue
                if re.match(drink_words, item, re.IGNORECASE):
                    found.append(("favorite_drink", item))
                elif tech_word.search(item) or re.search(r"\b[A-Z]", item):
                    found.append(("interests", item))

    facts: dict[str, str] = {}
    for key, value in found:
        value = normalize_text(value)
        if not value:
            continue
        if key in ("interests", "response_style"):
            sep, limit = (", ", 8) if key == "interests" else (" | ", 3)
            items = [x for x in facts.get(key, "").split(sep) if x and x.casefold() != value.casefold()]
            facts[key] = sep.join((items + [value])[-limit:])
        else:
            facts[key] = value
    return facts


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:

    labels = {label: key for key, label in PROFILE_FIELDS.items()}
    facts: dict[str, str] = {}
    gist: list[str] = []
    compacted = 0

    for message in messages:
        role = message.get("role", "user")
        content = message.get("content") or ""
        if role == "summary":
            section = ""
            for line in content.splitlines():
                count = re.match(r"^Tóm tắt (\d+) tin nhắn cũ", line)
                if count:
                    compacted += int(count.group(1))
                elif line in ("Fact:", "Ý chính:"):
                    section = line
                elif line.startswith("- ") and section == "Fact:" and ": " in line:
                    label, value = line[2:].split(": ", 1)
                    if label in labels:
                        facts[labels[label]] = value
                elif line.startswith("- ") and section == "Ý chính:":
                    gist.append(line[2:])
            continue

        compacted += 1
        if role == "user":
            for key, value in extract_profile_updates(content).items():
                if key in ("interests", "response_style") and facts.get(key):
                    sep, limit = (", ", 8) if key == "interests" else (" | ", 3)
                    new_items = value.split(sep)
                    keep = [x for x in facts[key].split(sep) if x.casefold() not in {n.casefold() for n in new_items}]
                    facts[key] = sep.join((keep + new_items)[-limit:])
                else:
                    facts[key] = value
        words = normalize_text(content).split()
        if words:
            gist.append(f"{role}: " + " ".join(words[:12]) + (" …" if len(words) > 12 else ""))

    if not facts and not gist:
        return ""
    lines = [f"Tóm tắt {compacted} tin nhắn cũ."]
    if facts:
        lines.append("Fact:")
        lines.extend(f"- {PROFILE_FIELDS[key]}: {facts[key]}" for key in PROFILE_FIELDS if key in facts)
    if gist and max_items > 0:
        lines.append("Ý chính:")
        lines.extend(f"- {item}" for item in gist[-max_items:])
    return "\n".join(lines)


@dataclass
class CompactMemoryManager:

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self.state.setdefault(thread_id, {"messages": [], "summary": "", "compactions": 0})
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        messages.append({"role": role, "content": content})

        total = estimate_tokens(str(thread["summary"])) + sum(estimate_tokens(m["content"]) for m in messages)
        keep = max(0, self.keep_messages)
        if total <= self.threshold_tokens or len(messages) <= keep:
            return

        split = len(messages) - keep
        old, recent = messages[:split], messages[split:]
        previous = [{"role": "summary", "content": str(thread["summary"])}] if thread["summary"] else []
        thread["summary"] = summarize_messages(previous + old)
        thread["messages"] = recent
        thread["compactions"] = int(thread["compactions"]) + 1  # type: ignore[arg-type]

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if thread is None:
            return {"messages": [], "summary": "", "compactions": 0}
        return {
            "messages": [dict(m) for m in thread["messages"]],  # type: ignore[union-attr]
            "summary": thread["summary"],
            "compactions": thread["compactions"],
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        return int(thread["compactions"]) if thread else 0  # type: ignore[arg-type]
