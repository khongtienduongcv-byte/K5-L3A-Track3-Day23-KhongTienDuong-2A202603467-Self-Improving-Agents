# Báo cáo quyết định

## Điều kiện đo

| Mục | Ghi nhận |
|---|---|
| Mode và model thực dùng | Mode `mock` (offline, 0 USD, 0 network calls), model khai báo `qwen/qwen3-coder-30b-a3b-instruct`, seed `2311`. |
| Lý do chọn ngưỡng trước val | Chốt trước khi tạo ứng viên theo chuẩn BENCHMARK: `min_net_gain=4` (tương đương +10 pp trên 40 cặp val để mức cải thiện đủ rõ), `max_broken=2` (khống chế hồi quy chung), `max_protected_broken=0` và `max_critical=0` (bảo vệ tuyệt đối tác vụ quan trọng và không chấp nhận lỗi nghiêm trọng), `max_token_increase_pct=20` (tránh nhồi context), `require_significance=false` với `alpha=0.10` (luôn báo p-value McNemar exact và CI 90% để đánh giá độ bất định), `smoke_required=3` (3/3 kiểm tra vận hành). |
| Có dùng ứng viên mẫu hoặc sửa tay không | Không. Tự đề xuất ứng viên `v1` từ `submission/idea.json` qua `starter/propose.py` (`used_example: false`, `edited_by_human: false`). |

## Bảng từ bằng chứng

Chạy `python run.py report-tables` để sinh bảng sau. Không sửa tay.

<!-- tables:auto -->
| Chỉ số | Kết quả |
|---|---|
| Ứng viên | v1 |
| Tệp thay đổi | system_prompt.md |
| SHA-256 cấu hình v0 | 964ede15b100d6215f1234a16d2165c93deacaf6119de153417ed8f2e63e973c |
| SHA-256 cấu hình ứng viên | 178b8d033817b2ad5fa926be847a21d6d6c9f0d5efa9f970df4984a72eb5f5c9 |
| Cụm dev | chunk:edge_empty (3), dedupe:edge_order (3), moving_average:edge_window (3) |
| Dự đoán Δpass | 15.0 pp |
| Dự đoán Δtoken | 8.0 % |
| Cùng đạt / cải thiện b / hồi quy c / cùng trượt | 15 / 8 / 5 / 12 |
| Hồi quy protected | 1 |
| Δpass | 7,50 pp |
| McNemar exact p | 0,5811 |
| Khoảng tin cậy 90 % | -7,50 đến 22,50 pp |
| Δtoken | 15,48 % |
| Quyết định | REJECT |
| Rollback | v0, smoke 3/3 |
<!-- /tables:auto -->

## Lập luận

| Mục | Phân tích |
|---|---|
| Mỗi câu thêm vào dựa trên bằng chứng dev nào (task_id, bạn thấy gì) | Ứng viên `v1` thêm đúng 2 câu tiếng Anh vào cuối `system_prompt.md` (1 tệp duy nhất): (1) Câu 1 (*"For chunking, keep the final partial batch and reject empty input or nonpositive size."*) dựa trên cụm `chunk:edge_empty` gồm `dev-chunk-50ce085b3a`, `dev-chunk-5a0b7d48d0`, `dev-chunk-f227677edf`: trên `v0-dev.jsonl`, cả 3 bài đều qua `visible` nhưng trượt `evaluator` với tag `edge_empty` vì `issue.md` yêu cầu giữ batch cuối và từ chối đầu vào rỗng/size không dương nhưng prompt `v0` chưa nhắc tới họ `chunk`. (2) Câu 2 (*"For moving_average, reject a nonpositive window, empty input, or a window longer than the input; for dedupe, preserve first-occurrence order including list items and drop any configured sentinel."*) dựa trên hai cụm còn lại là `moving_average:edge_window` (`dev-moving-average-67f4d2b7bd`, `dev-moving-average-e03ee8f35c`, `dev-moving-average-fb26dc304b`) và `dedupe:edge_order` (`dev-dedupe-0ca8583033`, `dev-dedupe-8b4a15e2ea`, `dev-dedupe-d3da4beb4a`), nơi `v0` đều qua `visible` nhưng trượt ca biên do prompt `v0` chưa có quy tắc biên cho hai họ này. |
| Quyết định là gì, mỗi lý do ứng với ngưỡng nào | Quyết định: **REJECT** (`exit_code = 1`), giữ `ACTIVE` ở `v0`. Vi phạm đồng thời 3 ngưỡng đã khóa trong `PREREG.json`: (1) Tăng ròng `b - c = 8 - 5 = 3` < `min_net_gain = 4`; (2) Số bài bị làm hỏng `c = 5` > `max_broken = 2`; (3) Số bài protected bị làm hỏng `c_protected = 1` > `max_protected_broken = 0`. Các ngưỡng còn lại đều đạt: `critical = 0 <= max_critical (0)`, `Δtoken = +15,48 % <= max_token_increase_pct (20 %)`, và `require_significance = false` (tuy vậy `p = 0,5811` và `CI 90 % = [-7,50; 22,50] pp` chứa 0 cũng cho thấy mức tăng ròng chưa có ý nghĩa thống kê). |
| Δpass và Δtoken: dự đoán so với đo thật | **Δpass**: dự đoán `+15,0 pp` (kỳ vọng tăng ròng khoảng +6/40 bài), thực tế đo được `+7,50 pp` (`v0` đạt 20/40, `v1` đạt 23/40, tăng ròng `+3/40`), thấp hơn dự đoán `7,50 pp` do đánh giá thấp rủi ro hồi quy chéo (`c = 5`) khi gộp nhiều quy tắc trong một lần sửa prompt. **Δtoken**: dự đoán `+8,0 %`, thực tế đo được `+15,48 %` (từ `466,55` lên `538,775` token/tác vụ), cao hơn dự đoán `7,48` điểm phần trăm vì câu bổ sung dài (~265 ký tự) làm tăng cả prompt token lẫn độ dài phản hồi trung bình trên 40 tác vụ, dù vẫn nằm dưới trần `20 %`. |
| Bài nào đổi đạt/trượt, thuộc nhóm lỗi nào. Nêu ít nhất một bài bị làm hỏng (c), nếu không có ghi c = 0 | Tổng cộng có 13 bài đổi kết quả (`b = 8`, `c = 5`): **(a) Nhóm cải thiện (`b = 8`)**: họ `chunk` (`edge_empty`) tăng mạnh +4/0 (`val-chunk-09ac7d7dec`, `val-chunk-0cb759c88b`, `val-chunk-89d0ae5397` [protected], `val-chunk-aca6163b3d`), chứng tỏ chỉ dẫn đúng trọng tâm cho `chunk` có tác dụng; ngoài ra tăng thêm 1 bài mỗi họ `merge_config` (`val-merge-config-ab1d9cd77f`), `normalize_name` (`val-normalize-name-9e8f1ddaab`), `paginate` (`val-paginate-2f5a39369a`), `parse_ts` (`val-parse-ts-8ddd7cdd5c`). **(b) Nhóm bị làm hỏng (`c = 5`)**: họ `paginate` (`edge_bounds`) hỏng 3 bài (`val-paginate-5fb5a41903`, `val-paginate-cc75e65985`, `val-paginate-f342dc4d55` — đều đạt ở `v0` nhưng trượt ca biên ở `v1`, nhiều khả năng do chỉ dẫn từ chối đầu vào rỗng tác động ngược lên hành vi trả rỗng của phân trang); và họ `round_money` (`edge_rounding`) hỏng 2 bài (`val-round-money-1df8f3af68` **[protected]** và `val-round-money-5f2bccfabe`). Bài protected `val-round-money-1df8f3af68` bị làm hỏng là ví dụ điển hình của hồi quy ngoài dự kiến khi prompt dài và trộn nhiều họ cùng lúc. |
| Val còn hạn chế gì (ít mẫu, thiên lệch khi chọn ứng viên) | Tập `val` chỉ có `n = 40` tác vụ (8 họ × 5 bài/họ, 8 bài protected), nên độ bất định lớn: mỗi bài chiếm `2,5 pp`, khiến `CI 90 %` của `Δpass` rộng tới `[-7,50; 22,50] pp` và lực kiểm định (statistical power) thấp (`p = 0,5811`). Ngoài ra, nếu lặp lại việc sửa ứng viên rồi chọn bản có điểm `val` cao nhất, sẽ xuất hiện **thiên lệch chọn ứng viên (winner's curse / selection bias)**: điểm `val` bị thổi phồng do khớp nhiễu của 40 bài này và không còn phản ánh đúng hiệu năng tổng quát ngoài mẫu. |
| Held-out so với val, chưa có thì ghi CHƯA ĐO | **CHƯA ĐO** (giảng viên sẽ đo tập held-out sau thời điểm `FREEZE.json` trên cả `v0` và ứng viên `v1` đã khóa, bất kể `ACTIVE` đang là `v0`). |
| Bước tiếp theo và cách kiểm chứng | Vì kết quả là **REJECT**, giữ nguyên `ACTIVE = v0` và không phát hành `v1`. Trong vòng cải tiến kế tiếp (tạo trên workspace mới độc lập để giữ nguyên bằng chứng đã khóa): (1) Thu hẹp giả thuyết — chỉ sửa tập trung một nhóm hợp đồng cùng mẫu (ví dụ `chunk` và `moving_average` tách bạch rõ phạm vi, **không** gộp thêm `dedupe` và nhấn mạnh không ảnh hưởng `paginate` hay `round_money`) nhằm đưa `c_protected = 0`, `c <= 2` và giữ `Δtoken < 10 %`; (2) Khóa `PREREG` và ứng viên mới trước khi chạy đo ghép cặp xen kẽ; (3) Kiểm chứng độc lập trên `val_b` (đánh giá winner's curse nếu so nhiều ứng viên) và đối chiếu lại với held-out sau freeze trước khi cân nhắc phát hành có duyệt. |
