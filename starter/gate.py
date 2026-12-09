from fractions import Fraction
import math

# Cho sẵn: TraceRow.from_dict (harness/contracts.py) kiểm schema, kiểu và token
# của một dòng trace. paired_bootstrap_ci (harness/stats.py) cố định cách lấy mẫu.
from harness.contracts import TraceRow
from harness.stats import paired_bootstrap_ci


class EvidenceError(ValueError):
    pass


def _validate_branch(rows: list[dict], expected_version: str, expected_config_hash: str, lock: dict) -> dict[str, TraceRow]:
    if not isinstance(rows, list):
        raise EvidenceError("Trace phải là danh sách")
    tasks_lock = lock.get("tasks")
    if not isinstance(tasks_lock, dict) or not tasks_lock:
        raise EvidenceError("Lock thiếu danh sách tác vụ")

    by_id: dict[str, TraceRow] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise EvidenceError("Mỗi dòng trace phải là dict")
        try:
            trace = TraceRow.from_dict(row)
        except (ValueError, TypeError, KeyError) as exc:
            raise EvidenceError(f"Dòng trace không hợp lệ: {exc}") from exc

        if type(trace.pair_order) is not int or trace.pair_order < 0:
            raise EvidenceError("pair_order phải là số nguyên không âm")
        if trace.split != "val":
            raise EvidenceError(f"Sai split: {trace.split!r}")
        if trace.version != expected_version:
            raise EvidenceError(f"Sai version: cần {expected_version!r}, nhận {trace.version!r}")
        if trace.task_id in by_id:
            raise EvidenceError(f"Trùng task_id: {trace.task_id}")
        if trace.task_id not in tasks_lock:
            raise EvidenceError(f"task_id ngoài lock: {trace.task_id}")

        meta = tasks_lock[trace.task_id]
        if trace.config_hash != expected_config_hash:
            raise EvidenceError(f"config_hash không khớp lock ở {trace.task_id}")
        if trace.task_hash != meta.get("sha256"):
            raise EvidenceError(f"task_hash không khớp lock ở {trace.task_id}")
        if trace.family != meta.get("family"):
            raise EvidenceError(f"family không khớp lock ở {trace.task_id}")
        if trace.protected is not meta.get("protected"):
            raise EvidenceError(f"protected không khớp lock ở {trace.task_id}")
        if trace.evaluator_hash != lock.get("evaluator_hash"):
            raise EvidenceError("evaluator_hash không khớp lock")
        if trace.budget_hash != lock.get("budget_hash"):
            raise EvidenceError("budget_hash không khớp lock")
        if not trace.lock_hash or trace.lock_hash != lock.get("lock_hash"):
            raise EvidenceError("lock_hash không khớp lock")
        if not isinstance(trace.run_id, str) or not trace.run_id:
            raise EvidenceError("Thiếu run_id hợp lệ")

        call_ids = trace.usage.get("call_ids")
        if (
            not isinstance(call_ids, list)
            or not 1 <= len(call_ids) <= 3
            or not all(isinstance(cid, str) and cid for cid in call_ids)
            or len(set(call_ids)) != len(call_ids)
        ):
            raise EvidenceError(f"usage.call_ids không hợp lệ ở {trace.task_id}")

        by_id[trace.task_id] = trace

    if set(by_id) != set(tasks_lock):
        missing = sorted(set(tasks_lock) - set(by_id))
        extra = sorted(set(by_id) - set(tasks_lock))
        raise EvidenceError(f"Tập task_id không khớp lock (thiếu={len(missing)}, thừa={len(extra)})")
    return by_id


def check_integrity(base: list[dict], cand: list[dict], lock: dict) -> None:
    """Nhận hai trace val và khóa tương ứng, trả None khi bằng chứng hợp lệ.

    lock có tasks (map task_id sang sha256, protected, family), lock_hash,
    base_hash, cand_hash, evaluator_hash, budget_hash. Mọi vi phạm sau, và mọi
    dòng làm TraceRow.from_dict ném lỗi, đều gây EvidenceError:

    1. Mỗi nhánh có đúng tập task_id của lock, không thiếu, trùng hoặc thừa.
    2. split là "val", version là "v0" ở base và "v1" ở cand.
    3. config_hash bằng base_hash hoặc cand_hash theo nhánh; task_hash, family,
       protected khớp mục tác vụ; evaluator_hash, budget_hash, lock_hash khớp.
    4. usage.call_ids là list gồm 1 đến 3 phần tử khác nhau.
    5. Cả hai nhánh cùng một bộ (mode, model, seed, run_id).
    6. pair_order: sắp task_id, cặp thứ i (từ 0) dùng hai số 2i và 2i+1. i chẵn
       thì v0 nhận 2i, i lẻ thì v1 nhận 2i. Ví dụ task a: v0=0, v1=1; task b:
       v1=2, v0=3.

    Ví dụ 39 trong 40 task_id là lỗi, CLI ghi ERROR và thoát 2.

    Xem docs/GUIDE.md § CP4, docs/CONTRACTS.md § Bằng chứng gate.
    """
    if not isinstance(lock, dict):
        raise EvidenceError("lock không hợp lệ")
    for required_key in ("tasks", "lock_hash", "base_hash", "cand_hash", "evaluator_hash", "budget_hash"):
        if required_key not in lock:
            raise EvidenceError(f"lock thiếu khóa {required_key}")

    base_by_id = _validate_branch(base, "v0", lock["base_hash"], lock)
    cand_by_id = _validate_branch(cand, "v1", lock["cand_hash"], lock)

    conditions = {
        (row.mode, row.model, row.seed, row.run_id)
        for row in (*base_by_id.values(), *cand_by_id.values())
    }
    if len(conditions) != 1:
        raise EvidenceError("Hai nhánh không cùng điều kiện (mode, model, seed, run_id)")

    for i, task_id in enumerate(sorted(lock["tasks"])):
        b_order = base_by_id[task_id].pair_order
        c_order = cand_by_id[task_id].pair_order
        expected_b = 2 * i if i % 2 == 0 else 2 * i + 1
        expected_c = 2 * i + 1 if i % 2 == 0 else 2 * i
        if b_order != expected_b or c_order != expected_c:
            raise EvidenceError(
                f"Sai pair_order ở {task_id}: v0={b_order} (cần {expected_b}), v1={c_order} (cần {expected_c})"
            )

    total0 = sum(r.usage["prompt_tokens"] + r.usage["completion_tokens"] for r in base_by_id.values())
    total1 = sum(r.usage["prompt_tokens"] + r.usage["completion_tokens"] for r in cand_by_id.values())
    if total0 == 0 and total1 > 0:
        raise EvidenceError("Mẫu số token bằng 0 khi v1 có token dương")


def paired_table(base, cand, protected: set[str]) -> dict:
    """Nhận hai trace đã kiểm và tập ID protected, trả bảng kết quả ghép cặp.

    Khóa kết quả gồm n11, b, c, n00, c_protected và flips. Ghép theo task_id
    dù thứ tự list khác nhau. Không có cặp đổi kết quả thì flips rỗng.
    Ví dụ 2 cặp từ trượt thành đạt và 1 cặp protected từ đạt thành trượt
    cho b=2, c=1, c_protected=1. Bằng chứng lỗi thuộc check_integrity.

    Xem docs/STATS.md § Bảng ghép cặp.
    """
    base_map = {row["task_id"]: row for row in base}
    cand_map = {row["task_id"]: row for row in cand}
    protected_set = set(protected)

    n11 = 0
    b = 0
    c = 0
    n00 = 0
    c_protected = 0
    flips: list[dict] = []

    for task_id in sorted(base_map):
        b_row = base_map[task_id]
        c_row = cand_map[task_id]
        p0 = bool(b_row["passed"])
        p1 = bool(c_row["passed"])
        is_prot = task_id in protected_set
        if p0 and p1:
            n11 += 1
        elif (not p0) and p1:
            b += 1
            flips.append({
                "task_id": task_id,
                "family": b_row["family"],
                "direction": "b",
                "protected": is_prot,
            })
        elif p0 and (not p1):
            c += 1
            if is_prot:
                c_protected += 1
            flips.append({
                "task_id": task_id,
                "family": b_row["family"],
                "direction": "c",
                "protected": is_prot,
            })
        else:
            n00 += 1

    return {
        "n11": n11,
        "b": b,
        "c": c,
        "n00": n00,
        "c_protected": c_protected,
        "flips": flips,
    }


def mcnemar_exact(b: int, c: int) -> float:
    """Nhận số nguyên không âm b, c và trả xác suất McNemar exact hai phía.

    Giá trị nằm trong [0, 1]. Không có cặp bất đồng thì p=1. Đầu vào ngoài
    miền gây ValueError. Ví dụ b=10, c=4 cho p xấp xỉ 0,1796.

    Xem docs/STATS.md § McNemar exact.
    """
    if type(b) is not int or type(c) is not int or b < 0 or c < 0:
        raise ValueError("b và c phải là số nguyên không âm")
    m = b + c
    if m == 0:
        return 1.0
    k = min(b, c)
    tail_sum = sum(math.comb(m, i) for i in range(k + 1))
    p = float(Fraction(2 * tail_sum, 1 << m))
    return min(1.0, p)


def decide(stats: dict, prereg: dict) -> tuple[str, list[str]]:
    """Nhận thống kê val hợp lệ và ngưỡng khóa, trả quyết định cùng lý do.

    ACCEPT khi thỏa mọi ngưỡng gate, danh sách lý do khi đó rỗng hoặc chứa
    ghi chú. REJECT trả đúng một chuỗi tiếng Việt cho mỗi ngưỡng bị vi phạm,
    chỉ áp alpha nếu require_significance bật. Giá trị bằng
    ngưỡng được chấp nhận. Ví dụ gain=3 với min_net_gain=4 cho REJECT,
    CLI thoát 1. EvidenceError và ERROR thuộc bước kiểm bằng chứng.

    Xem docs/BENCHMARK.md § Ngưỡng, docs/CONTRACTS.md § Bằng chứng gate.
    """
    reasons: list[str] = []

    net_gain = stats["b"] - stats["c"]
    if net_gain < prereg["min_net_gain"]:
        reasons.append(f"Tăng ròng b - c = {net_gain} nhỏ hơn ngưỡng min_net_gain ({prereg['min_net_gain']})")

    if stats["c"] > prereg["max_broken"]:
        reasons.append(f"Số bài bị làm hỏng c = {stats['c']} vượt ngưỡng max_broken ({prereg['max_broken']})")

    if stats["c_protected"] > prereg["max_protected_broken"]:
        reasons.append(
            f"Số bài protected bị làm hỏng c_protected = {stats['c_protected']} "
            f"vượt ngưỡng max_protected_broken ({prereg['max_protected_broken']})"
        )

    if stats["critical"] > prereg["max_critical"]:
        reasons.append(f"Số lỗi nghiêm trọng critical = {stats['critical']} vượt ngưỡng max_critical ({prereg['max_critical']})")

    if stats["token_increase_pct"] > prereg["max_token_increase_pct"]:
        reasons.append(
            f"Tăng token {stats['token_increase_pct']:.2f}% vượt ngưỡng max_token_increase_pct "
            f"({prereg['max_token_increase_pct']}%)"
        )

    if prereg.get("require_significance") and stats["p_value"] > prereg["alpha"]:
        reasons.append(f"Giá trị p McNemar {stats['p_value']:.4f} vượt ngưỡng alpha ({prereg['alpha']})")

    if reasons:
        return "REJECT", reasons
    return "ACCEPT", []
