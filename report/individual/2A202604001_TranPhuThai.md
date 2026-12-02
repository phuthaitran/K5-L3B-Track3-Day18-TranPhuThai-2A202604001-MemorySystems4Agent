# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Trần Phú Thái
- MSSV: 2A202604001
- Link repo và commit code đã chạy: https://github.com/phuthaitran/K5-L3B-Track3-Day18-TranPhuThai-2A202604001-MemorySystems4Agent, commit `45241b0`
- Python, hệ điều hành, lệnh cài đặt và chạy: 
    - Hệ điều hành: Ubuntu 24.04 trong WSL (Windows 11)
    - Python: Python 3.12.3 (chạy trong `.venv`)
    - Lệnh cài đặt và chạy:

MacOS/Linux: 
``` bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q
python lab/tools/test_lab.py lab/tests/student -q
python lab/src/benchmark.py
```

Windows:
``` powershell
python -m venv .venv
.venv/Scripts/Activate.ps1
python -m pip install -r lab/config/requirements.txt
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q
python lab/tools/test_lab.py lab/tests/student -q
python lab/src/benchmark.py
```

## Thiết kế CP1–CP3

Hệ thống tách bộ nhớ thành ba lớp độc lập. Baseline chỉ có lớp 1; Advanced có đủ ba lớp. Hai agent dùng chung estimator và chung hàm trích fact, nên mọi chênh lệch giữa chúng trong benchmark đến từ các lớp nhớ, không đến từ độ "thông minh" của phần offline.

| Lớp | Lưu ở đâu | Phạm vi | Baseline | Advanced |
|---|---|---|---|---|
| 1. Short-term | Message trên RAM, khoá theo thread | Một thread | Toàn bộ lịch sử thread | Chỉ phần recent (`keep_messages`) |
| 2. Compact | `summary` + recent trong `CompactMemoryManager` | Một thread | Không có | Có |
| 3. Persistent | File `User.md`, mỗi user một file | Một user, mọi thread, qua các lần tạo lại agent | Không có | Có |

**Lớp 1, short-term.**
- [`BaselineAgent._reply_offline`](../../lab/src/agent_baseline.py#L55) giữ toàn bộ message theo `thread_id` và mang hết vào prompt mỗi lượt. Nó nhớ trong cùng thread, nhưng thread mới của cùng user bắt đầu trống.
- Advanced chỉ giữ nguyên văn vài message gần nhất.

**Lớp 2, compact** ([`CompactMemoryManager.append`](../../lab/src/memory_store.py#L293), [`summarize_messages`](../../lab/src/memory_store.py#L234)).
- Khi `summary + messages` vượt `threshold_tokens` và còn message cũ hơn phần recent, phần cũ được nén và `compactions` tăng 1.
- Summary gồm `Fact:`, trích từ lời user, và tối đa 6 dòng `Ý chính:`, mỗi dòng 12 từ đầu.
- Summary mới kế thừa summary cũ, nên fact nói từ sớm không mất sau nhiều lần nén.

**Lớp 3, persistent** ([`UserProfileStore`](../../lab/src/memory_store.py#L35), [`extract_profile_updates`](../../lab/src/memory_store.py#L88)).
- `User.md` lưu mỗi fact một dòng `- <Nhãn PROFILE_FIELDS>: <giá trị>`.
- Fact được trích bằng regex. Câu hỏi và câu giả định bị bỏ qua. Mệnh đề phủ định hoặc nói về thông tin cũ ("không còn ở…") bị bỏ, và câu nhiễu ("câu đùa", "đi họp") chỉ được nhận khi có từ khẳng định như "vẫn".
- **Correction:** field đơn bị ghi đè tại chỗ bằng `edit_text`, nên giá trị cũ biến mất khỏi file. `interests` và `response_style` được gộp có giới hạn.
- `path_for` từ chối ID chứa `/ \ :` bằng `ValueError` và kiểm tra đường dẫn phải nằm trong root. ID không "gọn" được đổi thành `slug~hash` để hai user khác nhau không dùng chung file.

**Một lượt của Advanced** ([`_reply_offline`](../../lab/src/agent_advanced.py#L60)) chạy theo thứ tự: trích fact → cập nhật `User.md` → append tin nhắn user vào compact memory → đo prompt → sinh response → append câu trả lời → cộng token.
- Prompt = `User.md` + summary + recent ([`_estimate_prompt_context_tokens`](../../lab/src/agent_advanced.py#L119)); tin nhắn hiện tại được tính đúng một lần.
- [`_offline_response`](../../lab/src/agent_advanced.py#L132) đọc hồ sơ từ file và chỉ trả lời bằng giá trị hiện tại, không liệt kê giá trị cũ.
- Lịch sử compact được khoá theo `user_id + thread_id`, nên hai user dùng trùng tên thread không lẫn lịch sử.

**Hệ quả để đối chứng.**
- Baseline nhớ trong thread nhưng quên ở thread mới, và prompt của nó tăng gần bậc hai theo độ dài thread.
- Advanced nhớ qua thread và qua instance mới nhờ lớp 3, và giữ prompt gần như cố định ở thread dài nhờ lớp 2.
- Với hội thoại ngắn chưa chạm ngưỡng nén, Advanced vẫn phải cộng token hồ sơ vào mọi lượt nên có thể tốn prompt hơn Baseline.

## Hai bảng benchmark CP4

Số liệu lấy từ log chạy thật [`lab/results/benchmark.txt`](../../lab/results/benchmark.txt), chế độ offline, `compact_threshold_tokens=600`, `compact_keep_messages=4`.

**Standard** (10 conversation, 101 lượt, 14 câu recall)

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 3531 | 13870 | 0.00 | 1.00 | 0 | 0 |
| Advanced | 2984 | 22823 | 1.00 | 5.00 | 510 | 0 |

**Stress** (1 conversation, 16 lượt, 3 câu recall)

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2702 | 22180 | 0.00 | 1.33 | 0 | 0 |
| Advanced | 2879 | 8939 | 1.00 | 5.00 | 452 | 13 |

**Cách đo** ([`benchmark.py`](../../lab/src/benchmark.py)):
- **Recall** ([`recall_points`](../../lab/src/benchmark.py#L40)): chuẩn hoá NFC + `casefold()` cả hai phía. Đủ mọi chuỗi kỳ vọng = 1, một phần = 0.5, không có = 0, expected rỗng = 0. Lấy trung bình trên các câu recall.
- **Quality 0–5** ([`heuristic_quality`](../../lab/src/benchmark.py#L55)): `3 × tỉ lệ chuỗi kỳ vọng xuất hiện + 1 nếu câu trả lời gọn (1–80 token) + 1 nếu không nói "chưa biết / chưa có thông tin"`. Câu trả lời rỗng = 0. Đây là heuristic so khớp chuỗi, không phải đánh giá ngữ nghĩa của model thật.
- **Token:** dùng chung `estimate_tokens`.
  - *Agent tokens only* = user + assistant mỗi lượt, tính một lần.
  - *Prompt tokens processed* = context thực sự dùng ở từng lượt. Baseline: toàn bộ lịch sử thread. Advanced: `User.md` + summary + recent. Tin nhắn hiện tại được tính đúng một lần.
  - Cả hai cột và *Compactions* đều cộng qua mọi training thread **và** recall thread.
- **Giao thức** ([`run_agent_benchmark`](../../lab/src/benchmark.py#L80)):
  - Conversation chạy theo đúng thứ tự.
  - Ngay sau mỗi conversation, mỗi câu recall được hỏi trong một thread mới riêng.
  - Agent chỉ nhận câu hỏi; `expected_contains` chỉ vào hàm chấm.
  - Memory growth = tổng kích thước hồ sơ của mọi user trong suite, sau trừ trước.
- **State sạch** ([`main`](../../lab/src/benchmark.py#L143)): mỗi suite một `TemporaryDirectory`, mỗi agent một thư mục con (`dataclasses.replace(config, state_dir=...)`). Thư mục tự xoá khi xong, không đụng `state/` thật.
- **Đối chiếu hai lần chạy:** chạy lần hai và so bằng `cmp` với `benchmark.txt` → giống hệt từng byte.

## Phân tích và test CP5

**Recall qua instance mới.** Advanced đạt recall 1.00 ở cả hai suite vì mỗi câu recall chạy trên thread mới, và câu trả lời được đọc từ `User.md` trên đĩa (lớp 3). Baseline đạt 0.00 vì nó chỉ có lịch sử của thread hiện tại (lớp 1), mà thread recall thì trống. Correction hoạt động đúng:
- Standard trả "Huế", "MLOps engineer" chứ không phải Đà Nẵng hay backend engineer.
- Stress trả "Đà Nẵng", và không bị Hà Nội (nơi đi họp) hay "product manager" (câu đùa) ghi đè.

**Vì sao Advanced tốn prompt hơn ở hội thoại ngắn (Standard: 22 823 so với 13 870).** Tin nhắn Standard ngắn, nên lịch sử một thread không bao giờ vượt ngưỡng 600 token và không lần nén nào xảy ra. Advanced vẫn phải mang thêm `User.md` (khoảng 100–130 token, lớn dần qua các conversation) vào **mọi** lượt, kể cả 14 lượt recall. Lợi ích của Advanced ở suite này là recall, không phải token.

**Compact ở thread dài (Stress: 8 939 so với 22 180, khoảng 40%).** Mỗi tin nhắn Stress dài 100–200 token. Prompt của Baseline vì vậy tăng gần bậc hai: lượt thứ n đọc lại n−1 lượt trước. Advanced nén 13 lần, nên prompt mỗi lượt gần như cố định ở mức hồ sơ + summary (khoảng 190 token) + 4 message recent. *Agent tokens only* của hai bên gần nhau, vì cột này không tính phần lịch sử bị đọc lại. Chênh lệch chi phí thật nằm ở cột prompt.

**Memory growth.** `User.md` tăng 510 byte (Standard) và 452 byte (Stress). Hồ sơ không phình theo số lượt, nhờ hai cơ chế:
- Field đơn được ghi đè tại chỗ.
- `interests` giữ tối đa 8 mục, `response_style` giữ tối đa 3 chỉ dẫn.

Đổi lại, hồ sơ là chi phí cố định cộng vào mọi prompt.

**Rủi ro và giới hạn.**
- *Fact sai:* extraction bằng regex có thể ghi nhầm (ví dụ địa danh không có trong `vi_text.KNOWN_LOCATIONS` thì không nhận được), và fact sai sẽ tồn tại qua mọi phiên cho đến khi được đính chính.
- *Summary mất thông tin:* phần `Ý chính:` chỉ giữ 6 dòng, mỗi dòng 12 từ. Chi tiết như số liệu trong các bản tin Stress bị mất theo thiết kế; chỉ phần `Fact:` được bảo toàn.
- *Giới hạn so khớp chuỗi:* recall chỉ kiểm tra chuỗi có mặt, không bắt được câu trả lời chứa thêm fact sai. Quality của Baseline vẫn đạt 1–1.33 chỉ nhờ trả lời ngắn. Riêng câu recall đầu tiên của Stress ("Sang thread mới rồi, nhắc lại giúp mình…"), Baseline không nhận ra là câu hỏi vì nó chỉ bắt "nhắc lại" ở đầu câu, nên được 2 điểm quality cho câu "đã ghi nhận".
- *Offline:* response được ghép từ hồ sơ bằng template. Kết quả chứng minh bộ nhớ đúng, không đo chất lượng ngôn ngữ của một LLM thật hay hoá đơn API.

**Bốn test cá nhân** ([`lab/tests/student/test_agents.py`](../../lab/tests/student/test_agents.py), log [`pytest-student.txt`](../../lab/results/pytest-student.txt): 4 passed). Mỗi test dùng `tmp_path`, ép offline, ngưỡng nén 80, giữ 2 message.

| Test | Kiểm tra gì |
|---|---|
| `test_user_markdown_read_write_edit` | CRUD, `edit_text` thay đúng 1 lần / trả False khi không thấy, hai user (kể cả `Lan` và `lan`) khác file, ID thoát root bị chặn; correction qua agent: file chỉ còn Đà Lạt, không còn Cần Thơ; câu hỏi không làm file lớn thêm |
| `test_compact_trigger` | Nén ≥ 2 lần, recent giữ đúng nội dung và thứ tự, fact ở lượt đầu (tên, thú cưng) còn trong summary, summary ngắn hơn phần bị thay, thread khác không bị ảnh hưởng |
| `test_cross_session_recall` | **Ca ngoài dataset** (Minh Thư, Cần Thơ → Đà Lạt, công tác Singapore, câu đùa "data scientist"): instance mới + thread mới trả đúng tên / Đà Lạt / data engineer và không chứa Cần Thơ, Singapore, data scientist, hay thông tin của user khác; Baseline nhớ trong thread cũ, quên ở thread mới, không tạo `User.md` |
| `test_compact_reduces_prompt_load_on_long_thread` | Prompt của Advanced < 1/3 Baseline trên 31 lượt dài; prompt mỗi lượt của Baseline tăng > 10 lần còn Advanced < 2 lần; hồ sơ lớn được tính vào prompt; token hội thoại < token prompt |

Core test: [`pytest-core.txt`](../../lab/results/pytest-core.txt), 27 passed. Toàn suite (`test_lab.py -q`): 51 passed.

**Kiểm tra test có bắt lỗi thật không (mutation).** Tôi chạy test cá nhân trên một bản sao repo có cài lỗi cố ý. Cả 7 lỗi sau đều làm ít nhất một test fail:
- summary không kế thừa summary cũ;
- `edit_text` thay mọi lần xuất hiện;
- Baseline dùng chung lịch sử giữa các thread;
- Advanced trả lời không đọc hồ sơ;
- prompt bỏ `User.md`;
- correction nối thêm dòng thay vì ghi đè;
- không bao giờ nén.

**Một lỗi đã tìm được và cách sửa.**
- *Lỗi:* trong lần chạy đầu tiên trên dataset, câu conv-01 "Mình ở Đà Nẵng và đang làm backend engineer cho startup AI." không sinh fact nào.
- *Nguyên nhân:* danh sách từ hỏi có "ai" (= who), nên câu kết thúc bằng "AI." bị coi là câu hỏi và bị bỏ qua.
- *Sửa:* bỏ "ai" khỏi danh sách từ hỏi trong `extract_profile_updates`, ghi chú lý do ngay tại regex. Câu hỏi thật có "ai" (ví dụ "DũngCT là ai không?") vẫn bị loại vì có dấu `?`.
- *Bằng chứng kiểm lại:* câu trên cho ra `{location: Đà Nẵng, profession: backend engineer}`, và toàn bộ recall question của hai dataset vẫn cho `{}`.

Lỗi thứ hai nằm ở chính test: lần mutation đầu, lỗi "prompt bỏ `User.md`" không bị bắt, vì hồ sơ nhỏ hơn nhiều so với message dài trong recent. Tôi đã thêm ca hồ sơ lớn + tin nhắn ngắn ở instance mới; mutation này giờ làm test fail.

## Bonus và tự đánh giá

**Bonus:** không thực hiện. Live mode (`_maybe_build_langchain_agent`) giữ nguyên scaffold; không có confidence threshold hay memory decay.

**Tự chấm** (dựa trên test và log ở trên):

| Mã | Tiêu chí | Tự chấm |
|---|---|---:|
| C1 | Estimator dùng chung | 5/5 |
| C2 | CRUD hồ sơ, đường dẫn user | 10/10 |
| C3 | Compact có tác dụng | 15/15 |
| C4 | Baseline và counter | 10/10 |
| C5 | Persistent recall | 15/15 |
| C6 | Correction, nhiễu, tách user | 10/10 |
| C7 | Định nghĩa chỉ số | 10/10 |
| C8 | Giao thức benchmark | 10/10 |
| C9 | Test cá nhân | 5/5 |
| C10 | Báo cáo và bằng chứng | 10/10 |
| | **Tổng** | **100/100** |


**Phần còn thiếu / chưa tốt:**
- Extraction phụ thuộc regex và danh sách địa danh có sẵn.
- Baseline chỉ nhận "nhắc lại" ở đầu câu, lệch với Advanced (chỉ ảnh hưởng quality, không ảnh hưởng recall).
- Style được lưu dạng 3 chỉ dẫn nối nhau, nên câu trả lời dài hơn cần thiết.

## AI, tài liệu tham khảo và khó khăn

**Công cụ AI:** Claude Code (Anthropic) viết phần lớn code của `memory_store.py`, `agent_baseline.py`, `agent_advanced.py`, `benchmark.py`, bốn test cá nhân và bản nháp các mục báo cáo. Tôi đã tự đọc và kiểm tra code, chạy test và benchmark và chịu trách nhiệm giải thích code.

**Nguồn tham khảo:** Tài liệu của đề: `docs/contracts.md`, `docs/student_guide.md`, `docs/CHECKPOINTS.md`, `docs/exercises.md`, `docs/RUBRIC.md`, `docs/SUBMISSION.md`; docstring trong scaffold; helper `lab/src/vi_text.py`. Không dùng thư viện ngoài `requirements.txt`.

**Cách kiểm chứng:**
- Chạy autograder theo từng nhóm `cp1`…`cp4` trên WSL; chạy `check_frozen.py` sau mỗi bước.
- Chạy extraction trên toàn bộ turn và recall question của hai dataset để đọc hồ sơ cuối và summary bằng mắt, không chỉ nhìn test pass.
- Cộng token từng lượt bằng tay để so với counter.
- Chạy benchmark hai lần và so từng byte.
- Chạy mutation test để chắc test cá nhân bắt được lỗi.

**Khó khăn:** Khó khăn chính của bài là cần phải tách biệt các câu khẳng định ổn định, câu đính chính ("...không còn", "...trước đây"), và các câu gây nhiễu (đùa, giỡn, ...). Do đó, khi trích xuất profile cần đề ra các rule rõ ràng để tránh nhầm lẫn.

[Bổ sung: khó khăn bạn gặp và các quyết định thiết kế bạn tự giải thích được, ví dụ vì sao chọn field có cấu trúc thay vì ghi chú nguyên văn, vì sao khoá compact theo `user_id + thread_id`, vì sao Advanced tốn prompt hơn ở Standard.]
