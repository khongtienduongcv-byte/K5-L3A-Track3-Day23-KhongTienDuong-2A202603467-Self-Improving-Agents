from dataclasses import dataclass
import json
from pathlib import Path


class SplitError(ValueError):
    pass


@dataclass
class Cluster:
    key: str
    task_ids: list[str]
    evidence: list[dict]
    hypothesis: str = ""
    split: str = "dev"


def load_dev_trace(path: str) -> list[dict]:
    """Đọc tệp UTF-8 JSONL tại path, trả danh sách object theo thứ tự tệp.

    Bỏ dòng trắng, tệp rỗng cho danh sách rỗng. Một dòng thiếu split hoặc
    có split khác dev làm hỏng cả lượt đọc và gây SplitError. Tệp thiếu gây
    OSError, JSON lỗi gây ValueError. Ví dụ 2 dòng dev và 1 dòng trắng cho 2 row.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Tác vụ và trace.
    """
    text = Path(path).read_text(encoding="utf-8")
    rows: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if not isinstance(item, dict):
            raise ValueError("Mỗi dòng trace phải là JSON object")
        if item.get("split") != "dev":
            raise SplitError(f"Trace ngoài dev: {item.get('split')!r}")
        rows.append(item)
    return rows


def _is_test_result(event: object) -> bool:
    if not isinstance(event, dict):
        return False
    if "type" in event:
        return event.get("type") == "test_result"
    return "suite" in event and "passed" in event


def _first_failed_tag(row: dict) -> str | None:
    tags = row.get("failed_tags")
    if isinstance(tags, list):
        for tag in tags:
            if isinstance(tag, str) and tag.strip():
                return tag.strip()
    events = row.get("events")
    if isinstance(events, list):
        for event in events:
            if _is_test_result(event) and event.get("passed") is False:
                ev_tags = event.get("failed_tags")
                if isinstance(ev_tags, list):
                    for tag in ev_tags:
                        if isinstance(tag, str) and tag.strip():
                            return tag.strip()
    return None


def cluster_failures(rows: list[dict], min_size: int = 3) -> list[Cluster]:
    """Nhận trace dev và kích thước cụm tối thiểu, trả các Cluster tất định.

    Cụm dùng khóa family:tag đầu tiên, chỉ gồm tác vụ trượt, tính task_id
    duy nhất. Evidence lưu tối thiểu 2 event test_result thật dưới dạng
    {task_id, split, event}. hypothesis ban đầu rỗng. Loại cụm nhỏ hoặc
    thiếu evidence. Từ chối split khác dev bằng SplitError và min_size < 1
    bằng ValueError. Ví dụ 3 tác vụ cùng họ và tag đủ evidence tạo 1 cụm
    với min_size=3, còn 2 tác vụ tạo 0 cụm.

    Xem docs/GUIDE.md § CP1, docs/CONTRACTS.md § Hàm học viên.
    """
    if type(min_size) is not int or min_size < 1:
        raise ValueError("min_size phải là số nguyên >= 1")

    grouped: dict[str, dict[str, list[dict]]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Mỗi dòng trace phải là dict")
        if row.get("split") != "dev":
            raise SplitError(f"Trace ngoài dev: {row.get('split')!r}")
        if row.get("passed") is not False:
            continue
        family = row.get("family")
        task_id = row.get("task_id")
        tag = _first_failed_tag(row)
        if not (isinstance(family, str) and family.strip() and isinstance(task_id, str) and task_id.strip() and tag):
            continue
        key = f"{family.strip()}:{tag}"
        bucket = grouped.setdefault(key, {})
        task_events = bucket.setdefault(task_id, [])
        events = row.get("events")
        if isinstance(events, list):
            for event in events:
                if _is_test_result(event):
                    task_events.append(event)

    clusters: list[Cluster] = []
    for key in sorted(grouped):
        bucket = grouped[key]
        task_ids = sorted(bucket)
        if len(task_ids) < min_size:
            continue
        failing_evidence: list[dict] = []
        other_evidence: list[dict] = []
        for task_id in task_ids:
            for event in bucket[task_id]:
                entry = {"task_id": task_id, "split": "dev", "event": event}
                if event.get("passed") is False:
                    failing_evidence.append(entry)
                else:
                    other_evidence.append(entry)
        evidence = failing_evidence if len(failing_evidence) >= 2 else failing_evidence + other_evidence
        if len(evidence) < 2:
            continue
        clusters.append(Cluster(key=key, task_ids=task_ids, evidence=evidence, hypothesis="", split="dev"))

    clusters.sort(key=lambda item: (-len(item.task_ids), item.key))
    return clusters
