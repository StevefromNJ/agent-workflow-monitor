"""Version-local dispatch history. A reset retires evidence, not attempt numbers."""

from __future__ import annotations

import fcntl
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common import atomic_write_json


def dispatch_logs(directory: Path, ticket: str) -> list[Path]:
    # A prefix glob alone also matches e.g. ARCH-001-FIX when resetting ARCH-001.
    pattern = re.compile(rf"{re.escape(ticket)}-\d+(?:-\d{{6}})?\.log")
    return sorted(p for p in directory.glob("*.log") if pattern.fullmatch(p.name))


def dispatch_header(path: Path) -> dict[str, str]:
    with path.open("rb") as fh:
        text = fh.read(8192).decode("utf-8", errors="replace").split("===================================", 1)[0]
    headers = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep and key in {"Ticket ID", "Run ID", "Base SHA", "Attempt", "Caused By", "Downstream Owner", "Packet SHA256"}:
            headers[key] = value.strip()
    return headers


def _high_water(directory: Path, ticket: str) -> int:
    logs = dispatch_logs(directory, ticket)
    highest = len(logs)  # Legacy stage logs have no Attempt header.
    for path in logs:
        raw = dispatch_header(path).get("Attempt", "")
        if raw.isdecimal():
            highest = max(highest, int(raw))
    return highest


def record_attempt(directory: Path, ticket: str, minimum: int | None = None) -> int:
    """Reserve a unique number, or checkpoint the existing high-water mark before reset."""
    directory.mkdir(parents=True, exist_ok=True)
    counter = directory / "attempts.json"
    with (directory / "attempts.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        counts = json.loads(counter.read_text(encoding="utf-8")) if counter.exists() else {}
        prior = max(counts.get(ticket, 0), _high_water(directory, ticket))
        counts[ticket] = prior if minimum is None else max(minimum, prior + 1)
        atomic_write_json(counter, counts)
        return counts[ticket]


def check_review_chain(directory: Path, sha: str, *, release: bool) -> None:
    """Recheck standalone CLI handoffs against the same integration and live evidence."""
    v = directory.name
    required = {
        "STAGE1-GATES": ["STAGE1-GATES", f"STAGE1-GATES-{v}", f"QUALITY-GATES-{v}"],
        "REVIEW-DESIGN": ["REVIEW-DESIGN", f"DESIGN-REVIEW-{v}", f"REVIEW-DESIGN-{v}"],
        "REVIEW-ART": ["REVIEW-ART", f"ART-REVIEW-{v}", f"REVIEW-ART-{v}"],
    }
    if release:
        required["CODE-REVIEW"] = ["CODE-REVIEW", f"CODE-REVIEW-{v}"]
    changes = [p.stat().st_mtime_ns for p in directory.glob("*.log")
               if re.match(r"^(?:ARCH-|TASK-|REM\d*-|QG-|CR-FIX-|ART-FIX-|VISUAL-FIX-)", p.name)]
    changes.extend(p.stat().st_mtime_ns for p in (directory / ".monitor-resets").glob("*.reset")
                   if p.stem not in ("RELEASE-LOCK", "CODE-REVIEW"))
    threshold = max(changes, default=0)
    latest_review = 0
    for stage, names in required.items():
        candidates = [p for name in names for p in dispatch_logs(directory, name)]
        if not candidates:
            raise ValueError(f"Missing {stage} evidence")
        log = max(candidates, key=lambda p: p.stat().st_mtime_ns)
        changed = log.stat().st_mtime_ns
        if dispatch_header(log).get("Base SHA") != sha or changed < threshold:
            raise ValueError(f"Stale {stage} evidence")
        text = log.read_text(encoding="utf-8", errors="replace").replace("*", "").replace("`", "")
        if not re.search(r"=== ORCHESTRATOR CHILD EXIT code=0 utc=\S+ ===\s*\Z", text):
            raise ValueError(f"Incomplete or failed {stage}")
        verdicts = re.findall(r"(?im)^\s*(?:[-+]\s+)?(?:(?:overall|verdict|decision)\s*:\s*)?"
                              r"(PASS|FAIL|BLOCKED|APPROVED|CHANGES APPLIED|REJECTED)\b", text.upper())
        allowed = {"APPROVED", "CHANGES APPLIED"} if stage == "CODE-REVIEW" else {"PASS"}
        if not verdicts or verdicts[-1] not in allowed or {"FAIL", "BLOCKED", "REJECTED"}.intersection(verdicts):
            raise ValueError(f"Missing or negative {stage} verdict")
        if stage == "CODE-REVIEW" and (changed < latest_review or re.search(r"(?i)Remaining Findings\s*:\s*[1-9]", text)):
            raise ValueError("Code review is stale or has outstanding findings")
        latest_review = max(latest_review, changed)


def reserve_dispatch(directory: Path, ticket: str, minimum: int = 1) -> tuple[int, str, Path]:
    """Keep the monitor's second-resolution filename format without overwriting a fast retry."""
    attempt = record_attempt(directory, ticket, minimum)
    stamp = datetime.now(timezone.utc)
    while True:
        stem = f"{ticket}-{stamp:%Y%m%d-%H%M%S}"
        path = directory / f"{stem}.log"
        try:
            path.touch(exist_ok=False)
        except FileExistsError:
            stamp += timedelta(seconds=1)
            continue
        return attempt, f"{stem}-{secrets.token_hex(2)}", path
