from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import unicodedata

import pytest

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore, estimate_tokens


def make_config(tmp_path: Path):
    """Config cô lập cho từng test: state nằm trong `tmp_path`, ngưỡng compact nhỏ."""

    config = load_config(tmp_path)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    return replace(config, state_dir=state_dir, compact_threshold_tokens=80, compact_keep_messages=2)


def norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """CRUD `User.md`, tách user, chặn thoát root, và correction thật sự sửa file trên đĩa."""

    store = UserProfileStore(tmp_path / "profiles")
    assert store.read_text("lan") == "" and store.file_size("lan") == 0

    path = store.write_text("lan", "- Nơi ở hiện tại: Huế\n- Ghi chú: Huế mộng mơ\n")
    store.write_text("khoa", "- Nơi ở hiện tại: Nha Trang\n")
    assert Path(path).is_file() and Path(path).name == "User.md"
    assert store.path_for("lan") != store.path_for("khoa")
    # Hai ID chỉ khác hoa/thường vẫn phải là hai file khác nhau.
    assert store.path_for("Lan") != store.path_for("lan")

    # edit thay đúng MỘT lần xuất hiện; chuỗi không có -> False và file không đổi.
    assert store.edit_text("lan", "Huế", "Đà Lạt") is True
    assert store.read_text("lan") == "- Nơi ở hiện tại: Đà Lạt\n- Ghi chú: Huế mộng mơ\n"
    before = store.read_text("lan")
    assert store.edit_text("lan", "Cần Thơ", "x") is False
    assert store.read_text("lan") == before
    assert store.read_text("khoa") == "- Nơi ở hiện tại: Nha Trang\n"
    assert store.file_size("lan") == len(before.encode("utf-8"))

    # Đường dẫn user không được thoát khỏi thư mục profile.
    for bad in ("../../outside", "..\\outside", "C:/outside", ""):
        with pytest.raises(ValueError):
            store.path_for(bad)
    assert store.path_for("..").resolve().is_relative_to(store.root_dir.resolve())

    # Correction qua agent: file trên đĩa chỉ còn giá trị mới, câu hỏi không ghi gì thêm.
    config = make_config(tmp_path)
    agent = AdvancedAgent(config, force_offline=True)
    agent.reply("thu", "t", "Mình sống ở Cần Thơ. Mình làm data engineer.")
    agent.reply("thu", "t", "Mình không còn ở Cần Thơ, giờ mình chuyển sang sống ở Đà Lạt.")
    size_after_correction = agent.memory_file_size("thu")
    agent.reply("thu", "t", "Mình có còn sống ở Cần Thơ không?")
    profile = norm(agent.profile_store.read_text("thu"))
    assert "đà lạt" in profile and "cần thơ" not in profile and "data engineer" in profile
    assert agent.memory_file_size("thu") == size_after_correction


def test_compact_trigger(tmp_path: Path) -> None:
    """Thread dài phải compact: giữ đúng recent, summary ngắn hơn phần bị thay, giữ fact sớm."""

    manager = CompactMemoryManager(threshold_tokens=80, keep_messages=2)
    manager.append("long", "user", "Mình tên là Minh Thư. Mình nuôi một bé mèo tên Mướp.")
    filler = [("Nhật ký kỹ thuật về pipeline dữ liệu và cách giám sát hệ thống. " * 6) + str(i) for i in range(12)]
    for text in filler:
        manager.append("long", "user", text)
    manager.append("long", "assistant", "gần nhất một")
    manager.append("long", "user", "gần nhất hai")

    ctx = manager.context("long")
    assert manager.compaction_count("long") >= 2 and ctx["compactions"] == manager.compaction_count("long")
    assert ctx["messages"] == [
        {"role": "assistant", "content": "gần nhất một"},
        {"role": "user", "content": "gần nhất hai"},
    ]
    summary = norm(ctx["summary"])
    assert "minh thư" in summary and "mèo" in summary  # fact từ lượt đầu sống qua nhiều lần nén
    replaced_tokens = sum(estimate_tokens(t) for t in filler) + estimate_tokens("Mình tên là Minh Thư.")
    assert 0 < estimate_tokens(ctx["summary"]) < replaced_tokens  # nén thật, không chép nguyên văn

    # Thread khác độc lập; thread ngắn dưới ngưỡng không bị compact.
    manager.append("short", "user", "ngắn")
    assert manager.compaction_count("short") == 0
    assert manager.context("short") == {"messages": [{"role": "user", "content": "ngắn"}], "summary": "", "compactions": 0}

    # Agent dùng đúng manager: thread dài của Advanced cũng phải compact.
    agent = AdvancedAgent(make_config(tmp_path), force_offline=True)
    for text in filler:
        agent.reply("thu", "agent-long", text)
    assert agent.compaction_count("agent-long") > 0 and agent.compaction_count("other") == 0


def test_cross_session_recall(tmp_path: Path) -> None:
    """Ca ngoài dataset: Advanced nhớ qua instance mới + thread mới, đúng fact sau correction và
    bỏ qua nhiễu; Baseline quên ở thread mới; hai user không lẫn hồ sơ."""

    config = make_config(tmp_path)
    advanced = AdvancedAgent(config, force_offline=True)
    base_config = make_config(tmp_path / "baseline")  # state riêng để kiểm tra Baseline không ghi file
    baseline = BaselineAgent(base_config, force_offline=True)
    teach = [
        "Mình tên là Minh Thư. Mình sống ở Cần Thơ và làm data engineer.",
        "Mình không còn ở Cần Thơ, giờ mình chuyển sang sống ở Đà Lạt.",
        "Tuần sau mình đi công tác ở Singapore vài ngày.",
        "Data scientist chỉ là câu đùa của team, nghề của mình vẫn là data engineer.",
    ]
    for text in teach:
        advanced.reply("thu", "learn", text)
        baseline.reply("thu", "learn", text)
    advanced.reply("khoa", "learn", "Mình tên là Minh Khoa. Mình ở Nha Trang.")

    # Baseline vẫn nhớ trong thread cũ nhưng quên ở thread mới.
    assert "minh thư" in norm(baseline.reply("thu", "learn", "Mình tên gì?")["response"])
    fresh_base = norm(baseline.reply("thu", "fresh", "Mình tên gì và đang ở đâu?")["response"])
    assert "minh thư" not in fresh_base and "đà lạt" not in fresh_base
    assert baseline.memory_file_size("thu") == 0 and not list(base_config.state_dir.rglob("User.md"))
    assert advanced.memory_file_size("thu") > 0

    # Instance mới đọc lại từ đĩa (không dùng chung dict trên RAM với instance cũ).
    restarted = AdvancedAgent(config, force_offline=True)
    answer = norm(restarted.reply("thu", "fresh", "Tên mình là gì, hiện mình ở đâu và làm nghề gì?")["response"])
    assert "minh thư" in answer and "đà lạt" in answer and "data engineer" in answer
    for stale in ("cần thơ", "singapore", "data scientist", "minh khoa", "nha trang"):
        assert stale not in answer, stale


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """Luồng dài: prompt của Advanced (có profile) phải thấp hơn Baseline, và prompt mỗi lượt
    của Advanced không tăng theo độ dài thread như Baseline."""

    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    advanced.reply("reader", "long", "Mình tên là Minh Thư.")
    baseline.reply("reader", "long", "Mình tên là Minh Thư.")

    adv_turns, base_turns = [], []
    for index in range(30):
        text = ("Bản tin kỹ thuật dài về hệ thống gợi ý và chi phí suy luận. " * 8) + str(index)
        base_turns.append(baseline.reply("reader", "long", text)["prompt_tokens"])
        adv_turns.append(advanced.reply("reader", "long", text)["prompt_tokens"])

    assert advanced.compaction_count("long") > 0
    assert 0 < advanced.prompt_token_usage("long") < baseline.prompt_token_usage("long") / 3
    # Baseline: prompt lượt cuối gấp nhiều lần lượt đầu; Advanced: gần như phẳng.
    assert base_turns[-1] > 10 * base_turns[0]
    assert adv_turns[-1] < 2 * adv_turns[0]
    # Prompt của Advanced phải gồm profile: hồ sơ lớn + tin nhắn ngắn ở thread mới, instance mới
    # -> prompt lượt đó >= token(User.md) + token(tin nhắn), tức profile được tính đúng vào prompt.
    profile = "- Ghi chú: hồ sơ bền vững phải được mang vào prompt mỗi lượt.\n" * 20
    advanced.profile_store.write_text("big", profile)
    fresh = AdvancedAgent(config, force_offline=True).reply("big", "fresh", "Xin chào")
    assert fresh["prompt_tokens"] >= estimate_tokens(profile) + estimate_tokens("Xin chào")
    # Token hội thoại chỉ cộng user + assistant một lần, không cộng lịch sử lặp lại.
    assert advanced.token_usage("long") < advanced.prompt_token_usage("long")
