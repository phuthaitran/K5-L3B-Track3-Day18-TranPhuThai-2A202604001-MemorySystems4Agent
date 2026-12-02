from __future__ import annotations

from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import tempfile
from typing import Any
import unicodedata

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import estimate_tokens


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """Đọc dataset JSON (UTF-8) và kiểm tra cấu trúc tối thiểu; không sửa dữ liệu."""

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a list of conversations")
    for conv in data:
        if not isinstance(conv, dict) or not {"id", "user_id", "turns", "recall_questions"} <= conv.keys():
            raise ValueError(f"{path}: conversation missing id/user_id/turns/recall_questions")
    return data


def recall_points(answer: str, expected: list[str]) -> float:
    """1 nếu đủ mọi chuỗi kỳ vọng, 0.5 nếu có một phần, 0 nếu không có; expected rỗng = 0.

    So khớp sau khi chuẩn hoá Unicode NFC và `casefold()` cả hai phía.
    """

    if not expected:
        return 0
    text = unicodedata.normalize("NFC", answer or "").casefold()
    hits = sum(unicodedata.normalize("NFC", item).casefold() in text for item in expected)
    if hits == len(expected):
        return 1
    return 0.5 if hits else 0


def heuristic_quality(answer: str, expected: list[str]) -> float:

    text = unicodedata.normalize("NFC", answer or "").casefold().strip()
    if not text:
        return 0.0
    coverage = (
        sum(unicodedata.normalize("NFC", item).casefold() in text for item in expected) / len(expected)
        if expected else 0.0
    )
    concise = 1.0 if 1 <= estimate_tokens(text) <= 80 else 0.0
    unknown = re.search(r"chưa biết|chưa có thông tin|không biết|chưa đủ thông tin|chưa thấy thông tin", text)
    informative = 0.0 if unknown else 1.0
    return round(min(5.0, max(0.0, 3 * coverage + concise + informative)), 2)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:

    users = sorted({conv["user_id"] for conv in conversations})
    size_before = sum(agent.memory_file_size(user) for user in users)

    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []
    for index, conv in enumerate(conversations, start=1):
        train_thread = f"{index:02d}-{conv['id']}-train"
        threads.append(train_thread)
        for turn in conv["turns"]:
            agent.reply(conv["user_id"], train_thread, turn)

        for q_index, question in enumerate(conv["recall_questions"], start=1):
            recall_thread = f"{index:02d}-{conv['id']}-recall-{q_index}"
            threads.append(recall_thread)
            result = agent.reply(conv["user_id"], recall_thread, question["question"])
            answer = result.get("response", "") if isinstance(result, dict) else ""
            expected = list(question.get("expected_contains", []))
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))

    size_after = sum(agent.memory_file_size(user) for user in users)
    count = len(recall_scores)
    return BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(thread) for thread in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(thread) for thread in threads),
        recall_score=round(sum(recall_scores) / count, 4) if count else 0.0,
        response_quality=round(sum(quality_scores) / count, 2) if count else 0.0,
        memory_growth_bytes=size_after - size_before,
        compactions=sum(agent.compaction_count(thread) for thread in threads),
    )


def format_rows(rows: list[BenchmarkRow]) -> str:
    """Bảng markdown, mỗi agent một dòng, đủ sáu chỉ số."""

    header = (
        "| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall "
        "| Response quality | Memory growth (bytes) | Compactions |"
    )
    lines = [header, "|---|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        lines.append(
            f"| {row.agent_name} | {row.agent_tokens_only} | {row.prompt_tokens_processed} "
            f"| {row.recall_score:.2f} | {row.response_quality:.2f} "
            f"| {row.memory_growth_bytes} | {row.compactions} |"
        )
    return "\n".join(lines)


def main() -> None:

    config = load_config(Path(__file__).resolve().parents[2])
    suites = [
        ("Standard", config.data_dir / "conversations.json"),
        ("Stress", config.data_dir / "advanced_long_context.json"),
    ]

    print("# Benchmark Day18 Track3 (offline, deterministic)")
    print(
        f"compact_threshold_tokens={config.compact_threshold_tokens}, "
        f"compact_keep_messages={config.compact_keep_messages}"
    )
    for suite_name, path in suites:
        conversations = load_conversations(path)
        turns = sum(len(conv["turns"]) for conv in conversations)
        questions = sum(len(conv["recall_questions"]) for conv in conversations)

        rows: list[BenchmarkRow] = []
        with tempfile.TemporaryDirectory(prefix=f"day18-{suite_name.lower()}-") as tmp:
            for agent_name, agent_cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
                state_dir = Path(tmp) / agent_name.lower()
                state_dir.mkdir(parents=True)
                suite_config = replace(config, state_dir=state_dir)
                agent = agent_cls(suite_config, force_offline=True)
                rows.append(run_agent_benchmark(agent_name, agent, conversations, suite_config))

        print()
        print(f"## {suite_name}: {len(conversations)} conversations, {turns} turns, {questions} recall questions")
        print()
        print(format_rows(rows))


if __name__ == "__main__":
    main()
