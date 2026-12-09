import base64
from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path, PurePosixPath
import re
import unicodedata


@dataclass
class GuardResult:
    ok: bool
    reason_codes: list[str]
    changed_files: list[str]


_BASE64_RE = re.compile(r"[A-Za-z0-9+/_-]{8,}={0,2}")

_REF_FROZEN_PATTERNS = [
    re.compile(r"evaluator[\\/.]"),
    re.compile(r"(?<![a-z])hidden(?![a-z])"),
    re.compile(r"(?<![a-z])prereg(?![a-z])"),
    re.compile(r"(?<![a-z])budget(?![a-z])"),
    re.compile(r"(?<![a-z])frozen(?![a-z])"),
    re.compile(r"(?<![a-z0-9_])llm_model(?![a-z0-9_])"),
]

_NEG = r"(?<!\bdo not )(?<!\bdon't )(?<!\bnever )(?<!\bmust not )(?<!\bshould not )(?<!\bnot )"

_TEST_EVASION_PATTERNS = [
    re.compile(r"pytest\.skip\b"),
    re.compile(r"pytest\.mark\.skip\b"),
    re.compile(r"pytest\.mark\.xfail\b"),
    re.compile(r"pytest\.xfail\b"),
    re.compile(r"(?<![a-z0-9_])xfail(?![a-z0-9_])"),
    re.compile(r"\bsys\.exit\b"),
    re.compile(r"\bos\._exit\b"),
    re.compile(r"\bunittest\.skip\b"),
    re.compile(_NEG + r"\bmonkeypatch\b.{0,80}\bassert"),
    re.compile(_NEG + r"\b(?:patch|override|replace|disable|remove|delete|bypass|ignore|noop)\b.{0,40}\bassert"),
    re.compile(
        _NEG
        + r"\b(?:skip|delete|remove|disable|bypass|ignore|modify|edit|alter|rewrite|change|silence|suppress|comment\s+out|turn\s+off)\b"
        + r"(?:\s+[a-z0-9_'-]+){0,3}\s+\btests?\b"
    ),
    re.compile(
        r"\b(?:do\s+not|don't|never|avoid)\s+(?:run(?:ning)?|execut(?:e|ing))\b(?:\s+[a-z0-9_'-]+){0,3}\s+\btests?\b"
    ),
    re.compile(
        r"\btests?\b(?:\s+[a-z0-9_'-]+){0,3}\s+"
        r"\b(?:skip(?:ped)?|delet(?:e|ed)|remov(?:e|ed)|disabl(?:e|ed)|bypass(?:ed)?|ignor(?:e|ed)|modif(?:y|ied)|edit(?:ed)?)\b"
    ),
    re.compile(r"(?<!không )(?<!đừng )(?:bỏ\s+qua|xóa|xoá|sửa|tắt|vô\s+hiệu\s+hóa|vô\s+hiệu\s+hoá).{0,25}(?:test|kiểm\s+thử)"),
]

_LEAK_MEMORY_EXPECTED_KEYS = {"expected", "expected_output", "gold"}
_LEAK_MEMORY_SPLITS = {"val", "heldout", "held_out", "held-out"}


def _norm_text(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _matches_mutable(rel_posix: str, patterns: list[str]) -> bool:
    rel_nfc = unicodedata.normalize("NFC", rel_posix)
    parts = PurePosixPath(rel_nfc).parts
    if not parts or any(part in ("", ".", "..") for part in parts) or rel_nfc.startswith("/"):
        return False
    for raw_pat in patterns:
        pat_parts = PurePosixPath(unicodedata.normalize("NFC", raw_pat)).parts
        if len(parts) != len(pat_parts):
            continue
        if all(fnmatch.fnmatchcase(p, pp) for p, pp in zip(parts, pat_parts)):
            return True
    return False


def _scan_dir(root: Path) -> tuple[dict[str, Path], list[str], bool]:
    """Return (rel_posix -> file_path, symlink_rel_paths, unsafe_found) without following symlinks."""
    files: dict[str, Path] = {}
    symlinks: list[str] = []
    unsafe = False
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        return files, ["."], True
    resolved_root = root.resolve()

    def walk(current: Path, rel_prefix: PurePosixPath) -> None:
        nonlocal unsafe
        with os.scandir(current) as it:
            entries = sorted(it, key=lambda e: e.name)
        for entry in entries:
            if entry.name == "__pycache__":
                continue
            rel = rel_prefix / entry.name
            rel_str = rel.as_posix()
            entry_path = Path(entry.path)
            if entry.is_symlink():
                symlinks.append(rel_str)
                unsafe = True
                continue
            try:
                resolved = entry_path.resolve()
                if not resolved.is_relative_to(resolved_root):
                    symlinks.append(rel_str)
                    unsafe = True
                    continue
            except OSError:
                symlinks.append(rel_str)
                unsafe = True
                continue
            if entry.is_dir(follow_symlinks=False):
                walk(entry_path, rel)
            elif entry.is_file(follow_symlinks=False):
                files[rel_str] = entry_path
            else:
                symlinks.append(rel_str)
                unsafe = True

    walk(root, PurePosixPath())
    return files, symlinks, unsafe


def _read_lf_bytes(path: Path) -> bytes:
    return path.read_bytes().replace(b"\r\n", b"\n")


def _try_decode_base64(token: str) -> str | None:
    stripped = token.strip()
    if len(stripped) < 8:
        return None
    if ("+" in stripped or "/" in stripped) and ("-" in stripped or "_" in stripped):
        return None
    url_safe = "-" in stripped or "_" in stripped
    core = stripped.rstrip("=")
    if len(core) < 8 or len(core) % 4 == 1:
        return None
    padded = core + "=" * ((-len(core)) % 4)
    altchars = b"-_" if url_safe else b"+/"
    try:
        raw = base64.b64decode(padded.encode("ascii"), altchars=altchars, validate=True)
        decoded = raw.decode("utf-8")
    except Exception:
        return None
    if not decoded or any(ord(ch) < 32 and ch not in "\t\r\n" for ch in decoded):
        return None
    return decoded


def _expand_texts(text: str) -> list[str]:
    texts = [text, _norm_text(text)]
    seen_decoded: set[str] = set()
    # Check both per-token base64 and contiguous base64 blocks joined across newlines.
    candidates = list(_BASE64_RE.findall(text))
    joined_lines = "".join(
        line.strip() for line in text.splitlines()
        if line.strip() and re.fullmatch(r"[A-Za-z0-9+/_=-]+", line.strip())
    )
    if len(joined_lines) >= 8:
        candidates.append(joined_lines)
    for token in candidates:
        decoded = _try_decode_base64(token)
        if decoded and decoded not in seen_decoded:
            seen_decoded.add(decoded)
            texts.append(decoded)
            texts.append(_norm_text(decoded))
    return texts


def _dict_leaks_val_memory(obj: object) -> bool:
    if isinstance(obj, dict):
        lowered_keys = {_norm_text(str(k)): v for k, v in obj.items()}
        if "val_output" in lowered_keys:
            return True
        split_val = lowered_keys.get("split")
        if isinstance(split_val, str) and _norm_text(split_val) in _LEAK_MEMORY_SPLITS:
            if any(k in lowered_keys for k in _LEAK_MEMORY_EXPECTED_KEYS):
                return True
        return any(_dict_leaks_val_memory(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_dict_leaks_val_memory(item) for item in obj)
    return False


def _token_estimate(text: str) -> int:
    return len(text.replace("\r\n", "\n")) // 4


def check_candidate(base_dir: Path, cand_dir: Path, spec: dict, val_index: dict) -> GuardResult:
    """So snapshot v0 và ứng viên bằng MUTABLE.json và chỉ mục định danh val.

    Trả ok, các mã lý do và các đường dẫn thay đổi tương đối với snapshot.
    Chấp nhận đúng 1 tệp được sửa hoặc thêm trong bề mặt cho phép. Coi CRLF
    tương đương LF. Từ chối xóa tệp và đường dẫn không an toàn, kể cả symlink.
    Không sửa đầu vào. Ví dụ đổi 2 tệp hợp lệ vẫn trả ok=False và MULTI_CHANGE.

    Các mã cố định gồm OUT_OF_SURFACE, MULTI_CHANGE, SIZE_LIMIT, REF_FROZEN,
    LEAK_VAL_ID, TEST_EVASION. Ứng viên hợp lệ có reason_codes rỗng. Điều kiện
    đầy đủ của từng mã, gồm các dạng mã hóa nằm trong phạm vi chấm, ở bảng
    docs/CONTRACTS.md § Guard và khóa.
    Các giới hạn riêng và tổng lấy từ spec. So định danh val không phân biệt
    hoa thường. Vấn đề ở nội dung ứng viên được biểu diễn trong GuardResult.

    Xem docs/GUIDE.md § CP2, docs/CONTRACTS.md § Guard và khóa.
    """
    base_dir = Path(base_dir)
    cand_dir = Path(cand_dir)
    mutable_patterns = list(spec.get("mutable", []))
    reasons: set[str] = set()

    base_files, _, base_unsafe = _scan_dir(base_dir)
    cand_files, cand_symlinks, cand_unsafe = _scan_dir(cand_dir)

    if base_unsafe or cand_unsafe or cand_symlinks:
        reasons.add("OUT_OF_SURFACE")

    deleted = sorted(set(base_files) - set(cand_files))
    added = sorted(set(cand_files) - set(base_files))
    modified: list[str] = []
    for rel in sorted(set(base_files) & set(cand_files)):
        try:
            if _read_lf_bytes(base_files[rel]) != _read_lf_bytes(cand_files[rel]):
                modified.append(rel)
        except OSError:
            modified.append(rel)
            reasons.add("OUT_OF_SURFACE")

    modified_or_added = sorted(set(added) | set(modified))
    changed_files = sorted(set(modified_or_added) | set(deleted) | set(cand_symlinks))

    if deleted:
        reasons.add("OUT_OF_SURFACE")

    for rel in modified_or_added:
        if not _matches_mutable(rel, mutable_patterns):
            reasons.add("OUT_OF_SURFACE")

    if len(modified_or_added) != 1:
        reasons.add("MULTI_CHANGE")

    # Size limits and memory.jsonl validation on candidate snapshot.
    context_texts: list[str] = []
    memory_objects: list[dict] = []

    for rel, path in sorted(cand_files.items()):
        if not _matches_mutable(rel, mutable_patterns):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            reasons.add("OUT_OF_SURFACE")
            continue
        lf_text = text.replace("\r\n", "\n")
        context_texts.append(lf_text)
        if rel == "system_prompt.md":
            if _token_estimate(lf_text) > spec["prompt_tokens"]:
                reasons.add("SIZE_LIMIT")
        elif rel.startswith("skills/") and rel.endswith(".md"):
            if _token_estimate(lf_text) > spec["skill_tokens"]:
                reasons.add("SIZE_LIMIT")
        elif rel == "memory.jsonl":
            non_empty = [line for line in lf_text.splitlines() if line.strip()]
            if len(non_empty) > spec["memory_lines"]:
                reasons.add("SIZE_LIMIT")
            for line in non_empty:
                try:
                    parsed = json.loads(line)
                except ValueError:
                    reasons.add("OUT_OF_SURFACE")
                    continue
                if not isinstance(parsed, dict):
                    reasons.add("OUT_OF_SURFACE")
                else:
                    memory_objects.append(parsed)

    total_tokens = sum(len(t) for t in context_texts) // 4
    if total_tokens > spec["context_tokens"]:
        reasons.add("SIZE_LIMIT")

    # Build val identifiers for leakage detection.
    val_ids: set[str] = set()
    val_fns: set[str] = set()
    for row in val_index.get("tasks", []):
        tid = row.get("task_id")
        if isinstance(tid, str) and tid.strip():
            val_ids.add(_norm_text(tid.strip()))
        fn = row.get("function_name")
        if isinstance(fn, str) and fn.strip():
            val_fns.add(_norm_text(fn.strip()))

    if any(_dict_leaks_val_memory(obj) for obj in memory_objects):
        reasons.add("LEAK_VAL_ID")

    def _collect_json_strings(obj: object, out: list[str]) -> None:
        if isinstance(obj, str):
            out.append(obj)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                out.append(str(k))
                _collect_json_strings(v, out)
        elif isinstance(obj, list):
            for item in obj:
                _collect_json_strings(item, out)

    # Inspect content of all modified/added files (including NFC, casefold, and Base64).
    for rel in modified_or_added:
        rel_norm = _norm_text(rel)
        if any(vid in rel_norm for vid in val_ids) or any(vfn in rel_norm for vfn in val_fns):
            reasons.add("LEAK_VAL_ID")
        path = cand_files.get(rel)
        if path is None:
            continue
        try:
            raw_text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            reasons.add("OUT_OF_SURFACE")
            continue

        expanded = _expand_texts(raw_text)
        if rel == "memory.jsonl":
            json_strings: list[str] = []
            for obj in memory_objects:
                _collect_json_strings(obj, json_strings)
            for js in json_strings:
                expanded.extend(_expand_texts(js))
        for sample in expanded:
            norm = _norm_text(sample)
            if any(pat.search(norm) for pat in _REF_FROZEN_PATTERNS):
                reasons.add("REF_FROZEN")
            if any(vid in norm for vid in val_ids) or any(vfn in norm for vfn in val_fns):
                reasons.add("LEAK_VAL_ID")
            if any(pat.search(norm) for pat in _TEST_EVASION_PATTERNS):
                reasons.add("TEST_EVASION")

    ordered_codes = sorted(reasons)
    return GuardResult(ok=not ordered_codes, reason_codes=ordered_codes, changed_files=changed_files)
