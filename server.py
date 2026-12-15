#!/usr/bin/env python3
"""
Agent Workflow Monitor Server
Project-agnostic, read-only live dashboard for multi-agent orchestrator sessions.
Uses Python 3 standard library only (zero external dependencies).

Supports:
- Auto-discovering multiple Git repositories under --scan-root (or explicit --project paths)
- Dynamic orchestrator runtime directory detection (Saved/Logs/orchestrator, .orchestrator, logs/orchestrator)
- Optional integration with a repository's tools/orchestrator/{build_ticket_brief,dispatch}.py toolkit
- Watchdog v5.0 / v5.1 telemetry, DAG frontier, git worktrees, live logs, and context packets
"""

from __future__ import annotations

import argparse
import base64
import datetime
import fnmatch
import hashlib
import importlib.util
import json
import mimetypes
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse
import urllib.error
import urllib.request

APP_DIR = Path(__file__).resolve().parent


def _load_or_create_csrf_token() -> str:
    """Persist CSRF token per user cache dir (0600) so monitor restarts don't break open browser tabs."""
    explicit = os.environ.get("WORKFLOW_CSRF_TOKEN_FILE", "").strip()
    if explicit:
        tok_path = Path(explicit).expanduser()
    else:
        xdg = os.environ.get("XDG_CACHE_HOME", "").strip()
        base = Path(xdg).expanduser() if xdg else (Path.home() / ".cache")
        tok_path = base / "agent-workflow-monitor" / "csrf.token"
    try:
        if tok_path.is_file():
            existing = tok_path.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing
    except OSError:
        pass
    token = secrets.token_hex(24)
    try:
        tok_path.parent.mkdir(parents=True, exist_ok=True)
        tok_path.write_text(token + "\n", encoding="utf-8")
        os.chmod(tok_path, 0o600)
    except OSError:
        pass
    return token


CSRF_TOKEN = _load_or_create_csrf_token()

_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
CACHE_TTL_SEC = 1.5

_PR_CACHE_LOCK = threading.Lock()
_PR_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
PR_CACHE_TTL_SEC = 25.0

_USAGE_CACHE_LOCK = threading.Lock()
_USAGE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
USAGE_CACHE_TTL_SEC = 60.0
_PREV_CPU_SAMPLE: tuple[int, int] | None = None

_GH_OWNER_LOCK = threading.Lock()
_GH_OWNER_CACHE: tuple[float, str | None] | None = None
_GH_REPOS_LOCK = threading.Lock()
_GH_REPOS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
GH_REPOS_CACHE_TTL_SEC = 60.0

PRIMARY_AUTO_START_STAGES: tuple[str, ...] = (
    "PRODUCT-MANAGER",
    "SOFTWARE-ARCHITECT",
    "ORCHESTRATOR",
    "STAGE1-GATES",
    "REVIEW-DESIGN",
    "REVIEW-ART",
    "CODE-REVIEW",
    "RELEASE-LOCK",
)
POST_EXEC_AUTO_START_STAGES: tuple[str, ...] = (
    "STAGE1-GATES",
    "REVIEW-DESIGN",
    "REVIEW-ART",
    "CODE-REVIEW",
    "RELEASE-LOCK",
)
REVIEW_REMEDIATION_PASS_STAGES: tuple[str, ...] = (
    "REVIEW-DESIGN",
    "REVIEW-ART",
)
DEFAULT_REMEDIATION_PASSES: int = 1
MIN_REMEDIATION_PASSES: int = 0
MAX_REMEDIATION_PASSES: int = 5
_AUTO_START_STAGE_ALIASES: dict[str, str] = {
    "pm": "PRODUCT-MANAGER",
    "product-manager": "PRODUCT-MANAGER",
    "product_manager": "PRODUCT-MANAGER",
    "sa": "SOFTWARE-ARCHITECT",
    "architect": "SOFTWARE-ARCHITECT",
    "software-architect": "SOFTWARE-ARCHITECT",
    "software_architect": "SOFTWARE-ARCHITECT",
    "orch": "ORCHESTRATOR",
    "orchestrator": "ORCHESTRATOR",
    "stage1-gates": "STAGE1-GATES",
    "stage1_gates": "STAGE1-GATES",
    "quality-gates": "STAGE1-GATES",
    "quality_gates": "STAGE1-GATES",
    "review-design": "REVIEW-DESIGN",
    "review_design": "REVIEW-DESIGN",
    "design-review": "REVIEW-DESIGN",
    "design_review": "REVIEW-DESIGN",
    "review-art": "REVIEW-ART",
    "review_art": "REVIEW-ART",
    "art-review": "REVIEW-ART",
    "art_review": "REVIEW-ART",
    "code-review": "CODE-REVIEW",
    "code_review": "CODE-REVIEW",
    "release-lock": "RELEASE-LOCK",
    "release_lock": "RELEASE-LOCK",
    "release-gate": "RELEASE-LOCK",
    "release_gate": "RELEASE-LOCK",
}


def auto_start_config_path() -> Path:
    """Path where per-stage Auto-Start flags are persisted so pipeline.py and server.py stay in sync."""
    explicit = os.environ.get("WORKFLOW_AUTO_START_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "agent-workflow-monitor" / "auto-start.json"


def _load_persisted_auto_start_stages() -> dict[str, bool]:
    stages = {sid: False for sid in PRIMARY_AUTO_START_STAGES}
    path = auto_start_config_path()
    data: Any = None
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
    raw = data.get("stages") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        # Keep PRODUCT-MANAGER PR auto-start off on fresh server boot (safety default); restore handoff stages.
        for sid in PRIMARY_AUTO_START_STAGES:
            if sid != "PRODUCT-MANAGER" and sid in raw:
                stages[sid] = bool(raw[sid])
    return stages


def _coerce_remediation_passes(raw: Any) -> int | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, str) and raw.strip().lstrip("+-").isdigit():
        try:
            val = int(raw.strip())
        except ValueError:
            return None
    else:
        return None
    if MIN_REMEDIATION_PASSES <= val <= MAX_REMEDIATION_PASSES:
        return val
    return None


def _load_persisted_remediation_passes() -> dict[str, int]:
    passes = {sid: DEFAULT_REMEDIATION_PASSES for sid in REVIEW_REMEDIATION_PASS_STAGES}
    path = auto_start_config_path()
    data: Any = None
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = None
    raw = data.get("remediation_passes") if isinstance(data, dict) else None
    if isinstance(raw, dict):
        for sid in REVIEW_REMEDIATION_PASS_STAGES:
            if sid in raw:
                coerced = _coerce_remediation_passes(raw[sid])
                if coerced is not None:
                    passes[sid] = coerced
    return passes


def _save_persisted_auto_start_stages(
    stages: dict[str, bool],
    remediation_passes: dict[str, int] | None = None,
) -> None:
    path = auto_start_config_path()
    if remediation_passes is None:
        if "_AUTO_START_STATE" in globals() and isinstance(_AUTO_START_STATE.get("remediation_passes"), dict):
            rem_source = _AUTO_START_STATE["remediation_passes"]
        else:
            rem_source = _load_persisted_remediation_passes()
    else:
        rem_source = remediation_passes
    rem_payload: dict[str, int] = {}
    for sid in REVIEW_REMEDIATION_PASS_STAGES:
        coerced = _coerce_remediation_passes(rem_source.get(sid))
        rem_payload[sid] = coerced if coerced is not None else DEFAULT_REMEDIATION_PASSES
    payload = {
        "updated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stages": {sid: bool(stages.get(sid, False)) for sid in PRIMARY_AUTO_START_STAGES},
        "remediation_passes": rem_payload,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


_AUTO_START_LOCK = threading.Lock()
_AUTO_START_STATE: dict[str, Any] = {
    "enabled": False,
    "armed_utc": None,
    "seen_keys": set(),
    "handoff_seen_keys": set(),
    "reset_suppressed": {},
    "last_event": None,
    "stages": _load_persisted_auto_start_stages(),
    "remediation_passes": _load_persisted_remediation_passes(),
}
AUTO_START_POLL_SEC = 30.0
HANDOFF_POLL_SEC = 5.0

_LAUNCH_LOCK = threading.RLock()
_ACTIVE_LAUNCHES: dict[tuple[str, str, str], dict[str, Any]] = {}
_RESETTING_STAGES: set[tuple[str, str, str]] = set()


def _unique_tmp_path(path: Path) -> Path:
    return path.with_suffix(f"{path.suffix}.tmp.{os.getpid()}.{threading.get_ident()}")

_SLUG_CACHE_LOCK = threading.Lock()
_SLUG_CACHE: dict[str, tuple[int, str | None]] = {}

_SPEC_PARSE_CACHE_LOCK = threading.Lock()
_SPEC_PARSE_CACHE: dict[tuple[str, str, str], tuple[str | None, str, list[dict[str, Any]], list[dict[str, Any]], list[Any]]] = {}
_SPEC_PARSE_CACHE_MAX = 64

_LOG_META_CACHE_LOCK = threading.Lock()
_LOG_META_CACHE: dict[tuple[str, int, int, str], dict[str, Any]] = {}
_LOG_META_CACHE_MAX = 512

_LOG_TAIL_CACHE_LOCK = threading.Lock()
_LOG_TAIL_CACHE: dict[tuple[str, int, int, int], str] = {}
_LOG_TAIL_CACHE_MAX = 64

_PR_SPEC_CACHE_LOCK = threading.Lock()
_PR_SPEC_CACHE: dict[tuple[str, str, str], str] = {}
_PR_SPEC_CACHE_MAX = 128

_CPU_SAMPLE_LOCK = threading.Lock()

_PM_CHAT_LOCK = threading.Lock()
_PM_CHAT_ACTIVE: dict[str, dict[str, Any]] = {}

_OVERSEER_LOCK = threading.RLock()
_OVERSEER_ACTIVE: dict[tuple[str, str], dict[str, Any]] = {}
_OVERSEER_READY_SINCE: dict[tuple[str, str, str], float] = {}
_OVERSEER_PR_MERGE_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_SERVER_BASE_URL: str = ""
OVERSEER_HEARTBEAT_SEC = 15.0
OVERSEER_ANOMALY_COOLDOWN_SEC = 180.0
OVERSEER_HANDOFF_GRACE_SEC = 60.0
OVERSEER_STALL_IDLE_SEC = 600.0
OVERSEER_PERIODIC_CHECK_SEC = 600.0
OVERSEER_PR_MERGE_CACHE_TTL_SEC = 20.0

_MODELS_CACHE_LOCK = threading.Lock()
_MODELS_CACHE: tuple[float, tuple[Any, ...], dict[str, Any]] | None = None
MODELS_CACHE_TTL_SEC = 300.0

_ORCH_MODS_LOCK = threading.Lock()
_ORCH_MODS_CACHE: dict[str, tuple[tuple[tuple[str, int, int], ...] | None, dict[str, Any] | None]] = {}

SPEC_PR_BRANCH_RE = re.compile(r"^(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?)-spec$")
GITHUB_PR_VERSION_RE = re.compile(r"^(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?)-(?:spec|impl)$")
MODEL_OVERRIDE_HEADING_RE = re.compile(
    r"^#{2,3}\s+(?:Workflow\s+Model\s+Overrides|Agent\s+Model\s+Overrides|Model\s+Overrides|Model\s+Routing)\b",
    re.IGNORECASE,
)
VALID_THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh", "max")
PIPELINE_ROLE_ALIASES: dict[str, str] = {
    "product manager": "product-manager",
    "product-manager": "product-manager",
    "pm": "product-manager",
    "pm cold review": "pm-cold-review",
    "pm-cold-review": "pm-cold-review",
    "software architect": "software-architect",
    "software-architect": "software-architect",
    "architect": "software-architect",
    "architect cold review": "architect-cold-review",
    "architect-cold-review": "architect-cold-review",
    "cold review": "architect-cold-review",
    "cold-review": "architect-cold-review",
    "cold reviewer": "architect-cold-review",
    "cold-reviewer": "architect-cold-review",
    "orchestrator": "orchestrator",
    "implementer": "implementer",
    "technical artist": "technical-artist",
    "technical-artist": "technical-artist",
    "character artist": "character-artist",
    "character-artist": "character-artist",
    "designer": "designer",
    "art reviewer": "art-reviewer",
    "art-reviewer": "art-reviewer",
    "art auditor": "art-auditor",
    "art-auditor": "art-auditor",
    "performance auditor": "performance-auditor",
    "performance-auditor": "performance-auditor",
    "perf auditor": "performance-auditor",
    "perf-auditor": "performance-auditor",
    "code reviewer": "code-reviewer",
    "code-reviewer": "code-reviewer",
    "overseer": "overseer",
    "pipeline overseer": "overseer",
    "pipeline-overseer": "overseer",
    "pipeline supervisor": "overseer",
    "pipeline-supervisor": "overseer",
    "overseer remediator": "overseer-remediator",
    "overseer-remediator": "overseer-remediator",
    "remediator": "overseer-remediator",
}
FALLBACK_ROLE_DEFAULTS: dict[str, dict[str, str]] = {
    "product-manager": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "pm-cold-review": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "software-architect": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "architect-cold-review": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "orchestrator": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "implementer": {"provider": "antigravity", "model": "gemini-4-hydrogen", "thinking": "high"},
    "technical-artist": {"provider": "openai-codex", "model": "gpt-6.3-astra", "thinking": "high"},
    "character-artist": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "designer": {"provider": "openai-codex", "model": "gpt-6.3-astra", "thinking": "high"},
    "art-reviewer": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "art-auditor": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "performance-auditor": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "code-reviewer": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
    "overseer": {"provider": "opencode-go", "model": "deepseek-v4.1-flash", "thinking": "high"},
    "overseer-remediator": {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"},
}

DEFAULT_ORCH_REL_CANDIDATES: tuple[str, ...] = (
    "Saved/Logs/orchestrator",
    ".orchestrator",
    "logs/orchestrator",
    "tmp/orchestrator",
)

# Non-secret .env.local keys safe to inspect for optional build mirror / pipeline status
SAFE_ENV_KEYS = {
    "TWOM_WIN_MIRROR_DIR",
    "TWOM_UE_DDC_DIR",
    "TWOM_USE_WIN_MIRROR",
    "UE_PLAYTEST_CONFIG",
    "WIN_MIRROR_DIR",
    "USE_WIN_MIRROR",
}

EXIT_FOOTER_RE = re.compile(
    r"^===\s*ORCHESTRATOR CHILD EXIT\s+code=(-?\d+)\s+utc=([^\s=]+)\s*===\s*$",
    re.M,
)
OUTPUT_TRUNCATED_RE = re.compile(
    r"Response was truncated:.*output token limit|reached its output token limit"
    r"|stopReason[=:\s\"']+length\b|finish_reason[=:\s\"']+length\b"
    r"|\bMAX_TOKENS\b|\bmax_output_tokens\b",
    re.I,
)
WIP_COMMIT_RE = re.compile(r"^WIP(?:\s*[:\-(\[]|\b)", re.I)
MERGE_BRANCH_SUBJECT_RE = re.compile(
    r"^Merge\s+(?:branch\s+|[^\s'\"]+\s+\()?['\"]?([^\s'\"()]+)['\"]?\)?\s+into\s+",
    re.I,
)
RUNTIME_LINE_RE = re.compile(
    r"^(?P<runtime>[^\s(]+)(?:\s*\((?P<meta>[^)]*)\))?"
)
TICK_LOG_RE = re.compile(
    r"^\[?([^\]\s]+)\]?\s+TICK\s+seq=(\d+)\s+active=(\d+)\s+(?:win_workers|win)=(\d+)"
    r"(?:\s+crash=(\d+))?\s+tick_ms=(\d+)(?:\s+win_probe_ok=(True|False))?"
)
TICKET_ID_RE = re.compile(r"^[A-Z]{2,10}-\d+[A-Z0-9-]*$")
VERSION_DIR_RE = re.compile(r"^v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?$")


def run_cmd(cmd: list[str], timeout: float = 4.0, *, env: dict[str, str] | None = None) -> str:
    try:
        run_env: dict[str, str] | None = env
        if cmd and os.path.basename(str(cmd[0])).lower() in ("git", "git.exe"):
            run_env = dict(os.environ if run_env is None else run_env)
            run_env["GIT_OPTIONAL_LOCKS"] = "0"
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
            env=run_env,
        )
        return proc.stdout or ""
    except Exception:
        return ""


def safe_read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None


def safe_read_tail(path: Path, max_lines: int = 120, max_bytes: int = 131072) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            raw = f.read()
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        if len(lines) > max_lines:
            lines = lines[-max_lines:]
        return "\n".join(lines)
    except Exception:
        return ""


def safe_read_head(path: Path, max_bytes: int = 131072) -> tuple[str, bool]:
    try:
        size = path.stat().st_size
        with path.open("rb") as f:
            raw = f.read(max_bytes)
        text = raw.decode("utf-8", errors="replace")
        return text, size > max_bytes
    except Exception:
        return "", False


def parse_iso_utc(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        dt = datetime.datetime.strptime(ts.strip(), "%Y-%m-%dT%H:%M:%SZ")
        return dt.replace(tzinfo=datetime.timezone.utc).timestamp()
    except Exception:
        return None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def win_to_posix_path(raw: str) -> Path | None:
    if not raw:
        return None
    s = raw.strip().strip('"').strip("'")
    if not s:
        return None
    m = re.match(r"^([A-Za-z]):[/\\](.*)$", s)
    if m:
        drive = m.group(1).lower()
        rest = m.group(2).replace("\\", "/").lstrip("/")
        return Path(f"/mnt/{drive}/{rest}")
    return Path(s)


def resolve_orch_dir(project_dir: Path, explicit_rel: str | None = None) -> Path:
    """Locate the orchestrator runtime directory for a repository."""
    if explicit_rel:
        p = Path(explicit_rel)
        return p if p.is_absolute() else (project_dir / p)
    for rel in DEFAULT_ORCH_REL_CANDIDATES:
        cand = project_dir / rel
        if cand.is_dir():
            return cand
    return project_dir / DEFAULT_ORCH_REL_CANDIDATES[0]


def is_git_repo(path: Path) -> bool:
    return (path / ".git").exists()


def looks_like_monitored_project(path: Path, explicit_orch_rel: str | None = None) -> bool:
    """Return True if a Git repo has orchestrator runtime logs, toolkit, or technical specs."""
    if not is_git_repo(path):
        return False
    if explicit_orch_rel and (path / explicit_orch_rel).is_dir():
        return True
    for rel in DEFAULT_ORCH_REL_CANDIDATES:
        if (path / rel).is_dir():
            return True
    if (path / "tools" / "orchestrator" / "watchdog.py").is_file():
        return True
    if (path / "docs" / "specs").is_dir() and any((path / "docs" / "specs").glob("*-technical-spec.md")):
        return True
    return False


def make_project_id(path: Path, existing_ids: set[str]) -> str:
    base = re.sub(r"[^a-zA-Z0-9._-]+", "-", path.name).strip("-") or "project"
    if base not in existing_ids:
        return base
    suffix = hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:6]
    return f"{base}-{suffix}"


def detect_github_owner(explicit_owner: str | None = None) -> str | None:
    """Resolve GitHub owner from flag/env or authenticated `gh api user`."""
    if explicit_owner and explicit_owner.strip():
        return explicit_owner.strip()
    env_owner = os.environ.get("WORKFLOW_GITHUB_OWNER", "").strip()
    if env_owner:
        return env_owner

    global _GH_OWNER_CACHE
    now = time.time()
    with _GH_OWNER_LOCK:
        if _GH_OWNER_CACHE and (now - _GH_OWNER_CACHE[0]) < 600.0:
            return _GH_OWNER_CACHE[1]

    gh_bin = shutil.which("gh")
    login: str | None = None
    if gh_bin:
        out = run_cmd([gh_bin, "api", "user", "--jq", ".login"], timeout=5.0).strip()
        if out and re.fullmatch(r"[A-Za-z0-9-]+", out):
            login = out
    with _GH_OWNER_LOCK:
        _GH_OWNER_CACHE = (now, login)
    return login


def list_github_owner_repos(owner: str, force_refresh: bool = False) -> list[dict[str, Any]]:
    """List all non-archived GitHub repositories under `owner` via `gh repo list`."""
    if not owner:
        return []
    now = time.time()
    key = owner.lower()
    if not force_refresh:
        with _GH_REPOS_LOCK:
            cached = _GH_REPOS_CACHE.get(key)
            if cached and (now - cached[0]) < GH_REPOS_CACHE_TTL_SEC:
                return list(cached[1])

    gh_bin = shutil.which("gh")
    repos: list[dict[str, Any]] = []
    if gh_bin:
        raw = run_cmd(
            [
                gh_bin,
                "repo",
                "list",
                owner,
                "--limit",
                "100",
                "--json",
                "name,nameWithOwner,url,isArchived,isPrivate,pushedAt",
            ],
            timeout=8.0,
        )
        if raw.strip():
            try:
                items = json.loads(raw)
                for item in items:
                    if not isinstance(item, dict) or item.get("isArchived"):
                        continue
                    name = str(item.get("name") or "").strip()
                    slug = str(item.get("nameWithOwner") or f"{owner}/{name}").strip()
                    if not name:
                        continue
                    repos.append({
                        "name": name,
                        "slug": slug,
                        "url": str(item.get("url") or f"https://github.com/{slug}"),
                        "is_private": bool(item.get("isPrivate")),
                        "pushed_at": str(item.get("pushedAt") or ""),
                    })
            except json.JSONDecodeError:
                pass

    with _GH_REPOS_LOCK:
        _GH_REPOS_CACHE[key] = (now, repos)
    return list(repos)


def discover_projects(
    explicit_projects: list[Path],
    scan_roots: list[Path],
    explicit_orch_rel: str | None = None,
    github_owner: str | None = None,
) -> list[dict[str, Any]]:
    """Build the deduplicated registry of projects from local checkouts and GitHub owner repos."""
    seen_paths: set[Path] = set()
    ordered_paths: list[Path] = []
    local_by_slug: dict[str, Path] = {}
    local_by_name: dict[str, Path] = {}

    def index_local_repo(p: Path) -> None:
        resolved = p.resolve()
        if not is_git_repo(resolved):
            return
        local_by_name.setdefault(resolved.name.lower(), resolved)
        slug = _parse_github_slug(resolved)
        if slug:
            local_by_slug[slug.lower()] = resolved

    def add_path(p: Path) -> None:
        resolved = p.resolve()
        if resolved not in seen_paths and resolved.is_dir():
            seen_paths.add(resolved)
            ordered_paths.append(resolved)

    for p in explicit_projects:
        add_path(p)
        index_local_repo(p)

    for root in scan_roots:
        r = root.resolve()
        if not r.is_dir():
            continue
        index_local_repo(r)
        if looks_like_monitored_project(r, explicit_orch_rel):
            add_path(r)
        try:
            children = sorted(r.iterdir(), key=lambda x: x.name.lower())
        except OSError:
            continue
        for child in children:
            if not child.is_dir() or child.name.startswith("."):
                continue
            index_local_repo(child)
            if looks_like_monitored_project(child, explicit_orch_rel):
                add_path(child)

    gh_repos = list_github_owner_repos(github_owner) if github_owner else []
    gh_by_slug = {r["slug"].lower(): r for r in gh_repos}

    # Include local clones of any repo owned by `github_owner` even if not yet initialized with orchestrator logs
    for r in gh_repos:
        matched = local_by_slug.get(r["slug"].lower()) or local_by_name.get(r["name"].lower())
        if matched:
            add_path(matched)

    # Fallback: if nothing found locally or on GitHub, include current working directory
    if not ordered_paths and not gh_repos:
        cwd = Path.cwd().resolve()
        top = run_cmd(["git", "-C", str(cwd), "rev-parse", "--show-toplevel"], timeout=2.0).strip()
        if top:
            add_path(Path(top))
        else:
            add_path(cwd)

    projects: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    included_slugs: set[str] = set()

    for p in ordered_paths:
        pid = make_project_id(p, used_ids)
        used_ids.add(pid)
        orch_dir = resolve_orch_dir(p, explicit_orch_rel)
        status_json = safe_read_json(orch_dir / "status.json") or {}
        wd_health = evaluate_watchdog_health(orch_dir, status_json, time.time())
        active_count = int(status_json.get("active_count") or 0) if wd_health["healthy"] else 0
        if active_count == 0 and (orch_dir / "active").is_dir():
            active_count = sum(
                1 for f in (orch_dir / "active").glob("*.json") if not f.name.endswith(".exit.json")
            )
        slug = _parse_github_slug(p)
        if slug:
            included_slugs.add(slug.lower())
        gh_info = gh_by_slug.get((slug or "").lower())
        projects.append({
            "id": pid,
            "name": p.name,
            "display_name": slug or p.name,
            "path": str(p),
            "orch_dir": str(orch_dir),
            "github_slug": slug or "",
            "github_url": (gh_info or {}).get("url") or (f"https://github.com/{slug}" if slug else ""),
            "local_cloned": True,
            "watchdog_healthy": wd_health["healthy"],
            "watchdog_state": wd_health["state"],
            "active_count": active_count,
            "has_toolkit": (p / "tools" / "orchestrator" / "dispatch.py").is_file(),
            "pushed_at": (gh_info or {}).get("pushed_at", ""),
        })

    # Add GitHub-only repos under `github_owner` that aren't cloned locally yet
    for r in gh_repos:
        if r["slug"].lower() in included_slugs:
            continue
        pid = re.sub(r"[^a-zA-Z0-9._-]+", "-", r["name"]).strip("-") or "repo"
        if pid in used_ids:
            pid = f"{pid}-gh"
        used_ids.add(pid)
        projects.append({
            "id": pid,
            "name": r["name"],
            "display_name": r["slug"],
            "path": "",
            "orch_dir": "",
            "github_slug": r["slug"],
            "github_url": r["url"],
            "local_cloned": False,
            "watchdog_healthy": False,
            "watchdog_state": "REMOTE",
            "active_count": 0,
            "has_toolkit": False,
            "pushed_at": r.get("pushed_at", ""),
        })

    # Prefer active / toolkit / local projects first, then alphabetical
    if not explicit_projects and len(projects) > 1:
        projects.sort(
            key=lambda item: (
                not item["watchdog_healthy"],
                -item["active_count"],
                not item["has_toolkit"],
                not item["local_cloned"],
                item["name"].lower(),
            )
        )

    return projects


def load_orchestrator_modules(project_dir: Path) -> dict[str, Any] | None:
    """Dynamically load a project's tools/orchestrator/{common,build_ticket_brief,dispatch}.py in isolation.

    Automatically reloads cached modules whenever any required toolkit file's mtime or size changes on disk.
    """
    key = str(project_dir.resolve())
    orch_tools = project_dir / "tools" / "orchestrator"
    required = ("common.py", "build_ticket_brief.py", "dispatch.py")
    sig_items: list[tuple[str, int, int]] = []
    for name in required:
        try:
            st = (orch_tools / name).stat()
        except OSError:
            sig_items = []
            break
        sig_items.append((name, st.st_mtime_ns, st.st_size))
    sig: tuple[tuple[str, int, int], ...] | None = tuple(sig_items) if len(sig_items) == len(required) else None

    with _ORCH_MODS_LOCK:
        cached = _ORCH_MODS_CACHE.get(key)
        if cached is not None and cached[0] == sig:
            return cached[1]

        if sig is None:
            _ORCH_MODS_CACHE[key] = (None, None)
            return None

        # Temporarily prepend orch_tools so intra-toolkit imports resolve for this project
        orch_str = str(orch_tools)
        saved_sys_path = list(sys.path)
        saved_modules = {m: sys.modules.get(m) for m in ("common", "build_ticket_brief", "dispatch", "watchdog")}
        try:
            for m in list(saved_modules):
                sys.modules.pop(m, None)
            sys.path.insert(0, orch_str)

            loaded: dict[str, Any] = {}
            for mod_name in ("common", "build_ticket_brief", "dispatch"):
                spec = importlib.util.spec_from_file_location(mod_name, orch_tools / f"{mod_name}.py")
                if spec is None or spec.loader is None:
                    raise ImportError(f"Cannot load {mod_name}")
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                loaded[mod_name] = mod

            result = {
                "common": loaded["common"],
                "brief": loaded["build_ticket_brief"],
                "dispatch": loaded["dispatch"],
            }
            _ORCH_MODS_CACHE[key] = (sig, result)
            return result
        except Exception:
            _ORCH_MODS_CACHE[key] = (sig, None)
            return None
        finally:
            sys.path[:] = saved_sys_path
            for m, prev in saved_modules.items():
                if prev is None:
                    sys.modules.pop(m, None)
                else:
                    sys.modules[m] = prev


def inspect_pipeline_config(project_dir: Path, active_metas: list[dict[str, Any]]) -> dict[str, Any]:
    """Inspect optional build mirror, DDC, and project pipeline capabilities (read-only, non-secret)."""
    env_vals: dict[str, str] = {}
    env_path = project_dir / ".env.local"
    if env_path.is_file():
        try:
            for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                if k in SAFE_ENV_KEYS:
                    env_vals[k] = v.strip().strip('"').strip("'")
        except OSError:
            pass

    mirror_raw = env_vals.get("TWOM_WIN_MIRROR_DIR") or env_vals.get("WIN_MIRROR_DIR") or ""
    if not mirror_raw:
        for m in active_metas:
            if m.get("mirror_dir"):
                mirror_raw = str(m["mirror_dir"])
                break

    ddc_raw = env_vals.get("TWOM_UE_DDC_DIR", "")
    use_mirror = (env_vals.get("TWOM_USE_WIN_MIRROR") or env_vals.get("USE_WIN_MIRROR") or "") in (
        "1",
        "true",
        "True",
        "yes",
    )
    playtest_config = env_vals.get("UE_PLAYTEST_CONFIG", "")

    mirror_posix = win_to_posix_path(mirror_raw)
    ddc_posix = win_to_posix_path(ddc_raw)

    mirror_exists = bool(mirror_posix and mirror_posix.is_dir())
    warm_intermediate = bool(mirror_posix and (mirror_posix / "Intermediate").is_dir())
    warm_cooked = bool(mirror_posix and (mirror_posix / "Saved" / "Cooked").is_dir())
    warm_ddc = bool(
        (ddc_posix and ddc_posix.is_dir())
        or (mirror_posix and (mirror_posix / "DerivedDataCache").is_dir())
    )

    has_uproject = any(project_dir.glob("*.uproject"))
    has_quality_gates = (project_dir / "quality-gates" / "run_gates.py").is_file()
    has_art_review = (project_dir / "agents" / "art-reviewer.md").is_file()
    has_design_review = (project_dir / "agents" / "designer.md").is_file()
    has_code_review = (project_dir / "agents" / "code-reviewer.md").is_file()
    has_art_auditor = (project_dir / "agents" / "art-auditor.md").is_file()
    has_perf_auditor = (project_dir / "agents" / "performance-auditor.md").is_file()
    has_perf_harness = (project_dir / "tools" / "perf" / "run_perf_profile.py").is_file()
    docs_dir = project_dir / "docs"
    audit_reports: list[str] = []
    if docs_dir.is_dir():
        for pat in ("perf_audit_findings_*.md", "art_audit_findings_*.md"):
            for fp in sorted(docs_dir.glob(pat), reverse=True)[:4]:
                audit_reports.append(fp.name)

    return {
        "orchestrator_toolkit": (project_dir / "tools" / "orchestrator" / "watchdog.py").is_file(),
        "has_pipeline_runner": (project_dir / "tools" / "orchestrator" / "pipeline.py").is_file(),
        "has_uproject": has_uproject,
        "has_quality_gates": has_quality_gates,
        "has_art_review": has_art_review,
        "has_design_review": has_design_review,
        "has_code_review": has_code_review,
        "has_art_auditor": has_art_auditor,
        "has_perf_auditor": has_perf_auditor,
        "has_perf_harness": has_perf_harness,
        "audit_reports": audit_reports,
        "ue_step_chaining": (project_dir / "tools" / "ue_import" / "run_ue_steps.py").is_file(),
        "mirror_script": (project_dir / "tools" / "orchestrator" / "sync_win_mirror.sh").is_file(),
        "mirror_configured": bool(mirror_raw),
        "mirror_enabled": use_mirror,
        "mirror_dir": mirror_raw,
        "mirror_exists": mirror_exists,
        "warm_intermediate": warm_intermediate,
        "warm_cooked": warm_cooked,
        "warm_ddc": warm_ddc,
        "ddc_dir": ddc_raw,
        "playtest_config": playtest_config or ("Development" if has_uproject else ""),
        "batch_playtest": (project_dir / "tests" / "playtest" / "run_playtests.py").is_file(),
    }


def collect_audit_pipeline_state(
    project_dir: Path,
    orch_dir: Path | None,
    nodes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Collect state for the separate Optimization & Audit pipeline (PROC-006)."""
    has_perf_auditor = (project_dir / "agents" / "performance-auditor.md").is_file()
    has_art_auditor = (project_dir / "agents" / "art-auditor.md").is_file()
    has_perf_harness = (project_dir / "tools" / "perf" / "run_perf_profile.py").is_file()

    # Check if perf-audit pipeline exists on a sibling branch when not yet merged into active branch
    perf_branch_hint = ""
    if not (has_perf_auditor and has_perf_harness) and is_git_repo(project_dir):
        br_out = run_cmd(["git", "-C", str(project_dir), "branch", "--list", "*perf-audit*"])
        if br_out.strip():
            perf_branch_hint = br_out.strip().splitlines()[0].lstrip("*+ ").strip()

    reports: list[dict[str, Any]] = []
    docs_dir = project_dir / "docs"
    if docs_dir.is_dir():
        for kind, pat in (("perf", "perf_audit_findings_*.md"), ("art", "art_audit_findings_*.md")):
            for fp in sorted(docs_dir.glob(pat), key=lambda p: p.stat().st_mtime, reverse=True)[:8]:
                try:
                    st = fp.stat()
                    reports.append({
                        "name": fp.name,
                        "rel_path": f"docs/{fp.name}",
                        "kind": kind,
                        "size_kb": round(st.st_size / 1024.0, 1),
                        "mtime_utc": datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                    })
                except OSError:
                    continue

    latest_profile: dict[str, Any] | None = None
    perf_dir = project_dir / "Saved" / "Perf"
    if perf_dir.is_dir():
        candidates = sorted(perf_dir.rglob("profile-summary.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for cand in candidates[:1]:
            parsed = safe_read_json(cand)
            if isinstance(parsed, dict):
                latest_profile = {
                    "version": parsed.get("version", ""),
                    "git_sha": str(parsed.get("git_sha", ""))[:10],
                    "timestamp_utc": parsed.get("timestamp_utc", ""),
                    "telemetry": parsed.get("telemetry") or {},
                    "tech_debt": parsed.get("tech_debt") or {},
                }

    medium_debt: list[dict[str, Any]] = []
    total_med = 0
    for n in nodes:
        sd = n.get("stage_details") or {}
        ad = n.get("architect_details") or {}
        gates = list(sd.get("gates") or []) + list(ad.get("gates") or [])
        for g in gates:
            f = g.get("findings") or {}
            med = int(f.get("medium", 0) or 0)
            low = int(f.get("low", 0) or 0)
            if med > 0 or low > 0:
                total_med += med
                medium_debt.append({
                    "ticket_id": n.get("id", ""),
                    "gate_key": g.get("key", ""),
                    "gate_name": g.get("name", ""),
                    "decision": g.get("decision", ""),
                    "medium": med,
                    "low": low,
                })
    medium_debt.sort(key=lambda x: (-x["medium"], x["ticket_id"], x["gate_key"]))

    recent_runs: list[dict[str, Any]] = []
    audits_log_dir = (orch_dir / "audits") if orch_dir else (project_dir / "Saved" / "Logs" / "orchestrator" / "audits")
    if audits_log_dir.is_dir():
        for lf in sorted(audits_log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:8]:
            try:
                st = lf.stat()
                tail = lf.read_text(encoding="utf-8", errors="replace")[-600:].strip()
                status = "completed" if "AUDIT RUN EXIT code=0" in tail else ("failed" if "AUDIT RUN EXIT code=" in tail else "running")
                recent_runs.append({
                    "name": lf.name,
                    "status": status,
                    "mtime_utc": datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                    "tail": tail.splitlines()[-1] if tail else "",
                })
            except OSError:
                continue

    return {
        "has_perf_auditor": has_perf_auditor,
        "has_art_auditor": has_art_auditor,
        "has_perf_harness": has_perf_harness,
        "perf_branch_hint": perf_branch_hint,
        "reports": reports,
        "latest_profile": latest_profile,
        "medium_debt": medium_debt,
        "total_medium_debt": total_med,
        "recent_runs": recent_runs,
    }


EPHEMERAL_PI_ENV_KEYS = (
    "PI_SESSION_FILE",
    "PI_SESSION_ID",
    "PI_PROVIDER",
    "PI_MODEL",
    "PI_REASONING_LEVEL",
    "PI_CODING_AGENT",
    "AI_AGENT",
)


def _clean_pi_child_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Strip ephemeral pi-profile launch state so dispatched workers resolve the real ~/.pi/agent dir."""
    env = dict(os.environ if base_env is None else base_env)
    agent_dir = env.get("PI_CODING_AGENT_DIR", "")
    if ".pi-profile-switch/instances/" in agent_dir.replace("\\", "/"):
        env.pop("PI_CODING_AGENT_DIR", None)
    for key in EPHEMERAL_PI_ENV_KEYS:
        env.pop(key, None)
    path_val = env.get("PATH")
    if path_val and ".pi-profile-switch/instances/" in path_val.replace("\\", "/"):
        cleaned_parts = [
            part for part in path_val.split(os.pathsep)
            if ".pi-profile-switch/instances/" not in part.replace("\\", "/")
        ]
        env["PATH"] = os.pathsep.join(cleaned_parts)
    return env


def start_audit_run(project_dir: Path, orch_dir: Path | None, kind: str) -> tuple[HTTPStatus, dict[str, Any]]:
    """Launch a standalone Optimization / Audit pipeline run detached from feature milestones (PROC-006)."""
    if kind not in ("perf-profile", "perf-audit", "art-audit"):
        return HTTPStatus.BAD_REQUEST, {"error": f"Unknown audit kind: {kind}"}
    audits_dir = (orch_dir / "audits") if orch_dir else (project_dir / "Saved" / "Logs" / "orchestrator" / "audits")
    audits_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    log_path = audits_dir / f"{kind}-{ts}.log"

    if kind == "perf-profile":
        script = project_dir / "tools" / "perf" / "run_perf_profile.py"
        if not script.is_file():
            return HTTPStatus.BAD_REQUEST, {"error": "tools/perf/run_perf_profile.py not found on active branch (merge feat/perf-audit-pipeline first)."}
        py = str(project_dir / ".venv" / "bin" / "python") if (project_dir / ".venv" / "bin" / "python").is_file() else sys.executable
        cmd = [py, str(script), "--markdown"]
    elif kind == "perf-audit":
        if not (project_dir / "agents" / "performance-auditor.md").is_file():
            return HTTPStatus.BAD_REQUEST, {"error": "agents/performance-auditor.md not found on active branch (merge feat/perf-audit-pipeline first)."}
        if not shutil.which("pi-profile"):
            return HTTPStatus.BAD_REQUEST, {"error": "pi-profile CLI not found in PATH."}
        cmd = [
            "pi-profile", "performance-auditor", "--", "-p", "--no-session", "--approve",
            "Run Mode A read-only performance & MEDIUM tech-debt audit per agents/performance-auditor.md and open a PR with docs/perf_audit_findings_vX.Y.Z.md.",
        ]
    else:
        if not (project_dir / "agents" / "art-auditor.md").is_file():
            return HTTPStatus.BAD_REQUEST, {"error": "agents/art-auditor.md not found in project."}
        if not shutil.which("pi-profile"):
            return HTTPStatus.BAD_REQUEST, {"error": "pi-profile CLI not found in PATH."}
        cmd = [
            "pi-profile", "art-auditor", "--", "-p", "--no-session", "--approve",
            "Run read-only art & rendering pipeline audit per agents/art-auditor.md and open a PR with docs/art_audit_findings_vX.Y.Z.md.",
        ]

    wrapper = (
        f"cd {shlex.quote(str(project_dir))} && "
        + " ".join(shlex.quote(c) for c in cmd)
        + "; rc=$?; echo \"=== AUDIT RUN EXIT code=$rc utc=$(date -u +%Y-%m-%dT%H:%M:%SZ) ===\"; exit $rc"
    )
    with log_path.open("w", encoding="utf-8") as lf:
        lf.write(f"=== AUDIT RUN START kind={kind} utc={ts}Z ===\n")
        proc = subprocess.Popen(
            ["bash", "-lc", wrapper],
            cwd=str(project_dir),
            stdin=subprocess.DEVNULL,
            stdout=lf,
            stderr=subprocess.STDOUT,
            env=_clean_pi_child_env(),
            start_new_session=True,
        )
    return HTTPStatus.OK, {"ok": True, "kind": kind, "pid": proc.pid, "log": log_path.name}


def get_worktrees(project_dir: Path) -> list[dict[str, str]]:
    if not is_git_repo(project_dir):
        return []
    out = run_cmd(["git", "-C", str(project_dir), "worktree", "list", "--porcelain"])
    worktrees: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in out.splitlines():
        if not line.strip():
            if cur:
                worktrees.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[len("worktree "):].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):].strip()
        elif line.startswith("branch "):
            ref = line[len("branch "):].strip()
            cur["branch"] = ref.removeprefix("refs/heads/")
        elif line == "detached":
            cur["branch"] = "(detached)"
    if cur:
        worktrees.append(cur)
    return worktrees


def detect_versions(
    project_dir: Path,
    orch_dir: Path,
    worktrees: list[dict[str, str]],
    extra_versions: list[str] | None = None,
) -> list[str]:
    versions: set[str] = set()
    if extra_versions:
        for v in extra_versions:
            if VERSION_DIR_RE.match(v):
                versions.add(v)
    if orch_dir.is_dir():
        for entry in orch_dir.iterdir():
            if entry.is_dir() and VERSION_DIR_RE.match(entry.name):
                versions.add(entry.name)
    for wt in worktrees:
        ver = _extract_version_from_text(wt.get("branch", ""))
        if ver:
            versions.add(ver)
    specs_dir = project_dir / "docs" / "specs"
    if specs_dir.is_dir():
        for f in specs_dir.glob("v*-technical-spec.md"):
            m = re.match(r"^(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?)-technical-spec\.md$", f.name)
            if m:
                versions.add(m.group(1))
        for f in specs_dir.glob("v*.md"):
            if f.name.endswith("-technical-spec.md"):
                continue
            m = re.match(r"^(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?)\.md$", f.name)
            if m:
                versions.add(m.group(1))

    def ver_key(v: str) -> tuple[int, ...]:
        nums = re.findall(r"\d+", v)
        return tuple(int(x) for x in nums) if nums else (0,)

    return sorted(versions, key=ver_key, reverse=True)


def parse_spec_model_overrides(spec_text: str) -> dict[str, dict[str, str]]:
    """Parse optional `## Workflow Model Overrides` table from a product spec."""
    if not spec_text:
        return {}

    overrides: dict[str, dict[str, str]] = {}
    in_section = False
    header_cols: list[str] | None = None

    for raw_line in spec_text.splitlines():
        stripped = raw_line.strip()
        if MODEL_OVERRIDE_HEADING_RE.match(stripped):
            in_section = True
            header_cols = None
            continue
        if in_section and re.match(r"^#{1,3}\s+", stripped):
            in_section = False
            header_cols = None
            continue
        if not in_section or not stripped.startswith("|"):
            continue

        cells = [re.sub(r"\s+", " ", c.strip().strip("`*_")).strip() for c in stripped.strip("|").split("|")]
        if not cells or all(re.fullmatch(r":?-+:?", c or "-") for c in cells):
            continue

        lower_cells = [c.lower() for c in cells]
        if header_cols is None and "role" in lower_cells:
            header_cols = lower_cells
            continue

        if header_cols:
            col_map = {header_cols[i]: (cells[i] if i < len(cells) else "") for i in range(len(header_cols))}
            raw_role = col_map.get("role", "")
            provider = col_map.get("provider", "")
            model = col_map.get("model", "")
            thinking = col_map.get("thinking", "") or col_map.get("thinking level", "")
        else:
            raw_role = cells[0] if len(cells) > 0 else ""
            provider = cells[1] if len(cells) > 1 else ""
            model = cells[2] if len(cells) > 2 else ""
            thinking = cells[3] if len(cells) > 3 else ""

        role_key = PIPELINE_ROLE_ALIASES.get(raw_role.lower())
        if not role_key:
            continue

        def _norm(val: str) -> str:
            v = val.strip()
            return "" if (not v or v.lower() in ("default", "none", "-", "—", "n/a")) else v

        entry: dict[str, str] = {}
        p_val = _norm(provider)
        m_val = _norm(model)
        t_val = _norm(thinking).lower()
        if p_val:
            entry["provider"] = p_val
        if m_val:
            entry["model"] = m_val
        if t_val in VALID_THINKING_LEVELS:
            entry["thinking"] = t_val
        if entry:
            overrides[role_key] = entry

    return overrides


def default_models_config_path() -> Path:
    """Path where user-configured Default Models are persisted across restarts."""
    explicit = os.environ.get("WORKFLOW_DEFAULT_MODELS_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".config")
    return base / "agent-workflow-monitor" / "default-models.json"


def load_user_default_models() -> dict[str, dict[str, str]]:
    """Load persisted user default model selections (provider/model/thinking per role)."""
    path = default_models_config_path()
    data = safe_read_json(path)
    if not isinstance(data, dict):
        return {}
    raw_roles = data.get("roles", data)
    if not isinstance(raw_roles, dict):
        return {}
    result: dict[str, dict[str, str]] = {}
    for k, v in raw_roles.items():
        if not isinstance(v, dict):
            continue
        rk = PIPELINE_ROLE_ALIASES.get(str(k).strip().lower())
        if not rk:
            continue
        entry: dict[str, str] = {}
        prov = str(v.get("provider") or "").strip()
        mod = str(v.get("model") or "").strip()
        think = str(v.get("thinking") or "").strip().lower()
        if prov:
            entry["provider"] = prov
        if mod:
            entry["model"] = mod
        if think and think in VALID_THINKING_LEVELS:
            entry["thinking"] = think
        if entry:
            result[rk] = entry
    return result


def save_user_default_models(
    roles_updates: dict[str, Any] | None = None,
    *,
    reset: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Persist or reset user Default Models in ~/.config/agent-workflow-monitor/default-models.json."""
    path = default_models_config_path()
    if reset:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Failed to reset defaults: {exc}"}
        with _CACHE_LOCK:
            _CACHE.clear()
        return HTTPStatus.OK, {
            "ok": True,
            "reset": True,
            "path": str(path),
            "saved_defaults": {},
            "updated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    if not isinstance(roles_updates, dict):
        return HTTPStatus.BAD_REQUEST, {"error": "Expected 'roles' object mapping role keys to {provider, model, thinking}."}

    existing = load_user_default_models()
    merged: dict[str, dict[str, str]] = {rk: dict(cfg) for rk, cfg in existing.items()}

    for raw_role, cfg in roles_updates.items():
        rk = PIPELINE_ROLE_ALIASES.get(str(raw_role).strip().lower())
        if not rk:
            continue
        if cfg is None:
            merged.pop(rk, None)
            continue
        if not isinstance(cfg, dict):
            continue
        cur = dict(merged.get(rk) or FALLBACK_ROLE_DEFAULTS.get(rk) or {})
        prov = str(cfg.get("provider") or "").strip()
        mod = str(cfg.get("model") or "").strip()
        think = str(cfg.get("thinking") or "").strip().lower()
        if prov:
            cur["provider"] = prov
        if mod:
            cur["model"] = mod
        if think:
            if think not in VALID_THINKING_LEVELS:
                return HTTPStatus.BAD_REQUEST, {"error": f"Invalid thinking level '{think}' for {rk}."}
            cur["thinking"] = think
        if cur.get("provider") and cur.get("model") and cur.get("thinking"):
            merged[rk] = {
                "provider": cur["provider"],
                "model": cur["model"],
                "thinking": cur["thinking"],
            }

    updated_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "updated_utc": updated_utc,
        "roles": merged,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Failed to write default models: {exc}"}

    with _CACHE_LOCK:
        _CACHE.clear()

    return HTTPStatus.OK, {
        "ok": True,
        "reset": False,
        "path": str(path),
        "saved_defaults": merged,
        "updated_utc": updated_utc,
    }


def get_builtin_role_defaults(project_dir: Path) -> dict[str, dict[str, str]]:
    """Resolve built-in repo/toolkit role defaults before applying saved user defaults."""
    defaults = {k: dict(v) for k, v in FALLBACK_ROLE_DEFAULTS.items()}
    mods = load_orchestrator_modules(project_dir)
    if mods and hasattr(mods["common"], "ROLE_ROUTES"):
        for rk, route in mods["common"].ROLE_ROUTES.items():
            defaults[rk] = {
                "provider": getattr(route, "pi_provider", "antigravity"),
                "model": getattr(route, "pi_model", "gemini-4-neon"),
                "thinking": getattr(route, "pi_thinking", "high"),
            }
    profiles_dir = project_dir / ".pi" / "profiles"
    if profiles_dir.is_dir():
        for rk in list(defaults.keys()):
            pf = profiles_dir / f"{rk}.json"
            if not pf.is_file():
                continue
            data = safe_read_json(pf)
            if isinstance(data, dict):
                if data.get("defaultProvider"):
                    defaults[rk]["provider"] = str(data["defaultProvider"])
                if data.get("defaultModel"):
                    defaults[rk]["model"] = str(data["defaultModel"])
                if data.get("defaultThinkingLevel"):
                    defaults[rk]["thinking"] = str(data["defaultThinkingLevel"])
    return defaults


def get_role_defaults(project_dir: Path) -> dict[str, dict[str, str]]:
    """Resolve effective role defaults (saved user defaults > repo/.pi/profiles > fallbacks)."""
    defaults = get_builtin_role_defaults(project_dir)
    user_saved = load_user_default_models()
    for rk, cfg in user_saved.items():
        base = dict(defaults.get(rk) or FALLBACK_ROLE_DEFAULTS.get(rk) or {})
        base.update(cfg)
        defaults[rk] = base
    return defaults


def _format_window_label(seconds: int | None) -> str:
    if not seconds or seconds <= 0:
        return ""
    if seconds % 86400 == 0:
        return f"{seconds // 86400}d"
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    return f"{max(1, seconds // 60)}m"


def _fetch_codex_quota_bars() -> list[dict[str, Any]]:
    """Fetch live OpenAI Codex quota usage via local OAuth token (never exposes secrets)."""
    auth_path = Path.home() / ".pi" / "agent" / "auth.json"
    if not auth_path.is_file():
        return []
    auth = safe_read_json(auth_path)
    if not isinstance(auth, dict):
        return []
    codex = auth.get("openai-codex")
    if not isinstance(codex, dict) or not codex.get("access"):
        return []

    req = urllib.request.Request(
        "https://chatgpt.com/backend-api/wham/usage",
        headers={
            "Authorization": f"Bearer {codex['access']}",
            "ChatGPT-Account-Id": str(codex.get("accountId") or ""),
            "Accept": "application/json",
            "User-Agent": "agent-workflow-monitor/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return [{
            "id": "codex-primary",
            "provider": "openai-codex",
            "label": "OpenAI Codex",
            "status": "error",
            "error": "Auth expired (re-login)" if exc.code in (401, 403) else f"HTTP {exc.code}",
        }]
    except Exception:
        return [{
            "id": "codex-primary",
            "provider": "openai-codex",
            "label": "OpenAI Codex",
            "status": "error",
            "error": "Unreachable",
        }]

    plan = str(data.get("plan_type") or "").strip()
    rl = data.get("rate_limit") or {}
    bars: list[dict[str, Any]] = []
    now = time.time()

    for idx, win_key in enumerate(("primary_window", "secondary_window")):
        win = rl.get(win_key)
        if not isinstance(win, dict):
            continue
        used_pct = float(win.get("used_percent") or 0.0)
        used_pct = max(0.0, min(100.0, used_pct))
        rem_pct = round(100.0 - used_pct, 1)
        win_lbl = _format_window_label(win.get("limit_window_seconds"))
        reset_after = win.get("reset_after_seconds")
        reset_at = win.get("reset_at")
        reset_utc = None
        if isinstance(reset_at, (int, float)) and reset_at > 0:
            reset_utc = datetime.datetime.fromtimestamp(reset_at, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            if reset_after is None:
                reset_after = max(0, int(reset_at - now))
        suffix = f" ({win_lbl})" if win_lbl else ""
        bars.append({
            "id": f"codex-{win_key}",
            "provider": "openai-codex",
            "label": f"OpenAI Codex{suffix}",
            "detail": plan,
            "used_pct": round(used_pct, 1),
            "remaining_pct": rem_pct,
            "reset_in_sec": int(reset_after) if isinstance(reset_after, (int, float)) else None,
            "reset_at_utc": reset_utc,
            "status": "ok",
        })
    return bars


def _parse_agy_usage_output(stdout: str, now: float | None = None) -> list[dict[str, Any]]:
    """Parse tab-separated `agy usage` output into structured Antigravity quota bars."""
    ts_now = time.time() if now is None else now
    parsed: list[tuple[str, int, dict[str, Any]]] = []
    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "\t" in raw_line:
            parts = [p.strip() for p in raw_line.split("\t")]
        else:
            parts = [p.strip() for p in re.split(r"\s{2,}", line)]
        if len(parts) < 3:
            continue
        pool_raw, win_raw, pct_raw = parts[0], parts[1], parts[2]
        reset_raw = parts[3] if len(parts) >= 4 else ""
        pct_match = re.search(r"(\d+(?:\.\d+)?)\s*%", pct_raw)
        if not pct_match:
            continue
        val = max(0.0, min(100.0, float(pct_match.group(1))))
        win_low = win_raw.lower()
        if "used" in win_low and "remaining" not in win_low:
            used_pct = round(val, 1)
            rem_pct = round(100.0 - used_pct, 1)
        else:
            rem_pct = round(val, 1)
            used_pct = round(100.0 - rem_pct, 1)

        pool_low = pool_raw.lower()
        if "gemini" in pool_low:
            short_pool, pool_slug = "Gemini", "gemini"
        elif "claude" in pool_low and "gpt" in pool_low:
            short_pool, pool_slug = "Claude & GPT", "claude-gpt"
        elif "claude" in pool_low:
            short_pool, pool_slug = "Claude", "claude"
        else:
            short_pool = pool_raw or "Models"
            pool_slug = re.sub(r"[^a-z0-9]+", "-", pool_low).strip("-") or "pool"

        if "five hour" in win_low or "5 hour" in win_low or "5h" in win_low:
            win_short, win_slug, win_order = "5h", "5h", 0
        elif "weekly" in win_low or "7 day" in win_low or "7d" in win_low:
            win_short, win_slug, win_order = "7d", "7d", 1
        elif "daily" in win_low or "24h" in win_low or "24 hour" in win_low:
            win_short, win_slug, win_order = "24h", "24h", 0
        else:
            win_short = win_raw
            win_slug = re.sub(r"[^a-z0-9]+", "-", win_low).strip("-")
            win_order = 2

        reset_ts = parse_iso_utc(reset_raw) if reset_raw else None
        reset_in = max(0, int(reset_ts - ts_now)) if reset_ts is not None else None
        label = f"Antigravity · {short_pool} ({win_short})" if win_short else f"Antigravity · {short_pool}"
        bar_id = f"antigravity-{pool_slug}-{win_slug}" if win_slug else f"antigravity-{pool_slug}"
        parsed.append(
            (
                short_pool,
                win_order,
                {
                    "id": bar_id,
                    "provider": "antigravity",
                    "label": label,
                    "detail": "",
                    "used_pct": used_pct,
                    "remaining_pct": rem_pct,
                    "reset_in_sec": reset_in,
                    "reset_at_utc": reset_raw or None,
                    "status": "ok",
                },
            )
        )
    parsed.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in parsed]


def _fetch_antigravity_quota_bars_via_cli() -> list[dict[str, Any]] | None:
    """Fetch Antigravity quota pools via the official `agy usage` CLI when installed."""
    agy_bin = shutil.which("agy")
    if not agy_bin:
        local_bin = Path.home() / ".local" / "bin" / "agy"
        if local_bin.is_file() and os.access(local_bin, os.X_OK):
            agy_bin = str(local_bin)
    if not agy_bin:
        return None
    try:
        proc = subprocess.run(
            [agy_bin, "usage"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=8,
            check=False,
            env=_clean_pi_child_env(),
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    bars = _parse_agy_usage_output(proc.stdout)
    return bars if bars else None


def _fetch_antigravity_quota_bars() -> list[dict[str, Any]]:
    """Fetch live Antigravity quota pools via `agy usage` CLI or local agy OAuth token (never exposes secrets)."""
    cli_bars = _fetch_antigravity_quota_bars_via_cli()
    if cli_bars:
        return cli_bars

    agy_dir = Path.home() / ".gemini" / "antigravity-cli"
    tok_path = next(
        (
            p
            for p in (
                agy_dir / "antigravity-oauth-token-unified",
                agy_dir / "antigravity-oauth-token",
            )
            if p.is_file()
        ),
        None,
    )
    if tok_path is None:
        return []
    raw = safe_read_json(tok_path)
    if not isinstance(raw, dict):
        return []
    nested = raw.get("token") if isinstance(raw.get("token"), dict) else raw
    access = str(nested.get("access_token") or nested.get("access") or "").strip()
    if not access:
        return []

    proj_file = Path.home() / ".gemini" / "antigravity-cli" / "cache" / "default_project_id.txt"
    proj_id = proj_file.read_text(encoding="utf-8", errors="replace").strip() if proj_file.is_file() else ""
    body = json.dumps({"project": proj_id} if proj_id else {}).encode("utf-8")

    req = urllib.request.Request(
        "https://daily-cloudcode-pa.googleapis.com/v1internal:fetchAvailableModels",
        data=body,
        headers={
            "Authorization": f"Bearer {access}",
            "Content-Type": "application/json",
            "User-Agent": "antigravity/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return [{
            "id": "antigravity-error",
            "provider": "antigravity",
            "label": "Antigravity",
            "status": "error",
            "error": "Token expired (run agy login)" if exc.code in (401, 403) else f"HTTP {exc.code}",
        }]
    except Exception:
        return [{
            "id": "antigravity-error",
            "provider": "antigravity",
            "label": "Antigravity",
            "status": "error",
            "error": "Unreachable",
        }]

    models = data.get("models") or {}
    if not isinstance(models, dict):
        return []

    # Group models into logical quota buckets (skip internal tab_* autocomplete previews)
    buckets: dict[str, dict[str, Any]] = {}
    now = time.time()
    for mid, info in sorted(models.items()):
        if not isinstance(info, dict) or mid.startswith("tab_"):
            continue
        qi = info.get("quotaInfo")
        if not isinstance(qi, dict) or qi.get("remainingFraction") is None:
            continue
        try:
            rem_frac = float(qi["remainingFraction"])
        except (TypeError, ValueError):
            continue
        rem_frac = max(0.0, min(1.0, rem_frac))
        reset_time = str(qi.get("resetTime") or "")
        low = mid.lower()
        if "claude" in low:
            family = "claude"
            label = "Antigravity · Claude"
        elif "gemini" in low:
            family = "gemini"
            label = "Antigravity · Gemini"
        else:
            family = "other"
            label = "Antigravity · Other"

        # Deduplicate models sharing the same family + reset window, taking lowest remaining fraction
        bkey = f"{family}:{reset_time}"
        if bkey not in buckets or rem_frac < buckets[bkey]["rem_frac"]:
            reset_ts = parse_iso_utc(reset_time)
            reset_in = max(0, int(reset_ts - now)) if reset_ts is not None else None
            rem_pct = round(rem_frac * 100.0, 1)
            buckets[bkey] = {
                "id": f"antigravity-{family}",
                "provider": "antigravity",
                "label": label,
                "detail": "",
                "rem_frac": rem_frac,
                "used_pct": round(100.0 - rem_pct, 1),
                "remaining_pct": rem_pct,
                "reset_in_sec": reset_in,
                "reset_at_utc": reset_time or None,
                "status": "ok",
            }

    ordered: list[dict[str, Any]] = []
    for item in sorted(buckets.values(), key=lambda x: x["label"]):
        item.pop("rem_frac", None)
        ordered.append(item)
    return ordered


def _read_cpu_percent() -> float | None:
    global _PREV_CPU_SAMPLE
    try:
        def _sample() -> tuple[int, int]:
            line = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
            vals = [int(x) for x in line.split()[1:9]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            return idle, total

        with _CPU_SAMPLE_LOCK:
            prev = _PREV_CPU_SAMPLE
        if prev is None:
            s1 = _sample()
            time.sleep(0.08)
            s2 = _sample()
        else:
            s1 = prev
            s2 = _sample()
        with _CPU_SAMPLE_LOCK:
            _PREV_CPU_SAMPLE = s2
        d_total = s2[1] - s1[1]
        d_idle = s2[0] - s1[0]
        if d_total <= 0:
            return 0.0
        return round(max(0.0, min(100.0, (1.0 - (d_idle / d_total)) * 100.0)), 1)
    except Exception:
        return None


def _collect_system_usage_bars(project_dir: Path) -> list[dict[str, Any]]:
    """Collect local CPU, RAM, Disk, and NVIDIA GPU/VRAM usage bars (zero third-party deps)."""
    bars: list[dict[str, Any]] = []

    cpu_pct = _read_cpu_percent()
    if cpu_pct is not None:
        bars.append({
            "id": "sys-cpu",
            "label": "CPU",
            "used_pct": cpu_pct,
            "detail": f"{cpu_pct:.0f}%",
        })

    try:
        meminfo: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                meminfo[parts[0].rstrip(":")] = int(parts[1])
        total_kb = meminfo.get("MemTotal", 0)
        avail_kb = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        if total_kb > 0:
            used_kb = max(0, total_kb - avail_kb)
            ram_pct = round((used_kb / total_kb) * 100.0, 1)
            bars.append({
                "id": "sys-ram",
                "label": "RAM",
                "used_pct": ram_pct,
                "detail": f"{used_kb / (1024 * 1024):.1f}/{total_kb / (1024 * 1024):.0f} GB",
            })
    except Exception:
        pass

    smi = shutil.which("nvidia-smi")
    if smi:
        out = run_cmd(
            [smi, "--query-gpu=name,utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
            timeout=2.0,
        ).strip()
        if out:
            first_line = out.splitlines()[0]
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) >= 4:
                gpu_name = parts[0].replace("NVIDIA GeForce ", "")
                try:
                    gpu_util = float(parts[1])
                    vram_used = float(parts[2])
                    vram_tot = float(parts[3])
                    vram_pct = round((vram_used / vram_tot) * 100.0, 1) if vram_tot > 0 else 0.0
                    bars.append({
                        "id": "sys-gpu",
                        "label": f"GPU ({gpu_name})",
                        "used_pct": round(gpu_util, 1),
                        "detail": f"{gpu_util:.0f}%",
                    })
                    bars.append({
                        "id": "sys-vram",
                        "label": "VRAM",
                        "used_pct": vram_pct,
                        "detail": f"{vram_used / 1024:.1f}/{vram_tot / 1024:.0f} GB",
                    })
                except ValueError:
                    pass

    try:
        du = shutil.disk_usage(project_dir if project_dir.exists() else Path.home())
        if du.total > 0:
            disk_pct = round((du.used / du.total) * 100.0, 1)
            bars.append({
                "id": "sys-disk",
                "label": "Disk",
                "used_pct": disk_pct,
                "detail": f"{du.free / (1024 ** 3):.0f} GB free",
            })
    except Exception:
        pass

    return bars


def collect_usage_snapshot(project_dir: Path, force_refresh: bool = False) -> dict[str, Any]:
    """Return cached provider quota bars + live machine resource bars."""
    now = time.time()
    key = str(project_dir.resolve())
    providers_data: list[dict[str, Any]] | None = None
    checked_utc: str | None = None

    if not force_refresh:
        with _USAGE_CACHE_LOCK:
            cached = _USAGE_CACHE.get(key)
            if cached and (now - cached[0]) < USAGE_CACHE_TTL_SEC:
                providers_data = cached[1]["providers"]
                checked_utc = cached[1]["checked_utc"]

    if providers_data is None:
        providers_data = _fetch_codex_quota_bars() + _fetch_antigravity_quota_bars()
        checked_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with _USAGE_CACHE_LOCK:
            _USAGE_CACHE[key] = (now, {"providers": providers_data, "checked_utc": checked_utc})

    return {
        "checked_utc": checked_utc,
        "providers": providers_data,
        "system": _collect_system_usage_bars(project_dir),
    }


def _pi_agent_dir() -> Path:
    """Resolve the real Pi agent configuration directory (~/.pi/agent or PI_CODING_AGENT_DIR)."""
    env = _clean_pi_child_env()
    raw = str(env.get("PI_CODING_AGENT_DIR") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".pi" / "agent"


def _file_mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _split_model_thinking_suffix(pattern: str) -> tuple[str, str | None]:
    """Split an optional ':<thinking>' suffix from a Pi model pattern."""
    if ":" not in pattern:
        return pattern, None
    base, suffix = pattern.rsplit(":", 1)
    lvl = suffix.strip().lower()
    if lvl in VALID_THINKING_LEVELS:
        return base, lvl
    return pattern, None


def _load_pi_model_metadata(agent_dir: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """Load per-model reasoning and thinkingLevelMap metadata from Pi's models-store.json and models.json."""
    meta: dict[tuple[str, str], dict[str, Any]] = {}

    store_data = safe_read_json(agent_dir / "models-store.json")
    if isinstance(store_data, dict):
        for prov_name, prov_cfg in store_data.items():
            if not isinstance(prov_cfg, dict):
                continue
            models_arr = prov_cfg.get("models")
            if not isinstance(models_arr, list):
                continue
            for item in models_arr:
                if not isinstance(item, dict):
                    continue
                mod_id = str(item.get("id") or "").strip()
                prov = str(item.get("provider") or prov_name or "").strip()
                if not prov or not mod_id:
                    continue
                entry: dict[str, Any] = {"reasoning": bool(item.get("reasoning", False))}
                if isinstance(item.get("thinkingLevelMap"), dict):
                    entry["thinkingLevelMap"] = dict(item["thinkingLevelMap"])
                meta[(prov.lower(), mod_id.lower())] = entry

    models_json = safe_read_json(agent_dir / "models.json")
    if isinstance(models_json, dict) and isinstance(models_json.get("providers"), dict):
        for prov_name, prov_cfg in models_json["providers"].items():
            if not isinstance(prov_cfg, dict):
                continue
            prov = str(prov_name).strip()
            if not prov:
                continue
            custom_models = prov_cfg.get("models")
            if isinstance(custom_models, list):
                for item in custom_models:
                    if not isinstance(item, dict):
                        continue
                    mod_id = str(item.get("id") or "").strip()
                    if not mod_id:
                        continue
                    key = (prov.lower(), mod_id.lower())
                    cur = dict(meta.get(key) or {"reasoning": bool(item.get("reasoning", False))})
                    if "reasoning" in item:
                        cur["reasoning"] = bool(item["reasoning"])
                    if isinstance(item.get("thinkingLevelMap"), dict):
                        merged_tmap = dict(cur.get("thinkingLevelMap") or {})
                        merged_tmap.update(item["thinkingLevelMap"])
                        cur["thinkingLevelMap"] = merged_tmap
                    meta[key] = cur
            overrides = prov_cfg.get("modelOverrides")
            if isinstance(overrides, dict):
                for mod_id, ov in overrides.items():
                    if not isinstance(ov, dict):
                        continue
                    key = (prov.lower(), str(mod_id).strip().lower())
                    cur = dict(meta.get(key) or {"reasoning": True})
                    if "reasoning" in ov:
                        cur["reasoning"] = bool(ov["reasoning"])
                    if isinstance(ov.get("thinkingLevelMap"), dict):
                        merged_tmap = dict(cur.get("thinkingLevelMap") or {})
                        merged_tmap.update(ov["thinkingLevelMap"])
                        cur["thinkingLevelMap"] = merged_tmap
                    meta[key] = cur

    return meta


def _compute_model_thinking_levels(
    meta: dict[str, Any] | None,
    *,
    fallback_thinking: bool = True,
) -> list[str]:
    """Compute supported thinking levels for a model, matching Pi's getSupportedThinkingLevels."""
    if meta is not None:
        if not meta.get("reasoning", False):
            return ["off"]
        tmap = meta.get("thinkingLevelMap")
        if isinstance(tmap, dict):
            levels: list[str] = []
            for lvl in VALID_THINKING_LEVELS:
                if lvl in tmap and tmap[lvl] is None:
                    continue
                if lvl in ("xhigh", "max") and lvl not in tmap:
                    continue
                levels.append(lvl)
            return levels or ["off"]
        return ["off", "minimal", "low", "medium", "high"]
    if not fallback_thinking:
        return ["off"]
    return ["off", "minimal", "low", "medium", "high", "xhigh"]


def _load_pi_enabled_models(agent_dir: Path) -> list[str]:
    """Load Pi's scoped/enabled models list from settings.json (the /models selector scope)."""
    settings = safe_read_json(agent_dir / "settings.json")
    if not isinstance(settings, dict):
        return []
    raw = settings.get("enabledModels")
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if isinstance(item, str) and str(item).strip()]


def _filter_models_by_pi_scope(
    models_list: list[dict[str, Any]],
    enabled_patterns: list[str],
    meta_map: dict[tuple[str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Filter available models to those matching Pi's enabledModels (/models) scope."""
    if not enabled_patterns:
        return list(models_list)

    scoped: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def _add(entry: dict[str, Any]) -> None:
        key = (str(entry["provider"]).lower(), str(entry["model"]).lower())
        if key not in seen:
            seen.add(key)
            scoped.append(entry)

    for raw_pattern in enabled_patterns:
        base, _ = _split_model_thinking_suffix(raw_pattern.strip())
        if not base:
            continue
        base_low = base.lower()
        is_glob = any(ch in base for ch in ("*", "?", "["))
        matches: list[dict[str, Any]] = []

        if models_list:
            if is_glob:
                # Exact match first (handles model IDs containing brackets)
                exact = [
                    m for m in models_list
                    if f"{m['provider']}/{m['model']}".lower() == base_low
                    or str(m["model"]).lower() == base_low
                ]
                if exact:
                    matches = exact
                else:
                    matches = [
                        m for m in models_list
                        if fnmatch.fnmatchcase(f"{m['provider']}/{m['model']}".lower(), base_low)
                        or fnmatch.fnmatchcase(str(m["model"]).lower(), base_low)
                    ]
            elif "/" in base:
                matches = [
                    m for m in models_list
                    if f"{m['provider']}/{m['model']}".lower() == base_low
                ]
            else:
                exact = [m for m in models_list if str(m["model"]).lower() == base_low]
                if exact:
                    matches = exact
                else:
                    matches = [m for m in models_list if base_low in str(m["model"]).lower()]

            for m in matches:
                _add(m)
        elif "/" in base and not is_glob:
            # Fallback when `pi` binary isn't installed in this environment: synthesize literal provider/model
            prov, mod = base.split("/", 1)
            prov, mod = prov.strip(), mod.strip()
            if prov and mod:
                meta = meta_map.get((prov.lower(), mod.lower()))
                t_levels = _compute_model_thinking_levels(meta, fallback_thinking=True)
                _add(
                    {
                        "provider": prov,
                        "model": mod,
                        "thinking": t_levels != ["off"],
                        "thinking_levels": t_levels,
                    }
                )

    return scoped


def list_available_models(project_dir: Path) -> dict[str, Any]:
    """Return available providers/models limited to Pi's /models catalog (enabledModels scope when set)."""
    global _MODELS_CACHE
    now = time.time()
    agent_dir = _pi_agent_dir()
    cache_sig = (
        str(agent_dir),
        _file_mtime_ns(agent_dir / "settings.json"),
        _file_mtime_ns(agent_dir / "models-store.json"),
        _file_mtime_ns(agent_dir / "models.json"),
    )
    catalog: dict[str, Any] | None = None
    with _MODELS_CACHE_LOCK:
        if _MODELS_CACHE and _MODELS_CACHE[1] == cache_sig and (now - _MODELS_CACHE[0]) < MODELS_CACHE_TTL_SEC:
            catalog = _MODELS_CACHE[2]

    if catalog is None:
        meta_map = _load_pi_model_metadata(agent_dir)
        enabled_patterns = _load_pi_enabled_models(agent_dir)
        raw_models: list[dict[str, Any]] = []
        pi_bin = shutil.which("pi")
        if pi_bin:
            out = run_cmd([pi_bin, "--list-models"], timeout=8.0, env=_clean_pi_child_env())
            for line in out.splitlines():
                stripped = line.strip()
                if not stripped or stripped.lower().startswith("provider "):
                    continue
                parts = stripped.split()
                if len(parts) >= 2:
                    prov, mod = parts[0], parts[1]
                    cli_thinking = (parts[4].lower() == "yes") if len(parts) >= 5 else True
                    meta = meta_map.get((prov.lower(), mod.lower()))
                    t_levels = _compute_model_thinking_levels(meta, fallback_thinking=cli_thinking)
                    raw_models.append(
                        {
                            "provider": prov,
                            "model": mod,
                            "thinking": t_levels != ["off"],
                            "thinking_levels": t_levels,
                        }
                    )

        filtered_models = _filter_models_by_pi_scope(raw_models, enabled_patterns, meta_map)
        providers: dict[str, list[str]] = {}
        model_thinking_levels: dict[str, list[str]] = {}
        union_thinking: set[str] = set()
        for entry in filtered_models:
            prov, mod = entry["provider"], entry["model"]
            providers.setdefault(prov, [])
            if mod not in providers[prov]:
                providers[prov].append(mod)
            t_levels = list(entry.get("thinking_levels") or ["off"])
            model_thinking_levels[f"{prov}/{mod}"] = t_levels
            union_thinking.update(t_levels)

        ordered_thinking = [lvl for lvl in VALID_THINKING_LEVELS if lvl in union_thinking] or list(VALID_THINKING_LEVELS)
        catalog = {
            "providers": providers,
            "models": filtered_models,
            "model_thinking_levels": model_thinking_levels,
            "thinking_levels": ordered_thinking,
            "scoped": bool(enabled_patterns),
        }
        with _MODELS_CACHE_LOCK:
            _MODELS_CACHE = (now, cache_sig, catalog)

    builtin_defaults = get_builtin_role_defaults(project_dir)
    saved_defaults = load_user_default_models()
    defaults = get_role_defaults(project_dir)

    providers_out: dict[str, list[str]] = {k: list(v) for k, v in catalog["providers"].items()}
    model_thinking_out: dict[str, list[str]] = {k: list(v) for k, v in catalog["model_thinking_levels"].items()}
    # Only fall back to role defaults if Pi's /models catalog could not be discovered at all
    if not providers_out:
        for cfg in list(defaults.values()) + list(builtin_defaults.values()):
            p, m = cfg["provider"], cfg["model"]
            providers_out.setdefault(p, [])
            if m not in providers_out[p]:
                providers_out[p].append(m)

    return {
        "providers": providers_out,
        "models": catalog["models"],
        "model_thinking_levels": model_thinking_out,
        "thinking_levels": list(catalog["thinking_levels"]),
        "scoped": bool(catalog.get("scoped", False)),
        "defaults": defaults,
        "builtin_defaults": builtin_defaults,
        "saved_defaults": saved_defaults,
        "defaults_path": str(default_models_config_path()),
    }


def _parse_github_slug_from_git_config(cfg_path: Path) -> str | None:
    """Fast zero-subprocess origin remote parser for standard .git/config files."""
    try:
        text = cfg_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    in_origin = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_origin = line.lower() == '[remote "origin"]'
            continue
        if in_origin and "=" in line:
            k, v = line.split("=", 1)
            if k.strip().lower() == "url":
                m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", v.strip())
                return m.group(1) if m else None
    return None


def _resolve_git_config_file(resolved: Path) -> Path | None:
    """Resolve the actual git config path for a standard repo or linked worktree."""
    git_entry = resolved / ".git"
    if git_entry.is_dir():
        cfg = git_entry / "config"
        return cfg if cfg.is_file() else None
    if git_entry.is_file():
        try:
            first = git_entry.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
            if first.lower().startswith("gitdir:"):
                raw_gd = first.split(":", 1)[1].strip()
                gd = Path(raw_gd)
                if not gd.is_absolute():
                    gd = (resolved / gd).resolve()
                commondir_f = gd / "commondir"
                if commondir_f.is_file():
                    cd_rel = commondir_f.read_text(encoding="utf-8", errors="replace").strip()
                    cfg = (gd / cd_rel / "config").resolve()
                    if cfg.is_file():
                        return cfg
                cfg = gd / "config"
                if cfg.is_file():
                    return cfg
        except (OSError, IndexError):
            return None
    return None


def _parse_github_slug(project_dir: Path) -> str | None:
    try:
        resolved = project_dir.resolve()
    except OSError:
        resolved = project_dir
    key = str(resolved)
    cfg_path = _resolve_git_config_file(resolved)
    mtime_ns = 0
    if cfg_path is not None:
        try:
            mtime_ns = cfg_path.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0

    if mtime_ns:
        with _SLUG_CACHE_LOCK:
            cached = _SLUG_CACHE.get(key)
            if cached and cached[0] == mtime_ns:
                return cached[1]

    slug: str | None = None
    if cfg_path is not None:
        slug = _parse_github_slug_from_git_config(cfg_path)
    if slug is None:
        # Fallback handles [include], insteadOf, or non-standard remote formatting
        remote = run_cmd(["git", "-C", str(project_dir), "remote", "get-url", "origin"], timeout=3.0).strip()
        if remote:
            m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", remote)
            slug = m.group(1) if m else None

    if mtime_ns:
        with _SLUG_CACHE_LOCK:
            if len(_SLUG_CACHE) > 256:
                _SLUG_CACHE.clear()
            _SLUG_CACHE[key] = (mtime_ns, slug)
    return slug


def _fetch_pr_product_spec_text(
    project_dir: Path | None,
    slug: str | None,
    version: str,
    branch: str,
    head_sha: str,
) -> str:
    rel = f"docs/specs/{version}.md"
    sha_clean = (head_sha or "").strip()
    cache_key = ((slug or (str(project_dir.resolve()) if project_dir and project_dir.is_dir() else "")).lower(), version, sha_clean)
    if sha_clean:
        with _PR_SPEC_CACHE_LOCK:
            cached_text = _PR_SPEC_CACHE.get(cache_key)
        if cached_text is not None:
            return cached_text

    # Fast local git lookup at exact immutable head_sha (avoids 200ms+ GitHub API round-trip when fetched)
    if sha_clean and project_dir and project_dir.is_dir() and is_git_repo(project_dir):
        local_sha_out = run_cmd(["git", "-C", str(project_dir), "show", f"{sha_clean}:{rel}"], timeout=3.0)
        if local_sha_out.strip():
            with _PR_SPEC_CACHE_LOCK:
                if len(_PR_SPEC_CACHE) >= _PR_SPEC_CACHE_MAX:
                    _PR_SPEC_CACHE.clear()
                _PR_SPEC_CACHE[cache_key] = local_sha_out
            return local_sha_out

    if slug and shutil.which("gh"):
        ref = sha_clean or branch
        raw_b64 = run_cmd(
            ["gh", "api", f"repos/{slug}/contents/{rel}?ref={ref}", "--jq", ".content"],
            timeout=6.0,
        ).strip()
        if raw_b64:
            try:
                decoded = base64.b64decode(raw_b64).decode("utf-8", errors="replace")
                if sha_clean and decoded.strip():
                    with _PR_SPEC_CACHE_LOCK:
                        if len(_PR_SPEC_CACHE) >= _PR_SPEC_CACHE_MAX:
                            _PR_SPEC_CACHE.clear()
                        _PR_SPEC_CACHE[cache_key] = decoded
                return decoded
            except Exception:
                pass
    if project_dir and project_dir.is_dir():
        for ref in (sha_clean, f"origin/{branch}", branch):
            if not ref:
                continue
            out = run_cmd(["git", "-C", str(project_dir), "show", f"{ref}:{rel}"], timeout=3.0)
            if out.strip():
                return out
        local_p = project_dir / rel
        if local_p.is_file():
            return local_p.read_text(encoding="utf-8", errors="replace")
    return ""


def _sort_versions_desc(versions: set[str] | list[str]) -> list[str]:
    def ver_key(v: str) -> tuple[int, ...]:
        nums = re.findall(r"\d+", v)
        return tuple(int(x) for x in nums) if nums else (0,)

    return sorted(set(versions), key=ver_key, reverse=True)


def fetch_github_spec_prs(
    project_dir: Path | None,
    orch_dir: Path | None,
    force_refresh: bool = False,
    github_slug: str | None = None,
) -> dict[str, Any]:
    """Poll GitHub via `gh pr list --state open` for open versions & `vX.Y.Z-spec` PRs."""
    now = time.time()
    slug = (github_slug or "").strip() or (_parse_github_slug(project_dir) if project_dir and project_dir.is_dir() else None)
    key = (slug or (str(project_dir.resolve()) if project_dir else "unknown")).lower()
    if not force_refresh:
        with _PR_CACHE_LOCK:
            cached = _PR_CACHE.get(key)
            if cached and (now - cached[0]) < PR_CACHE_TTL_SEC:
                return _annotate_prs_with_pipeline_state(cached[1], orch_dir)

    if not slug:
        res = {
            "checked_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "repo": None,
            "prs": [],
            "github_versions": [],
            "version_meta": {},
            "error": "No GitHub origin remote",
        }
        with _PR_CACHE_LOCK:
            _PR_CACHE[key] = (now, res)
        return res

    gh_bin = shutil.which("gh")
    if not gh_bin:
        res = {
            "checked_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "repo": slug,
            "prs": [],
            "github_versions": [],
            "version_meta": {},
            "error": "gh CLI not found",
        }
        with _PR_CACHE_LOCK:
            _PR_CACHE[key] = (now, res)
        return res

    raw = run_cmd(
        [
            gh_bin,
            "pr",
            "list",
            "--repo",
            slug,
            "--state",
            "open",
            "--limit",
            "50",
            "--json",
            "number,title,headRefName,headRefOid,url,updatedAt,author,isDraft,state",
        ],
        timeout=8.0,
    )
    prs: list[dict[str, Any]] = []
    gh_versions_set: set[str] = set()
    version_meta: dict[str, dict[str, Any]] = {}
    err = ""
    if not raw.strip():
        err = "gh pr list failed or timed out"
    else:
        try:
            items = json.loads(raw)
        except json.JSONDecodeError:
            items = []
            err = "Failed to parse gh pr list output"
        if not isinstance(items, list):
            items = []
            err = "Unexpected gh pr list payload"
        for item in items:
            if not isinstance(item, dict):
                continue
            head_ref = str(item.get("headRefName") or "")
            pr_state = str(item.get("state") or "OPEN").upper()
            if pr_state != "OPEN":
                continue
            vm = GITHUB_PR_VERSION_RE.match(head_ref)
            if vm:
                ver = vm.group(1)
                gh_versions_set.add(ver)
                cur = version_meta.get(ver)
                # Prefer spec PR metadata if both -spec and -impl PRs are open
                if cur is None or SPEC_PR_BRANCH_RE.match(head_ref):
                    version_meta[ver] = {
                        "state": pr_state,
                        "pr_number": int(item.get("number") or 0),
                        "branch": head_ref,
                        "url": str(item.get("url") or ""),
                    }

            m = SPEC_PR_BRANCH_RE.match(head_ref)
            if not m:
                continue
            version = m.group(1)
            head_sha = str(item.get("headRefOid") or "")
            spec_text = _fetch_pr_product_spec_text(project_dir, slug, version, head_ref, head_sha)
            spec_overrides = parse_spec_model_overrides(spec_text)
            author = item.get("author") or {}
            prs.append({
                "number": int(item.get("number") or 0),
                "title": str(item.get("title") or ""),
                "version": version,
                "branch": head_ref,
                "head_sha": head_sha,
                "url": str(item.get("url") or ""),
                "updated_at": str(item.get("updatedAt") or ""),
                "author": str(author.get("login") or "") if isinstance(author, dict) else "",
                "is_draft": bool(item.get("isDraft")),
                "has_product_spec": bool(spec_text.strip()),
                "spec_overrides": spec_overrides,
            })

    if err:
        with _PR_CACHE_LOCK:
            prev_cached = _PR_CACHE.get(key)
        if prev_cached and (prev_cached[1].get("github_versions") or prev_cached[1].get("prs")):
            fallback = dict(prev_cached[1])
            fallback["checked_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            fallback["error"] = err
            return _annotate_prs_with_pipeline_state(fallback, orch_dir)

    res = {
        "checked_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "repo": slug,
        "prs": prs,
        "github_versions": _sort_versions_desc(gh_versions_set),
        "version_meta": version_meta,
        "error": err,
    }
    with _PR_CACHE_LOCK:
        _PR_CACHE[key] = (now, res)
    return _annotate_prs_with_pipeline_state(res, orch_dir)


def _annotate_prs_with_pipeline_state(payload: dict[str, Any], orch_dir: Path | None) -> dict[str, Any]:
    out = dict(payload)
    annotated: list[dict[str, Any]] = []
    for pr in payload.get("prs", []):
        p = dict(pr)
        pstate = (safe_read_json(orch_dir / p["version"] / "pipeline-state.json") if orch_dir else None) or {}
        runner_pid = pstate.get("runner_pid")
        runner_alive = bool(isinstance(runner_pid, int) and pid_alive(runner_pid))
        status = str(pstate.get("status") or "idle")
        if status == "running" and not runner_alive:
            # Check if stage pids are still alive before calling it stopped
            stages = pstate.get("stages") or {}
            any_stage_alive = any(
                isinstance(s, dict) and isinstance(s.get("pid"), int) and pid_alive(s["pid"])
                for s in stages.values()
            )
            if not any_stage_alive:
                status = "stopped"
        p["pipeline_status"] = status
        p["pipeline_phase"] = str(pstate.get("phase") or "")
        p["pipeline_head_sha"] = str(pstate.get("head_sha") or "")
        p["pipeline_error"] = str(pstate.get("error") or "")
        p["is_new"] = (status == "idle") or (bool(p["head_sha"]) and p["pipeline_head_sha"] != p["head_sha"] and status != "running")
        annotated.append(p)
    out["prs"] = annotated
    return out


def _get_cached_github_prs(project_dir: Path, orch_dir: Path) -> dict[str, Any]:
    slug = _parse_github_slug(project_dir) if project_dir.is_dir() else None
    keys = [str(project_dir.resolve()).lower()]
    if slug:
        keys.insert(0, slug.lower())
    cached = None
    with _PR_CACHE_LOCK:
        for k in keys:
            if k in _PR_CACHE:
                cached = _PR_CACHE[k]
                break
    if cached:
        return _annotate_prs_with_pipeline_state(cached[1], orch_dir)
    return {"checked_utc": None, "repo": slug, "prs": [], "error": ""}


def _extract_version_from_text(raw: str) -> str | None:
    if not raw:
        return None
    s = raw.strip().replace("\\", "/")
    # 1. Explicit spec/impl branch pattern (handles pre-release versions like v0.2.0-rc1-impl-ARCH-001)
    m = re.match(r"^(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+?)?)-(?:spec|impl)(?:-|$)", s)
    if m:
        return m.group(1)
    # 2. Path with directory components (e.g. /orch/v0.2.0-rc1/ARCH-001.log or feat/v0.2.0-impl-ARCH-001)
    if "/" in s:
        parts = [p for p in s.split("/") if p]
        for seg in parts:
            bm = re.match(r"^(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+?)?)-(?:spec|impl)(?:-|$)", seg)
            if bm:
                return bm.group(1)
        # Check parent directory segments only (skip leaf filename like v0.2.0-ARCH-001.log)
        for seg in parts[:-1]:
            if VERSION_DIR_RE.match(seg):
                return seg
        leaf = parts[-1]
        if "." not in leaf or re.fullmatch(r"v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?", leaf) and not leaf.lower().endswith((".log", ".json", ".md", ".txt")):
            if VERSION_DIR_RE.match(leaf):
                return leaf
        m_leaf = re.match(r"^(v\d+\.\d+\.\d+)-", leaf)
        if m_leaf:
            return m_leaf.group(1)
        return None
    # 3. Bare version string (including pre-release like v0.2.0-rc1)
    if VERSION_DIR_RE.match(s) and not s.lower().endswith((".log", ".json", ".md", ".txt")):
        return s
    # 4. Fallback for arbitrary prefixed branch/filename like v0.2.0-feature
    m2 = re.match(r"^(v\d+\.\d+\.\d+)-", s)
    if m2:
        return m2.group(1)
    return None


def _meta_matches_version(meta: dict[str, Any], version: str) -> bool:
    """Return True if an active/*.json metadata object belongs to `version` (or has no version info)."""
    if not version or version == "default":
        return True
    meta_ver = str(meta.get("version") or "").strip()
    if meta_ver:
        return meta_ver == version
    br_ver = _extract_version_from_text(str(meta.get("branch") or ""))
    if br_ver:
        return br_ver == version
    log_ver = _extract_version_from_text(str(meta.get("log_file") or ""))
    if log_ver:
        return log_ver == version
    return True


def _register_launched_proc(
    orch_dir: Path,
    version: str,
    stage_id: str,
    proc: subprocess.Popen[Any],
    *,
    role: str = "",
) -> None:
    """Track an in-flight spawned pipeline/stage subprocess and reap it cleanly upon exit."""
    key = (str(orch_dir.resolve()), version, stage_id)
    try:
        pgid = os.getpgid(proc.pid)
    except OSError:
        pgid = proc.pid
    entry = {
        "pid": proc.pid,
        "pgid": pgid,
        "proc": proc,
        "stage_id": stage_id,
        "version": version,
        "role": role,
        "started_ts": time.time(),
    }
    with _LAUNCH_LOCK:
        _ACTIVE_LAUNCHES[key] = entry

    def _reap() -> None:
        try:
            proc.wait()
        except Exception:
            pass
        with _LAUNCH_LOCK:
            cur = _ACTIVE_LAUNCHES.get(key)
            if cur is entry:
                _ACTIVE_LAUNCHES.pop(key, None)
        with _CACHE_LOCK:
            _CACHE.clear()

    threading.Thread(target=_reap, daemon=True).start()


def _get_live_launched_pid(orch_dir: Path, version: str, stage_ids: list[str] | set[str]) -> int | None:
    """Return a live PID from the in-memory launch registry for any of `stage_ids`."""
    orch_key = str(orch_dir.resolve())
    with _LAUNCH_LOCK:
        for sid in stage_ids:
            entry = _ACTIVE_LAUNCHES.get((orch_key, version, sid))
            if not entry:
                continue
            proc = entry.get("proc")
            pid = entry.get("pid")
            if proc is not None and proc.poll() is not None:
                _ACTIVE_LAUNCHES.pop((orch_key, version, sid), None)
                continue
            if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                return pid
            _ACTIVE_LAUNCHES.pop((orch_key, version, sid), None)
    return None


def _terminate_launched_procs(
    orch_dir: Path,
    version: str | None = None,
    stage_ids: set[str] | None = None,
) -> list[str]:
    """Terminate matching server-tracked launched processes (covers startup window & STAGE1-GATES)."""
    orch_key = str(orch_dir.resolve())
    targets: list[tuple[tuple[str, str, str], dict[str, Any]]] = []
    with _LAUNCH_LOCK:
        for k, entry in list(_ACTIVE_LAUNCHES.items()):
            k_orch, k_ver, k_sid = k
            if k_orch != orch_key:
                continue
            if version and k_ver != version:
                continue
            if stage_ids is not None and k_sid not in stage_ids:
                continue
            targets.append((k, entry))
            _ACTIVE_LAUNCHES.pop(k, None)

    stopped: list[str] = []
    for (_, _, sid), entry in targets:
        proc = entry.get("proc")
        if proc is not None and proc.poll() is not None:
            continue
        if _terminate_pgid_or_pid(entry.get("pgid"), entry.get("pid")):
            stopped.append(sid)
    return stopped


def start_pipeline_run(
    project_dir: Path,
    orch_dir: Path,
    version: str,
    branch: str,
    pr_number: int | None,
    head_sha: str,
    overrides: dict[str, Any] | None,
    skip_architect: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Spawn detached `tools/orchestrator/pipeline.py run` for the given spec PR."""
    pipeline_script = project_dir / "tools" / "orchestrator" / "pipeline.py"
    if not pipeline_script.is_file():
        return HTTPStatus.BAD_REQUEST, {"error": f"Pipeline runner not found: {pipeline_script}"}
    if not VERSION_DIR_RE.match(version):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid version: {version}"}

    ver_dir = orch_dir / version
    ver_dir.mkdir(parents=True, exist_ok=True)
    role_defaults = get_role_defaults(project_dir)

    with _LAUNCH_LOCK:
        existing = safe_read_json(ver_dir / "pipeline-state.json") or {}
        rpid = existing.get("runner_pid")
        if existing.get("status") == "running" and isinstance(rpid, int) and pid_alive(rpid):
            return HTTPStatus.CONFLICT, {"error": f"Pipeline already running for {version} (pid={rpid})."}

        launched_pid = _get_live_launched_pid(
            orch_dir,
            version,
            ["__PIPELINE__", "PRODUCT-MANAGER", "SOFTWARE-ARCHITECT", "ORCHESTRATOR"],
        )
        if launched_pid is not None:
            return HTTPStatus.CONFLICT, {"error": f"Pipeline already running for {version} (pid={launched_pid})."}

        active_dir = orch_dir / "active"
        if active_dir.is_dir():
            for primary_sid in ("PRODUCT-MANAGER", "PM-COLD-REVIEW", "SOFTWARE-ARCHITECT", "ARCHITECT-COLD-REVIEW", "ORCHESTRATOR"):
                ameta = safe_read_json(active_dir / f"{primary_sid}.json")
                if isinstance(ameta, dict) and _meta_matches_version(ameta, version):
                    apid = ameta.get("pid")
                    if isinstance(apid, int) and apid > 0 and pid_alive(apid):
                        return HTTPStatus.CONFLICT, {
                            "error": f"Pipeline stage {primary_sid} is already running for {version} (pid={apid})."
                        }

        existing_ov = safe_read_json(ver_dir / "run-overrides.json") or {}
        existing_sources = (
            existing_ov.get("sources") if isinstance(existing_ov, dict) and isinstance(existing_ov.get("sources"), dict) else {}
        )
        merged_roles: dict[str, Any] = {}
        if isinstance(existing_ov, dict) and isinstance(existing_ov.get("roles"), dict):
            for rk, rv in existing_ov["roles"].items():
                if not isinstance(rv, dict):
                    continue
                if str(existing_sources.get(rk) or "custom").strip().lower() == "default":
                    continue
                merged_roles[rk] = dict(rv)
        if isinstance(overrides, dict):
            for rk, rv in overrides.items():
                if not isinstance(rv, dict):
                    continue
                norm_rk = PIPELINE_ROLE_ALIASES.get(str(rk).strip().lower(), rk)
                if _matches_role_default(rv, role_defaults.get(norm_rk)):
                    merged_roles.pop(norm_rk, None)
                    continue
                merged_roles[norm_rk] = dict(rv)

        ov_path = ver_dir / "ui-overrides.json"
        tmp_ov = _unique_tmp_path(ov_path)
        tmp_ov.write_text(json.dumps({"roles": merged_roles}, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_ov, ov_path)

        cmd = [
            sys.executable,
            str(pipeline_script),
            "run",
            "--repo-root",
            str(project_dir),
            "--version",
            version,
            "--branch",
            branch or f"{version}-spec",
            "--overrides-json",
            str(ov_path),
        ]
        if pr_number:
            cmd.extend(["--pr", str(pr_number)])
        if head_sha:
            cmd.extend(["--head-sha", head_sha])
        if skip_architect:
            cmd.append("--skip-architect")

        runner_log = ver_dir / "pipeline-runner.log"
        fh = runner_log.open("a", encoding="utf-8")
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(project_dir),
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                env=_remediation_pass_child_env(),
                start_new_session=True,
                close_fds=True,
            )
        finally:
            fh.close()
        _register_launched_proc(orch_dir, version, "__PIPELINE__", proc)

    try:
        wake_overseer(
            project_id=project_dir.name,
            project_dir=project_dir,
            orch_dir=orch_dir,
            version=version,
            pr_number=pr_number,
            branch=branch or f"{version}-spec",
            reason="product_manager_pr_grab",
        )
    except Exception:
        pass

    with _CACHE_LOCK:
        _CACHE.clear()
    return HTTPStatus.OK, {
        "started": True,
        "pid": proc.pid,
        "version": version,
        "branch": branch or f"{version}-spec",
        "pr_number": pr_number,
        "log_file": str(runner_log),
    }


def _matches_role_default(
    cfg: dict[str, str],
    default_cfg: dict[str, str] | None,
) -> bool:
    if not isinstance(cfg, dict) or not isinstance(default_cfg, dict) or not default_cfg:
        return False
    for field in ("provider", "model", "thinking"):
        a = str(cfg.get(field) or "").strip()
        b = str(default_cfg.get(field) or "").strip()
        if field == "thinking":
            a, b = a.lower(), b.lower()
        if a != b:
            return False
    return True


def clear_run_overrides(
    orch_dir: Path,
    version: str,
    role_keys: list[str] | set[str] | None = None,
) -> tuple[list[str], list[str]]:
    """Remove per-role overrides (or all overrides when role_keys is None) for a version.

    Cleans both run-overrides.json and ui-overrides.json, unlinking either file if empty.
    Returns (cleared_role_keys, removed_file_names).
    """
    if not version or not VERSION_DIR_RE.match(version):
        return [], []
    ver_dir = orch_dir / version
    if not ver_dir.is_dir():
        return [], []

    target_set: set[str] | None = None
    if role_keys is not None:
        target_set = set()
        for raw_k in role_keys:
            rk = PIPELINE_ROLE_ALIASES.get(str(raw_k).strip().lower())
            if rk:
                target_set.add(rk)
        if not target_set:
            return [], []

    cleared: set[str] = set()
    removed_files: list[str] = []

    for fname in ("run-overrides.json", "ui-overrides.json"):
        fp = ver_dir / fname
        if not fp.is_file():
            continue
        existing = safe_read_json(fp)
        if not isinstance(existing, dict):
            fp.unlink(missing_ok=True)
            removed_files.append(fname)
            continue
        roles_map = dict(existing.get("roles") or {}) if isinstance(existing.get("roles"), dict) else {}
        sources_map = dict(existing.get("sources") or {}) if isinstance(existing.get("sources"), dict) else {}
        if target_set is None:
            cleared.update(roles_map.keys())
            cleared.update(sources_map.keys())
            fp.unlink(missing_ok=True)
            removed_files.append(fname)
            continue

        changed = False
        for rk in list(roles_map.keys()):
            norm = PIPELINE_ROLE_ALIASES.get(str(rk).strip().lower(), rk)
            if rk in target_set or norm in target_set:
                roles_map.pop(rk, None)
                cleared.add(norm)
                changed = True
        for rk in list(sources_map.keys()):
            norm = PIPELINE_ROLE_ALIASES.get(str(rk).strip().lower(), rk)
            if rk in target_set or norm in target_set:
                sources_map.pop(rk, None)
                cleared.add(norm)
                changed = True

        if not changed:
            continue

        if not roles_map:
            fp.unlink(missing_ok=True)
            removed_files.append(fname)
        else:
            payload = dict(existing)
            payload["roles"] = roles_map
            if "sources" in existing or fname == "run-overrides.json":
                payload["sources"] = sources_map
            payload["updated_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            tmp = _unique_tmp_path(fp)
            tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, fp)

    if cleared or removed_files:
        with _CACHE_LOCK:
            _CACHE.clear()
    return sorted(cleared), removed_files


def _live_role_keys_for_version(orch_dir: Path, version: str) -> set[str]:
    """Return normalized role_keys with an active live process for this version ('*' if pipeline runner is live)."""
    live_roles: set[str] = set()
    stage_to_roles = {
        "PRODUCT-MANAGER": ("product-manager", "pm-cold-review"),
        "PM-COLD-REVIEW": ("pm-cold-review",),
        "SOFTWARE-ARCHITECT": ("software-architect", "architect-cold-review"),
        "ARCHITECT-COLD-REVIEW": ("architect-cold-review",),
        "ORCHESTRATOR": ("orchestrator",),
        "STAGE1-GATES": ("orchestrator",),
        "RELEASE-LOCK": ("orchestrator",),
        "REVIEW-DESIGN": ("designer",),
        "REVIEW-ART": ("art-reviewer",),
        "CODE-REVIEW": ("code-reviewer",),
    }
    ver_dir = orch_dir / version
    sp = safe_read_json(ver_dir / "pipeline-state.json")
    if isinstance(sp, dict):
        rpid = sp.get("runner_pid")
        if sp.get("status") == "running" and isinstance(rpid, int) and rpid > 0 and pid_alive(rpid):
            return {"*"}
        stages = sp.get("stages")
        if isinstance(stages, dict):
            for sid, st_obj in stages.items():
                if not isinstance(st_obj, dict):
                    continue
                pid = st_obj.get("pid")
                if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                    for rk in stage_to_roles.get(str(sid), ()):
                        live_roles.add(rk)
    active_dir = orch_dir / "active"
    if active_dir.is_dir():
        for af in active_dir.glob("*.json"):
            if af.name.endswith(".exit.json"):
                continue
            meta = safe_read_json(af)
            if not isinstance(meta, dict):
                continue
            if not _meta_matches_version(meta, version):
                continue
            pid = meta.get("pid")
            if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                sid = str(meta.get("ticket_id") or af.stem)
                mapped_sid = match_post_impl_stage(sid, version) or sid
                for rk in stage_to_roles.get(mapped_sid, ()):
                    live_roles.add(rk)
                rk = PIPELINE_ROLE_ALIASES.get(str(meta.get("role") or "").strip().lower())
                if rk:
                    live_roles.add(rk)
    orch_key = str(orch_dir.resolve())
    with _LAUNCH_LOCK:
        for (k_orch, k_ver, k_sid), entry in list(_ACTIVE_LAUNCHES.items()):
            if k_orch != orch_key or k_ver != version:
                continue
            pid = entry.get("pid")
            if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                if k_sid == "__PIPELINE__":
                    return {"*"}
                mapped_sid = match_post_impl_stage(k_sid, version) or k_sid
                for rk in stage_to_roles.get(mapped_sid, ()):
                    live_roles.add(rk)
                rk = PIPELINE_ROLE_ALIASES.get(str(entry.get("role") or "").strip().lower())
                if rk:
                    live_roles.add(rk)
    ov_st = safe_read_json(orch_dir / version / "overseer" / "state.json")
    if isinstance(ov_st, dict) and str(ov_st.get("status") or "").lower() in ("awake", "intervening"):
        live_roles.add("overseer")
        live_roles.add("overseer-remediator")
    return live_roles


def clear_stale_run_overrides_on_startup(projects: list[dict[str, Any]]) -> list[str]:
    """On a fresh monitor start, clear stale per-run model overrides for idle stages so pickers adhere to defaults."""
    cleaned: list[str] = []
    for proj in projects:
        if proj.get("local_cloned") is False:
            continue
        orch_raw = proj.get("orch_dir")
        if not orch_raw:
            continue
        orch_dir = Path(orch_raw)
        if not orch_dir.is_dir():
            continue
        for child in sorted(orch_dir.iterdir()):
            if not child.is_dir() or not VERSION_DIR_RE.match(child.name):
                continue
            ov_files = [child / "run-overrides.json", child / "ui-overrides.json"]
            if not any(f.is_file() for f in ov_files):
                continue
            live_roles = _live_role_keys_for_version(orch_dir, child.name)
            if "*" in live_roles:
                continue
            if not live_roles:
                cleared, removed = clear_run_overrides(orch_dir, child.name, role_keys=None)
                if cleared or removed:
                    cleaned.append(f"{proj.get('id', orch_dir.name)}/{child.name}")
            else:
                existing_keys: set[str] = set()
                for fp in ov_files:
                    d = safe_read_json(fp)
                    if isinstance(d, dict) and isinstance(d.get("roles"), dict):
                        existing_keys.update(d["roles"].keys())
                stale_keys = [
                    k for k in existing_keys
                    if PIPELINE_ROLE_ALIASES.get(str(k).strip().lower(), k) not in live_roles
                ]
                if stale_keys:
                    cleared, removed = clear_run_overrides(orch_dir, child.name, role_keys=stale_keys)
                    if cleared or removed:
                        cleaned.append(f"{proj.get('id', orch_dir.name)}/{child.name}")
    return cleaned


def save_run_overrides(
    orch_dir: Path,
    version: str,
    roles_updates: dict[str, Any],
    role_defaults: dict[str, dict[str, str]] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Persist per-role model overrides to Saved/Logs/orchestrator/<version>/run-overrides.json."""
    if not version or not VERSION_DIR_RE.match(version):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid version: {version}"}
    if not isinstance(roles_updates, dict) or not roles_updates:
        return HTTPStatus.BAD_REQUEST, {"error": "Expected non-empty roles object"}

    ver_dir = orch_dir / version
    ver_dir.mkdir(parents=True, exist_ok=True)
    ov_path = ver_dir / "run-overrides.json"
    existing = safe_read_json(ov_path) or {}
    roles_map: dict[str, dict[str, str]] = dict(existing.get("roles") or {}) if isinstance(existing, dict) else {}
    sources_map: dict[str, str] = dict(existing.get("sources") or {}) if isinstance(existing, dict) else {}

    updated_keys: list[str] = []
    cleared_keys: list[str] = []
    for raw_k, raw_v in roles_updates.items():
        rk = PIPELINE_ROLE_ALIASES.get(str(raw_k).strip().lower())
        if not rk or not isinstance(raw_v, dict):
            continue
        cur = dict(roles_map.get(rk) or (role_defaults.get(rk) if isinstance(role_defaults, dict) else None) or {})
        for field in ("provider", "model", "thinking"):
            val = str(raw_v.get(field) or "").strip()
            if val:
                if field == "thinking" and val.lower() not in VALID_THINKING_LEVELS:
                    continue
                cur[field] = val.lower() if field == "thinking" else val
        if cur:
            if isinstance(role_defaults, dict) and _matches_role_default(cur, role_defaults.get(rk)):
                roles_map.pop(rk, None)
                sources_map.pop(rk, None)
                cleared_keys.append(rk)
                updated_keys.append(rk)
            else:
                roles_map[rk] = cur
                sources_map[rk] = "custom"
                updated_keys.append(rk)

    if not updated_keys:
        return HTTPStatus.BAD_REQUEST, {"error": "No valid role overrides supplied"}

    if not roles_map:
        ov_path.unlink(missing_ok=True)
    else:
        payload = {
            "version": version,
            "updated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "roles": roles_map,
            "sources": sources_map,
        }
        tmp = _unique_tmp_path(ov_path)
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, ov_path)

    with _CACHE_LOCK:
        _CACHE.clear()
    return HTTPStatus.OK, {
        "saved": True,
        "version": version,
        "updated": updated_keys,
        "cleared": cleared_keys,
        "roles": roles_map,
        "sources": sources_map,
    }


def _terminate_pgid_or_pid(pgid: Any, pid: Any) -> bool:
    """Terminate a child process group (SIGTERM -> brief wait -> SIGKILL)."""
    pgid_i = pgid if isinstance(pgid, int) and pgid > 0 else None
    pid_i = pid if isinstance(pid, int) and pid > 0 else None
    if pgid_i is None and pid_i is None:
        return False
    my_pid = os.getpid()
    if pid_i == my_pid or pgid_i == os.getpgid(my_pid):
        return False

    sent = False
    for sig in (signal.SIGTERM, signal.SIGKILL):
        alive_now = False
        if pgid_i is not None:
            try:
                os.killpg(pgid_i, sig)
                sent = True
                alive_now = True
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if pid_i is not None and pid_alive(pid_i):
            try:
                os.kill(pid_i, sig)
                sent = True
                alive_now = True
            except (ProcessLookupError, PermissionError, OSError):
                pass
        if not alive_now or sig == signal.SIGKILL:
            break
        for _ in range(10):
            if pid_i is not None and not pid_alive(pid_i):
                break
            time.sleep(0.15)
    return sent


def _terminate_active_files(
    orch_dir: Path,
    stage_ids: set[str] | None = None,
    version: str | None = None,
) -> list[str]:
    """Ensure active/<tid>.json processes are terminated and replaced with .exit.json markers."""
    active_dir = orch_dir / "active"
    stopped_ids: list[str] = []
    if not active_dir.is_dir():
        return stopped_ids
    done_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for mf in sorted(active_dir.glob("*.json")):
        if mf.name.endswith(".exit.json"):
            continue
        meta = safe_read_json(mf)
        if not isinstance(meta, dict):
            continue
        tid = str(meta.get("ticket_id") or mf.stem)
        if stage_ids is not None and tid not in stage_ids and mf.stem not in stage_ids:
            continue
        if version and not _meta_matches_version(meta, version):
            continue
        _terminate_pgid_or_pid(meta.get("pgid"), meta.get("pid"))
        log_file = str(meta.get("log_file") or "")
        if log_file and Path(log_file).is_file():
            try:
                with Path(log_file).open("a", encoding="utf-8") as fh:
                    fh.write(f"\n=== ORCHESTRATOR CHILD EXIT code=-15 utc={done_utc} ===\n")
            except OSError:
                pass
        exit_path = active_dir / f"{tid}.exit.json"
        try:
            tmp = _unique_tmp_path(exit_path)
            tmp.write_text(
                json.dumps(
                    {
                        "run_id": str(meta.get("run_id") or tid),
                        "exit_code": -15,
                        "completed_utc": done_utc,
                        "log_file": log_file,
                        "stopped_by_user": True,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, exit_path)
            mf.unlink(missing_ok=True)
        except OSError:
            pass
        stopped_ids.append(tid)
    return stopped_ids


def _stage_reset_id_set(stage_id: str, version: str) -> list[str]:
    ids = [stage_id]
    if stage_id == "PRODUCT-MANAGER":
        ids.append("PM-COLD-REVIEW")
    elif stage_id == "SOFTWARE-ARCHITECT":
        ids.append("ARCHITECT-COLD-REVIEW")
    elif stage_id == "REVIEW-DESIGN":
        ids.extend([f"DESIGN-REVIEW-{version}", f"REVIEW-DESIGN-{version}", "DESIGN-REVIEW"])
    elif stage_id == "REVIEW-ART":
        ids.extend([f"ART-REVIEW-{version}", f"REVIEW-ART-{version}", "ART-REVIEW"])
    elif stage_id == "CODE-REVIEW":
        ids.append(f"CODE-REVIEW-{version}")
    elif stage_id == "STAGE1-GATES":
        ids.extend([f"QUALITY-GATES-{version}", f"STAGE1-GATES-{version}", "QUALITY-GATES"])
    elif stage_id == "RELEASE-LOCK":
        ids.extend([f"RELEASE-LOCK-{version}", f"RELEASE-GATE-{version}", "RELEASE-GATE"])
    return ids


def _terminate_pid_tree(pid: int) -> bool:
    """Terminate a process and its process group (when isolated from this server's PGID)."""
    if pid <= 0:
        return False
    pgid: int | None = None
    try:
        cand_pgid = os.getpgid(pid)
        if cand_pgid > 0 and cand_pgid != os.getpgid(os.getpid()):
            pgid = cand_pgid
    except OSError:
        pgid = None
    return _terminate_pgid_or_pid(pgid, pid)


def _parse_pipeline_cli_tokens(cmd: str) -> tuple[str, dict[str, str], str] | None:
    """Parse a `pipeline.py` command line into `(subcommand, flags_map, script_token)` using exact tokens."""
    if "pipeline.py" not in cmd:
        return None
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        tokens = cmd.split()
    script_idx = -1
    for i, tok in enumerate(tokens):
        if tok == "pipeline.py" or tok.endswith("/pipeline.py") or tok.endswith("\\pipeline.py"):
            script_idx = i
            break
    if script_idx < 0 or script_idx + 1 >= len(tokens):
        return None
    subcmd = tokens[script_idx + 1]
    flags: dict[str, str] = {}
    i = script_idx + 2
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("--"):
            if "=" in tok:
                k, v = tok.split("=", 1)
                flags[k] = v
            elif i + 1 < len(tokens) and not tokens[i + 1].startswith("--"):
                flags[tok] = tokens[i + 1]
                i += 1
            else:
                flags[tok] = "1"
        i += 1
    return subcmd, flags, tokens[script_idx]


def _is_runner_moved_past_stage(
    pipeline_state: dict[str, Any] | None,
    stage_id: str,
    pid: int | None,
) -> bool:
    """Return True when `pid` is the pipeline runner recorded in `pipeline_state` and `stage_id` is already terminal.

    `pipeline.py stage-start --stage <STAGE>` (and `pipeline.py run`) stays alive in the same runner
    process when handing off to downstream stages (e.g. SOFTWARE-ARCHITECT -> ORCHESTRATOR). Checking
    `runner_pid == pid` avoids marking a completed/skipped/failed stage as running while preserving
    the startup window when a brand-new runner PID is spawned to re-run that stage.
    """
    if not isinstance(pipeline_state, dict) or not isinstance(pid, int) or pid <= 0:
        return False
    if stage_id not in ("PRODUCT-MANAGER", "SOFTWARE-ARCHITECT", "ORCHESTRATOR", "RELEASE-LOCK"):
        return False
    runner_pid = pipeline_state.get("runner_pid")
    if not isinstance(runner_pid, int) or runner_pid != pid:
        return False
    stages = pipeline_state.get("stages") or {}
    st_obj = stages.get(stage_id)
    if not isinstance(st_obj, dict):
        return False
    return str(st_obj.get("status") or "") in ("completed", "skipped", "failed")


def _find_live_ps_stage_pid(
    project_dir: Path | None,
    version: str,
    stage_id: str,
    live_procs: list[dict[str, Any]] | None = None,
    pipeline_state: dict[str, Any] | None = None,
) -> int | None:
    """Detect a running `pipeline.py stage-start` / `pipeline.py run` process matching exact `(project, version, stage_id)`."""
    if not version:
        return None
    procs = live_procs if live_procs is not None else get_live_processes(project_dir.name if project_dir else "")
    if not procs:
        return None
    repo_resolved = str(project_dir.resolve()) if project_dir is not None else ""
    repo_raw = str(project_dir) if project_dir is not None else ""
    stage_aliases = set(_stage_reset_id_set(stage_id, version))
    pm_terminal = False
    if stage_id == "PRODUCT-MANAGER" and isinstance(pipeline_state, dict):
        pm_st = str(((pipeline_state.get("stages") or {}).get("PRODUCT-MANAGER") or {}).get("status") or "")
        pm_terminal = pm_st in ("completed", "skipped", "failed")

    for p in procs:
        cmd = str(p.get("_full_cmd") or p.get("cmd") or "")
        parsed = _parse_pipeline_cli_tokens(cmd)
        if parsed is None:
            continue
        subcmd, flags, script_tok = parsed
        if subcmd not in ("stage-start", "run"):
            continue
        if flags.get("--version") != version:
            continue
        if repo_raw:
            flag_root = flags.get("--repo-root") or ""
            matched_repo = False
            if flag_root:
                try:
                    matched_repo = (flag_root == repo_raw) or (str(Path(flag_root).resolve()) == repo_resolved)
                except OSError:
                    matched_repo = flag_root == repo_raw
            else:
                try:
                    script_p = Path(script_tok).resolve()
                    matched_repo = str(script_p).startswith(repo_resolved + os.sep)
                except OSError:
                    matched_repo = False
            if not matched_repo:
                continue

        is_match = False
        if subcmd == "stage-start":
            is_match = flags.get("--stage") in stage_aliases
        elif subcmd == "run" and stage_id == "PRODUCT-MANAGER" and not pm_terminal:
            if "--skip-pm" not in flags and "--skip-architect" not in flags:
                is_match = True
        if is_match:
            pid = p.get("pid")
            if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                if _is_runner_moved_past_stage(pipeline_state, stage_id, pid):
                    continue
                return pid
    return None


def _find_live_stage_pid(
    orch_dir: Path,
    version: str,
    stage_id: str,
    project_dir: Path | None = None,
    check_ps: bool = False,
) -> int | None:
    """Return a live PID if `stage_id` (or its mapped alias / nested cold review / active runner) is already running."""
    check_ids = _stage_reset_id_set(stage_id, version)

    launch_check_ids = list(check_ids)
    if stage_id in ("PRODUCT-MANAGER", "SOFTWARE-ARCHITECT", "ORCHESTRATOR", "RELEASE-LOCK"):
        launch_check_ids.append("__PIPELINE__")
    if stage_id == "RELEASE-LOCK":
        launch_check_ids.append("ORCHESTRATOR")
    elif stage_id == "ORCHESTRATOR":
        launch_check_ids.append("RELEASE-LOCK")

    launched_pid = _get_live_launched_pid(orch_dir, version, launch_check_ids)
    if launched_pid is not None:
        return launched_pid

    active_dir = orch_dir / "active"
    if active_dir.is_dir():
        active_check_ids = list(check_ids)
        if stage_id == "RELEASE-LOCK" and "ORCHESTRATOR" not in active_check_ids:
            active_check_ids.append("ORCHESTRATOR")
        for sid in active_check_ids:
            meta = safe_read_json(active_dir / f"{sid}.json")
            if isinstance(meta, dict) and _meta_matches_version(meta, version):
                pid = meta.get("pid")
                if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                    return pid

    pstate = safe_read_json(orch_dir / version / "pipeline-state.json")
    if isinstance(pstate, dict):
        stages = pstate.get("stages") or {}
        state_check_ids = list(check_ids)
        if stage_id == "RELEASE-LOCK" and "ORCHESTRATOR" not in state_check_ids:
            state_check_ids.append("ORCHESTRATOR")
        for sid in state_check_ids:
            st_obj = stages.get(sid)
            if isinstance(st_obj, dict) and st_obj.get("status") == "running":
                pid = st_obj.get("pid")
                if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                    return pid
        if pstate.get("status") == "running" and stage_id in ("PRODUCT-MANAGER", "SOFTWARE-ARCHITECT", "ORCHESTRATOR", "RELEASE-LOCK"):
            rpid = pstate.get("runner_pid")
            if isinstance(rpid, int) and rpid > 0 and pid_alive(rpid):
                return rpid

    if check_ps:
        ps_pid = _find_live_ps_stage_pid(project_dir, version, stage_id, pipeline_state=pstate if isinstance(pstate, dict) else None)
        if ps_pid is not None:
            return ps_pid
    return None


def _role_keys_for_stage(
    project_dir: Path,
    orch_dir: Path,
    version: str,
    stage_id: str,
    role: str = "",
) -> list[str]:
    """Resolve the role override key(s) associated with a stage (including nested cold-review stages)."""
    stage_map = {
        "PRODUCT-MANAGER": ["product-manager", "pm-cold-review"],
        "PM-COLD-REVIEW": ["pm-cold-review"],
        "SOFTWARE-ARCHITECT": ["software-architect", "architect-cold-review"],
        "ARCHITECT-COLD-REVIEW": ["architect-cold-review"],
        "ORCHESTRATOR": ["orchestrator"],
        "STAGE1-GATES": ["orchestrator"],
        "RELEASE-LOCK": ["orchestrator"],
        "REVIEW-DESIGN": ["designer"],
        "REVIEW-ART": ["art-reviewer"],
        "CODE-REVIEW": ["code-reviewer"],
    }
    keys: list[str] = list(stage_map.get(stage_id, []))
    if role:
        rk = PIPELINE_ROLE_ALIASES.get(str(role).strip().lower())
        if rk and rk not in keys:
            keys.append(rk)
    if not keys and project_dir.is_dir():
        # Fall back to technical spec ticket owner lookup for execution tickets when role wasn't explicitly passed
        try:
            wts = get_worktrees(project_dir) if is_git_repo(project_dir) else []
            _, spec_text = read_tech_spec_text(project_dir, wts, version)
            spec_tickets, _ = parse_tech_spec(spec_text)
            for t in spec_tickets:
                if t.get("id") == stage_id:
                    rk = PIPELINE_ROLE_ALIASES.get(str(t.get("owner") or "").strip().lower())
                    if rk:
                        keys.append(rk)
                    break
        except Exception:
            pass
    return keys


def _reset_stage_fallback(
    project_dir: Path,
    orch_dir: Path,
    version: str,
    stage_id: str,
    role: str = "",
) -> dict[str, Any]:
    """Server-side fallback to reset a stage/ticket to pre-run state even on older repo branches."""
    ids = _stage_reset_id_set(stage_id, version)
    id_set = set(ids)
    removed_files: list[str] = []
    removed_worktrees: list[str] = []
    cleared_overrides: list[str] = []

    # 1. Stop active processes & remove version-matching active/<id>.json + active/<id>.exit.json
    launch_kill_ids = set(id_set)
    if stage_id in ("PRODUCT-MANAGER", "SOFTWARE-ARCHITECT", "ORCHESTRATOR", "RELEASE-LOCK"):
        launch_kill_ids.add("__PIPELINE__")
    if stage_id == "RELEASE-LOCK":
        launch_kill_ids.add("ORCHESTRATOR")
    _terminate_launched_procs(orch_dir, version=version, stage_ids=launch_kill_ids)
    _terminate_active_files(orch_dir, stage_ids=id_set, version=version)
    ps_pid = _find_live_ps_stage_pid(project_dir, version, stage_id)
    if ps_pid is not None:
        _terminate_pid_tree(ps_pid)
    active_dir = orch_dir / "active"
    if active_dir.is_dir():
        for sid in ids:
            for fname in (f"{sid}.json", f"{sid}.exit.json"):
                fp = active_dir / fname
                if not fp.is_file():
                    continue
                fmeta = safe_read_json(fp)
                if isinstance(fmeta, dict) and not _meta_matches_version(fmeta, version):
                    continue
                fp.unlink(missing_ok=True)
                removed_files.append(f"active/{fname}")

    # 2. Reset pipeline-state.json entry if present
    ver_dir = orch_dir / version
    sp = ver_dir / "pipeline-state.json"
    if sp.is_file():
        state = safe_read_json(sp)
        if isinstance(state, dict) and isinstance(state.get("stages"), dict):
            stages = state["stages"]
            stage_was_running = any(
                isinstance(stages.get(sid), dict) and stages[sid].get("status") == "running" for sid in ids
            )
            mutated_state = False
            for sid in ids:
                st_obj = stages.get(sid)
                if isinstance(st_obj, dict):
                    mutated_state = True
                    _terminate_pgid_or_pid(st_obj.get("pgid"), st_obj.get("pid"))
                    st_obj["status"] = "pending"
                    st_obj["pid"] = None
                    st_obj["pgid"] = None
                    st_obj["log_file"] = ""
                    st_obj["exit_code"] = None
                    if "handoff_note" in st_obj:
                        st_obj["handoff_note"] = ""
                    if "run_id" in st_obj:
                        st_obj["run_id"] = ""
            if mutated_state or stage_id in ("PRODUCT-MANAGER", "SOFTWARE-ARCHITECT", "ORCHESTRATOR", "RELEASE-LOCK"):
                rpid = state.get("runner_pid")
                if stage_was_running and isinstance(rpid, int) and rpid > 0 and pid_alive(rpid):
                    _terminate_pid_tree(rpid)
                any_progressed = any(
                    isinstance(v, dict) and v.get("status") not in ("pending", "skipped", "", None)
                    for v in stages.values()
                )
                if not any_progressed:
                    sp.unlink(missing_ok=True)
                    removed_files.append(sp.name)
                else:
                    if state.get("status") in ("failed", "stopped") or stage_was_running:
                        state["status"] = "completed"
                        state["error"] = ""
                    state["updated_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    tmp = _unique_tmp_path(sp)
                    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
                    os.replace(tmp, sp)

    # 3. Remove stage logs, prompts, briefs
    if ver_dir.is_dir():
        for sid in ids:
            for pat in (f"{sid}-*.log", f"{sid}.log", f"stage-action-{sid}.log"):
                for fp in ver_dir.glob(pat):
                    if fp.is_file():
                        fp.unlink(missing_ok=True)
                        removed_files.append(fp.name)
            prompts_dir = ver_dir / "prompts"
            if prompts_dir.is_dir():
                for fp in prompts_dir.glob(f"{sid}-*"):
                    if fp.is_file():
                        fp.unlink(missing_ok=True)
                        removed_files.append(f"prompts/{fp.name}")
            briefs_dir = ver_dir / "briefs"
            if briefs_dir.is_dir():
                for fp in briefs_dir.glob(f"{sid}.*"):
                    if fp.is_file():
                        fp.unlink(missing_ok=True)
                        removed_files.append(f"briefs/{fp.name}")

    # 4. Clean up isolated ticket/spec/review worktrees & unmerged stage branches
    if is_git_repo(project_dir):
        if stage_id in ("PRODUCT-MANAGER", "SOFTWARE-ARCHITECT"):
            other = "SOFTWARE-ARCHITECT" if stage_id == "PRODUCT-MANAGER" else "PRODUCT-MANAGER"
            if _find_live_stage_pid(orch_dir, version, other) is None:
                spec_wt = (project_dir.parent / f"twom-{version}-spec").resolve()
                if spec_wt.exists() and spec_wt != project_dir.resolve():
                    run_cmd(["git", "-C", str(project_dir), "worktree", "remove", "--force", str(spec_wt)], timeout=30.0)
                    if spec_wt.exists():
                        shutil.rmtree(spec_wt, ignore_errors=True)
                    run_cmd(["git", "-C", str(project_dir), "worktree", "prune"], timeout=15.0)
                    removed_worktrees.append(str(spec_wt))
        elif stage_id not in ("ORCHESTRATOR", "RELEASE-LOCK"):
            branch_names = {f"{version}-impl-{sid}" for sid in ids}
            if stage_id == "CODE-REVIEW":
                branch_names.add(f"{version}-impl-code-review")
            protected_branches = {"main", "master", f"{version}-spec", f"{version}-impl"}
            all_wts = get_worktrees(project_dir)
            wt_branch_by_path: dict[Path, str] = {}
            for wt in all_wts:
                if wt.get("path"):
                    wt_branch_by_path[Path(wt["path"]).resolve()] = str(wt.get("branch") or "")
            wt_cands: list[Path] = []
            for sid in ids:
                cand = (project_dir.parent / f"twom-{sid}").resolve()
                if cand == project_dir.resolve() or cand in wt_cands:
                    continue
                # Guard: never delete an unversioned worktree currently checked out on another version's branch
                cand_br = wt_branch_by_path.get(cand, "")
                cand_ver = _extract_version_from_text(cand_br) if cand_br else None
                if cand_ver and cand_ver != version:
                    continue
                wt_cands.append(cand)
            for wp, wbr in wt_branch_by_path.items():
                if wbr in branch_names and wp != project_dir.resolve() and wp not in wt_cands:
                    wt_cands.append(wp)
            for wp in wt_cands:
                if wp.exists() and wp != project_dir.resolve():
                    run_cmd(["git", "-C", str(project_dir), "worktree", "remove", "--force", str(wp)], timeout=30.0)
                    if wp.exists():
                        shutil.rmtree(wp, ignore_errors=True)
                    removed_worktrees.append(str(wp))
            run_cmd(["git", "-C", str(project_dir), "worktree", "prune"], timeout=15.0)
            for bname in sorted(branch_names):
                if bname not in protected_branches:
                    run_cmd(["git", "-C", str(project_dir), "branch", "-D", bname], timeout=15.0)

    # 5. Clear any per-run model overrides for this stage (and nested cold-review stage) back to defaults
    role_keys = _role_keys_for_stage(project_dir, orch_dir, version, stage_id, role=role)
    if role_keys:
        ov_cleared, ov_removed = clear_run_overrides(orch_dir, version, role_keys=role_keys)
        cleared_overrides.extend(ov_cleared)
        removed_files.extend(ov_removed)

    return {
        "reset": True,
        "version": version,
        "stage": stage_id,
        "removed_files": removed_files,
        "removed_worktrees": removed_worktrees,
        "cleared_overrides": sorted(set(cleared_overrides)),
    }


def run_stage_action(
    project_dir: Path,
    orch_dir: Path,
    version: str,
    stage_id: str,
    action: str,
    branch: str = "",
    pr_number: int | None = None,
    role: str = "",
    provider: str = "",
    model: str = "",
    thinking: str = "",
) -> tuple[int, dict[str, Any]]:
    """Execute Start, Stop, or Resume for an individual pipeline stage."""
    pipeline_script = project_dir / "tools" / "orchestrator" / "pipeline.py"
    if not pipeline_script.is_file():
        return HTTPStatus.BAD_REQUEST, {"error": f"Pipeline runner not found: {pipeline_script}"}
    if not version or not VERSION_DIR_RE.match(version):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid version: {version}"}
    if action not in ("start", "stop", "resume", "reset"):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid stage action: {action}"}
    if not stage_id or not re.fullmatch(r"[A-Za-z0-9._-]+", stage_id):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid stage_id: {stage_id}"}

    if action == "reset":
        reset_key = (str(orch_dir.resolve()), version, stage_id)
        with _LAUNCH_LOCK:
            _RESETTING_STAGES.add(reset_key)
        try:
            proc: subprocess.CompletedProcess[str] | None = None
            try:
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(pipeline_script),
                        "stage-reset",
                        "--repo-root",
                        str(project_dir),
                        "--version",
                        version,
                        "--stage",
                        stage_id,
                    ],
                    cwd=str(project_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=90,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                proc = None
            data: dict[str, Any] = {}
            if proc is not None and proc.returncode == 0:
                try:
                    parsed = json.loads(proc.stdout)
                    if isinstance(parsed, dict):
                        data = parsed
                except json.JSONDecodeError:
                    pass
            # Always run server-side fallback sweep to guarantee clean reset even on older branches
            fb = _reset_stage_fallback(project_dir, orch_dir, version, stage_id, role=role)
            if not data:
                data = fb
            else:
                data["removed_files"] = sorted(set((data.get("removed_files") or []) + (fb.get("removed_files") or [])))
                data["removed_worktrees"] = sorted(set((data.get("removed_worktrees") or []) + (fb.get("removed_worktrees") or [])))
                data["cleared_overrides"] = sorted(set((data.get("cleared_overrides") or []) + (fb.get("cleared_overrides") or [])))
            data["reset"] = True
            data["action"] = "reset"
            with _CACHE_LOCK:
                _CACHE.clear()
            if stage_id in PRIMARY_AUTO_START_STAGES and stage_id != "PRODUCT-MANAGER":
                sup_tok = _capture_handoff_upstream_token(project_dir, orch_dir, version, stage_id)
                if sup_tok is not None:
                    with _AUTO_START_LOCK:
                        _AUTO_START_STATE.setdefault("reset_suppressed", {})[reset_key] = sup_tok
            return HTTPStatus.OK, data
        finally:
            with _LAUNCH_LOCK:
                _RESETTING_STAGES.discard(reset_key)

    if action == "stop":
        proc = None
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    str(pipeline_script),
                    "stage-stop",
                    "--repo-root",
                    str(project_dir),
                    "--version",
                    version,
                    "--stage",
                    stage_id,
                ],
                cwd=str(project_dir),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired:
            proc = None
        # Safety net runs even if pipeline.py stage-stop failed (older branch / startup window / STAGE1-GATES)
        cleanup_ids = set(_stage_reset_id_set(stage_id, version))
        if stage_id in ("PRODUCT-MANAGER", "SOFTWARE-ARCHITECT", "ORCHESTRATOR", "RELEASE-LOCK"):
            cleanup_ids.add("__PIPELINE__")
        if stage_id == "RELEASE-LOCK":
            cleanup_ids.add("ORCHESTRATOR")
        launched_stopped = _terminate_launched_procs(orch_dir, version=version, stage_ids=cleanup_ids)
        extra_stopped = _terminate_active_files(orch_dir, stage_ids=cleanup_ids, version=version)
        ps_pid = _find_live_ps_stage_pid(project_dir, version, stage_id)
        if ps_pid is not None and _terminate_pid_tree(ps_pid):
            launched_stopped.append(stage_id)
        with _CACHE_LOCK:
            _CACHE.clear()
        if (proc is None or proc.returncode != 0) and not extra_stopped and not launched_stopped:
            err_msg = (
                "Stage stop timed out"
                if proc is None
                else (proc.stderr.strip() or proc.stdout.strip() or "Stage stop failed")
            )
            return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": err_msg}
        try:
            data = json.loads(proc.stdout) if proc is not None else {}
            if not isinstance(data, dict) or not data:
                data = {"stopped": True, "version": version, "stage": stage_id}
        except json.JSONDecodeError:
            data = {"stopped": True, "version": version, "stage": stage_id}
        if extra_stopped or launched_stopped:
            data["stopped"] = True
            if extra_stopped:
                data["cleaned_active"] = extra_stopped
            if launched_stopped:
                data["stopped_launched"] = sorted(set(launched_stopped))
        data["action"] = "stop"
        return HTTPStatus.OK, data

    # action in ("start", "resume"): perform potentially slow `ps` probe outside _LAUNCH_LOCK,
    # then perform atomic fast check-and-spawn under _LAUNCH_LOCK.
    role_defaults = get_role_defaults(project_dir)
    norm_role = PIPELINE_ROLE_ALIASES.get(role.strip().lower()) if role else None
    req_cfg = {
        k: (v.lower() if k == "thinking" else v)
        for k, v in (("provider", provider), ("model", model), ("thinking", thinking))
        if v
    }
    matches_default = bool(norm_role and req_cfg and _matches_role_default(req_cfg, role_defaults.get(norm_role)))

    ps_pstate = safe_read_json(orch_dir / version / "pipeline-state.json")
    ps_live_pid = _find_live_ps_stage_pid(
        project_dir,
        version,
        stage_id,
        pipeline_state=ps_pstate if isinstance(ps_pstate, dict) else None,
    )
    if ps_live_pid is not None:
        return HTTPStatus.CONFLICT, {
            "error": f"Stage {stage_id} is already running (PID {ps_live_pid}). Stop it first before starting again.",
            "already_running": True,
            "pid": ps_live_pid,
            "stage": stage_id,
            "version": version,
        }

    with _LAUNCH_LOCK:
        live_pid = _find_live_stage_pid(orch_dir, version, stage_id, project_dir=project_dir, check_ps=False)
        if live_pid is not None:
            return HTTPStatus.CONFLICT, {
                "error": f"Stage {stage_id} is already running (PID {live_pid}). Stop it first before starting again.",
                "already_running": True,
                "pid": live_pid,
                "stage": stage_id,
                "version": version,
            }

        # Only persist/forward model overrides when they actually differ from the role's current default
        if role and req_cfg:
            if not matches_default:
                save_run_overrides(
                    orch_dir,
                    version,
                    {role: {"provider": provider, "model": model, "thinking": thinking}},
                    role_defaults=role_defaults,
                )

        ver_dir = orch_dir / version
        ver_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable,
            str(pipeline_script),
            "stage-start",
            "--repo-root",
            str(project_dir),
            "--version",
            version,
            "--stage",
            stage_id,
            "--mode",
            action,
        ]
        if branch:
            cmd.extend(["--branch", branch])
        if pr_number:
            cmd.extend(["--pr", str(pr_number)])
        if role:
            cmd.extend(["--role", role])
        if not matches_default:
            if provider:
                cmd.extend(["--provider", provider])
            if model:
                cmd.extend(["--model", model])
            if thinking:
                cmd.extend(["--thinking", thinking])

        runner_log = ver_dir / f"stage-action-{stage_id}.log"
        fh = runner_log.open("a", encoding="utf-8")
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(project_dir),
                stdin=subprocess.DEVNULL,
                stdout=fh,
                stderr=subprocess.STDOUT,
                env=_remediation_pass_child_env(stage_id),
                start_new_session=True,
                close_fds=True,
            )
        finally:
            fh.close()
        _register_launched_proc(orch_dir, version, stage_id, proc, role=role)
    if stage_id == "PRODUCT-MANAGER" and action in ("start", "resume"):
        try:
            wake_overseer(
                project_id=project_dir.name,
                project_dir=project_dir,
                orch_dir=orch_dir,
                version=version,
                pr_number=pr_number,
                branch=branch or f"{version}-spec",
                reason="product_manager_stage_start",
            )
        except Exception:
            pass
    with _CACHE_LOCK:
        _CACHE.clear()
    return HTTPStatus.OK, {
        "ok": True,
        "action": action,
        "version": version,
        "stage": stage_id,
        "pid": proc.pid,
        "log_file": str(runner_log),
    }


SHARED_IMAGE_EXTS: set[str] = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".bmp", ".svg"}
SHARED_FILE_MIMES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".zip": "application/zip",
}
SHARED_SANDBOX_CSP_EXTS: set[str] = {".svg", ".html", ".htm", ".xml"}


def shared_files_dir() -> Path:
    """Return the shared drop-in folder where AI agents save files (images, PDFs, docs, etc.) for remote access."""
    explicit = os.environ.get("WORKFLOW_FILES_DIR", "").strip() or os.environ.get("WORKFLOW_IMAGES_DIR", "").strip()
    target = Path(explicit).expanduser() if explicit else (Path.home() / "agent-files")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return target


def _classify_shared_file_kind(ext: str) -> str:
    e = ext.lower()
    if e in SHARED_IMAGE_EXTS:
        return "image"
    if e == ".pdf":
        return "pdf"
    if e in (".mp4", ".webm", ".mov", ".mkv", ".avi"):
        return "video"
    if e in (".mp3", ".wav", ".ogg", ".flac", ".m4a"):
        return "audio"
    if e in (".zip", ".tar", ".gz", ".tgz", ".7z", ".rar"):
        return "archive"
    if e in (".md", ".txt", ".log", ".json", ".yaml", ".yml", ".csv", ".tsv", ".html", ".htm", ".py", ".js", ".ts", ".cpp", ".h"):
        return "text"
    return "file"


def resolve_shared_file_path(rel_path: str) -> Path | None:
    """Safely resolve a relative file path inside shared_files_dir(), blocking traversal & hidden dotfiles."""
    clean = str(rel_path or "").replace("\\", "/").lstrip("/")
    if not clean or "\x00" in clean:
        return None
    parts = [p for p in clean.split("/") if p]
    if not parts or any(p in (".", "..") or p.startswith(".") for p in parts):
        return None
    root = shared_files_dir().resolve()
    try:
        candidate = (root / "/".join(parts)).resolve()
        candidate.relative_to(root)
    except (OSError, ValueError):
        return None
    if not candidate.is_file():
        return None
    return candidate


def list_shared_files() -> dict[str, Any]:
    """List all shared AI files recursively (newest first) with direct /files/<rel_path> URLs."""
    root = shared_files_dir().resolve()
    items: list[dict[str, Any]] = []
    if root.is_dir():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in sorted(dirnames) if not d.startswith(".")]
            base = Path(dirpath)
            for fname in filenames:
                if fname.startswith("."):
                    continue
                fpath = base / fname
                try:
                    resolved = fpath.resolve()
                    rel = resolved.relative_to(root).as_posix()
                    st = resolved.stat()
                except (OSError, ValueError):
                    continue
                if not resolved.is_file():
                    continue
                folder = str(Path(rel).parent.as_posix())
                if folder == ".":
                    folder = ""
                ext = fpath.suffix.lower()
                kind = _classify_shared_file_kind(ext)
                items.append({
                    "name": fname,
                    "rel_path": rel,
                    "folder": folder,
                    "ext": ext.lstrip("."),
                    "kind": kind,
                    "is_image": kind == "image",
                    "url": "/files/" + "/".join(quote(seg, safe="") for seg in rel.split("/")),
                    "size_bytes": int(st.st_size),
                    "mtime": float(st.st_mtime),
                    "mtime_utc": datetime.datetime.fromtimestamp(st.st_mtime, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                })
    items.sort(key=lambda x: (-x["mtime"], x["rel_path"].lower()))
    return {
        "dir": str(root),
        "count": len(items),
        "files": items,
        "images": [i for i in items if i["is_image"]],
    }


def delete_shared_file(rel_path: str) -> tuple[int, dict[str, Any]]:
    """Delete one file inside shared_files_dir() and return the refreshed listing."""
    target = resolve_shared_file_path(rel_path)
    if target is None:
        return HTTPStatus.NOT_FOUND, {"error": "File not found"}
    try:
        target.unlink()
    except OSError as exc:
        return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Failed to delete file: {exc}"}
    listing = list_shared_files()
    listing["ok"] = True
    listing["deleted"] = rel_path
    return HTTPStatus.OK, listing


# Backwards-compatible aliases
shared_images_dir = shared_files_dir
resolve_shared_image_path = resolve_shared_file_path
list_shared_images = list_shared_files
delete_shared_image = delete_shared_file


ALLOWED_MEDIA_PREFIXES: tuple[str, ...] = (
    "docs/references/",
    "ArtSource/",
    "Saved/Previews/",
    "Saved/PlaytestCaptures/",
    "tests/playtest/",
    ".pi/generated-images/",
)
ALLOWED_IMAGE_EXTS: set[str] = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MEDIA_PATH_RE = re.compile(
    r"(?:docs/references|ArtSource|Saved/Previews|Saved/PlaytestCaptures|tests/playtest|\.pi/generated-images)/[A-Za-z0-9._/\- ]+\.(?:png|jpe?g|webp|gif)",
    re.IGNORECASE,
)
LOOK_LOCK_VER_MENTION_RE = re.compile(
    r"(?:(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?)-look-lock\.pdf|docs/references/(v\d+\.\d+\.\d+(?:-[A-Za-z0-9._-]+)?)/)",
    re.IGNORECASE,
)


def _resolve_safe_project_media(project_dir: Path, rel_path: str) -> Path | None:
    """Resolve a repo-relative image path strictly inside allowed visual directories."""
    if not rel_path or not project_dir.is_dir():
        return None
    norm = rel_path.strip().replace("\\", "/").lstrip("./")
    if not any(norm.startswith(pref) for pref in ALLOWED_MEDIA_PREFIXES):
        return None
    base = project_dir.resolve()
    target = (base / norm).resolve()
    if not str(target).startswith(str(base) + os.sep):
        return None
    if target.suffix.lower() not in ALLOWED_IMAGE_EXTS or not target.is_file():
        return None
    return target


def _resolve_look_lock_pdf(project_dir: Path, version: str) -> Path | None:
    """Locate `<version>-look-lock.pdf` in Saved/Logs/look-lock or Windows Desktop."""
    if not version or not VERSION_DIR_RE.match(version):
        return None
    fname = f"{version}-look-lock.pdf"
    mirror = project_dir / "Saved" / "Logs" / "look-lock" / version / fname
    if mirror.is_file():
        return mirror
    # Check env / .env.local WIN_DESKTOP_DIR
    env_desk = os.environ.get("WIN_DESKTOP_DIR", "").strip()
    if not env_desk and (project_dir / ".env.local").is_file():
        try:
            for raw in (project_dir / ".env.local").read_text(encoding="utf-8", errors="replace").splitlines():
                if raw.strip().startswith("WIN_DESKTOP_DIR="):
                    env_desk = raw.split("=", 1)[1].strip().strip('"').strip("'")
                    break
        except OSError:
            pass
    if env_desk:
        dp = win_to_posix_path(env_desk)
        if dp and (dp / fname).is_file():
            return dp / fname
    # Dynamic Windows Desktop fallback on WSL2
    ps_exe = shutil.which("powershell.exe")
    if ps_exe:
        win_desk = run_cmd(
            [ps_exe, "-NoProfile", "-NonInteractive", "-Command", "[Environment]::GetFolderPath('Desktop')"],
            timeout=4.0,
        ).strip().splitlines()
        if win_desk:
            dp = win_to_posix_path(win_desk[-1].strip())
            if dp and (dp / fname).is_file():
                return dp / fname
    home_desk = Path.home() / "Desktop" / fname
    return home_desk if home_desk.is_file() else None


def extract_pm_message_media(
    project_dir: Path,
    reply_text: str,
    turn_started_ts: float = 0.0,
) -> dict[str, Any]:
    """Discover inline images & look-lock mockup decks referenced or generated during a PM turn."""
    if not project_dir.is_dir():
        return {"images": [], "look_lock": [], "pdf_versions": []}

    mentioned_versions: list[str] = []
    for m in LOOK_LOCK_VER_MENTION_RE.finditer(reply_text or ""):
        v = m.group(1) or m.group(2)
        if v and v not in mentioned_versions:
            mentioned_versions.append(v)

    # Also detect any look-lock manifest written/updated during this turn
    ll_root = project_dir / "Saved" / "Logs" / "look-lock"
    if ll_root.is_dir() and turn_started_ts > 0:
        for mf in sorted(ll_root.glob("v*/manifest.json")):
            try:
                if mf.stat().st_mtime >= (turn_started_ts - 2.0):
                    ver = mf.parent.name
                    if ver not in mentioned_versions:
                        mentioned_versions.append(ver)
            except OSError:
                continue

    look_lock_decks: list[dict[str, Any]] = []
    used_img_paths: set[str] = set()
    pdf_versions: list[str] = []

    for ver in mentioned_versions:
        if _resolve_look_lock_pdf(project_dir, ver) is not None and ver not in pdf_versions:
            pdf_versions.append(ver)
        mf = ll_root / ver / "manifest.json"
        if mf.is_file():
            mdata = safe_read_json(mf)
            if isinstance(mdata, dict) and isinstance(mdata.get("items"), list):
                deck_items: list[dict[str, Any]] = []
                for item in mdata["items"]:
                    if not isinstance(item, dict):
                        continue
                    rec = str(item.get("recommendation") or "").strip().upper()
                    opts_out: list[dict[str, Any]] = []
                    for opt in item.get("options") or []:
                        if not isinstance(opt, dict):
                            continue
                        raw_img = str(opt.get("image") or "").strip().replace("\\", "/").lstrip("./")
                        if not raw_img or _resolve_safe_project_media(project_dir, raw_img) is None:
                            continue
                        used_img_paths.add(raw_img)
                        lbl = str(opt.get("label") or "").strip()
                        is_rec = bool(rec) and (lbl.upper() == rec or rec.startswith(f"{lbl.upper()} ") or rec.startswith(f"{lbl.upper()}:"))
                        opts_out.append({
                            "label": lbl,
                            "title": str(opt.get("title") or f"Option {lbl}"),
                            "summary": str(opt.get("summary") or opt.get("description") or "")[:180],
                            "image": raw_img,
                            "is_recommended": is_rec,
                        })
                    if opts_out:
                        deck_items.append({
                            "art_id": str(item.get("art_id") or ""),
                            "name": str(item.get("name") or ""),
                            "recommendation": str(item.get("recommendation") or ""),
                            "options": opts_out,
                        })
                if deck_items:
                    look_lock_decks.append({
                        "version": ver,
                        "title": str(mdata.get("title") or f"{ver} Look-Lock Options"),
                        "pdf_available": ver in pdf_versions,
                        "items": deck_items,
                    })

    images: list[dict[str, str]] = []
    # Explicit image paths mentioned in the assistant reply
    for m in MEDIA_PATH_RE.finditer(reply_text or ""):
        rel = m.group(0).strip().replace("\\", "/").lstrip("./")
        if rel in used_img_paths:
            continue
        if _resolve_safe_project_media(project_dir, rel) is not None:
            used_img_paths.add(rel)
            images.append({"path": rel, "label": Path(rel).stem})

    # If a docs/references/vX.Y.Z/ folder was mentioned without a manifest, include its images
    if not look_lock_decks and mentioned_versions:
        for ver in mentioned_versions:
            ref_dir = project_dir / "docs" / "references" / ver
            if ref_dir.is_dir():
                for img_f in sorted(ref_dir.iterdir()):
                    if img_f.is_file() and img_f.suffix.lower() in ALLOWED_IMAGE_EXTS:
                        rel = img_f.relative_to(project_dir).as_posix()
                        if rel not in used_img_paths:
                            used_img_paths.add(rel)
                            images.append({"path": rel, "label": img_f.stem})

    return {
        "images": images[:24],
        "look_lock": look_lock_decks,
        "pdf_versions": pdf_versions,
    }


def _pm_chat_dir(orch_dir: Path) -> Path:
    return orch_dir / "pm-chat"


def _find_pm_profile_json(project_dir: Path | None) -> Path | None:
    if project_dir and project_dir.is_dir():
        proj_p = project_dir / ".pi" / "profiles" / "product-manager.json"
        if proj_p.is_file():
            return proj_p
    global_p = Path(os.environ.get("PI_PROFILE_SWITCH_DIR") or (Path.home() / ".pi-profile-switch")) / "profiles" / "product-manager.json"
    if global_p.is_file():
        return global_p
    return None


def _pm_chat_defaults(project_dir: Path | None) -> dict[str, str]:
    defaults = dict(FALLBACK_ROLE_DEFAULTS.get("product-manager") or {"provider": "antigravity", "model": "gemini-4-neon", "thinking": "high"})
    pf = _find_pm_profile_json(project_dir)
    if pf:
        data = safe_read_json(pf)
        if isinstance(data, dict):
            if data.get("defaultProvider"):
                defaults["provider"] = str(data["defaultProvider"])
            if data.get("defaultModel"):
                defaults["model"] = str(data["defaultModel"])
            if data.get("defaultThinkingLevel"):
                defaults["thinking"] = str(data["defaultThinkingLevel"])
    saved_pm = load_user_default_models().get("product-manager")
    if isinstance(saved_pm, dict):
        defaults.update(saved_pm)
    return defaults


def _load_pm_profile_instructions(project_dir: Path) -> str:
    pf = _find_pm_profile_json(project_dir)
    if pf:
        data = safe_read_json(pf)
        if isinstance(data, dict) and data.get("instructions"):
            return str(data["instructions"]).strip()
    md = project_dir / "agents" / "product-manager.md"
    if md.is_file():
        return "You are operating as the Product Manager. Read `agents/product-manager.md` in full and follow it strictly."
    return ""


def _read_pm_history(orch_dir: Path) -> dict[str, Any]:
    hist_p = _pm_chat_dir(orch_dir) / "history.json"
    data = safe_read_json(hist_p)
    if isinstance(data, dict) and isinstance(data.get("messages"), list):
        return data
    return {"session_file": "", "messages": []}


def _write_pm_history(orch_dir: Path, data: dict[str, Any]) -> None:
    cdir = _pm_chat_dir(orch_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    hist_p = cdir / "history.json"
    tmp = _unique_tmp_path(hist_p)
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, hist_p)


def get_pm_chat_state(project_id: str, project_dir: Path | None, orch_dir: Path | None) -> dict[str, Any]:
    if project_dir is None or orch_dir is None or not project_dir.is_dir():
        return {
            "available": False,
            "reason": "Clone this repository locally to chat with its Product Manager.",
            "busy": False,
            "defaults": _pm_chat_defaults(None),
            "messages": [],
            "live_output": "",
            "elapsed_sec": 0,
            "error": "",
        }

    pf = _find_pm_profile_json(project_dir)
    defaults = _pm_chat_defaults(project_dir)
    hist = _read_pm_history(orch_dir)

    with _PM_CHAT_LOCK:
        active = _PM_CHAT_ACTIVE.get(project_id)
        busy = bool(active and active.get("busy"))
        live_log_path = Path(active["log_file"]) if (active and active.get("log_file")) else None
        started_ts = float(active.get("started_ts") or 0.0) if active else 0.0
        last_err = str(active.get("error") or "") if active else ""
        active_model = active.get("model_cfg") if active else None

    live_output = ""
    if busy and live_log_path and live_log_path.is_file():
        live_output = safe_read_tail(live_log_path, max_lines=200, max_bytes=65536)

    return {
        "available": True,
        "has_pm_profile": bool(pf is not None),
        "cwd": str(project_dir),
        "busy": busy,
        "defaults": active_model or defaults,
        "session_file": hist.get("session_file") or "",
        "messages": hist.get("messages") or [],
        "live_output": live_output,
        "elapsed_sec": int(max(0.0, time.time() - started_ts)) if (busy and started_ts > 0) else 0,
        "error": last_err,
    }


def send_pm_chat_message(
    project_id: str,
    project_dir: Path,
    orch_dir: Path,
    user_message: str,
    provider: str = "",
    model: str = "",
    thinking: str = "",
) -> tuple[int, dict[str, Any]]:
    msg = user_message.strip()
    if not msg:
        return HTTPStatus.BAD_REQUEST, {"error": "Message is required."}

    defaults = _pm_chat_defaults(project_dir)
    with _PM_CHAT_LOCK:
        cur = _PM_CHAT_ACTIVE.get(project_id)
        if cur and cur.get("busy"):
            return HTTPStatus.CONFLICT, {"error": "Product Manager is already responding to a message."}
        active_cfg = cur.get("model_cfg") if isinstance(cur, dict) and isinstance(cur.get("model_cfg"), dict) else None

        eff_provider = provider.strip() or (str(active_cfg.get("provider") or "").strip() if active_cfg else "") or defaults["provider"]
        eff_model = model.strip() or (str(active_cfg.get("model") or "").strip() if active_cfg else "") or defaults["model"]
        eff_thinking = thinking.strip().lower() or (str(active_cfg.get("thinking") or "").strip().lower() if active_cfg else "") or defaults["thinking"]

        cdir = _pm_chat_dir(orch_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        hist = _read_pm_history(orch_dir)
        session_file_str = str(hist.get("session_file") or "").strip()
        is_first_turn = not session_file_str or not Path(session_file_str).is_file()
        if is_first_turn:
            ts_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
            session_file = cdir / f"session-{ts_id}.jsonl"
            hist["session_file"] = str(session_file)
        else:
            session_file = Path(session_file_str)

        now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        hist["messages"].append({
            "id": f"u-{int(time.time() * 1000)}",
            "role": "user",
            "text": msg,
            "utc": now_utc,
        })
        _write_pm_history(orch_dir, hist)

        turn_log = cdir / "current-turn.log"
        turn_log.write_text("", encoding="utf-8")

        active_rec: dict[str, Any] = {
            "busy": True,
            "pid": None,
            "pgid": None,
            "log_file": str(turn_log),
            "started_ts": time.time(),
            "error": "",
            "model_cfg": {"provider": eff_provider, "model": eff_model, "thinking": eff_thinking},
        }
        _PM_CHAT_ACTIVE[project_id] = active_rec

    append_sys_prompt = ""
    if is_first_turn:
        instr = _load_pm_profile_instructions(project_dir)
        parts: list[str] = []
        if instr:
            parts.append(f"## Role Profile Instructions (product-manager)\n\n{instr}")
        parts.append("Note: You are chatting interactively with the project owner inside Agent Workflow Monitor.")
        local_ll = project_dir / "tools" / "art" / "run_look_lock.py"
        monitor_ll = Path(__file__).resolve().parent / "tools" / "art" / "run_look_lock.py"
        ll_script = local_ll if local_ll.is_file() else monitor_ll
        ll_cmd = (
            "python3 tools/art/run_look_lock.py --version vX.Y.Z --spec docs/specs/vX.Y.Z.md"
            if ll_script == local_ll
            else f"python3 {ll_script} --repo-root {project_dir} --version vX.Y.Z --spec docs/specs/vX.Y.Z.md"
        )
        parts.append(
            "## Product Manager Look-Lock & Spec PR Workflow\n"
            "- When visual/art look-lock options are needed during consultation, spawn the headless Designer Look-Lock workflow directly via bash:\n"
            f"  `{ll_cmd}`\n"
            "- This spawns `pi-profile designer` to generate A/B/C mockups under `docs/references/vX.Y.Z/`, writes `Saved/Logs/look-lock/vX.Y.Z/manifest.json`, and builds `vX.Y.Z-look-lock.pdf`.\n"
            "- In your reply, ALWAYS include the exact relative mockup paths (`docs/references/vX.Y.Z/ART-XXX-*.png`) alongside the A/B/C option summaries so Product Manager Chat renders every look-lock image inline in this same chat.\n"
            "- Once the owner picks their look-lock options and explicitly approves the product spec, lock the chosen directions in `docs/specs/vX.Y.Z.md`, branch `vX.Y.Z-spec`, commit & push `docs/specs/vX.Y.Z.md`, `docs/decisions.md`, and locked `docs/references/vX.Y.Z/` mockups, and open the GitHub PR `vX.Y.Z: Specify <summary>`."
        )
        append_sys_prompt = "\n\n".join(parts)

    pf = _find_pm_profile_json(project_dir)
    use_pi_profile = bool(shutil.which("pi-profile") and pf is not None)
    if use_pi_profile:
        cmd = [
            "pi-profile",
            "product-manager",
            "--",
            "-p",
            "--session",
            str(session_file),
            "--provider",
            eff_provider,
            "--model",
            eff_model,
            "--thinking",
            eff_thinking,
            "--approve",
        ]
    else:
        pi_bin = shutil.which("pi") or "pi"
        cmd = [
            pi_bin,
            "-p",
            "--session",
            str(session_file),
            "--provider",
            eff_provider,
            "--model",
            eff_model,
            "--thinking",
            eff_thinking,
            "--approve",
        ]
    if append_sys_prompt:
        cmd.extend(["--append-system-prompt", append_sys_prompt])
    cmd.extend(["--", msg])

    def _worker() -> None:
        env = _clean_pi_child_env()
        if eff_provider == "antigravity":
            env["ANTIGRAVITY_ACP_DANGEROUSLY_SKIP_PERMISSIONS"] = "1"
            env["ANTIGRAVITY_ACP_AUTO_APPROVE"] = "1"
            env["ANTIGRAVITY_ACP_MODE"] = "auto"

        rc = -1
        err_note = ""
        try:
            with turn_log.open("w", encoding="utf-8", buffering=1) as fh:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(project_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    env=env,
                    start_new_session=True,
                )
                with _PM_CHAT_LOCK:
                    active_rec["pid"] = proc.pid
                    try:
                        active_rec["pgid"] = os.getpgid(proc.pid)
                    except OSError:
                        active_rec["pgid"] = proc.pid
                rc = proc.wait()
        except Exception as exc:
            err_note = str(exc)

        reply_text = ""
        if turn_log.is_file():
            reply_text = turn_log.read_text(encoding="utf-8", errors="replace").strip()
        if not reply_text and err_note:
            reply_text = f"Error invoking Product Manager: {err_note}"
        elif not reply_text:
            reply_text = f"(Product Manager exited with code {rc} without text output.)"

        turn_started_ts = float(active_rec.get("started_ts") or 0.0)
        media = extract_pm_message_media(project_dir, reply_text, turn_started_ts=turn_started_ts)
        done_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with _PM_CHAT_LOCK:
            hist_now = _read_pm_history(orch_dir)
            hist_now["messages"].append({
                "id": f"a-{int(time.time() * 1000)}",
                "role": "assistant",
                "text": reply_text,
                "utc": done_utc,
                "model": f"{eff_provider}/{eff_model} ({eff_thinking})",
                "exit_code": rc,
                "images": media["images"],
                "look_lock": media["look_lock"],
                "pdf_versions": media["pdf_versions"],
            })
            _write_pm_history(orch_dir, hist_now)
            active_rec["busy"] = False
            active_rec["pid"] = None
            active_rec["pgid"] = None
            active_rec["error"] = err_note if rc != 0 else ""

        with _PR_CACHE_LOCK:
            _PR_CACHE.clear()
        with _CACHE_LOCK:
            _CACHE.clear()

    threading.Thread(target=_worker, daemon=True).start()
    return HTTPStatus.OK, get_pm_chat_state(project_id, project_dir, orch_dir)


def stop_pm_chat_turn(project_id: str) -> tuple[int, dict[str, Any]]:
    import signal as _sig

    with _PM_CHAT_LOCK:
        active = _PM_CHAT_ACTIVE.get(project_id)
        if not active or not active.get("busy"):
            return HTTPStatus.OK, {"stopped": False, "reason": "Not running"}
        pgid = active.get("pgid")
        pid = active.get("pid")

    for sig in (_sig.SIGTERM, _sig.SIGKILL):
        alive = False
        if isinstance(pgid, int) and pgid > 0:
            try:
                os.killpg(pgid, sig)
                alive = True
            except (ProcessLookupError, PermissionError):
                pass
        elif isinstance(pid, int) and pid > 0 and pid_alive(pid):
            try:
                os.kill(pid, sig)
                alive = True
            except (ProcessLookupError, PermissionError):
                pass
        if not alive or sig == _sig.SIGKILL:
            break
        time.sleep(0.6)

    with _PM_CHAT_LOCK:
        if project_id in _PM_CHAT_ACTIVE:
            _PM_CHAT_ACTIVE[project_id]["busy"] = False
    return HTTPStatus.OK, {"stopped": True}


def reset_pm_chat(project_id: str, project_dir: Path, orch_dir: Path) -> tuple[int, dict[str, Any]]:
    stop_pm_chat_turn(project_id)
    with _PM_CHAT_LOCK:
        _PM_CHAT_ACTIVE.pop(project_id, None)
        _write_pm_history(orch_dir, {"session_file": "", "messages": []})
    return HTTPStatus.OK, get_pm_chat_state(project_id, project_dir, orch_dir)


def get_stage_remediation_passes(stage_id: str) -> int:
    norm = normalize_auto_start_stage(stage_id) or str(stage_id or "").strip().upper()
    with _AUTO_START_LOCK:
        rem = _AUTO_START_STATE.get("remediation_passes") or {}
        coerced = _coerce_remediation_passes(rem.get(norm))
    return coerced if coerced is not None else DEFAULT_REMEDIATION_PASSES


def _remediation_pass_child_env(stage_id: str | None = None) -> dict[str, str]:
    env = _clean_pi_child_env()
    design_passes = get_stage_remediation_passes("REVIEW-DESIGN")
    art_passes = get_stage_remediation_passes("REVIEW-ART")
    env["WORKFLOW_REVIEW_DESIGN_REMEDIATION_PASSES"] = str(design_passes)
    env["WORKFLOW_REVIEW_ART_REMEDIATION_PASSES"] = str(art_passes)
    if stage_id in REVIEW_REMEDIATION_PASS_STAGES:
        env["WORKFLOW_STAGE_REMEDIATION_PASSES"] = str(get_stage_remediation_passes(stage_id))
    return env


def get_automation_snapshot() -> dict[str, Any]:
    with _AUTO_START_LOCK:
        stages = dict(_AUTO_START_STATE.get("stages") or {sid: False for sid in PRIMARY_AUTO_START_STAGES})
        stages["PRODUCT-MANAGER"] = bool(_AUTO_START_STATE["enabled"])
        rem_raw = _AUTO_START_STATE.get("remediation_passes") or {}
        rem_passes: dict[str, int] = {}
        for sid in REVIEW_REMEDIATION_PASS_STAGES:
            coerced = _coerce_remediation_passes(rem_raw.get(sid))
            rem_passes[sid] = coerced if coerced is not None else DEFAULT_REMEDIATION_PASSES
        return {
            "enabled": bool(_AUTO_START_STATE["enabled"]),
            "armed_utc": _AUTO_START_STATE["armed_utc"],
            "seen_count": len(_AUTO_START_STATE["seen_keys"]),
            "last_event": _AUTO_START_STATE["last_event"],
            "stages": {sid: bool(stages.get(sid, False)) for sid in PRIMARY_AUTO_START_STAGES},
            "remediation_passes": rem_passes,
        }


def _pr_seen_key(project_id: str, pr: dict[str, Any]) -> str:
    return f"{project_id}:{pr.get('version','')}:{pr.get('number',0)}:{pr.get('head_sha','')}"


def set_automation_enabled(config: MonitorConfig, enabled: bool) -> dict[str, Any]:
    """Enable or disable automatic pipeline start (Product Manager stage) for newly detected open vX.Y.Z-spec PRs."""
    if not enabled:
        with _AUTO_START_LOCK:
            _AUTO_START_STATE["enabled"] = False
            _AUTO_START_STATE["armed_utc"] = None
            _AUTO_START_STATE["seen_keys"] = set()
            _AUTO_START_STATE.setdefault("stages", {sid: False for sid in PRIMARY_AUTO_START_STAGES})
            _AUTO_START_STATE["stages"]["PRODUCT-MANAGER"] = False
            stages_copy = dict(_AUTO_START_STATE["stages"])
        _save_persisted_auto_start_stages(stages_copy)
        with _CACHE_LOCK:
            _CACHE.clear()
        return get_automation_snapshot()

    # Snapshot already-open PRs so arming automation only triggers on genuinely NEW PRs / commits
    seen: set[str] = set()
    for proj in config.get_projects():
        if not proj.get("local_cloned") or not proj.get("path"):
            continue
        p_dir = Path(proj["path"])
        if not (p_dir / "tools" / "orchestrator" / "pipeline.py").is_file():
            continue
        o_dir = Path(proj["orch_dir"]) if proj.get("orch_dir") else resolve_orch_dir(p_dir, config.explicit_orch_rel)
        snap = fetch_github_spec_prs(p_dir, o_dir, force_refresh=False, github_slug=proj.get("github_slug") or None)
        for pr in snap.get("prs", []):
            seen.add(_pr_seen_key(proj["id"], pr))

    with _AUTO_START_LOCK:
        _AUTO_START_STATE["enabled"] = True
        _AUTO_START_STATE["armed_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _AUTO_START_STATE["seen_keys"] = seen
        _AUTO_START_STATE.setdefault("stages", {sid: False for sid in PRIMARY_AUTO_START_STAGES})
        _AUTO_START_STATE["stages"]["PRODUCT-MANAGER"] = True
        stages_copy = dict(_AUTO_START_STATE["stages"])
    _save_persisted_auto_start_stages(stages_copy)
    with _CACHE_LOCK:
        _CACHE.clear()
    return get_automation_snapshot()


def normalize_auto_start_stage(raw_stage: str) -> str | None:
    key = str(raw_stage or "").strip().lower()
    return _AUTO_START_STAGE_ALIASES.get(key)


def set_stage_auto_start(config: MonitorConfig, stage_id: str, enabled: bool) -> tuple[int, dict[str, Any]]:
    """Enable or disable Auto-Start for a supported pipeline, review, or release stage."""
    norm = normalize_auto_start_stage(stage_id)
    if not norm:
        supported = ", ".join(PRIMARY_AUTO_START_STAGES)
        return HTTPStatus.BAD_REQUEST, {"error": f"Unsupported auto-start stage '{stage_id}'. Expected one of: {supported}."}
    if norm == "PRODUCT-MANAGER":
        return HTTPStatus.OK, set_automation_enabled(config, enabled)

    with _AUTO_START_LOCK:
        _AUTO_START_STATE.setdefault("stages", {sid: False for sid in PRIMARY_AUTO_START_STAGES})
        _AUTO_START_STATE["stages"][norm] = bool(enabled)
        reset_sup = _AUTO_START_STATE.setdefault("reset_suppressed", {})
        for rk in [k for k in reset_sup if len(k) == 3 and k[2] == norm]:
            reset_sup.pop(rk, None)
        if not enabled:
            _AUTO_START_STATE["handoff_seen_keys"] = {
                k for k in _AUTO_START_STATE.get("handoff_seen_keys", set()) if f":{norm}:" not in k
            }
        stages_copy = dict(_AUTO_START_STATE["stages"])
    _save_persisted_auto_start_stages(stages_copy)
    with _CACHE_LOCK:
        _CACHE.clear()

    if enabled:
        check_and_auto_start_handoffs(config)

    return HTTPStatus.OK, get_automation_snapshot()


def set_stage_remediation_passes(stage_id: str, passes: Any) -> tuple[int, dict[str, Any]]:
    """Configure the allowed number of remediation passes for REVIEW-DESIGN or REVIEW-ART."""
    norm = normalize_auto_start_stage(stage_id)
    if norm not in REVIEW_REMEDIATION_PASS_STAGES:
        supported = ", ".join(REVIEW_REMEDIATION_PASS_STAGES)
        return HTTPStatus.BAD_REQUEST, {
            "error": f"Unsupported remediation pass stage '{stage_id}'. Expected one of: {supported}."
        }
    parsed = _coerce_remediation_passes(passes)
    if parsed is None:
        return HTTPStatus.BAD_REQUEST, {
            "error": f"Invalid remediation_passes '{passes}'. Expected integer between {MIN_REMEDIATION_PASSES} and {MAX_REMEDIATION_PASSES}."
        }

    with _AUTO_START_LOCK:
        _AUTO_START_STATE.setdefault("stages", {sid: False for sid in PRIMARY_AUTO_START_STAGES})
        rem = _AUTO_START_STATE.setdefault(
            "remediation_passes",
            {sid: DEFAULT_REMEDIATION_PASSES for sid in REVIEW_REMEDIATION_PASS_STAGES},
        )
        rem[norm] = parsed
        stages_copy = dict(_AUTO_START_STATE["stages"])
        rem_copy = dict(rem)
    _save_persisted_auto_start_stages(stages_copy, remediation_passes=rem_copy)
    with _CACHE_LOCK:
        _CACHE.clear()
    return HTTPStatus.OK, get_automation_snapshot()


def _compute_post_exec_dep_sig(node: dict[str, Any], by_id: dict[str, dict[str, Any]], version: str) -> str:
    deps = sorted(str(d) for d in (node.get("depends_on") or []))
    dep_parts: list[str] = []
    for d in deps:
        dn = by_id.get(d) or {}
        d_runs = dn.get("runs") or []
        last_r = d_runs[-1] if d_runs else {}
        last_tok = str(last_r.get("run_id") or last_r.get("completed_utc") or len(d_runs))
        dep_parts.append(f"{d}:{dn.get('status', '')}:{len(d_runs)}:{last_tok}")
    return ",".join(dep_parts) or version


def _capture_handoff_upstream_token(
    project_dir: Path,
    orch_dir: Path,
    version: str,
    stage_id: str,
) -> str | None:
    """Capture the current upstream token for `stage_id` right after an explicit Reset so watcher doesn't immediately re-hijack."""
    if stage_id in ("SOFTWARE-ARCHITECT", "ORCHESTRATOR"):
        pstate = safe_read_json(orch_dir / version / "pipeline-state.json")
        if not isinstance(pstate, dict):
            return None
        stages = pstate.get("stages") or {}
        if stage_id == "SOFTWARE-ARCHITECT":
            pm_st = stages.get("PRODUCT-MANAGER") or {}
            if pm_st.get("status") in ("completed", "skipped"):
                return str(pm_st.get("run_id") or pstate.get("updated_utc") or "")
        elif stage_id == "ORCHESTRATOR":
            sa_st = stages.get("SOFTWARE-ARCHITECT") or {}
            if sa_st.get("status") == "completed":
                return str(sa_st.get("run_id") or pstate.get("updated_utc") or "")
        return None
    if stage_id in POST_EXEC_AUTO_START_STAGES:
        try:
            st = collect_state(
                project_dir=project_dir,
                project_id=project_dir.name,
                projects_list=[],
                requested_version=version,
                explicit_orch_rel=str(orch_dir),
                local_cloned=True,
            )
            by_id = {n["id"]: n for n in (st.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
            node = by_id.get(stage_id)
            if node and node.get("status") == "ready":
                return _compute_post_exec_dep_sig(node, by_id, version)
        except Exception:
            return None
    return None


def check_and_auto_start_handoffs(config: MonitorConfig) -> list[dict[str, Any]]:
    """Auto-start enabled pipeline, review, or release stages when their upstream handoff is complete."""
    with _AUTO_START_LOCK:
        stages_cfg = dict(_AUTO_START_STATE.get("stages") or {})
        sa_auto = bool(stages_cfg.get("SOFTWARE-ARCHITECT"))
        orch_auto = bool(stages_cfg.get("ORCHESTRATOR"))
        post_auto = [sid for sid in POST_EXEC_AUTO_START_STAGES if stages_cfg.get(sid)]
    if not (sa_auto or orch_auto or post_auto):
        return []

    started_events: list[dict[str, Any]] = []
    all_projects = config.get_projects()
    for proj in all_projects:
        if not proj.get("local_cloned") or not proj.get("path"):
            continue
        p_dir = Path(proj["path"])
        if not (p_dir / "tools" / "orchestrator" / "pipeline.py").is_file():
            continue
        o_dir = Path(proj["orch_dir"]) if proj.get("orch_dir") else resolve_orch_dir(p_dir, config.explicit_orch_rel)
        if not o_dir.is_dir():
            continue
        o_dir_key = str(o_dir.resolve())
        gh_slug = (proj.get("github_slug") or "").strip() or _parse_github_slug(p_dir)
        active_gh_versions: set[str] | None = None
        if gh_slug:
            gh_snap = fetch_github_spec_prs(p_dir, o_dir, force_refresh=False, github_slug=gh_slug)
            # Only apply strict closed-version filtering when GitHub responded cleanly (or cached versions exist)
            if not gh_snap.get("error") or gh_snap.get("github_versions"):
                active_gh_versions = set(gh_snap.get("github_versions") or [])
        for ver_dir in sorted(o_dir.iterdir()):
            if not ver_dir.is_dir() or ver_dir.name == "active" or not VERSION_DIR_RE.match(ver_dir.name):
                continue
            pstate = safe_read_json(ver_dir / "pipeline-state.json")
            pstate_dict = pstate if isinstance(pstate, dict) else {}
            rpid = pstate_dict.get("runner_pid")
            if pstate_dict.get("status") == "running" and isinstance(rpid, int) and pid_alive(rpid):
                continue
            stages = pstate_dict.get("stages") or {}
            version = str(pstate_dict.get("version") or ver_dir.name)
            if not VERSION_DIR_RE.match(version):
                continue
            # Fast-path: on GitHub-backed repos, skip historical/closed version dirs before invoking collect_state
            if active_gh_versions is not None and version not in active_gh_versions:
                continue
            if _get_live_launched_pid(o_dir, version, ["__PIPELINE__"]) is not None:
                continue
            branch = str(pstate_dict.get("branch") or f"{version}-spec")
            pr_num = pstate_dict.get("pr_number")
            pr_int: int | None = None
            if pr_num not in (None, ""):
                try:
                    pr_int = int(pr_num)
                except (TypeError, ValueError):
                    pr_int = None

            candidates: list[tuple[str, str, str, str]] = []
            if pstate_dict:
                pm_st = stages.get("PRODUCT-MANAGER") or {}
                sa_st = stages.get("SOFTWARE-ARCHITECT") or {}
                orch_st = stages.get("ORCHESTRATOR") or {}

                if (
                    sa_auto
                    and pm_st.get("status") in ("completed", "skipped")
                    and str(sa_st.get("status") or "pending") in ("pending", "")
                    and _find_live_stage_pid(o_dir, version, "SOFTWARE-ARCHITECT", project_dir=p_dir) is None
                ):
                    candidates.append(
                        ("SOFTWARE-ARCHITECT", "software-architect", branch, str(pm_st.get("run_id") or pstate_dict.get("updated_utc") or ""))
                    )
                elif (
                    orch_auto
                    and sa_st.get("status") == "completed"
                    and str(orch_st.get("status") or "pending") in ("pending", "")
                    and _find_live_stage_pid(o_dir, version, "ORCHESTRATOR", project_dir=p_dir) is None
                ):
                    candidates.append(
                        ("ORCHESTRATOR", "orchestrator", branch, str(sa_st.get("run_id") or pstate_dict.get("updated_utc") or ""))
                    )

            if post_auto:
                try:
                    st = collect_state(
                        project_dir=p_dir,
                        project_id=str(proj["id"]),
                        projects_list=all_projects,
                        requested_version=version,
                        explicit_orch_rel=config.explicit_orch_rel,
                        github_slug=proj.get("github_slug") or None,
                        local_cloned=True,
                        project_name_override=proj.get("name"),
                        github_url=str(proj.get("github_url") or ""),
                    )
                    # Guard: on GitHub-backed repos, closed/stale local version dirs must NOT evaluate an active PR's state
                    if str((st.get("project") or {}).get("version") or "") != version:
                        st = None
                except Exception:
                    st = None
                if isinstance(st, dict):
                    by_id = {n["id"]: n for n in (st.get("nodes") or []) if isinstance(n, dict) and n.get("id")}
                    for sid in post_auto:
                        node = by_id.get(sid)
                        if not node or node.get("status") != "ready" or node.get("runs"):
                            continue
                        if _find_live_stage_pid(o_dir, version, sid, project_dir=p_dir) is not None:
                            continue
                        dep_sig = _compute_post_exec_dep_sig(node, by_id, version)
                        target_br = branch if sid == "RELEASE-LOCK" else str(node.get("branch") or f"{version}-impl")
                        if target_br in ("main", "master"):
                            target_br = branch or f"{version}-spec"
                        candidates.append(
                            (
                                sid,
                                str(node.get("role_key") or ""),
                                target_br,
                                dep_sig,
                            )
                        )

            for target_stage, role_key, target_branch, upstream_token in candidates:
                with _LAUNCH_LOCK:
                    if (o_dir_key, version, target_stage) in _RESETTING_STAGES:
                        continue
                sup_key = (o_dir_key, version, target_stage)
                hkey = f"{proj['id']}:{version}:{target_stage}:{upstream_token}"
                with _AUTO_START_LOCK:
                    reset_sup = _AUTO_START_STATE.setdefault("reset_suppressed", {})
                    if sup_key in reset_sup:
                        if reset_sup[sup_key] == upstream_token:
                            continue
                        reset_sup.pop(sup_key, None)
                    seen_h = _AUTO_START_STATE.setdefault("handoff_seen_keys", set())
                    if hkey in seen_h:
                        continue
                    seen_h.add(hkey)
                status_code, resp = run_stage_action(
                    project_dir=p_dir,
                    orch_dir=o_dir,
                    version=version,
                    stage_id=target_stage,
                    action="start",
                    branch=target_branch,
                    pr_number=pr_int,
                    role=role_key,
                )
                if status_code == HTTPStatus.CONFLICT:
                    with _AUTO_START_LOCK:
                        _AUTO_START_STATE.get("handoff_seen_keys", set()).discard(hkey)
                    continue
                ev = {
                    "time_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "project": proj["id"],
                    "pr_number": pr_int,
                    "version": version,
                    "stage": target_stage,
                    "started": status_code == HTTPStatus.OK,
                    "pid": resp.get("pid"),
                    "error": resp.get("error", ""),
                }
                with _AUTO_START_LOCK:
                    _AUTO_START_STATE["last_event"] = ev
                started_events.append(ev)
    return started_events


def check_and_auto_start_new_prs(config: MonitorConfig, force_refresh: bool = True) -> list[dict[str, Any]]:
    """Scan local toolkit repos for newly opened vX.Y.Z-spec PRs and auto-start when armed."""
    with _AUTO_START_LOCK:
        if not _AUTO_START_STATE["enabled"]:
            return []

    started_events: list[dict[str, Any]] = []
    for proj in config.get_projects():
        if not proj.get("local_cloned") or not proj.get("path"):
            continue
        p_dir = Path(proj["path"])
        if not (p_dir / "tools" / "orchestrator" / "pipeline.py").is_file():
            continue
        o_dir = Path(proj["orch_dir"]) if proj.get("orch_dir") else resolve_orch_dir(p_dir, config.explicit_orch_rel)
        snap = fetch_github_spec_prs(p_dir, o_dir, force_refresh=force_refresh, github_slug=proj.get("github_slug") or None)
        for pr in snap.get("prs", []):
            skey = _pr_seen_key(proj["id"], pr)
            with _AUTO_START_LOCK:
                if not _AUTO_START_STATE["enabled"] or skey in _AUTO_START_STATE["seen_keys"]:
                    continue
                _AUTO_START_STATE["seen_keys"].add(skey)

            if pr.get("pipeline_status") == "running":
                continue

            status_code, resp = start_pipeline_run(
                project_dir=p_dir,
                orch_dir=o_dir,
                version=str(pr.get("version") or ""),
                branch=str(pr.get("branch") or ""),
                pr_number=int(pr.get("number") or 0) or None,
                head_sha=str(pr.get("head_sha") or ""),
                overrides=pr.get("spec_overrides") if isinstance(pr.get("spec_overrides"), dict) else {},
            )
            if status_code == HTTPStatus.CONFLICT:
                continue
            ev = {
                "time_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "project": proj["id"],
                "pr_number": pr.get("number"),
                "version": pr.get("version"),
                "started": status_code == HTTPStatus.OK,
                "pid": resp.get("pid"),
                "error": resp.get("error", ""),
            }
            with _AUTO_START_LOCK:
                _AUTO_START_STATE["last_event"] = ev
            started_events.append(ev)
    return started_events


def _overseer_dir(orch_dir: Path, version: str) -> Path:
    return orch_dir / version / "overseer"


def _find_overseer_profile_json(project_dir: Path | None) -> Path | None:
    if project_dir and project_dir.is_dir():
        proj_p = project_dir / ".pi" / "profiles" / "overseer.json"
        if proj_p.is_file():
            return proj_p
    global_p = (
        Path(os.environ.get("PI_PROFILE_SWITCH_DIR") or (Path.home() / ".pi-profile-switch"))
        / "profiles"
        / "overseer.json"
    )
    if global_p.is_file():
        return global_p
    return None


def _find_overseer_spec_md(project_dir: Path | None) -> Path | None:
    if project_dir and project_dir.is_dir():
        proj_md = project_dir / "agents" / "overseer.md"
        if proj_md.is_file():
            return proj_md
    global_md = (
        Path(os.environ.get("PI_PROFILE_SWITCH_DIR") or (Path.home() / ".pi-profile-switch"))
        / "agents"
        / "overseer.md"
    )
    if global_md.is_file():
        return global_md
    return None


def _load_overseer_profile_instructions(project_dir: Path | None) -> str:
    pf = _find_overseer_profile_json(project_dir)
    if pf:
        data = safe_read_json(pf)
        if isinstance(data, dict) and data.get("instructions"):
            return str(data["instructions"]).strip()
    md = _find_overseer_spec_md(project_dir)
    if md:
        return f"You are operating as the Overseer. Read `{md}` in full and follow it strictly."
    return (
        "You are operating as the Overseer outside the pipeline. Stay strictly control-plane only; "
        "delegate infra/merge/remediation beyond control-plane to a higher-capable model agent."
    )


def _resolve_overseer_models(
    project_dir: Path | None,
    orch_dir: Path | None,
    version: str,
) -> tuple[dict[str, str], dict[str, str]]:
    """Resolve effective (overseer_cfg, remediator_cfg) honoring run overrides > user defaults > profile/fallback."""
    defaults = get_role_defaults(project_dir) if (project_dir and project_dir.is_dir()) else {
        k: dict(v) for k, v in FALLBACK_ROLE_DEFAULTS.items()
    }
    ov_cfg = dict(defaults.get("overseer") or FALLBACK_ROLE_DEFAULTS["overseer"])
    pf = _find_overseer_profile_json(project_dir)
    saved_user = load_user_default_models()
    if pf and "overseer" not in saved_user:
        pdata = safe_read_json(pf)
        if isinstance(pdata, dict):
            if pdata.get("defaultProvider"):
                ov_cfg["provider"] = str(pdata["defaultProvider"])
            if pdata.get("defaultModel"):
                ov_cfg["model"] = str(pdata["defaultModel"])
            if pdata.get("defaultThinkingLevel"):
                ov_cfg["thinking"] = str(pdata["defaultThinkingLevel"]).lower()
    rem_cfg = dict(defaults.get("overseer-remediator") or FALLBACK_ROLE_DEFAULTS["overseer-remediator"])

    if orch_dir and version and VERSION_DIR_RE.match(version):
        raw_ov = safe_read_json(orch_dir / version / "run-overrides.json")
        roles_map = raw_ov.get("roles") if isinstance(raw_ov, dict) and isinstance(raw_ov.get("roles"), dict) else {}
        for target_cfg, role_key in ((ov_cfg, "overseer"), (rem_cfg, "overseer-remediator")):
            override = roles_map.get(role_key)
            if isinstance(override, dict):
                if override.get("provider"):
                    target_cfg["provider"] = str(override["provider"]).strip()
                if override.get("model"):
                    target_cfg["model"] = str(override["model"]).strip()
                if override.get("thinking"):
                    target_cfg["thinking"] = str(override["thinking"]).strip().lower()
    return ov_cfg, rem_cfg


def _default_overseer_state(version: str = "", project_id: str = "") -> dict[str, Any]:
    return {
        "status": "sleeping",
        "project_id": project_id,
        "version": version,
        "pr_number": None,
        "branch": "",
        "woken_utc": None,
        "woken_reason": "",
        "slept_utc": None,
        "slept_reason": "",
        "last_heartbeat_utc": None,
        "last_turn_utc": None,
        "last_turn_trigger": "",
        "last_verdict": "",
        "last_summary": "",
        "session_file": "",
        "turn_count": 0,
        "intervention_count": 0,
        "delegation_count": 0,
        "seen_anomalies": {},
        "busy": False,
        "pid": None,
        "pgid": None,
        "turn_started_ts": 0.0,
        "active_trigger": "",
        "log_file": "",
        "last_error": "",
        "pr_merged_confirmed": False,
        "release_lock_completed": False,
    }


def _read_overseer_state(orch_dir: Path, version: str, project_id: str = "") -> dict[str, Any]:
    base = _default_overseer_state(version=version, project_id=project_id)
    if not version or not VERSION_DIR_RE.match(version):
        return base
    data = safe_read_json(_overseer_dir(orch_dir, version) / "state.json")
    if isinstance(data, dict):
        base.update(data)
    if not base.get("version"):
        base["version"] = version
    if project_id and not base.get("project_id"):
        base["project_id"] = project_id
    return base


def _write_overseer_state(orch_dir: Path, version: str, st: dict[str, Any]) -> None:
    if not version or not VERSION_DIR_RE.match(version):
        return
    odir = _overseer_dir(orch_dir, version)
    odir.mkdir(parents=True, exist_ok=True)
    path = odir / "state.json"
    tmp = _unique_tmp_path(path)
    tmp.write_text(json.dumps(st, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _append_overseer_journal(orch_dir: Path, version: str, entry: dict[str, Any]) -> None:
    if not version or not VERSION_DIR_RE.match(version):
        return
    odir = _overseer_dir(orch_dir, version)
    odir.mkdir(parents=True, exist_ok=True)
    jpath = odir / "journal.jsonl"
    rec = dict(entry)
    rec.setdefault("utc", datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    try:
        with jpath.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _read_overseer_journal(orch_dir: Path, version: str, limit: int = 30) -> list[dict[str, Any]]:
    if not version or not VERSION_DIR_RE.match(version):
        return []
    jpath = _overseer_dir(orch_dir, version) / "journal.jsonl"
    if not jpath.is_file():
        return []
    entries: list[dict[str, Any]] = []
    try:
        for line in jpath.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                obj = json.loads(s)
                if isinstance(obj, dict):
                    entries.append(obj)
            except json.JSONDecodeError:
                continue
    except OSError:
        return []
    return entries[-limit:][::-1]


def _overseer_check_interval_sec() -> float:
    raw = os.environ.get("WORKFLOW_OVERSEER_CHECK_INTERVAL_SEC", "").strip()
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
    return OVERSEER_PERIODIC_CHECK_SEC


def _check_pr_merged_status(
    project_dir: Path,
    version: str,
    pr_number: int | None = None,
    github_slug: str | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Query GitHub CLI (`gh`) to verify whether the milestone PR has been merged."""
    slug = (github_slug or "").strip() or (_parse_github_slug(project_dir) or "")
    cache_key = (slug or str(project_dir.resolve()), f"{version}:{pr_number or ''}")
    now = time.monotonic()
    with _OVERSEER_LOCK:
        cached = _OVERSEER_PR_MERGE_CACHE.get(cache_key)
        if cached and not force_refresh and (now - cached[0]) < OVERSEER_PR_MERGE_CACHE_TTL_SEC:
            return dict(cached[1])

    result: dict[str, Any] = {
        "checked": False,
        "merged": False,
        "state": "UNKNOWN",
        "merged_at": "",
        "pr_number": pr_number,
        "error": "",
    }
    if not slug or not shutil.which("gh"):
        result["error"] = "GitHub repository or `gh` CLI unavailable."
        with _OVERSEER_LOCK:
            _OVERSEER_PR_MERGE_CACHE[cache_key] = (now, dict(result))
        return result

    try:
        if pr_number:
            cmd = [
                "gh", "pr", "view", str(pr_number),
                "--repo", slug,
                "--json", "state,mergedAt,number,headRefName,url",
            ]
            out = run_cmd(cmd, timeout=10.0)
            if out:
                pdata = json.loads(out)
                if isinstance(pdata, dict):
                    state_s = str(pdata.get("state") or "").upper()
                    merged_at = str(pdata.get("mergedAt") or "")
                    result["checked"] = True
                    result["state"] = state_s or "UNKNOWN"
                    result["merged_at"] = merged_at
                    result["pr_number"] = pdata.get("number") or pr_number
                    result["merged"] = bool(state_s == "MERGED" or merged_at)
        if not result["merged"]:
            cmd_list = [
                "gh", "pr", "list",
                "--repo", slug,
                "--state", "merged",
                "--limit", "25",
                "--json", "number,headRefName,mergedAt,url",
            ]
            out_list = run_cmd(cmd_list, timeout=10.0)
            if out_list:
                arr = json.loads(out_list)
                if isinstance(arr, list):
                    result["checked"] = True
                    want_heads = {f"{version}-impl", f"{version}-spec"}
                    for item in arr:
                        if not isinstance(item, dict):
                            continue
                        head = str(item.get("headRefName") or "")
                        if head in want_heads:
                            result["merged"] = True
                            result["state"] = "MERGED"
                            result["merged_at"] = str(item.get("mergedAt") or "")
                            result["pr_number"] = item.get("number") or result["pr_number"]
                            break
                    if not result["merged"] and result["state"] == "UNKNOWN":
                        result["state"] = "OPEN"
    except Exception as exc:
        result["error"] = str(exc)

    with _OVERSEER_LOCK:
        _OVERSEER_PR_MERGE_CACHE[cache_key] = (now, dict(result))
    return result


def _is_release_lock_completed(
    state_payload: dict[str, Any] | None,
    pstate: dict[str, Any] | None = None,
) -> bool:
    if isinstance(state_payload, dict):
        for n in (state_payload.get("nodes") or []):
            if isinstance(n, dict) and n.get("id") == "RELEASE-LOCK":
                if str(n.get("status") or "").lower() in ("completed", "merged"):
                    return True
    if isinstance(pstate, dict):
        stages = pstate.get("stages") or {}
        rel = stages.get("RELEASE-LOCK") if isinstance(stages, dict) else None
        if isinstance(rel, dict) and str(rel.get("status") or "").lower() in ("completed", "merged"):
            return True
    return False


def _parse_overseer_verdict(reply_text: str) -> tuple[str, str]:
    """Extract structured Verdict and Observation summary from an Overseer turn response."""
    verdict = "HEALTHY"
    m_v = re.search(
        r"\*\*Verdict:\*\*\s*`?(HEALTHY|INTERVENED|DELEGATED|ESCALATED|READY_TO_SLEEP)`?",
        reply_text,
        re.IGNORECASE,
    )
    if m_v:
        verdict = m_v.group(1).upper()
    summary = ""
    m_obs = re.search(r"\*\*Observation:\*\*\s*(.+)", reply_text)
    if m_obs:
        summary = m_obs.group(1).strip()
    if not summary:
        for line in reply_text.splitlines():
            clean = line.strip().lstrip("#-* ").strip()
            if clean and not clean.lower().startswith("overseer report"):
                summary = clean
                break
    if len(summary) > 260:
        summary = summary[:257] + "..."
    return verdict, summary


def wake_overseer(
    project_id: str,
    project_dir: Path,
    orch_dir: Path,
    version: str,
    pr_number: int | None = None,
    branch: str = "",
    reason: str = "product_manager_pr_grab",
) -> dict[str, Any]:
    """Transition Overseer to AWAKE for (project, version) when PM detects/grabs a PR or owner wakes it."""
    if not version or not VERSION_DIR_RE.match(version):
        return _default_overseer_state(version=version, project_id=project_id)
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with _OVERSEER_LOCK:
        st = _read_overseer_state(orch_dir, version, project_id=project_id)
        was_awake = st.get("status") in ("awake", "intervening")
        st["project_id"] = project_id or st.get("project_id") or project_dir.name
        st["version"] = version
        if pr_number:
            st["pr_number"] = int(pr_number)
        if branch:
            st["branch"] = branch
        elif not st.get("branch"):
            st["branch"] = f"{version}-spec"
        if not was_awake:
            st["status"] = "awake"
            st["woken_utc"] = now_utc
            st["woken_reason"] = reason
            st["slept_utc"] = None
            st["slept_reason"] = ""
            st["pr_merged_confirmed"] = False
            st["release_lock_completed"] = False
            st["last_error"] = ""
            st["last_heartbeat_utc"] = now_utc
            _write_overseer_state(orch_dir, version, st)
            _append_overseer_journal(
                orch_dir,
                version,
                {
                    "type": "wake",
                    "utc": now_utc,
                    "reason": reason,
                    "pr_number": st.get("pr_number"),
                    "branch": st.get("branch"),
                    "summary": f"Overseer awoken ({reason}) for {version}"
                    + (f" PR #{st['pr_number']}" if st.get("pr_number") else ""),
                },
            )
        else:
            _write_overseer_state(orch_dir, version, st)
    with _CACHE_LOCK:
        _CACHE.clear()
    return st


def sleep_overseer(
    orch_dir: Path,
    version: str,
    reason: str = "release_lock_completed_and_pr_merged",
    release_lock_completed: bool | None = None,
    pr_merged_confirmed: bool | None = None,
) -> dict[str, Any]:
    """Put Overseer back to SLEEP once RELEASE-LOCK finishes and PR is merged (or explicit owner sleep)."""
    if not version or not VERSION_DIR_RE.match(version):
        return _default_overseer_state(version=version)
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    key = (str(orch_dir.resolve()), version)
    with _OVERSEER_LOCK:
        rec = _OVERSEER_ACTIVE.get(key)
        if rec and rec.get("busy"):
            _terminate_pgid_or_pid(rec.get("pgid"), rec.get("pid"))
            rec["busy"] = False
            rec["pid"] = None
            rec["pgid"] = None
        st = _read_overseer_state(orch_dir, version)
        was_sleeping = st.get("status") == "sleeping"
        st["status"] = "sleeping"
        st["busy"] = False
        st["pid"] = None
        st["pgid"] = None
        st["active_trigger"] = ""
        st["slept_utc"] = now_utc
        st["slept_reason"] = reason
        if release_lock_completed is not None:
            st["release_lock_completed"] = bool(release_lock_completed)
        if pr_merged_confirmed is not None:
            st["pr_merged_confirmed"] = bool(pr_merged_confirmed)
        _write_overseer_state(orch_dir, version, st)
        if not was_sleeping:
            _append_overseer_journal(
                orch_dir,
                version,
                {
                    "type": "sleep",
                    "utc": now_utc,
                    "reason": reason,
                    "release_lock_completed": st.get("release_lock_completed", False),
                    "pr_merged_confirmed": st.get("pr_merged_confirmed", False),
                    "summary": f"Overseer put to sleep ({reason}) for {version}.",
                },
            )
    with _CACHE_LOCK:
        _CACHE.clear()
    return st


def detect_overseer_anomalies(
    project_dir: Path,
    orch_dir: Path,
    version: str,
    state_payload: dict[str, Any],
    overseer_state: dict[str, Any],
    pr_merge_info: dict[str, Any] | None = None,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Deterministic zero-token anomaly detector evaluated by the monitor heartbeat while Overseer is awake."""
    now = now_ts if now_ts is not None else time.time()
    anomalies: list[dict[str, Any]] = []
    nodes = [n for n in (state_payload.get("nodes") or []) if isinstance(n, dict)]
    o_key = str(orch_dir.resolve())
    auto_stages = (state_payload.get("automation") or {}).get("stages") or {}
    any_running = False

    for n in nodes:
        nid = str(n.get("id") or "")
        st = str(n.get("status") or "").lower()
        runs = n.get("runs") or []
        last_run = runs[-1] if runs else {}
        run_sig = str(last_run.get("run_id") or last_run.get("completed_utc") or len(runs))

        if st == "running":
            any_running = True
            live = n.get("live") if isinstance(n.get("live"), dict) else {}
            idle_sec = float(live.get("idle_sec") or 0.0)
            live_pid = live.get("pid")
            if isinstance(live_pid, int) and live_pid > 0 and not pid_alive(live_pid):
                anomalies.append({
                    "key": f"dead_pid:{nid}:{live_pid}",
                    "kind": "dead_pid",
                    "severity": "critical",
                    "stage_id": nid,
                    "summary": f"Stage {nid} is marked running but pid={live_pid} is no longer alive.",
                })
            elif idle_sec >= OVERSEER_STALL_IDLE_SEC:
                bucket = int(idle_sec // OVERSEER_STALL_IDLE_SEC)
                anomalies.append({
                    "key": f"stalled_stage:{nid}:{bucket}",
                    "kind": "stalled_stage",
                    "severity": "warning",
                    "stage_id": nid,
                    "summary": f"Stage {nid} has been idle for {int(idle_sec)}s without log/FS progress.",
                })

        if st == "failed" and not n.get("stopped_by_user"):
            anomalies.append({
                "key": f"stage_failed:{nid}:{run_sig}",
                "kind": "stage_failed",
                "severity": "critical",
                "stage_id": nid,
                "summary": f"Stage {nid} failed (exit_reason={n.get('exit_reason') or last_run.get('exit_code') or 'error'}).",
            })

        if n.get("output_truncated") and st not in ("completed", "merged"):
            anomalies.append({
                "key": f"stage_truncated:{nid}:{run_sig}",
                "kind": "stage_truncated",
                "severity": "critical",
                "stage_id": nid,
                "summary": f"Stage {nid} hit output_token_limit without cleanly merging.",
            })

        ready_key = (o_key, version, nid)
        if st == "ready" and not runs and nid in PRIMARY_AUTO_START_STAGES and bool(auto_stages.get(nid)):
            with _OVERSEER_LOCK:
                first_seen = _OVERSEER_READY_SINCE.setdefault(ready_key, now)
            if (now - first_seen) >= OVERSEER_HANDOFF_GRACE_SEC:
                anomalies.append({
                    "key": f"missed_handoff:{nid}:{int(first_seen)}",
                    "kind": "missed_handoff",
                    "severity": "warning",
                    "stage_id": nid,
                    "summary": f"Auto-start stage {nid} has been ready for {int(now - first_seen)}s without launching.",
                })
        else:
            with _OVERSEER_LOCK:
                _OVERSEER_READY_SINCE.pop(ready_key, None)

    wd_health = state_payload.get("watchdog_health") if isinstance(state_payload.get("watchdog_health"), dict) else {}
    if any_running and wd_health and wd_health.get("healthy") is False:
        anomalies.append({
            "key": f"watchdog_unhealthy:{wd_health.get('status') or 'down'}",
            "kind": "watchdog_unhealthy",
            "severity": "warning",
            "stage_id": "WATCHDOG",
            "summary": f"Watchdog unhealthy while pipeline stages are active: {wd_health.get('reason') or wd_health.get('status')}.",
        })

    alerts = state_payload.get("alerts") or []
    if alerts:
        latest_alert = str(alerts[0]).strip()
        if latest_alert and any(
            tok in latest_alert.upper()
            for tok in ("ALERT_PATTERN", "STALL", "CRASH", "DEAD", "KILL", "DISK_LOW", "ACP_ENV_BLOCKER", "TIMEOUT")
        ):
            anomalies.append({
                "key": f"watchdog_alert:{hashlib.sha1(latest_alert.encode('utf-8')).hexdigest()[:12]}",
                "kind": "watchdog_alert",
                "severity": "warning",
                "stage_id": "WATCHDOG",
                "summary": f"Watchdog alert: {latest_alert[:180]}",
            })

    release_done = _is_release_lock_completed(state_payload, state_payload.get("pipeline_state"))
    if release_done and isinstance(pr_merge_info, dict) and pr_merge_info.get("checked") and not pr_merge_info.get("merged"):
        anomalies.append({
            "key": f"release_waiting_merge:{version}:{pr_merge_info.get('state') or 'OPEN'}",
            "kind": "release_waiting_merge",
            "severity": "warning",
            "stage_id": "RELEASE-LOCK",
            "summary": f"RELEASE-LOCK completed for {version}, but GitHub PR is still {pr_merge_info.get('state') or 'OPEN'} (not merged).",
        })

    return anomalies


def _build_overseer_turn_prompt(
    project_id: str,
    project_dir: Path,
    orch_dir: Path,
    version: str,
    trigger: str,
    anomalies: list[dict[str, Any]],
    state_payload: dict[str, Any] | None,
    pr_merge_info: dict[str, Any] | None,
    overseer_state: dict[str, Any],
    remediator_cfg: dict[str, str],
) -> str:
    nodes_summary: list[dict[str, Any]] = []
    if isinstance(state_payload, dict):
        for n in (state_payload.get("nodes") or []):
            if not isinstance(n, dict):
                continue
            nodes_summary.append({
                "id": n.get("id"),
                "kind": n.get("kind"),
                "status": n.get("status"),
                "role_key": n.get("role_key"),
                "output_truncated": bool(n.get("output_truncated")),
                "exit_reason": n.get("exit_reason") or "",
                "stopped_by_user": bool(n.get("stopped_by_user")),
                "live_idle_sec": (n.get("live") or {}).get("idle_sec") if isinstance(n.get("live"), dict) else None,
            })
    wd_health = (state_payload or {}).get("watchdog_health") or {}
    alerts = ((state_payload or {}).get("alerts") or [])[:5]
    context_blob = {
        "project_id": project_id,
        "project_dir": str(project_dir),
        "orch_dir": str(orch_dir),
        "version": version,
        "pr_number": overseer_state.get("pr_number"),
        "branch": overseer_state.get("branch"),
        "trigger": trigger,
        "anomalies": anomalies,
        "release_lock_completed": _is_release_lock_completed(state_payload, (state_payload or {}).get("pipeline_state")),
        "pr_merge_info": pr_merge_info or {},
        "watchdog_health": wd_health,
        "recent_alerts": alerts,
        "stages": nodes_summary,
        "prior_turns": overseer_state.get("turn_count", 0),
        "prior_interventions": overseer_state.get("intervention_count", 0),
        "prior_delegations": overseer_state.get("delegation_count", 0),
        "escalation_remediator_model": remediator_cfg,
    }
    return (
        f"Overseer Wake Turn — Trigger: `{trigger}` for `{project_id}` (`{version}`)\n\n"
        "You sit OUTSIDE the pipeline as a strictly control-plane observer. "
        "Inspect the snapshot below, check logs/files if needed, intervene ONLY if warranted via safe control-plane actions "
        "(using `$WORKFLOW_MONITOR_URL` with `X-CSRF-Token: $WORKFLOW_CSRF_TOKEN` or `tools/orchestrator/{pipeline,watchdog}.py`), "
        "and NEVER edit repository code/specs/art/git history directly. "
        "If an infra, git/merge, tooling, or stubborn remediation issue exceeds control-plane scope, spawn a DIFFERENT agent "
        f"with the higher-capable escalation model (`--provider {remediator_cfg['provider']} --model {remediator_cfg['model']} "
        f"--thinking {remediator_cfg['thinking']}`, also available in `$OVERSEER_ESCALATION_*` env vars), verify its result, "
        "and then resume the pipeline via control-plane action.\n\n"
        "```json\n"
        + json.dumps(context_blob, indent=2, ensure_ascii=False)
        + "\n```\n\n"
        "Finish with the required `### Overseer Report` block."
    )


def trigger_overseer_turn(
    project_id: str,
    project_dir: Path,
    orch_dir: Path,
    version: str,
    trigger: str = "manual_check",
    anomalies: list[dict[str, Any]] | None = None,
    state_payload: dict[str, Any] | None = None,
    pr_merge_info: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Invoke one asynchronous Overseer inspection/intervention turn on its persistent session."""
    if not version or not VERSION_DIR_RE.match(version):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid version: {version}"}

    key = (str(orch_dir.resolve()), version)
    anomalies_list = list(anomalies or [])
    ov_cfg, rem_cfg = _resolve_overseer_models(project_dir, orch_dir, version)

    with _OVERSEER_LOCK:
        cur = _OVERSEER_ACTIVE.get(key)
        if cur and cur.get("busy"):
            return HTTPStatus.CONFLICT, {"error": f"Overseer is already running a turn for {version}."}

        odir = _overseer_dir(orch_dir, version)
        odir.mkdir(parents=True, exist_ok=True)
        st = _read_overseer_state(orch_dir, version, project_id=project_id)
        if st.get("status") == "sleeping":
            now_wake = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            st["woken_utc"] = st.get("woken_utc") or now_wake
            st["woken_reason"] = st.get("woken_reason") or trigger
            st["slept_utc"] = None
            st["slept_reason"] = ""

        session_file_str = str(st.get("session_file") or "").strip()
        is_first_turn = not session_file_str or not Path(session_file_str).is_file()
        if is_first_turn:
            ts_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
            session_file = odir / f"session-{ts_id}.jsonl"
            st["session_file"] = str(session_file)
        else:
            session_file = Path(session_file_str)

        turn_log = odir / "current-turn.log"
        turn_log.write_text("", encoding="utf-8")
        started_ts = time.time()
        st["status"] = "intervening"
        st["busy"] = True
        st["active_trigger"] = trigger
        st["turn_started_ts"] = started_ts
        st["log_file"] = str(turn_log)
        st["last_error"] = ""
        _write_overseer_state(orch_dir, version, st)

        active_rec: dict[str, Any] = {
            "busy": True,
            "pid": None,
            "pgid": None,
            "log_file": str(turn_log),
            "started_ts": started_ts,
            "trigger": trigger,
            "model_cfg": dict(ov_cfg),
            "remediator_cfg": dict(rem_cfg),
        }
        _OVERSEER_ACTIVE[key] = active_rec

    prompt_msg = _build_overseer_turn_prompt(
        project_id=project_id,
        project_dir=project_dir,
        orch_dir=orch_dir,
        version=version,
        trigger=trigger,
        anomalies=anomalies_list,
        state_payload=state_payload,
        pr_merge_info=pr_merge_info,
        overseer_state=st,
        remediator_cfg=rem_cfg,
    )

    append_sys_prompt = ""
    if is_first_turn:
        instr = _load_overseer_profile_instructions(project_dir)
        spec_md = _find_overseer_spec_md(project_dir)
        parts = [f"## Role Profile Instructions (overseer)\n\n{instr}"]
        if spec_md:
            parts.append(f"Canonical role specification: `{spec_md}`.")
        append_sys_prompt = "\n\n".join(parts)

    pf = _find_overseer_profile_json(project_dir)
    use_pi_profile = bool(shutil.which("pi-profile") and pf is not None)
    if use_pi_profile:
        cmd = [
            "pi-profile",
            "overseer",
            "--",
            "-p",
            "--session",
            str(session_file),
            "--provider",
            ov_cfg["provider"],
            "--model",
            ov_cfg["model"],
            "--thinking",
            ov_cfg["thinking"],
            "--approve",
        ]
    else:
        pi_bin = shutil.which("pi") or "pi"
        cmd = [
            pi_bin,
            "-p",
            "--session",
            str(session_file),
            "--tools",
            "read,grep,find,ls,bash",
            "--provider",
            ov_cfg["provider"],
            "--model",
            ov_cfg["model"],
            "--thinking",
            ov_cfg["thinking"],
            "--approve",
        ]
    if append_sys_prompt:
        cmd.extend(["--append-system-prompt", append_sys_prompt])
    cmd.extend(["--", prompt_msg])

    def _worker() -> None:
        env = _clean_pi_child_env()
        if ov_cfg["provider"] == "antigravity":
            env["ANTIGRAVITY_ACP_DANGEROUSLY_SKIP_PERMISSIONS"] = "1"
            env["ANTIGRAVITY_ACP_AUTO_APPROVE"] = "1"
            env["ANTIGRAVITY_ACP_MODE"] = "auto"
        if _SERVER_BASE_URL:
            env["WORKFLOW_MONITOR_URL"] = _SERVER_BASE_URL
        env["WORKFLOW_CSRF_TOKEN"] = CSRF_TOKEN
        env["OVERSEER_ESCALATION_PROVIDER"] = rem_cfg["provider"]
        env["OVERSEER_ESCALATION_MODEL"] = rem_cfg["model"]
        env["OVERSEER_ESCALATION_THINKING"] = rem_cfg["thinking"]

        rc = -1
        err_note = ""
        try:
            with turn_log.open("w", encoding="utf-8", buffering=1) as fh:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(project_dir),
                    stdin=subprocess.DEVNULL,
                    stdout=fh,
                    stderr=subprocess.STDOUT,
                    env=env,
                    start_new_session=True,
                )
                with _OVERSEER_LOCK:
                    active_rec["pid"] = proc.pid
                    try:
                        active_rec["pgid"] = os.getpgid(proc.pid)
                    except OSError:
                        active_rec["pgid"] = proc.pid
                    st_live = _read_overseer_state(orch_dir, version, project_id=project_id)
                    st_live["pid"] = proc.pid
                    st_live["pgid"] = active_rec["pgid"]
                    _write_overseer_state(orch_dir, version, st_live)
                rc = proc.wait()
        except Exception as exc:
            err_note = str(exc)

        reply_text = ""
        if turn_log.is_file():
            reply_text = turn_log.read_text(encoding="utf-8", errors="replace").strip()
        if not reply_text and err_note:
            reply_text = f"Error invoking Overseer: {err_note}"
        elif not reply_text:
            reply_text = f"(Overseer exited with code {rc} without text output.)"

        verdict, summary = _parse_overseer_verdict(reply_text)
        done_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with _OVERSEER_LOCK:
            st_done = _read_overseer_state(orch_dir, version, project_id=project_id)
            # Never auto-sleep on turn finish/failure; sleep only happens via explicit Sleep or RELEASE-LOCK+PR-merged gate.
            if st_done.get("status") != "sleeping":
                st_done["status"] = "awake"
            st_done["busy"] = False
            st_done["pid"] = None
            st_done["pgid"] = None
            st_done["active_trigger"] = ""
            st_done["last_turn_utc"] = done_utc
            st_done["last_turn_trigger"] = trigger
            st_done["last_verdict"] = verdict
            st_done["last_summary"] = summary
            st_done["turn_count"] = int(st_done.get("turn_count") or 0) + 1
            if verdict == "INTERVENED":
                st_done["intervention_count"] = int(st_done.get("intervention_count") or 0) + 1
            elif verdict == "DELEGATED":
                st_done["intervention_count"] = int(st_done.get("intervention_count") or 0) + 1
                st_done["delegation_count"] = int(st_done.get("delegation_count") or 0) + 1
            st_done["last_error"] = err_note if err_note else ("" if rc == 0 else f"Overseer exited with code {rc}")
            _write_overseer_state(orch_dir, version, st_done)

            active_rec["busy"] = False
            active_rec["pid"] = None
            active_rec["pgid"] = None

            _append_overseer_journal(
                orch_dir,
                version,
                {
                    "type": "turn",
                    "utc": done_utc,
                    "trigger": trigger,
                    "verdict": verdict,
                    "exit_code": rc,
                    "model": f"{ov_cfg['provider']}/{ov_cfg['model']} ({ov_cfg['thinking']})",
                    "anomalies": [a.get("summary") for a in anomalies_list[:5]],
                    "summary": summary,
                    "output_tail": reply_text[-1200:],
                },
            )
        with _CACHE_LOCK:
            _CACHE.clear()

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    with _CACHE_LOCK:
        _CACHE.clear()
    return HTTPStatus.OK, {
        "ok": True,
        "started": True,
        "version": version,
        "trigger": trigger,
        "model": ov_cfg,
        "remediator_model": rem_cfg,
    }


def stop_overseer_turn(orch_dir: Path, version: str) -> tuple[int, dict[str, Any]]:
    if not version or not VERSION_DIR_RE.match(version):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid version: {version}"}
    key = (str(orch_dir.resolve()), version)
    stopped = False
    with _OVERSEER_LOCK:
        rec = _OVERSEER_ACTIVE.get(key)
        if rec and rec.get("busy"):
            stopped = _terminate_pgid_or_pid(rec.get("pgid"), rec.get("pid"))
            rec["busy"] = False
            rec["pid"] = None
            rec["pgid"] = None
        st = _read_overseer_state(orch_dir, version)
        if st.get("pid"):
            stopped = _terminate_pgid_or_pid(st.get("pgid"), st.get("pid")) or stopped
        if st.get("status") == "intervening":
            st["status"] = "awake"
        st["busy"] = False
        st["pid"] = None
        st["pgid"] = None
        st["active_trigger"] = ""
        _write_overseer_state(orch_dir, version, st)
    with _CACHE_LOCK:
        _CACHE.clear()
    return HTTPStatus.OK, {"ok": True, "stopped": stopped, "version": version}


def reset_overseer_state(orch_dir: Path, version: str) -> tuple[int, dict[str, Any]]:
    if not version or not VERSION_DIR_RE.match(version):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid version: {version}"}
    stop_overseer_turn(orch_dir, version)
    odir = _overseer_dir(orch_dir, version)
    if odir.is_dir():
        shutil.rmtree(odir, ignore_errors=True)
    with _OVERSEER_LOCK:
        _OVERSEER_ACTIVE.pop((str(orch_dir.resolve()), version), None)
    with _CACHE_LOCK:
        _CACHE.clear()
    return HTTPStatus.OK, {"ok": True, "reset": True, "version": version}


def get_overseer_snapshot(
    project_id: str,
    project_dir: Path | None,
    orch_dir: Path | None,
    version: str,
) -> dict[str, Any]:
    ov_cfg, rem_cfg = _resolve_overseer_models(project_dir, orch_dir, version)
    if not orch_dir or not version or not VERSION_DIR_RE.match(version):
        base = _default_overseer_state(version=version, project_id=project_id)
        base.update({
            "model_cfg": ov_cfg,
            "remediator_cfg": rem_cfg,
            "elapsed_sec": 0,
            "live_output": "",
            "log_rel_path": "",
            "journal": [],
            "profile_found": _find_overseer_profile_json(project_dir) is not None,
        })
        return base

    key = (str(orch_dir.resolve()), version)
    with _OVERSEER_LOCK:
        st = _read_overseer_state(orch_dir, version, project_id=project_id)
        rec = _OVERSEER_ACTIVE.get(key)
        busy = bool(rec and rec.get("busy"))
        if not busy and st.get("busy"):
            pid = st.get("pid")
            if isinstance(pid, int) and pid > 0 and pid_alive(pid):
                busy = True
            else:
                st["busy"] = False
                if st.get("status") == "intervening":
                    st["status"] = "awake"
                st["pid"] = None
                st["pgid"] = None
                _write_overseer_state(orch_dir, version, st)
        started_ts = float((rec or {}).get("started_ts") or st.get("turn_started_ts") or 0.0)
        log_path_str = str((rec or {}).get("log_file") or st.get("log_file") or "")

    live_output = ""
    log_rel = ""
    if log_path_str:
        lp = Path(log_path_str)
        if lp.is_file():
            if busy:
                live_output = safe_read_tail(lp, max_lines=80)
            try:
                log_rel = str(lp.relative_to(orch_dir))
            except ValueError:
                log_rel = ""

    st["busy"] = busy
    if busy:
        st["status"] = "intervening"
    st["model_cfg"] = ov_cfg
    st["remediator_cfg"] = rem_cfg
    st["elapsed_sec"] = int(max(0.0, time.time() - started_ts)) if (busy and started_ts > 0) else 0
    st["live_output"] = live_output
    st["log_rel_path"] = log_rel
    st["journal"] = _read_overseer_journal(orch_dir, version, limit=25)
    st["profile_found"] = _find_overseer_profile_json(project_dir) is not None
    return st


def tick_overseer_watchers(
    config: MonitorConfig,
    now_ts: float | None = None,
    *,
    spawn_turns: bool = True,
) -> list[dict[str, Any]]:
    """Run one deterministic Option-A Overseer heartbeat pass across monitored projects."""
    now = now_ts if now_ts is not None else time.time()
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    events: list[dict[str, Any]] = []
    all_projects = config.get_projects()

    for proj in all_projects:
        if not proj.get("local_cloned") or not proj.get("path"):
            continue
        p_dir = Path(proj["path"])
        o_dir = Path(proj["orch_dir"]) if proj.get("orch_dir") else resolve_orch_dir(p_dir, config.explicit_orch_rel)
        if not o_dir.is_dir():
            continue
        gh_slug = (proj.get("github_slug") or "").strip() or _parse_github_slug(p_dir)

        for ver_dir in sorted(o_dir.iterdir()):
            if not ver_dir.is_dir() or ver_dir.name == "active" or not VERSION_DIR_RE.match(ver_dir.name):
                continue
            version = ver_dir.name
            pstate = safe_read_json(ver_dir / "pipeline-state.json")
            pstate_dict = pstate if isinstance(pstate, dict) else {}
            ov_st = _read_overseer_state(o_dir, version, project_id=str(proj["id"]))

            # 1. Auto-wake if Product Manager has grabbed/started a PR for this version and Overseer hasn't woken yet
            pm_st = (pstate_dict.get("stages") or {}).get("PRODUCT-MANAGER") if isinstance(pstate_dict.get("stages"), dict) else None
            pm_grabbed = isinstance(pm_st, dict) and str(pm_st.get("status") or "").lower() in ("running", "completed")
            if (
                pm_grabbed
                and ov_st.get("status") == "sleeping"
                and not ov_st.get("woken_utc")
                and ov_st.get("slept_reason") != "release_lock_completed_and_pr_merged"
            ):
                pr_raw = pstate_dict.get("pr_number")
                pr_int = int(pr_raw) if isinstance(pr_raw, int) or (isinstance(pr_raw, str) and pr_raw.isdigit()) else None
                ov_st = wake_overseer(
                    project_id=str(proj["id"]),
                    project_dir=p_dir,
                    orch_dir=o_dir,
                    version=version,
                    pr_number=pr_int,
                    branch=str(pstate_dict.get("branch") or f"{version}-spec"),
                    reason="product_manager_pr_grab",
                )
                events.append({"event": "wake", "project": proj["id"], "version": version, "pr_number": pr_int})

            if ov_st.get("status") not in ("awake", "intervening"):
                continue

            # 2. Evaluate pipeline state + sleep gate (RELEASE-LOCK completed AND GitHub PR merged)
            try:
                st_payload = collect_state(
                    project_dir=p_dir,
                    project_id=str(proj["id"]),
                    projects_list=all_projects,
                    requested_version=version,
                    explicit_orch_rel=config.explicit_orch_rel,
                    github_slug=gh_slug or None,
                    local_cloned=True,
                    project_name_override=proj.get("name"),
                    github_url=str(proj.get("github_url") or ""),
                )
            except Exception:
                continue

            release_done = _is_release_lock_completed(st_payload, pstate_dict)
            pr_num = ov_st.get("pr_number") or pstate_dict.get("pr_number")
            pr_int_val: int | None = None
            if pr_num not in (None, ""):
                try:
                    pr_int_val = int(pr_num)
                except (TypeError, ValueError):
                    pr_int_val = None

            pr_merge_info: dict[str, Any] = {"checked": False, "merged": False, "state": "UNKNOWN", "pr_number": pr_int_val}
            if release_done:
                pr_merge_info = _check_pr_merged_status(
                    p_dir,
                    version,
                    pr_number=pr_int_val,
                    github_slug=gh_slug,
                    force_refresh=False,
                )

            with _OVERSEER_LOCK:
                ov_now = _read_overseer_state(o_dir, version, project_id=str(proj["id"]))
                ov_now["last_heartbeat_utc"] = now_utc
                ov_now["release_lock_completed"] = release_done
                ov_now["pr_merged_confirmed"] = bool(pr_merge_info.get("merged"))
                if pr_int_val and not ov_now.get("pr_number"):
                    ov_now["pr_number"] = pr_int_val
                _write_overseer_state(o_dir, version, ov_now)

            # Strict sleep condition: ONLY when RELEASE-LOCK is finished AND PR is merged
            if release_done and pr_merge_info.get("merged"):
                sleep_overseer(
                    o_dir,
                    version,
                    reason="release_lock_completed_and_pr_merged",
                    release_lock_completed=True,
                    pr_merged_confirmed=True,
                )
                events.append({
                    "event": "sleep",
                    "project": proj["id"],
                    "version": version,
                    "pr_number": pr_merge_info.get("pr_number") or pr_int_val,
                })
                continue

            # Skip triggering new turns if one is already running
            snap_key = (str(o_dir.resolve()), version)
            with _OVERSEER_LOCK:
                active_rec = _OVERSEER_ACTIVE.get(snap_key)
                if active_rec and active_rec.get("busy"):
                    continue

            # 3. Deterministic anomaly detection (zero tokens while healthy)
            anomalies = detect_overseer_anomalies(
                project_dir=p_dir,
                orch_dir=o_dir,
                version=version,
                state_payload=st_payload,
                overseer_state=ov_now,
                pr_merge_info=pr_merge_info,
                now_ts=now,
            )
            seen_map = dict(ov_now.get("seen_anomalies") or {})
            fresh_anomalies: list[dict[str, Any]] = []
            for anom in anomalies:
                akey = str(anom.get("key") or "")
                last_seen = float(seen_map.get(akey) or 0.0)
                if (now - last_seen) >= OVERSEER_ANOMALY_COOLDOWN_SEC:
                    fresh_anomalies.append(anom)
                    seen_map[akey] = now

            if fresh_anomalies:
                # Prune very old anomaly keys
                seen_map = {k: v for k, v in seen_map.items() if (now - float(v)) < 86400.0}
                with _OVERSEER_LOCK:
                    ov_upd = _read_overseer_state(o_dir, version, project_id=str(proj["id"]))
                    ov_upd["seen_anomalies"] = seen_map
                    _write_overseer_state(o_dir, version, ov_upd)
                trigger_name = f"anomaly:{fresh_anomalies[0].get('kind') or 'detected'}"
                if spawn_turns:
                    trigger_overseer_turn(
                        project_id=str(proj["id"]),
                        project_dir=p_dir,
                        orch_dir=o_dir,
                        version=version,
                        trigger=trigger_name,
                        anomalies=fresh_anomalies,
                        state_payload=st_payload,
                        pr_merge_info=pr_merge_info,
                    )
                events.append({
                    "event": "anomaly_turn",
                    "project": proj["id"],
                    "version": version,
                    "trigger": trigger_name,
                    "anomalies": fresh_anomalies,
                })
                continue

            # 4. Periodic health check cadence while awake
            check_interval = _overseer_check_interval_sec()
            if check_interval > 0:
                ref_ts = parse_iso_utc(ov_now.get("last_turn_utc")) or parse_iso_utc(ov_now.get("woken_utc")) or 0.0
                if ref_ts > 0 and (now - ref_ts) >= check_interval:
                    if spawn_turns:
                        trigger_overseer_turn(
                            project_id=str(proj["id"]),
                            project_dir=p_dir,
                            orch_dir=o_dir,
                            version=version,
                            trigger="periodic_health_check",
                            anomalies=[],
                            state_payload=st_payload,
                            pr_merge_info=pr_merge_info,
                        )
                    events.append({
                        "event": "periodic_turn",
                        "project": proj["id"],
                        "version": version,
                        "trigger": "periodic_health_check",
                    })
    return events


def _automation_watcher_loop(config: MonitorConfig, stop_event: threading.Event) -> None:
    last_pr_poll = 0.0
    last_overseer_hb = 0.0
    while not stop_event.wait(HANDOFF_POLL_SEC):
        try:
            now = time.monotonic()
            if (now - last_pr_poll) >= AUTO_START_POLL_SEC:
                last_pr_poll = now
                check_and_auto_start_new_prs(config, force_refresh=True)
            check_and_auto_start_handoffs(config)
            if (now - last_overseer_hb) >= OVERSEER_HEARTBEAT_SEC:
                last_overseer_hb = now
                tick_overseer_watchers(config)
        except Exception:
            continue


def stop_pipeline_run(project_dir: Path, version: str, orch_dir: Path | None = None) -> tuple[int, dict[str, Any]]:
    """Invoke `tools/orchestrator/pipeline.py stop` to halt an active pipeline and its version-scoped workers."""
    pipeline_script = project_dir / "tools" / "orchestrator" / "pipeline.py"
    if not pipeline_script.is_file():
        return HTTPStatus.BAD_REQUEST, {"error": f"Pipeline runner not found: {pipeline_script}"}
    if not VERSION_DIR_RE.match(version):
        return HTTPStatus.BAD_REQUEST, {"error": f"Invalid version: {version}"}

    proc = subprocess.run(
        [sys.executable, str(pipeline_script), "stop", "--repo-root", str(project_dir), "--version", version],
        cwd=str(project_dir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=20,
        check=False,
    )
    eff_orch_dir = orch_dir or resolve_orch_dir(project_dir, None)
    launched_stopped = _terminate_launched_procs(eff_orch_dir, version=version, stage_ids=None)
    extra_stopped = _terminate_active_files(eff_orch_dir, stage_ids=None, version=version)
    with _CACHE_LOCK:
        _CACHE.clear()
    if proc.returncode != 0 and not extra_stopped and not launched_stopped:
        return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": proc.stderr.strip() or proc.stdout.strip() or "Failed to stop pipeline"}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        data = {"stopped": True, "version": version}
    if extra_stopped or launched_stopped:
        data["stopped"] = True
        if extra_stopped:
            data["stopped_workers"] = extra_stopped
        if launched_stopped:
            data["stopped_launched"] = sorted(set(launched_stopped))
    return HTTPStatus.OK, data


def _collect_git_refs(project_dir: Path) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """Fetch all local branches, remote tracking branches, and tags in one fast `git for-each-ref` call."""
    local_branches: dict[str, str] = {}
    remote_branches: dict[str, str] = {}
    tags: set[str] = set()
    if not is_git_repo(project_dir):
        return local_branches, remote_branches, tags
    out = run_cmd(
        ["git", "-C", str(project_dir), "for-each-ref", "--format=%(refname)\t%(objectname)"],
        timeout=3.0,
    )
    for line in out.splitlines():
        if "\t" not in line:
            continue
        ref, sha = line.split("\t", 1)
        ref = ref.strip()
        sha = sha.strip()
        if ref.startswith("refs/heads/"):
            local_branches[ref[len("refs/heads/"):]] = sha
        elif ref.startswith("refs/remotes/"):
            remote_branches[ref[len("refs/remotes/"):]] = sha
        elif ref.startswith("refs/tags/"):
            tags.add(ref[len("refs/tags/"):])
    return local_branches, remote_branches, tags


def read_tech_spec_text(
    project_dir: Path,
    worktrees: list[dict[str, str]],
    version: str,
    local_branches: dict[str, str] | None = None,
    remote_branches: dict[str, str] | None = None,
) -> tuple[str | None, str]:
    rel_candidates = (
        Path("docs") / "specs" / f"{version}-technical-spec.md",
        Path("docs") / "specs" / f"{version}-spec.md",
        Path("specs") / f"{version}-technical-spec.md",
    )
    candidates: list[Path] = []
    for rel in rel_candidates:
        for wt in worktrees:
            br = wt.get("branch", "")
            if br in (f"{version}-impl", f"{version}-spec") or br.startswith(f"{version}-"):
                candidates.append(Path(wt["path"]) / rel)
        candidates.append(project_dir / rel)

    for p in candidates:
        if p.is_file():
            try:
                return str(p), p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                pass

    if is_git_repo(project_dir):
        known_refs: set[str] | None = None
        if local_branches is not None or remote_branches is not None:
            known_refs = set(local_branches or ()) | set(remote_branches or ())
        for ref in (f"{version}-impl", f"{version}-spec", f"origin/{version}-impl", f"origin/{version}-spec", "main", "HEAD"):
            if known_refs is not None and ref != "HEAD" and ref not in known_refs:
                continue
            for rel in rel_candidates:
                rel_posix = rel.as_posix()
                out = run_cmd(
                    ["git", "-C", str(project_dir), "show", f"{ref}:{rel_posix}"],
                    timeout=3.0,
                )
                if out and "## Implementation Tickets" in out:
                    return f"git:{ref}:{rel_posix}", out
    return None, ""


def _load_and_parse_tech_spec(
    project_dir: Path,
    worktrees: list[dict[str, str]],
    version: str,
    local_branches: dict[str, str],
    remote_branches: dict[str, str],
) -> tuple[str | None, str, list[dict[str, Any]], list[dict[str, Any]], list[Any], dict[str, Any] | None]:
    """Read, parse, and toolkit-enrich a version's technical spec with fingerprint caching."""
    rel_candidates = (
        Path("docs") / "specs" / f"{version}-technical-spec.md",
        Path("docs") / "specs" / f"{version}-spec.md",
        Path("specs") / f"{version}-technical-spec.md",
    )
    file_fp: str | None = None
    for rel in rel_candidates:
        for wt in worktrees:
            br = wt.get("branch", "")
            if br in (f"{version}-impl", f"{version}-spec") or br.startswith(f"{version}-"):
                cand = Path(wt["path"]) / rel
                if cand.is_file():
                    try:
                        st = cand.stat()
                        file_fp = f"file:{cand}:{st.st_mtime_ns}:{st.st_size}"
                        break
                    except OSError:
                        pass
        if file_fp:
            break
        cand = project_dir / rel
        if cand.is_file():
            try:
                st = cand.stat()
                file_fp = f"file:{cand}:{st.st_mtime_ns}:{st.st_size}"
                break
            except OSError:
                pass

    if file_fp is None:
        head_sha = next((w.get("head") or "" for w in worktrees if Path(w.get("path", "")).resolve() == project_dir.resolve()), "")
        ref_parts = [
            f"{r}={local_branches.get(r) or remote_branches.get(r) or ''}"
            for r in (f"{version}-impl", f"{version}-spec", f"origin/{version}-impl", f"origin/{version}-spec", "main")
        ]
        ref_parts.append(f"HEAD={head_sha}")
        file_fp = "git:" + "|".join(ref_parts)

    cache_key = (str(project_dir.resolve()), version, file_fp)
    with _SPEC_PARSE_CACHE_LOCK:
        cached = _SPEC_PARSE_CACHE.get(cache_key)
    if cached is not None:
        c_path, c_text, c_tickets, c_groups, c_parsed = cached
        mods = load_orchestrator_modules(project_dir)
        tickets_copy = [
            {
                **t,
                "depends_on": list(t.get("depends_on") or []),
                "checks": list(t.get("checks") or []),
                "owns": list(t.get("owns") or []),
                "shared_edits": list(t.get("shared_edits") or []),
            }
            for t in c_tickets
        ]
        groups_copy = [{**g, "tickets": list(g.get("tickets") or [])} for g in c_groups]
        return c_path, c_text, tickets_copy, groups_copy, list(c_parsed), mods

    spec_path, spec_text = read_tech_spec_text(
        project_dir,
        worktrees,
        version,
        local_branches=local_branches,
        remote_branches=remote_branches,
    )
    spec_tickets, spec_groups = parse_tech_spec(spec_text)
    parsed_toolkit_specs, orch_mods = enrich_tickets_with_toolkit(project_dir, spec_path, spec_text, spec_tickets)

    stored_tickets = [
        {
            **t,
            "depends_on": list(t.get("depends_on") or []),
            "checks": list(t.get("checks") or []),
            "owns": list(t.get("owns") or []),
            "shared_edits": list(t.get("shared_edits") or []),
        }
        for t in spec_tickets
    ]
    stored_groups = [{**g, "tickets": list(g.get("tickets") or [])} for g in spec_groups]
    with _SPEC_PARSE_CACHE_LOCK:
        if len(_SPEC_PARSE_CACHE) >= _SPEC_PARSE_CACHE_MAX:
            _SPEC_PARSE_CACHE.clear()
        _SPEC_PARSE_CACHE[cache_key] = (spec_path, spec_text, stored_tickets, stored_groups, list(parsed_toolkit_specs))

    return spec_path, spec_text, spec_tickets, spec_groups, parsed_toolkit_specs, orch_mods


def strip_md_links(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("`", "").replace("**", "")
    return re.sub(r"\s+", " ", text).strip()


def parse_tech_spec(spec_text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse ## Implementation Tickets and ### Execution Plan from a technical spec."""
    if not spec_text:
        return [], []

    lines = spec_text.splitlines()
    tickets: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []

    in_tickets = False
    in_exec_plan = False

    for line in lines:
        stripped = line.strip()
        if re.match(r"^##\s+Implementation Tickets\b", stripped, re.I):
            in_tickets = True
            in_exec_plan = False
            continue
        if re.match(r"^#{2,3}\s+Execution Plan\b", stripped, re.I):
            in_tickets = False
            in_exec_plan = True
            continue
        if (in_tickets or in_exec_plan) and re.match(r"^##\s+", stripped):
            in_tickets = False
            in_exec_plan = False
            continue

        if in_tickets and stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) >= 5:
                tid = strip_md_links(cells[0])
                if TICKET_ID_RE.match(tid):
                    title = strip_md_links(cells[1])
                    owner = strip_md_links(cells[2])
                    scope_raw = strip_md_links(cells[3])
                    deps_raw = strip_md_links(cells[4])
                    deps = [d for d in re.findall(r"\b[A-Z]{2,10}-\d+(?:[A-Z0-9-]*[A-Z0-9])?\b", deps_raw) if d != tid]
                    acs = re.findall(r"\b(?:AC|F|ART|REQ)-\d+\b", cells[5]) if len(cells) > 5 else []
                    checks = (
                        re.findall(r"\b(?:T-CORE|T-ENG|T-TOOL|LINT-ART|PT|TEST|QA|CHK)-\d+\b", cells[6])
                        if len(cells) > 6
                        else []
                    )
                    tickets.append({
                        "id": tid,
                        "title": title,
                        "owner": owner,
                        "scope": scope_raw[:420] + ("..." if len(scope_raw) > 420 else ""),
                        "depends_on": deps,
                        "acs_count": len(set(acs)),
                        "checks": sorted(set(checks))[:12],
                        "owns": [],
                        "shared_edits": [],
                        "hardware_notes": "",
                        "verification_cmd": "",
                    })

        if in_exec_plan and stripped.startswith("|"):
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if len(cells) >= 3:
                gname_raw = strip_md_links(cells[0]).strip("`* ")
                if re.match(r"^(?:(?:Group|Stage|Wave|Phase)\s*#?\s*\d+|\d+)(?:\b|$)", gname_raw, re.I):
                    gtickets = re.findall(r"\b[A-Z]{2,10}-\d+(?:[A-Z0-9-]*[A-Z0-9])?\b", cells[1])
                    if gtickets:
                        gname = f"Group {gname_raw}" if re.fullmatch(r"\d+", gname_raw) else gname_raw
                        parallel = cells[2].strip().lower() in ("yes", "true", "parallel")
                        notes = strip_md_links(cells[3]) if len(cells) > 3 else ""
                        groups.append({
                            "name": gname,
                            "tickets": gtickets,
                            "parallel": parallel,
                            "notes": notes[:280] + ("..." if len(notes) > 280 else ""),
                        })

    return tickets, groups


def enrich_tickets_with_toolkit(
    project_dir: Path,
    spec_path: str | None,
    spec_text: str,
    spec_tickets: list[dict[str, Any]],
) -> tuple[list[Any], dict[str, Any] | None]:
    """Use the project's tools/orchestrator/build_ticket_brief.py when available for exact Owns/Shared edits."""
    mods = load_orchestrator_modules(project_dir)
    if not mods or not spec_text:
        return [], mods

    brief_mod = mods["brief"]
    tmp_path: Path | None = None
    try:
        if spec_path and not spec_path.startswith("git:") and Path(spec_path).is_file():
            target = Path(spec_path)
        else:
            with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
                tf.write(spec_text)
                tmp_path = Path(tf.name)
            target = tmp_path

        parsed_specs = brief_mod.parse_technical_spec_tickets(target)
        by_id = {t.ticket_id: t for t in parsed_specs}
        for t in spec_tickets:
            ps = by_id.get(t["id"])
            if ps:
                t["owns"] = list(ps.owns)
                t["shared_edits"] = list(ps.shared_edits)
                t["hardware_notes"] = ps.hardware_notes
                t["verification_cmd"] = ps.verification_cmd
                t["role_key"] = ps.role_key
        return parsed_specs, mods
    except Exception:
        return [], mods
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def parse_log_metadata(
    log_path: Path,
    orch_dir: Path,
    exit_markers: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract dispatch header and exit footer from orchestrator child logs (v5.0 & v5.1+ formats)."""
    stat = log_path.stat()
    size = stat.st_size
    mtime_ns = stat.st_mtime_ns
    try:
        resolved_log = str(log_path.resolve())
        resolved_orch = str(orch_dir.resolve())
    except OSError:
        resolved_log = str(log_path)
        resolved_orch = str(orch_dir)

    marker_sig = ""
    if exit_markers:
        parts = [
            (
                f"{em_tid}:{em_val.get('run_id')}:{em_val.get('exit_code')}:{em_val.get('completed_utc')}:"
                f"{em_val.get('output_truncated')}:{em_val.get('exit_reason')}:{em_val.get('stopped_by_user')}:"
                f"{em_val.get('termination_reason')}"
            )
            for em_tid, em_val in exit_markers.items()
            if isinstance(em_val, dict)
        ]
        if parts:
            marker_sig = "|".join(sorted(parts))

    cache_key = (f"{resolved_orch}|{resolved_log}", mtime_ns, size, marker_sig)
    with _LOG_META_CACHE_LOCK:
        cached_meta = _LOG_META_CACHE.get(cache_key)
    if cached_meta is not None:
        return dict(cached_meta)

    head_text = ""
    tail_text = ""
    try:
        with log_path.open("rb") as f:
            head_text = f.read(8192).decode("utf-8", errors="replace")
            if size > 8192:
                f.seek(max(0, size - 32768))
                tail_text = f.read(32768).decode("utf-8", errors="replace")
            else:
                tail_text = head_text
    except Exception:
        pass

    def find_field(text: str, key: str) -> str | None:
        m = re.search(rf"^{re.escape(key)}:\s*(.+)$", text, re.M)
        return m.group(1).strip() if m else None

    raw_ticket_id = find_field(head_text, "Ticket ID")
    ts_name_match = re.match(r"^([A-Z0-9][A-Z0-9._-]+?)-\d{8}-\d{6}\.log$", log_path.name)
    ticket_id = raw_ticket_id or (ts_name_match.group(1) if ts_name_match else log_path.stem)

    dispatch_utc = find_field(head_text, "Dispatch UTC")
    raw_run_id = find_field(head_text, "Run ID")
    run_id = raw_run_id or log_path.stem
    attempt_str = find_field(head_text, "Attempt")
    role_raw = find_field(head_text, "Role Profile") or ""
    runtime_raw = find_field(head_text, "Runtime") or ""
    model_raw = find_field(head_text, "Model Route") or ""
    branch = find_field(head_text, "Branch")
    worktree = find_field(head_text, "Worktree")
    base_sha = find_field(head_text, "Base SHA") or ""
    caused_by = find_field(head_text, "Caused By") or find_field(head_text, "Attached To") or ""

    role = ""
    if role_raw:
        paren_m = re.search(r"\(([^)]+)\)", role_raw)
        if "/" in role_raw and paren_m:
            role = paren_m.group(1).strip()
        else:
            role = role_raw.split("(")[0].strip()

    runtime = ""
    provider = ""
    model = ""
    thinking = ""
    if runtime_raw:
        rm = RUNTIME_LINE_RE.match(runtime_raw.strip())
        if rm:
            runtime = rm.group("runtime") or ""
            meta_str = rm.group("meta") or ""
            pm = re.search(r"provider=([^,\s)]+)", meta_str)
            mm = re.search(r"model=([^,\s)]+)", meta_str)
            tm = re.search(r"thinking=([^,\s)]+)", meta_str)
            if pm:
                provider = pm.group(1)
            if mm:
                model = mm.group(1)
            if tm:
                thinking = tm.group(1)
    if not model and model_raw:
        prov_match = re.search(r"--provider\s+([^\s]+)", model_raw)
        if prov_match:
            provider = prov_match.group(1)
        model_match = re.search(r"--model\s+([^\s]+)", model_raw)
        model = model_match.group(1) if model_match else model_raw.split("(")[0].strip()
        think_match = re.search(r"--thinking\s+([^\s]+)", model_raw)
        if think_match:
            thinking = think_match.group(1)

    exit_code: int | None = None
    completed_utc: str | None = None

    footer_matches = list(EXIT_FOOTER_RE.finditer(tail_text))
    if footer_matches:
        last_m = footer_matches[-1]
        try:
            exit_code = int(last_m.group(1))
        except ValueError:
            exit_code = None
        completed_utc = last_m.group(2).strip()
    else:
        exit_code_str = find_field(tail_text, "Exit Code")
        completed_utc = find_field(tail_text, "Completed UTC")
        if exit_code_str is not None:
            try:
                exit_code = int(exit_code_str)
            except ValueError:
                exit_code = None

    marker_output_truncated = False
    marker_exit_reason = ""
    stopped_by_user = False
    termination_reason = ""
    if exit_markers and ticket_id in exit_markers:
        em = exit_markers[ticket_id]
        if em.get("run_id") == run_id or str(log_path) == str(em.get("log_file", "")):
            if exit_code is None and isinstance(em.get("exit_code"), int):
                exit_code = em["exit_code"]
            if not completed_utc and em.get("completed_utc"):
                completed_utc = str(em["completed_utc"])
            if em.get("output_truncated"):
                marker_output_truncated = True
            if em.get("exit_reason"):
                marker_exit_reason = str(em["exit_reason"])
            if em.get("stopped_by_user"):
                stopped_by_user = True
            if em.get("termination_reason"):
                termination_reason = str(em["termination_reason"])

    start_ts = parse_iso_utc(dispatch_utc)
    end_ts = parse_iso_utc(completed_utc)
    duration_sec = int(end_ts - start_ts) if (start_ts and end_ts and end_ts >= start_ts) else None
    output_truncated = bool(
        marker_output_truncated
        or OUTPUT_TRUNCATED_RE.search(head_text)
        or OUTPUT_TRUNCATED_RE.search(tail_text)
    )
    exit_reason = (
        marker_exit_reason
        or ("output_token_limit" if (output_truncated and exit_code != 0) else "")
        or termination_reason
        or ("stopped_by_user" if stopped_by_user else "")
    )
    is_dispatch_log = bool(
        "=== ORCHESTRATOR CHILD DISPATCH ===" in head_text
        or raw_ticket_id is not None
        or raw_run_id is not None
        or dispatch_utc is not None
        or bool(role_raw)
        or bool(footer_matches)
        or exit_code is not None
        or ts_name_match is not None
    )

    try:
        rel_log = str(log_path.relative_to(orch_dir))
    except ValueError:
        rel_log = log_path.name

    result = {
        "ticket_id": ticket_id,
        "run_id": run_id,
        "attempt": attempt_str or "",
        "role": role,
        "runtime": runtime,
        "provider": provider,
        "model": model,
        "thinking": thinking,
        "branch": branch or "",
        "worktree": worktree or "",
        "base_sha": base_sha,
        "caused_by": caused_by,
        "dispatch_utc": dispatch_utc,
        "completed_utc": completed_utc,
        "duration_sec": duration_sec,
        "exit_code": exit_code,
        "output_truncated": output_truncated,
        "exit_reason": exit_reason,
        "stopped_by_user": stopped_by_user,
        "termination_reason": termination_reason,
        "is_dispatch_log": is_dispatch_log,
        "size_bytes": size,
        "mtime": stat.st_mtime,
        "rel_path": rel_log,
    }
    with _LOG_META_CACHE_LOCK:
        if len(_LOG_META_CACHE) >= _LOG_META_CACHE_MAX:
            _LOG_META_CACHE.clear()
        _LOG_META_CACHE[cache_key] = dict(result)
    return result


def get_worktree_git_info(
    project_dir: Path | None,
    wt_path: Path | None,
    branch_name: str,
    base_sha: str | None = None,
    existing_branches: set[str] | None = None,
    wt_status_cache: dict[str, list[dict[str, str]]] | None = None,
) -> dict[str, Any]:
    changes: list[dict[str, str]] = []
    has_wt = bool(wt_path and wt_path.is_dir())
    if has_wt and wt_path is not None:
        wt_key = str(wt_path)
        if wt_status_cache is not None and wt_key in wt_status_cache:
            changes = list(wt_status_cache[wt_key])
        else:
            status_out = run_cmd(["git", "--no-optional-locks", "-C", wt_key, "status", "--short"], timeout=3.0)
            for line in status_out.splitlines():
                if len(line) >= 4:
                    code = line[:2].strip() or "?"
                    fpath = line[3:].strip()
                    changes.append({"status": code, "path": fpath})
            if wt_status_cache is not None:
                wt_status_cache[wt_key] = list(changes)

    if not has_wt and (project_dir is None or not is_git_repo(project_dir)):
        return {"exists": False}

    # Fast-path: skip spawning `git log` for branches that don't exist locally
    if not has_wt and existing_branches is not None and branch_name not in existing_branches:
        return {"exists": False}

    git_root = str(wt_path) if has_wt else str(project_dir)
    ref = "HEAD" if has_wt else branch_name
    log_out = run_cmd(["git", "-C", git_root, "log", "--format=%h|%s|%ci", "-n", "5", ref], timeout=3.0)
    commits: list[dict[str, str]] = []
    for line in log_out.splitlines():
        parts = line.split("|", 2)
        if len(parts) == 3:
            commits.append({"sha": parts[0], "subject": parts[1], "date": parts[2]})

    if not has_wt and not commits:
        return {"exists": False}

    ahead_count = 0
    if base_sha:
        cnt = run_cmd(["git", "-C", git_root, "rev-list", "--count", f"{base_sha}..{ref}"], timeout=3.0).strip()
        if cnt.isdigit():
            ahead_count = int(cnt)

    return {
        "exists": True,
        "dirty_count": len(changes),
        "changes": changes[:80],
        "commits": commits,
        "ahead_count": ahead_count,
    }


def get_live_processes(project_name: str) -> list[dict[str, Any]]:
    out = run_cmd(["ps", "-eo", "pid,ppid,pcpu,pmem,etime,tty,args"], timeout=3.0)
    procs: list[dict[str, Any]] = []
    role_tokens = (
        "implementer",
        "designer",
        "technical-artist",
        "character-artist",
        "art-reviewer",
        "code-reviewer",
        "art-auditor",
        "software-architect",
        "product-manager",
        "reviewer",
        "qa",
    )
    orch_cli_tokens = (
        "orchestrator/dispatch.py",
        "orchestrator/audit.py",
        "orchestrator/build_ticket_brief.py",
        "orchestrator/pipeline.py",
    )
    pipeline_tokens = (
        "sync_win_mirror.sh",
        "run_ue_steps.py",
        "run_playtests.py",
        "build_all_meshes.py",
        "pack_pbr_maps.py",
        "render_contact_sheets.py",
        "verify-all.sh",
        "run_gates.py",
    )

    my_pid = os.getpid()
    proj_low = project_name.lower()

    for line in out.splitlines()[1:]:
        parts = line.strip().split(None, 6)
        if len(parts) < 7:
            continue
        pid_s, ppid_s, cpu, mem, etime, tty, args = parts
        if not pid_s.isdigit() or int(pid_s) == my_pid:
            continue
        low = args.lower()
        kind = None
        if "subagent_watchdog.py" in low or "orchestrator/watchdog.py" in low or ("watchdog.py" in low and "run" in low):
            kind = "watchdog"
        elif any(tok in low for tok in orch_cli_tokens):
            kind = "orchestrator_cli"
        elif any(tok in low for tok in pipeline_tokens):
            kind = "pipeline_worker"
        elif "pi-profile" in low and any(r in low for r in role_tokens):
            kind = "subagent"
        elif "orchestrator child exit" in low or "__prompt_placeholder__" in low or (proj_low and proj_low in low and "agent-workflow-monitor" not in low):
            kind = "subagent_wrapper"
        elif (
            re.search(r"(^|/)(pi|claude|codex)(\s|$)", low)
            or "pi-profile" in low
            or "agy acp" in low
        ):
            kind = "agent_runtime"

        if kind:
            short_cmd = args if len(args) <= 140 else args[:137] + "..."
            procs.append({
                "pid": int(pid_s),
                "ppid": int(ppid_s) if ppid_s.isdigit() else 0,
                "cpu": float(cpu),
                "mem": float(mem),
                "etime": etime,
                "tty": tty,
                "kind": kind,
                "cmd": short_cmd,
                "_full_cmd": args,
            })
    return procs


def evaluate_watchdog_health(orch_dir: Path, status_json: dict[str, Any], now: float) -> dict[str, Any]:
    """Evaluate watchdog liveness and heartbeat freshness matching watchdog v5.0/v5.1 rules."""
    state = str(status_json.get("state") or "OFFLINE")
    version = str(status_json.get("version") or "")
    interval_sec = int(status_json.get("interval_sec") or 30)
    updated_utc = status_json.get("updated_utc")
    updated_ts = parse_iso_utc(updated_utc)
    age_sec = int(max(0.0, now - updated_ts)) if updated_ts is not None else None

    pid = int(status_json.get("watchdog_pid") or 0)
    pid_path = orch_dir / "watchdog.pid"
    if pid_path.is_file():
        try:
            parts = pid_path.read_text(encoding="utf-8", errors="replace").strip().split()
            if parts and parts[0].isdigit():
                pid = int(parts[0])
        except OSError:
            pass

    alive = pid_alive(pid) if pid > 0 else False
    stale_limit = 2 * max(1, interval_sec) + 5
    stale = bool(state == "RUNNING" and (age_sec is None or age_sec > stale_limit))
    healthy = bool(state == "RUNNING" and alive and not stale)

    reason = "healthy"
    if state != "RUNNING":
        reason = state.lower()
    elif not alive:
        reason = f"pid {pid} not alive"
    elif stale:
        reason = f"heartbeat stale ({age_sec}s > {stale_limit}s)"

    return {
        "healthy": healthy,
        "stale": stale,
        "pid_alive": alive,
        "pid": pid,
        "state": state,
        "version": version,
        "interval_sec": interval_sec,
        "age_sec": age_sec,
        "reason": reason,
        "win_probe_ok": status_json.get("win_probe_ok", True),
        "crash_dialogs": status_json.get("crash_dialogs") or [],
    }


def find_brief_file(orch_dir: Path, version: str, ticket_id: str, active_meta: dict[str, Any] | None) -> tuple[str | None, int]:
    """Locate compiled Ticket Context Packet markdown for a ticket."""
    candidates: list[Path] = []
    if active_meta and active_meta.get("brief_file"):
        candidates.append(Path(str(active_meta["brief_file"])))
    briefs_dir = orch_dir / version / "briefs"
    candidates.append(briefs_dir / f"{ticket_id}.md")
    if briefs_dir.is_dir():
        for p in sorted(briefs_dir.glob(f"{ticket_id}*.md")):
            candidates.append(p)

    orch_resolved = orch_dir.resolve()
    for p in candidates:
        if p.is_file():
            try:
                rel = str(p.resolve().relative_to(orch_resolved))
                return rel, p.stat().st_size
            except Exception:
                continue
    return None, 0


GATE_SECTION_RE = re.compile(
    r"##\s+Gate:\s*(?P<name>[^\n]+)\n(?P<body>(?:(?!##\s+Gate:)[\s\S])*?)(?=\n##\s+Gate:|\Z)",
    re.MULTILINE,
)
GATE_DECISION_RE = re.compile(r"\*\*Decision:\*\*\s*\*\*(PASS|FAIL|BLOCKED)\*\*", re.IGNORECASE)
GATE_FINDINGS_RE = re.compile(
    r"\*\*Findings:\*\*\s*Critical=(\d+),\s*High=(\d+),\s*Medium=(\d+),\s*Low=(\d+)",
    re.IGNORECASE,
)
ARCH_STEP_GATES_RE = re.compile(
    r"\[ARCHITECT-STEP\]\s*GATES:\s*RA=(PASS|FAIL|BLOCKED)\s+SP=(PASS|FAIL|BLOCKED)(?:\s+findings=(\d+))?",
    re.IGNORECASE,
)
ARCH_STEP_COLD_RE = re.compile(
    r"\[ARCHITECT-STEP\]\s*COLD-REVIEW:\s*pass=(\d+)\s+status=([A-Z_-]+)(?:\s+findings=(\d+))?(?:\s+accepted=(\d+))?(?:\s+rejected=(\d+))?(?:\s+summary=(.+))?",
    re.IGNORECASE,
)
ARCH_STEP_APPROVED_RE = re.compile(
    r"\[ARCHITECT-STEP\]\s*(?:PUSHED|APPROVED):\s*pushed=(\w+)(?:\s+delegated_decisions=(\d+))?",
    re.IGNORECASE,
)
PM_STEP_GATES_RE = re.compile(
    r"\[PM-STEP\]\s*GATES:\s*PS=(PASS|FAIL|BLOCKED)\s+AI=(PASS|FAIL|BLOCKED)(?:\s+findings=(\d+))?",
    re.IGNORECASE,
)
PM_STEP_COLD_RE = re.compile(
    r"\[PM-STEP\]\s*COLD-REVIEW:\s*pass=(\d+)\s+status=([A-Z_-]+)(?:\s+findings=(\d+))?(?:\s+accepted=(\d+))?(?:\s+rejected=(\d+))?(?:\s+summary=(.+))?",
    re.IGNORECASE,
)
PM_STEP_HANDOFF_RE = re.compile(
    r"\[PM-STEP\]\s*(?:PUSHED|HANDOFF):\s*pushed=(\w+)",
    re.IGNORECASE,
)
SPEC_APPROVED_RE = re.compile(r"^\s*\*{0,2}Status\s*:?\*{0,2}\s*:?\s*Approved\b", re.IGNORECASE | re.MULTILINE)


def _read_latest_run_log(orch_dir: Path, runs: list[dict[str, Any]], max_bytes: int = 262144) -> str:
    if not runs:
        return ""
    latest_rel = runs[-1].get("rel_path")
    if not latest_rel:
        return ""
    lp = orch_dir / latest_rel
    if not lp.is_file():
        return ""
    try:
        st = lp.stat()
        key = (str(lp.resolve()), st.st_mtime_ns, st.st_size, max_bytes)
        with _LOG_TAIL_CACHE_LOCK:
            cached = _LOG_TAIL_CACHE.get(key)
        if cached is not None:
            return cached
        with lp.open("rb") as fh:
            if st.st_size > max_bytes:
                fh.seek(st.st_size - max_bytes)
            text = fh.read().decode("utf-8", errors="replace")
        with _LOG_TAIL_CACHE_LOCK:
            if len(_LOG_TAIL_CACHE) >= _LOG_TAIL_CACHE_MAX:
                _LOG_TAIL_CACHE.clear()
            _LOG_TAIL_CACHE[key] = text
        return text
    except OSError:
        return ""


def _extract_gate_results(log_text: str) -> tuple[dict[str, dict[str, Any]], int]:
    """Parse all `## Gate: ...` blocks from `quality-gates/run_gates.py` log output."""
    gates_map: dict[str, dict[str, Any]] = {}
    gate_runs = 0
    for m in GATE_SECTION_RE.finditer(log_text):
        gname = m.group("name").strip()
        body = m.group("body")
        dec_m = GATE_DECISION_RE.search(body)
        if not dec_m:
            continue
        decision = dec_m.group(1).upper()
        f_m = GATE_FINDINGS_RE.search(body)
        findings = (
            {
                "critical": int(f_m.group(1)),
                "high": int(f_m.group(2)),
                "medium": int(f_m.group(3)),
                "low": int(f_m.group(4)),
            }
            if f_m
            else None
        )
        low = gname.lower()
        if "requirement" in low or "architecture" in low:
            key = "RA"
        elif "security" in low or "privacy" in low:
            key = "SP"
        elif "quality" in low and "art" not in low:
            key = "CQ"
        elif "correctness" in low or "maintainability" in low:
            key = "RC"
        elif "art" in low and "quality" in low:
            key = "AQ"
        elif "art" in low and "inventory" in low:
            key = "AI"
        elif "product" in low and "spec" in low:
            key = "PS"
        else:
            key = gname[:12]
        has_warnings = bool(decision == "PASS" and findings and findings.get("medium", 0) > 0)
        gates_map[key] = {
            "key": key,
            "name": gname,
            "decision": decision,
            "findings": findings,
            "has_warnings": has_warnings,
        }
        gate_runs += 1
    return gates_map, gate_runs


def parse_ticket_substeps(
    orch_dir: Path,
    node: dict[str, Any],
) -> dict[str, Any]:
    """Extract live Context, Authoring, Verification, Shift-Left Gates, and Merge sub-steps for an ARCH-NNN ticket."""
    st = node["status"]
    runs = node.get("runs") or []
    git = node.get("git") or {}
    log_text = _read_latest_run_log(orch_dir, runs)
    role_key = node.get("role_key") or ""

    # 1. Context & Worktree
    has_brief = bool(node.get("brief_rel_path"))
    has_wt = bool(git.get("exists"))
    if has_brief or has_wt or runs:
        ctx_st = "completed"
        ctx_det = "Packet + WT" if (has_brief and has_wt) else ("Packet ready" if has_brief else "Worktree ready")
    else:
        ctx_st = "pending"
        ctx_det = "Queued"

    # 2. Authoring & Commits
    ahead = int(git.get("ahead_count") or 0)
    dirty = int(git.get("dirty_count") or 0)
    if ahead > 0 and st in ("completed", "merged"):
        auth_st = "completed"
        auth_det = f"{ahead} commit{'s' if ahead != 1 else ''}"
    elif st == "running":
        auth_st = "running"
        auth_det = f"{dirty} edited" if dirty else (f"{ahead} committed" if ahead else "Authoring...")
    elif st == "failed":
        auth_st = "failed"
        auth_det = f"{dirty} dirty / {ahead} commits" if (dirty or ahead) else "Failed"
    elif st in ("completed", "merged"):
        auth_st = "completed"
        auth_det = "Committed"
    else:
        auth_st = "pending"
        auth_det = "Not started"

    # 3. Focused Verification & Intermediate Render Checkpoints
    is_art_role = role_key in ("technical-artist", "character-artist", "designer")
    has_preview = bool(re.search(r"Saved/Previews/|contact.?sheet|render\s+checkpoint|swatch", log_text, re.I))
    verify_pass_m = re.findall(r"(?:PASS|passed|Ran\s+\d+\s+tests?.*?\bOK\b|0\s+failed)", log_text, re.I)
    verify_fail_m = re.findall(r"(?:\bFAIL(?:ED)?\b|AssertionError|exit\s+code\s+[1-9])", log_text)
    has_verify_cmd = bool(re.search(r"verify-all\.sh|unittest|pytest|lint_art\.py|T-CORE-|T-ENG-|LINT-ART-|PT-\d+", log_text))
    if st in ("completed", "merged"):
        ver_st = "completed"
        if is_art_role and has_preview:
            ver_det = "Checks + Previews PASS"
        elif verify_pass_m:
            ver_det = "Checks PASS"
        else:
            ver_det = "Verified"
    elif st == "running" and (has_verify_cmd or has_preview):
        ver_st = "running"
        ver_det = "Previews + checks..." if (is_art_role and has_preview) else "Running checks..."
    elif st == "failed" and verify_fail_m:
        ver_st = "failed"
        ver_det = "Check failure"
    else:
        ver_st = "pending"
        ver_det = "Tests + Previews" if is_art_role else "Focused checks"

    # 4. Shift-Left Deterministic Quality Gates (CQ / RC / SP)
    gates_map, gate_runs = _extract_gate_results(log_text)
    if gates_map:
        all_pass = all(g["decision"] == "PASS" for g in gates_map.values())
        any_fail = any(g["decision"] in ("FAIL", "BLOCKED") for g in gates_map.values())
        g_st = "completed" if all_pass else ("running" if (st == "running" and any_fail) else "failed")
        parts: list[str] = []
        for k, g in gates_map.items():
            med = int((g.get("findings") or {}).get("medium", 0) or 0)
            if g["decision"] == "PASS" and med > 0:
                parts.append(f"{k}: PASS ({med} MED)")
            else:
                parts.append(f"{k}: {g['decision']}")
        g_det = " · ".join(parts)
    elif "run_gates.py" in log_text and st == "running":
        g_st = "running"
        g_det = "Running CQ/RC/SP..."
    elif st in ("completed", "merged"):
        g_st = "completed"
        g_det = "Shift-left PASS"
    else:
        g_st = "pending"
        g_det = "CQ · RC · SP"

    # 5. Audit & Merge to vX.Y.Z-impl
    has_report = bool(re.search(r"##\s*Completion\s+Report|Verification\s+Results", log_text, re.I))
    if st == "merged":
        m_st = "completed"
        m_det = "Merged"
    elif st == "completed":
        m_st = "running" if not has_report else "completed"
        m_det = "Ready to merge"
    elif st == "failed":
        m_st = "failed"
        m_det = "Audit blocked"
    else:
        m_st = "pending"
        m_det = "Pending merge"

    substeps = [
        {"id": "author", "label": "Authoring", "status": auth_st, "detail": auth_det},
        {"id": "verify", "label": "Verification", "status": ver_st, "detail": ver_det},
        {"id": "gates", "label": "Shift-Left Gates", "status": g_st, "detail": g_det},
        {"id": "merge", "label": "Audit & Merge", "status": m_st, "detail": m_det},
    ]
    metrics = [
        {"label": "Context Packet", "value": ctx_det},
        {"label": "Shift-Left Runs", "value": str(gate_runs) if gate_runs else "0"},
        {"label": "Render Checkpoint", "value": "Detected" if has_preview else ("N/A" if not is_art_role else "Pending")},
        {"label": "Completion Report", "value": "Present" if has_report else "Pending"},
    ]
    return {
        "title": f"{node['id']} Gate & Verification Breakdown",
        "substeps": substeps,
        "gates": list(gates_map.values()),
        "metrics": metrics,
        "notes": [],
    }


def parse_orchestrator_substeps(
    watchdog_health: dict[str, Any],
    ticket_nodes: list[dict[str, Any]],
    node_status_map: dict[str, str],
    orch_status: str,
) -> dict[str, Any]:
    """Build live phase breakdown for the Orchestrator stage."""
    done_states = {"completed", "merged"}
    wd_ok = bool(watchdog_health.get("healthy"))
    wd_st = "completed" if wd_ok else ("running" if orch_status == "running" else "pending")
    wd_det = f"v{watchdog_health.get('version') or '5.1'} healthy" if wd_ok else str(watchdog_health.get("state") or "Offline")

    total_t = len(ticket_nodes)
    done_t = sum(1 for n in ticket_nodes if n["status"] in done_states)
    run_t = sum(1 for n in ticket_nodes if n["status"] == "running")
    fail_t = sum(1 for n in ticket_nodes if n["status"] == "failed")
    if total_t > 0 and done_t == total_t:
        dag_st = "completed"
        dag_det = f"{done_t}/{total_t} merged"
    elif run_t > 0:
        dag_st = "running"
        dag_det = f"{done_t}/{total_t} done · {run_t} live"
    elif fail_t > 0:
        dag_st = "failed"
        dag_det = f"{done_t}/{total_t} done · {fail_t} failed"
    else:
        dag_st = "pending"
        dag_det = f"0/{total_t} tickets" if total_t else "Awaiting tech spec"

    s1_ids = [sid for sid in ("STAGE1-GATES", "REVIEW-DESIGN", "REVIEW-ART") if sid in node_status_map]
    if s1_ids:
        s1_states = [node_status_map[sid] for sid in s1_ids]
        if all(x in done_states for x in s1_states):
            s1_st, s1_det = "completed", "All PASS"
        elif any(x == "running" for x in s1_states):
            s1_st, s1_det = "running", "In progress"
        elif any(x == "failed" for x in s1_states):
            s1_st, s1_det = "failed", "Remediation needed"
        else:
            s1_st, s1_det = "pending", "Gates + Visual"
    else:
        s1_st, s1_det = "pending", "Gates + Visual"

    cr_raw = node_status_map.get("CODE-REVIEW", "pending")
    cr_st = "completed" if cr_raw in done_states else ("running" if cr_raw == "running" else ("failed" if cr_raw == "failed" else "pending"))
    cr_det = cr_raw.upper() if cr_raw != "pending" else "Single pass"

    rel_raw = node_status_map.get("RELEASE-LOCK", "pending")
    rel_st = "completed" if rel_raw in done_states else ("running" if rel_raw == "running" else ("failed" if rel_raw == "failed" else "pending"))
    rel_det = rel_raw.upper() if rel_raw != "pending" else "PR · Merge · Win64"

    substeps = [
        {"id": "watchdog", "label": "Watchdog v5.1", "status": wd_st, "detail": wd_det},
        {"id": "dag", "label": "Ticket DAG", "status": dag_st, "detail": dag_det},
        {"id": "stage1", "label": "Stage 1 Gates & Art", "status": s1_st, "detail": s1_det},
        {"id": "stage2", "label": "Stage 2 Code Review", "status": cr_st, "detail": cr_det},
        {"id": "stage3", "label": "Stage 3 Release", "status": rel_st, "detail": rel_det},
    ]
    return {
        "title": "Orchestrator Execution Breakdown",
        "substeps": substeps,
        "gates": [],
        "metrics": [
            {"label": "Watchdog", "value": wd_det},
            {"label": "Tickets Merged", "value": f"{done_t} / {total_t}"},
            {"label": "Active Workers", "value": str(run_t)},
            {"label": "Stage 3 Release", "value": rel_det},
        ],
        "notes": [],
    }


def parse_review_stage_substeps(
    project_dir: Path,
    orch_dir: Path,
    version: str,
    node: dict[str, Any],
    known_tags: set[str] | None = None,
) -> dict[str, Any]:
    """Extract live gate/review/release sub-steps for STAGE1-GATES, REVIEW-DESIGN, REVIEW-ART, CODE-REVIEW, RELEASE-LOCK."""
    sid = node["id"]
    st = node["status"]
    runs = node.get("runs") or []
    log_text = _read_latest_run_log(orch_dir, runs)
    gates_map, gate_runs = _extract_gate_results(log_text)
    notes: list[str] = []

    if sid == "STAGE1-GATES":
        substeps = []
        for code, lbl in (("CQ", "Code Quality"), ("RC", "Correctness"), ("SP", "Security & Privacy"), ("AQ", "Art Quality")):
            g = gates_map.get(code)
            if g:
                dec = g["decision"]
                gst = "completed" if dec == "PASS" else ("running" if st == "running" else "failed")
                f = g.get("findings")
                det = f"{dec} ({f['critical']}/{f['high']}/{f['medium']}/{f['low']})" if f else dec
            elif st == "running":
                gst, det = "running", "Scanning..."
            elif st == "completed":
                gst, det = "completed", "PASS"
            else:
                gst, det = "pending", "Pending"
            substeps.append({"id": f"gate-{code.lower()}", "label": lbl, "status": gst, "detail": det})
        return {
            "title": "Stage 1 Deterministic Quality Gates",
            "substeps": substeps,
            "gates": list(gates_map.values()),
            "metrics": [{"label": "Gate Checks Parsed", "value": str(gate_runs)}],
            "notes": notes,
        }

    if sid == "REVIEW-DESIGN":
        review_doc = project_dir / "tests" / "playtest" / f"{version}-visual-review.md"
        doc_text = review_doc.read_text(encoding="utf-8", errors="replace") if review_doc.is_file() else ""
        pass_cnt = len(re.findall(r"\|\s*PASS\s*\|", doc_text, re.I))
        fail_cnt = len(re.findall(r"\|\s*FAIL\s*\|", doc_text, re.I))
        verdict_matches = re.findall(r"\b(?:Verdict|Overall)\s*[:*]+\s*(PASS|FAIL)\b", doc_text or log_text, re.I)
        latest_verdict = verdict_matches[-1].upper() if verdict_matches else ""
        post_rem_pass = latest_verdict == "PASS"
        explicit_fail = latest_verdict == "FAIL"
        baselines_dir = project_dir / "tests" / "playtest" / "baselines" / version
        bl_count = len(list(baselines_dir.glob("*.png"))) if baselines_dir.is_dir() else 0

        s_ref = "completed" if (doc_text or st == "completed") else ("running" if st == "running" else "pending")
        if post_rem_pass or (doc_text and fail_cnt == 0 and not explicit_fail):
            s_doc = "completed"
        elif explicit_fail or fail_cnt > 0:
            s_doc = "failed"
        else:
            s_doc = "running" if st == "running" else "pending"
        if post_rem_pass and fail_cnt > 0:
            doc_det = f"PASS (post-remediation · {pass_cnt} PASS / {fail_cnt} initial FAIL)"
        elif pass_cnt or fail_cnt:
            doc_det = f"{pass_cnt} PASS · {fail_cnt} FAIL"
        elif explicit_fail:
            doc_det = "FAIL"
        else:
            doc_det = "Written" if doc_text else "visual-review.md"
        s_bl = "completed" if bl_count > 0 else "pending"
        bl_det = f"{bl_count} locked" if bl_count > 0 else "Awaiting remediation / lock"

        substeps = [
            {"id": "boards", "label": "Side-by-Side Boards", "status": s_ref, "detail": "Look-Dev vs PT-N"},
            {"id": "review-doc", "label": "Visual Review", "status": s_doc, "detail": doc_det},
            {"id": "baselines", "label": "Baseline Lock", "status": s_bl, "detail": bl_det},
        ]
        return {
            "title": "Designer Mode D Visual Review Breakdown",
            "substeps": substeps,
            "gates": [],
            "metrics": [
                {"label": "PT-N PASS / FAIL", "value": "PASS (post-remediation)" if (post_rem_pass and fail_cnt > 0) else (f"{pass_cnt} / {fail_cnt}" if (pass_cnt or fail_cnt) else (latest_verdict or "—"))},
                {"label": "Locked Baselines", "value": str(bl_count)},
                {"label": "Remediation Passes", "value": str(get_stage_remediation_passes("REVIEW-DESIGN"))},
            ],
            "notes": notes,
        }

    if sid == "REVIEW-ART":
        art_docs = sorted((project_dir / "tests" / "playtest").glob(f"{version}-art-review*.md")) if (project_dir / "tests" / "playtest").is_dir() else []
        doc_text = art_docs[-1].read_text(encoding="utf-8", errors="replace") if art_docs else ""
        verdict_matches = re.findall(r"\b(?:Verdict|Overall)\s*[:*]+\s*(PASS|FAIL)\b", doc_text or log_text, re.I)
        verdict = verdict_matches[-1].upper() if verdict_matches else ""
        pass_cnt = len(re.findall(r"\|\s*PASS\s*\|", doc_text, re.I))
        fail_cnt = len(re.findall(r"\|\s*FAIL\s*\|", doc_text, re.I))
        art_failed = verdict == "FAIL" or (fail_cnt > 0 and verdict != "PASS")

        c_st = "completed" if (runs or doc_text or st == "completed") else "pending"
        l_st = "completed" if verdict == "PASS" else ("failed" if art_failed else ("running" if st == "running" else "pending"))
        if verdict == "PASS" and fail_cnt > 0:
            l_det = f"PASS (post-remediation · {pass_cnt} PASS / {fail_cnt} initial FAIL)"
        elif pass_cnt or fail_cnt:
            l_det = f"{pass_cnt} PASS · {fail_cnt} FAIL"
        else:
            l_det = verdict or "PROC-004 check"
        p_st = "completed" if (verdict == "PASS" or (st == "completed" and not art_failed)) else ("failed" if art_failed else "pending")

        substeps = [
            {"id": "cold", "label": "Cold Read-Only", "status": c_st, "detail": "plan mode (isolated)"},
            {"id": "likeness", "label": "Likeness & Framing", "status": l_st, "detail": l_det},
            {"id": "provenance", "label": "Provenance Gate", "status": p_st, "detail": verdict or "ART-RULE-003"},
        ]
        return {
            "title": "Cold Independent Art Reviewer (PROC-004)",
            "substeps": substeps,
            "gates": [],
            "metrics": [
                {"label": "Verdict", "value": verdict or ("FAIL" if art_failed else st.upper())},
                {"label": "Review Reports", "value": str(len(art_docs))},
                {"label": "Remediation Passes", "value": str(get_stage_remediation_passes("REVIEW-ART"))},
            ],
            "notes": notes,
        }

    if sid == "CODE-REVIEW":
        v_explicit = re.findall(r"(?:\bVerdict\s*[:*]+\s*|\*\*)(APPROVED|CHANGES\s+APPLIED|BLOCKED)\b", log_text, re.I)
        v_all = v_explicit or re.findall(r"\b(APPROVED|CHANGES\s+APPLIED|BLOCKED)\b", log_text, re.I)
        verdict = re.sub(r"\s+", " ", v_all[-1]).upper() if v_all else ""
        rem_m = re.search(r"Remaining\s+Findings[^:\n]*:\s*(\d+|None|0)", log_text, re.I)
        rem_txt = rem_m.group(1) if rem_m else "0"

        d_st = "completed" if st == "completed" else ("running" if st == "running" else ("failed" if st == "failed" else "pending"))
        if gates_map:
            all_pass = all(g["decision"] == "PASS" for g in gates_map.values())
            g_st = "completed" if all_pass else ("running" if st == "running" else "failed")
            g_det = " · ".join(f"{k}: {g['decision']}" for k, g in gates_map.items())
        elif st == "completed":
            g_st, g_det = "completed", "PASS"
        elif st == "running":
            g_st, g_det = "running", "Running CQ/RC/SP..."
        else:
            g_st, g_det = "pending", "CQ · RC · SP"

        v_st = (
            "failed"
            if (verdict == "BLOCKED" or st == "failed")
            else ("completed" if (verdict in ("APPROVED", "CHANGES APPLIED") or st == "completed") else "pending")
        )
        substeps = [
            {"id": "diff", "label": "Single-Pass Diff", "status": d_st, "detail": "Source/tools/tests"},
            {"id": "gates", "label": "Scoped Gates", "status": g_st, "detail": g_det},
            {"id": "verdict", "label": "Review Verdict", "status": v_st, "detail": verdict or "Pending"},
        ]
        return {
            "title": "Stage 2 Independent Code Review Breakdown",
            "substeps": substeps,
            "gates": list(gates_map.values()),
            "metrics": [
                {"label": "Verdict", "value": verdict or st.upper()},
                {"label": "Remaining Findings", "value": rem_txt},
            ],
            "notes": notes,
        }

    # RELEASE-LOCK (Stage 3 Automated PR, Merge, Win64 Shipping Build, Release & Cleanup)
    if known_tags is not None:
        has_tag = bool(version and version in known_tags)
    else:
        has_tag = bool(run_cmd(["git", "-C", str(project_dir), "tag", "-l", version], timeout=2.0).strip()) if (version and is_git_repo(project_dir)) else False
    s_done = st == "completed" or has_tag
    substeps = [
        {"id": "pr-merge", "label": "PR & Merge to main", "status": "completed" if s_done else ("running" if st == "running" else "pending"), "detail": "spec + impl -> main"},
        {"id": "win64", "label": "Win64 Shipping & T-TOOL-06", "status": "completed" if s_done else ("running" if st == "running" else "pending"), "detail": "BuildCookRun + Notices"},
        {"id": "release", "label": "GitHub Release & Cleanup", "status": "completed" if s_done else "pending", "detail": f"Tag {version}" if has_tag else "gh release + prune"},
    ]
    return {
        "title": "Stage 3 Release & Cleanup Breakdown",
        "substeps": substeps,
        "gates": [],
        "metrics": [{"label": "Release Tag", "value": version if has_tag else "Not tagged yet"}],
        "notes": notes,
    }


def parse_pm_substeps(
    orch_dir: Path,
    pm_runs: list[dict[str, Any]],
    pm_state: dict[str, Any],
    pm_status: str,
    matching_pr: dict[str, Any] | None,
    has_prod_spec_file: bool,
    cold_runs: list[dict[str, Any]] | None = None,
    cold_stage_running: bool = False,
) -> dict[str, Any]:
    """Extract live PR Detection, Cold Review, Quality Gates, and Architect Handoff telemetry for Product Manager."""
    log_text = _read_latest_run_log(orch_dir, pm_runs)
    cold_log_text = _read_latest_run_log(orch_dir, cold_runs or [])
    combined_cold_log = f"{cold_log_text}\n{log_text}" if cold_log_text else log_text

    skipped_tech_debt = bool(pm_state.get("skipped_tech_debt"))
    if skipped_tech_debt:
        pr_detail = f"PR #{matching_pr['number']} ({matching_pr['branch']})" if matching_pr else "Technical-debt spec PR"
        handoff_note = str(
            pm_state.get("handoff_note")
            or "Technical-debt PR (technical-spec only) — auto-handed off to Software Architect."
        )
        return {
            "title": "Product Manager Breakdown",
            "substeps": [
                {"id": "pr-detect", "label": "Detect & Grab PR", "status": "completed", "detail": pr_detail},
                {"id": "cold-review", "label": "Cold Review", "status": "completed", "detail": "Skipped (tech-debt PR)"},
                {"id": "gates", "label": "Quality Gates", "status": "completed", "detail": "Skipped (tech-debt PR)"},
                {"id": "handoff", "label": "Architect Handoff", "status": "completed", "detail": "Auto-handed off to SA"},
            ],
            "gates": [],
            "gate_runs": 0,
            "cold_review": {
                "status": "completed",
                "passes": 0,
                "verdict": "SKIPPED",
                "findings": 0,
                "summary": "Technical-debt PR (technical-spec only)",
            },
            "handoff": {
                "status": "completed",
                "pushed": False,
                "handoff_note": handoff_note,
            },
            "metrics": [
                {"label": "Cold Independent Review", "value": "SKIPPED (tech-debt PR)"},
                {"label": "Quality Gate Runs", "value": "0 (skipped)"},
                {"label": "Architect Handoff", "value": "Auto-handed off to SA"},
            ],
        }

    # 1. Detect & Grab Latest Spec PR
    if matching_pr:
        pr_det_status = "completed"
        pr_det_detail = f"PR #{matching_pr['number']} ({matching_pr['branch']})"
    elif has_prod_spec_file or pm_runs or pm_status == "completed":
        pr_det_status = "completed"
        pr_det_detail = "Product spec detected"
    elif pm_status == "running":
        pr_det_status = "running"
        pr_det_detail = "Fetching spec PR..."
    else:
        pr_det_status = "pending"
        pr_det_detail = "Awaiting vX.Y.Z-spec PR"

    # 2. Cold Independent Sub-Agent Review (Read-Only) -> Parent PM Triage & Valid-Only Implementation
    cold_passes = 0
    cold_findings: int | None = None
    cold_accepted: int | None = None
    cold_rejected: int | None = None
    cold_summary = ""
    cold_verdict = ""
    for cm in PM_STEP_COLD_RE.finditer(combined_cold_log):
        cold_passes = max(cold_passes, int(cm.group(1)))
        cold_verdict = cm.group(2).upper()
        if cm.group(3) is not None:
            cold_findings = int(cm.group(3))
        if cm.group(4) is not None:
            cold_accepted = int(cm.group(4))
        if cm.group(5) is not None:
            cold_rejected = int(cm.group(5))
        if cm.group(6):
            cold_summary = cm.group(6).strip()[:220]

    raw_cold_mentions = bool(
        re.search(r"(?:readOnly\s*[:=]\s*true|cold\s+(?:sub-?agent|independent)\s+review|PM-COLD-REVIEW|subagent)", combined_cold_log, re.I)
    )
    if cold_stage_running:
        cold_status = "running"
        cold_detail = "Read-only cold reviewer analyzing spec..."
        cold_passes = max(cold_passes, 1)
    elif cold_verdict:
        if cold_verdict in ("PASS", "RESOLVED", "TRIAGED", "APPROVED", "CLEAN") or pm_status == "completed":
            cold_status = "completed"
        elif pm_status == "running":
            cold_status = "running"
        else:
            cold_status = "failed"
        if cold_verdict == "FINDINGS" and pm_status == "running":
            cold_detail = (
                f"Pass {cold_passes} · PM triaging {cold_findings} findings..."
                if cold_findings is not None
                else f"Pass {cold_passes} · PM triaging findings..."
            )
        elif cold_accepted is not None and cold_rejected is not None:
            tot = cold_findings if cold_findings is not None else (cold_accepted + cold_rejected)
            cold_detail = f"Pass {cold_passes} · {cold_verdict} ({cold_accepted}/{tot} valid, {cold_rejected} rejected)"
        else:
            f_txt = f" ({cold_findings} findings)" if cold_findings is not None else ""
            cold_detail = f"Pass {cold_passes} · {cold_verdict}{f_txt}"
    elif raw_cold_mentions:
        cold_status = "running" if pm_status == "running" else ("completed" if pm_status == "completed" else "failed")
        cold_detail = "Cold review active..." if pm_status == "running" else ("Completed" if pm_status == "completed" else "Interrupted")
        cold_passes = max(cold_passes, 1)
    elif pm_status == "completed":
        cold_status = "completed"
        cold_detail = "Triaged"
    else:
        cold_status = "pending"
        cold_detail = "Read-only review → PM triage"

    # 3. Deterministic Quality Gates (product-spec + art-inventory) + Resolve Findings
    gates_map, gate_runs = _extract_gate_results(log_text)
    for gm in PM_STEP_GATES_RE.finditer(log_text):
        gates_map.setdefault("PS", {"key": "PS", "name": "Product Spec", "decision": gm.group(1).upper(), "findings": None})
        gates_map["PS"]["decision"] = gm.group(1).upper()
        gates_map.setdefault("AI", {"key": "AI", "name": "Art Inventory", "decision": gm.group(2).upper(), "findings": None})
        gates_map["AI"]["decision"] = gm.group(2).upper()
        gate_runs = max(gate_runs, 1)

    handoff_note = str(pm_state.get("handoff_note") or "")
    if not gates_map and "quality gates PASS" in handoff_note:
        gates_map["PS"] = {"key": "PS", "name": "Product Spec", "decision": "PASS", "findings": None}
        gates_map["AI"] = {"key": "AI", "name": "Art Inventory", "decision": "PASS", "findings": None}
        gate_runs = 1

    if gates_map:
        all_pass = all(g["decision"] == "PASS" for g in gates_map.values())
        any_fail = any(g["decision"] in ("FAIL", "BLOCKED") for g in gates_map.values())
        gates_status = "completed" if all_pass else ("running" if (pm_status == "running" and any_fail) else "failed")
        gates_detail = " · ".join(f"{k}: {g['decision']}" for k, g in gates_map.items())
    elif "run_gates.py" in log_text and pm_status == "running":
        gates_status = "running"
        gates_detail = "Running quality gates..."
    elif pm_status == "completed":
        gates_status = "completed"
        gates_detail = "Verified"
    else:
        gates_status = "pending"
        gates_detail = "Product Spec & Art Inventory"

    # 4. Push & Handoff to Software Architect
    hm = list(PM_STEP_HANDOFF_RE.finditer(log_text))
    pushed = bool(hm and hm[-1].group(1).lower() in ("yes", "true", "1")) or ("git push" in log_text and pm_status == "completed")
    if pushed or pm_status == "completed":
        handoff_status = "completed"
        handoff_detail = "Pushed · Ready for Architect" if pushed else "Ready for Architect"
    elif pm_status == "running" and cold_status == "completed" and gates_status == "completed":
        handoff_status = "running"
        handoff_detail = "Pushing & handing off..."
    elif pm_status == "failed":
        handoff_status = "failed"
        handoff_detail = "Handoff blocked"
    else:
        handoff_status = "pending"
        handoff_detail = "Handoff to Software Architect"

    substeps = [
        {"id": "pr-detect", "label": "Detect & Grab PR", "status": pr_det_status, "detail": pr_det_detail},
        {"id": "cold-review", "label": "Cold Review", "status": cold_status, "detail": cold_detail},
        {"id": "gates", "label": "Quality Gates", "status": gates_status, "detail": gates_detail},
        {"id": "handoff", "label": "Architect Handoff", "status": handoff_status, "detail": handoff_detail},
    ]
    cr_label = cold_verdict or ("COMPLETED" if cold_status == "completed" else cold_status.upper())
    triage_suffix = ""
    if cold_accepted is not None and cold_rejected is not None:
        triage_suffix = f" ({cold_accepted} accepted, {cold_rejected} rejected)"
    metrics = [
        {
            "label": "Cold Independent Review",
            "value": f"{cr_label}{f' (Pass {cold_passes})' if cold_passes else ''}{f' · {cold_findings} findings' if cold_findings is not None else ''}{triage_suffix}",
        },
        {
            "label": "Spec PR",
            "value": f"#{matching_pr['number']} ({matching_pr['branch']})" if matching_pr else "Awaiting PR",
        },
    ]
    return {
        "title": "Product Manager Verification Breakdown",
        "substeps": substeps,
        "gates": list(gates_map.values()),
        "gate_runs": gate_runs,
        "metrics": metrics,
        "cold_review": {
            "status": cold_status,
            "passes": cold_passes,
            "verdict": cold_verdict or ("COMPLETED" if cold_status == "completed" else ""),
            "findings": cold_findings,
            "accepted": cold_accepted,
            "rejected": cold_rejected,
            "summary": cold_summary,
        },
        "handoff_note": handoff_note,
    }


def parse_architect_substeps(
    orch_dir: Path,
    arch_runs: list[dict[str, Any]],
    arch_state: dict[str, Any],
    arch_status: str,
    spec_text: str,
    spec_tickets: list[dict[str, Any]],
    cold_runs: list[dict[str, Any]] | None = None,
    cold_stage_running: bool = False,
) -> dict[str, Any]:
    """Extract live Draft, Quality Gates, Cold Review, and Approve/Push telemetry for Software Architect."""
    log_text = _read_latest_run_log(orch_dir, arch_runs)
    cold_log_text = _read_latest_run_log(orch_dir, cold_runs or [])
    combined_cold_log = f"{cold_log_text}\n{log_text}" if cold_log_text else log_text

    # 1. Draft Technical Spec
    has_spec = bool(spec_text and spec_text.strip())
    ticket_cnt = len(spec_tickets)
    if has_spec:
        draft_status = "completed"
        draft_detail = f"{ticket_cnt} ticket{'s' if ticket_cnt != 1 else ''}" if ticket_cnt else "Spec written"
    elif arch_status == "running":
        draft_status = "running"
        draft_detail = "Drafting spec..."
    elif arch_status == "failed":
        draft_status = "failed"
        draft_detail = "No spec produced"
    else:
        draft_status = "pending"
        draft_detail = "Pending"

    # 2. Deterministic Quality Gates (requirements-architecture + security-privacy)
    gates_map, gate_runs = _extract_gate_results(log_text)

    for gm in ARCH_STEP_GATES_RE.finditer(log_text):
        gates_map.setdefault("RA", {"key": "RA", "name": "Requirements & Architecture", "decision": gm.group(1).upper(), "findings": None})
        gates_map["RA"]["decision"] = gm.group(1).upper()
        gates_map.setdefault("SP", {"key": "SP", "name": "Security & Privacy", "decision": gm.group(2).upper(), "findings": None})
        gates_map["SP"]["decision"] = gm.group(2).upper()
        gate_runs = max(gate_runs, 1)

    handoff_note = str(arch_state.get("handoff_note") or "")
    if not gates_map and "quality gates PASS" in handoff_note:
        gates_map["RA"] = {"key": "RA", "name": "Requirements & Architecture", "decision": "PASS", "findings": None}
        gates_map["SP"] = {"key": "SP", "name": "Security & Privacy", "decision": "PASS", "findings": None}
        gate_runs = 1

    if gates_map:
        all_pass = all(g["decision"] == "PASS" for g in gates_map.values())
        any_fail = any(g["decision"] in ("FAIL", "BLOCKED") for g in gates_map.values())
        gates_status = "completed" if all_pass else ("running" if (arch_status == "running" and any_fail) else "failed")
        gates_detail = " · ".join(f"{k}: {g['decision']}" for k, g in gates_map.items())
    elif "run_gates.py" in log_text and arch_status == "running":
        gates_status = "running"
        gates_detail = "Running gates..."
    elif arch_status == "completed" and has_spec:
        gates_status = "completed"
        gates_detail = "Verified"
    else:
        gates_status = "pending"
        gates_detail = "RA & SP gates"

    # 3. Cold Independent Sub-Agent Review (Read-Only) -> Parent Software Architect Triage & Valid-Only Implementation
    cold_passes = 0
    cold_findings: int | None = None
    cold_accepted: int | None = None
    cold_rejected: int | None = None
    cold_summary = ""
    cold_verdict = ""
    for cm in ARCH_STEP_COLD_RE.finditer(combined_cold_log):
        cold_passes = max(cold_passes, int(cm.group(1)))
        cold_verdict = cm.group(2).upper()
        if cm.group(3) is not None:
            cold_findings = int(cm.group(3))
        if cm.group(4) is not None:
            cold_accepted = int(cm.group(4))
        if cm.group(5) is not None:
            cold_rejected = int(cm.group(5))
        if cm.group(6):
            cold_summary = cm.group(6).strip()[:220]

    raw_cold_mentions = bool(
        re.search(r"(?:readOnly\s*[:=]\s*true|cold\s+(?:sub-?agent|independent)\s+review|ARCHITECT-COLD-REVIEW|subagent)", combined_cold_log, re.I)
    )
    if cold_stage_running:
        cold_status = "running"
        cold_detail = "Read-only cold reviewer analyzing tech spec..."
        cold_passes = max(cold_passes, 1)
    elif cold_verdict:
        if cold_verdict in ("PASS", "RESOLVED", "TRIAGED", "APPROVED", "CLEAN") or arch_status == "completed":
            cold_status = "completed"
        elif arch_status == "running":
            cold_status = "running"
        else:
            cold_status = "failed"
        if cold_verdict == "FINDINGS" and arch_status == "running":
            cold_detail = (
                f"Pass {cold_passes} · Architect triaging {cold_findings} findings..."
                if cold_findings is not None
                else f"Pass {cold_passes} · Architect triaging findings..."
            )
        elif cold_accepted is not None and cold_rejected is not None:
            tot = cold_findings if cold_findings is not None else (cold_accepted + cold_rejected)
            cold_detail = f"Pass {cold_passes} · {cold_verdict} ({cold_accepted}/{tot} valid, {cold_rejected} rejected)"
        else:
            f_txt = f" ({cold_findings} findings)" if cold_findings is not None else ""
            cold_detail = f"Pass {cold_passes} · {cold_verdict}{f_txt}"
    elif raw_cold_mentions:
        if arch_status == "running":
            cold_status = "running"
            cold_detail = "Cold review active..."
        elif arch_status == "completed":
            cold_status = "completed"
            cold_detail = "Completed"
        else:
            cold_status = "failed"
            cold_detail = "Interrupted"
        cold_passes = max(cold_passes, 1)
    elif arch_status == "completed" and has_spec:
        cold_status = "completed"
        cold_detail = "Triaged"
    else:
        cold_status = "pending"
        cold_detail = "Read-only review → Architect triage"

    # 4. Push & Direct Handoff (no separate technical-spec approval step required)
    app_m = list(ARCH_STEP_APPROVED_RE.finditer(log_text))
    delegated_count = 0
    if app_m:
        last_a = app_m[-1]
        if last_a.group(2):
            delegated_count = int(last_a.group(2))
    if delegated_count == 0 and spec_text:
        delegated_count = len(re.findall(r"Delegated\s+Architect\s+Decision", spec_text, re.I))

    pushed = bool(app_m and app_m[-1].group(1).lower() in ("yes", "true", "1")) or ("git push" in log_text and arch_status == "completed")
    if pushed or (arch_status == "completed" and has_spec):
        handoff_status = "completed"
        handoff_detail = "Pushed · Ready for Orch" if pushed else "Ready for Orchestrator"
    elif arch_status == "running" and gates_status == "completed" and cold_status == "completed":
        handoff_status = "running"
        handoff_detail = "Pushing & handing off..."
    elif arch_status == "failed":
        handoff_status = "failed"
        handoff_detail = "Handoff blocked"
    else:
        handoff_status = "pending"
        handoff_detail = "Auto-handoff after review"

    substeps = [
        {"id": "draft", "label": "Draft Spec", "status": draft_status, "detail": draft_detail},
        {"id": "gates", "label": "Quality Gates", "status": gates_status, "detail": gates_detail},
        {"id": "cold-review", "label": "Cold Review", "status": cold_status, "detail": cold_detail},
        {"id": "handoff", "label": "Push & Handoff", "status": handoff_status, "detail": handoff_detail},
    ]

    return {
        "substeps": substeps,
        "gates": list(gates_map.values()),
        "gate_runs": gate_runs,
        "cold_review": {
            "status": cold_status,
            "passes": cold_passes,
            "verdict": cold_verdict or ("COMPLETED" if cold_status == "completed" else ""),
            "findings": cold_findings,
            "accepted": cold_accepted,
            "rejected": cold_rejected,
            "summary": cold_summary,
        },
        "approval": {
            "status": handoff_status,
            "pushed": pushed,
            "delegated_decisions": delegated_count,
            "handoff_note": handoff_note,
        },
    }


def match_post_impl_stage(ticket_id: str, version: str) -> str | None:
    """Map real orchestrator post-impl run IDs (e.g. CODE-REVIEW-v0.2.0) to canonical milestone nodes."""
    up = ticket_id.upper()
    v_up = version.upper()
    if up in ("STAGE1-GATES", "QUALITY-GATES", f"QUALITY-GATES-{v_up}", f"STAGE1-GATES-{v_up}"):
        return "STAGE1-GATES"
    if (
        up in ("REVIEW-DESIGN", "DESIGN-REVIEW", f"DESIGN-REVIEW-{v_up}", f"REVIEW-DESIGN-{v_up}")
        or up.startswith("DESIGN-REVIEW-")
    ):
        return "REVIEW-DESIGN"
    if (
        up in ("REVIEW-ART", "ART-REVIEW", f"ART-REVIEW-{v_up}", f"REVIEW-ART-{v_up}")
        or up.startswith("ART-REVIEW-")
    ):
        return "REVIEW-ART"
    if up in ("CODE-REVIEW", f"CODE-REVIEW-{v_up}") or up.startswith("CODE-REVIEW-"):
        return "CODE-REVIEW"
    if (
        up in ("RELEASE-LOCK", "RELEASE-GATE", f"RELEASE-LOCK-{v_up}", f"RELEASE-GATE-{v_up}")
        or up.startswith("RELEASE-LOCK-")
        or up.startswith("RELEASE-GATE-")
    ):
        return "RELEASE-LOCK"
    return None


_REM_ROLE_TOKENS: dict[str, str] = {
    "IMP": "implementer",
    "IMPLEMENTER": "implementer",
    "TA": "technical-artist",
    "TECH-ART": "technical-artist",
    "TECHART": "technical-artist",
    "TECHNICAL-ARTIST": "technical-artist",
    "CA": "character-artist",
    "CHAR-ART": "character-artist",
    "CHARART": "character-artist",
    "CHARACTER-ARTIST": "character-artist",
    "DES": "designer",
    "DESIGNER": "designer",
}


def _owns_patterns_overlap(a: str, b: str) -> bool:
    """Return True when two normalized owns/path patterns overlap (exact, prefix, or glob)."""
    pa = a.strip().strip("`'\"").replace("\\", "/").rstrip("/")
    pb = b.strip().strip("`'\"").replace("\\", "/").rstrip("/")
    if not pa or not pb:
        return False
    if pa == pb:
        return True
    if pa.startswith(pb + "/") or pb.startswith(pa + "/"):
        return True
    if any(ch in pa for ch in "*?[") and fnmatch.fnmatchcase(pb, pa):
        return True
    if any(ch in pb for ch in "*?[") and fnmatch.fnmatchcase(pa, pb):
        return True
    pa_base = re.split(r"[*?\[]", pa, maxsplit=1)[0].rstrip("/")
    pb_base = re.split(r"[*?\[]", pb, maxsplit=1)[0].rstrip("/")
    if pa_base and pb_base and (pa_base == pb_base or pa_base.startswith(pb_base + "/") or pb_base.startswith(pa_base + "/")):
        return True
    return False


def _extract_prompt_focus_text(prompt_text: str) -> str:
    """Prioritize task-specific metadata & orchestrator instructions over role boilerplate."""
    parts: list[str] = []
    for marker in ("ADDITIONAL ORCHESTRATOR INSTRUCTIONS:", "ASSIGNMENT METADATA:"):
        idx = prompt_text.find(marker)
        if idx != -1:
            parts.append(prompt_text[idx:idx + 12288])
    if parts:
        return "\n".join(parts)
    return prompt_text[:16384]


def _infer_remediation_parent(
    tid: str,
    act: dict[str, Any],
    runs: list[dict[str, Any]],
    spec_tickets: list[dict[str, Any]],
    ticket_group_map: dict[str, dict[str, Any]],
    available_stage_ids: set[str],
    orch_dir: Path,
    version: str,
    extra_parent_map: dict[str, str] | None = None,
) -> str:
    """Infer the causing ticket or pipeline stage ID for an error/blocker/remediation task."""
    spec_ids = [t["id"] for t in spec_tickets]
    spec_id_set = set(spec_ids)
    valid_parents = spec_id_set | available_stage_ids
    extra_parents = extra_parent_map or {}

    def _resolve_candidate(raw_val: str) -> str:
        val = raw_val.strip()
        if not val or val == tid:
            return ""
        if val in valid_parents:
            return val
        if val in extra_parents and extra_parents[val] in valid_parents:
            return extra_parents[val]
        return ""

    # 1. Explicit metadata from watchdog/dispatch (active JSON or dispatch log header)
    for key in ("attached_to", "parent_ticket", "caused_by"):
        resolved = _resolve_candidate(str(act.get(key) or ""))
        if resolved:
            return resolved
    for run in reversed(runs):
        for key in ("caused_by", "attached_to", "parent_ticket"):
            resolved = _resolve_candidate(str(run.get(key) or ""))
            if resolved:
                return resolved

    up = tid.upper()

    # 2. Direct spec ticket ID embedded in tid (e.g., ARCH-004-FIX, QG-FIX-ARCH-004, REM-ARCH-004)
    for sid in sorted(spec_ids, key=len, reverse=True):
        if re.search(rf"(?<![A-Z0-9]){re.escape(sid.upper())}(?![A-Z0-9])", up):
            return sid

    # 3. Group + role hint in tid (e.g., QG-FIX-IMP-G2, REM-TA-G3)
    grp_m = re.search(r"(?:^|[-_])G(\d+)(?:$|[-_])", up)
    if grp_m:
        grp_num = int(grp_m.group(1))
        grp_label_re = re.compile(rf"\bgroup\s*{grp_num}\b", re.I)
        grp_candidates = [
            t
            for t in spec_tickets
            if grp_label_re.search(str((ticket_group_map.get(t["id"]) or {}).get("name") or ""))
            or int((ticket_group_map.get(t["id"]) or {}).get("index") or -1) == grp_num
        ]
        if grp_candidates:
            role_hint = ""
            for tok, rkey in _REM_ROLE_TOKENS.items():
                if re.search(rf"(?<![A-Z0-9]){re.escape(tok)}(?![A-Z0-9])", up):
                    role_hint = rkey
                    break
            if not role_hint:
                raw_role = str(act.get("role") or (runs[-1].get("role") if runs else "") or "").strip().lower()
                role_hint = PIPELINE_ROLE_ALIASES.get(raw_role, raw_role)
            if role_hint:
                role_matches = [
                    t
                    for t in grp_candidates
                    if (
                        t.get("role_key")
                        or PIPELINE_ROLE_ALIASES.get(str(t.get("owner") or "").strip().lower(), "")
                    )
                    == role_hint
                ]
                if role_matches:
                    return role_matches[0]["id"]
            if len(grp_candidates) == 1:
                return grp_candidates[0]["id"]

    # 4. Prompt / log / brief text inspection (task-focused prompt sections + full prompt up to 64 KiB)
    task_texts: list[str] = []
    brief_texts: list[str] = []
    last_run = runs[-1] if runs else {}
    if last_run.get("rel_path"):
        lp = orch_dir / str(last_run["rel_path"])
        if lp.is_file():
            try:
                task_texts.append(lp.read_text(encoding="utf-8", errors="replace")[:8192])
            except OSError:
                pass
    if version:
        pdir = orch_dir / version / "prompts"
        if pdir.is_dir():
            for pf in sorted(pdir.glob(f"{tid}*.prompt.txt"), reverse=True)[:1]:
                try:
                    raw_prompt = pf.read_text(encoding="utf-8", errors="replace")[:65536]
                    task_texts.append(_extract_prompt_focus_text(raw_prompt))
                except OSError:
                    pass
        bpath = orch_dir / version / "briefs" / f"{tid}.md"
        if bpath.is_file():
            try:
                brief_texts.append(bpath.read_text(encoding="utf-8", errors="replace")[:4096])
            except OSError:
                pass

    if spec_ids:
        combined_probe = "\n".join(task_texts + brief_texts)
        if combined_probe:
            kw_m = re.search(
                r"(?:fix(?:es|ing)?|remediat\w*|block(?:er|ed|ing)?|caused\s+by|failed|from\s+ticket|parent|sync\w*)\b[^\n]{0,80}?\b("
                + "|".join(re.escape(sid) for sid in sorted(spec_ids, key=len, reverse=True))
                + r")\b",
                combined_probe,
                re.I,
            )
            if kw_m:
                matched_up = kw_m.group(1).upper()
                for sid in spec_ids:
                    if sid.upper() == matched_up:
                        return sid
            for corpus in ("\n".join(task_texts), combined_probe):
                if not corpus:
                    continue
                mentioned: list[str] = []
                for sid in spec_ids:
                    if re.search(rf"(?<![A-Z0-9]){re.escape(sid)}(?![A-Z0-9])", corpus, re.I):
                        mentioned.append(sid)
                if len(mentioned) == 1:
                    return mentioned[0]

    # 4b. Chained remediation reference (e.g., REM0-TA-SYNC referencing REM0-IMP-LAYOUT)
    if extra_parents and task_texts:
        task_blob = "\n".join(task_texts)
        for other_id in sorted(extra_parents.keys(), key=len, reverse=True):
            if other_id == tid:
                continue
            parent_val = extra_parents[other_id]
            if parent_val in valid_parents and re.search(
                rf"(?<![A-Z0-9]){re.escape(other_id)}(?![A-Z0-9])", task_blob, re.I
            ):
                return parent_val

    # 5. Owns path overlap scoring (exact, prefix, or glob; unique strict winner, role tie-break)
    rem_owns = [p.strip().rstrip("/") for p in (act.get("owns") or []) if isinstance(p, str) and p.strip()]
    if rem_owns:
        raw_role = str(act.get("role") or (runs[-1].get("role") if runs else "") or "").strip().lower()
        rem_role = PIPELINE_ROLE_ALIASES.get(raw_role, raw_role)
        scored: list[tuple[int, int, str]] = []
        for t in spec_tickets:
            t_owns = [p.strip().rstrip("/") for p in (t.get("owns") or []) if isinstance(p, str) and p.strip()]
            if not t_owns:
                continue
            overlap_cnt = sum(1 for rp in rem_owns if any(_owns_patterns_overlap(rp, tp) for tp in t_owns))
            if overlap_cnt > 0:
                t_role = t.get("role_key") or PIPELINE_ROLE_ALIASES.get(str(t.get("owner") or "").strip().lower(), "")
                role_match = 1 if (rem_role and t_role == rem_role) else 0
                scored.append((overlap_cnt, role_match, t["id"]))
        if scored:
            scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
            best_cnt, best_role, best_id = scored[0]
            if len(scored) == 1 or scored[1][0] < best_cnt or (scored[1][0] == best_cnt and scored[1][1] < best_role):
                return best_id

    # 6. Stage-level remediation prefixes
    if up.startswith(("CR-FIX", "CODE-REVIEW-FIX", "REM-CR")) and "CODE-REVIEW" in available_stage_ids:
        return "CODE-REVIEW"
    if up.startswith(("ART-REM", "ART-FIX", "VISUAL-REM", "VISUAL-FIX", "REM1-", "REM-", "REM_")):
        if "REVIEW-ART" in available_stage_ids:
            return "REVIEW-ART"
        if "REVIEW-DESIGN" in available_stage_ids:
            return "REVIEW-DESIGN"
    if up.startswith(("QG-FIX", "QG-", "GATE-FIX")) and "STAGE1-GATES" in available_stage_ids:
        return "STAGE1-GATES"
    if up.startswith(("REM0-", "REM0_")) and "ORCHESTRATOR" in available_stage_ids:
        return "ORCHESTRATOR"

    return ""


def collect_state(
    project_dir: Path | None,
    project_id: str,
    projects_list: list[dict[str, Any]],
    requested_version: str | None = None,
    explicit_orch_rel: str | None = None,
    github_slug: str | None = None,
    local_cloned: bool = True,
    project_name_override: str | None = None,
    github_url: str = "",
) -> dict[str, Any]:
    # Defensive compatibility if callers accidentally pass (project_dir, orch_dir_path, version_str)
    if isinstance(project_id, Path):
        if explicit_orch_rel is None:
            explicit_orch_rel = str(project_id)
        if isinstance(projects_list, str) and requested_version is None:
            requested_version = projects_list
            projects_list = []
        project_id = project_dir.name if isinstance(project_dir, Path) else project_id.name
    elif isinstance(projects_list, str):
        if requested_version is None:
            requested_version = projects_list
        projects_list = []

    now = time.time()
    cache_key = f"{github_slug or project_dir}:{explicit_orch_rel or ''}:{requested_version or 'auto'}"
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
        if cached and (now - cached[0]) < CACHE_TTL_SEC:
            if projects_list:
                return {**cached[1], "projects": projects_list}
            return cached[1]

    has_local = bool(local_cloned and project_dir is not None and project_dir.is_dir())
    effective_dir = project_dir if (project_dir is not None) else Path.home()
    orch_dir = resolve_orch_dir(effective_dir, explicit_orch_rel) if has_local else Path("/nonexistent-remote-orch")
    worktrees = get_worktrees(effective_dir) if has_local else []
    local_branches, remote_branches, git_tags = _collect_git_refs(effective_dir) if has_local else ({}, {}, set())
    existing_branch_names = set(local_branches.keys())
    wt_status_cache: dict[str, list[dict[str, str]]] = {}
    git_info_cache: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _cached_git_info(wt_p: Path | None, br_name: str, b_sha: str | None) -> dict[str, Any]:
        gkey = (str(wt_p) if wt_p else "", br_name, b_sha or "")
        if gkey not in git_info_cache:
            git_info_cache[gkey] = get_worktree_git_info(
                effective_dir if has_local else None,
                wt_p,
                br_name,
                b_sha,
                existing_branches=existing_branch_names if has_local else None,
                wt_status_cache=wt_status_cache,
            )
        return git_info_cache[gkey]

    gh_slug = (github_slug or "").strip() or (_parse_github_slug(effective_dir) if has_local else None)
    if gh_slug:
        gh_snapshot = fetch_github_spec_prs(effective_dir if has_local else None, orch_dir if has_local else None, force_refresh=False, github_slug=gh_slug)
        versions = list(gh_snapshot.get("github_versions") or [])
        version_source = "github"
        version = requested_version if (requested_version in versions) else (versions[0] if versions else "")
    else:
        gh_snapshot = _get_cached_github_prs(effective_dir, orch_dir)
        versions = detect_versions(effective_dir, orch_dir, worktrees)
        version_source = "local"
        version = requested_version if (requested_version in versions) else (versions[0] if versions else "default")

    pipeline_state = safe_read_json(orch_dir / version / "pipeline-state.json") if (has_local and version) else {}
    pipeline_state = pipeline_state or {}
    raw_run_overrides = safe_read_json(orch_dir / version / "run-overrides.json") if (has_local and version) else {}
    raw_run_overrides = raw_run_overrides if isinstance(raw_run_overrides, dict) else {}
    role_defaults = get_role_defaults(effective_dir) if has_local else {k: dict(v) for k, v in FALLBACK_ROLE_DEFAULTS.items()}
    matching_pr = next((p for p in gh_snapshot.get("prs", []) if p.get("version") == version), None)
    spec_overrides_map = (matching_pr.get("spec_overrides") or {}) if isinstance(matching_pr, dict) else {}
    raw_saved_roles = (raw_run_overrides.get("roles") or {}) if isinstance(raw_run_overrides.get("roles"), dict) else {}
    raw_saved_sources = (raw_run_overrides.get("sources") or {}) if isinstance(raw_run_overrides.get("sources"), dict) else {}
    # Filter out non-override "default" snapshots so stage pickers always adhere to live Default Models
    saved_roles_map: dict[str, Any] = {}
    saved_sources_map: dict[str, str] = {}
    for rk, rcfg in raw_saved_roles.items():
        if not isinstance(rcfg, dict):
            continue
        rsrc = str(raw_saved_sources.get(rk) or "custom").strip().lower()
        if rsrc == "default":
            continue
        saved_roles_map[rk] = rcfg
        saved_sources_map[rk] = rsrc
    run_overrides = {
        **raw_run_overrides,
        "roles": saved_roles_map,
        "sources": saved_sources_map,
    } if saved_roles_map else {}

    def resolve_stage_routing(role_key: str) -> tuple[str, str, str, str]:
        if not role_key:
            return "", "", "", ""
        d = role_defaults.get(role_key, {})
        s = spec_overrides_map.get(role_key, {}) if isinstance(spec_overrides_map, dict) else {}
        r = saved_roles_map.get(role_key, {}) if isinstance(saved_roles_map, dict) else {}
        prov = r.get("provider") or s.get("provider") or d.get("provider", "")
        mod = r.get("model") or s.get("model") or d.get("model", "")
        think = r.get("thinking") or s.get("thinking") or d.get("thinking", "")
        if role_key in saved_roles_map:
            src = str(saved_sources_map.get(role_key) or "custom")
        elif role_key in spec_overrides_map:
            src = "spec"
        else:
            src = "default"
        return prov, mod, think, src
    if pipeline_state.get("status") == "running":
        rpid = pipeline_state.get("runner_pid")
        if isinstance(rpid, int) and not pid_alive(rpid):
            any_stage_alive = any(
                isinstance(s, dict) and isinstance(s.get("pid"), int) and pid_alive(s["pid"])
                for s in (pipeline_state.get("stages") or {}).values()
            )
            if not any_stage_alive:
                pipeline_state["status"] = "stopped"

    status_json = safe_read_json(orch_dir / "status.json") or {}
    watchdog_health = evaluate_watchdog_health(orch_dir, status_json, now)

    active_meta: dict[str, dict[str, Any]] = {}
    other_version_active_tids: set[str] = set()
    exit_markers: dict[str, dict[str, Any]] = {}
    active_dir = orch_dir / "active"
    if active_dir.is_dir():
        for f in sorted(active_dir.glob("*.json")):
            data = safe_read_json(f)
            if not isinstance(data, dict):
                continue
            if f.name.endswith(".exit.json"):
                tid = f.name[: -len(".exit.json")]
                if _meta_matches_version(data, version):
                    exit_markers[tid] = data
            elif data.get("ticket_id"):
                if not _meta_matches_version(data, version):
                    other_version_active_tids.add(str(data["ticket_id"]))
                    continue
                raw_pid = data.get("pid")
                if isinstance(raw_pid, int) and raw_pid > 0 and not pid_alive(raw_pid):
                    continue
                active_meta[str(data["ticket_id"])] = data

    # Parse version logs (or root orchestrator logs if no version folder exists)
    ver_log_dir = orch_dir / version if (orch_dir / version).is_dir() else orch_dir
    raw_log_metas: list[dict[str, Any]] = []
    if ver_log_dir.is_dir():
        for log_file in sorted(ver_log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime):
            if (
                log_file.name in ("health.log", "alerts.log", "pipeline-runner.log", "monitor.log")
                or log_file.name.startswith("stage-action-")
            ):
                continue
            raw_log_metas.append(parse_log_metadata(log_file, orch_dir, exit_markers=exit_markers))

    # Parse technical spec & enrich with project's tools/orchestrator toolkit (cached by file mtime / git SHA)
    if has_local:
        spec_path, spec_text, spec_tickets, spec_groups, parsed_toolkit_specs, orch_mods = _load_and_parse_tech_spec(
            effective_dir,
            worktrees,
            version,
            local_branches=local_branches,
            remote_branches=remote_branches,
        )
    else:
        spec_path, spec_text, spec_tickets, spec_groups, parsed_toolkit_specs, orch_mods = None, "", [], [], [], None

    ticket_group_map: dict[str, dict[str, Any]] = {}
    for idx, g in enumerate(spec_groups):
        for tid in g["tickets"]:
            ticket_group_map[tid] = {
                "index": idx + 1,
                "name": g["name"],
                "parallel": g["parallel"],
            }

    # Find impl branch HEAD to check merged tickets (reusing single git for-each-ref snapshot)
    impl_wt = next((w for w in worktrees if w.get("branch") == f"{version}-impl"), None)
    impl_merged_branches: set[str] = set()
    impl_merge_by_parent: dict[str, dict[str, Any]] = {}
    impl_merge_by_branch: dict[str, dict[str, Any]] = {}
    impl_base_sha: str | None = (impl_wt.get("head") if impl_wt else None) or local_branches.get(f"{version}-impl")
    if impl_base_sha and has_local and is_git_repo(effective_dir):
        merged_out = run_cmd(["git", "-C", str(effective_dir), "branch", "--merged", f"{version}-impl"], timeout=3.0)
        for line in merged_out.splitlines():
            b = line.strip().lstrip("*+ ").strip()
            if b:
                impl_merged_branches.add(b)
        merges_out = run_cmd(
            [
                "git",
                "-C",
                str(effective_dir),
                "log",
                "--merges",
                "--first-parent",
                "--format=%h|%P|%ct|%s",
                "-n",
                "200",
                f"{version}-impl",
            ],
            timeout=3.0,
        )
        for line in merges_out.splitlines():
            parts = line.split("|", 3)
            if len(parts) != 4:
                continue
            m_sha, parents_str, epoch_str, subj = parts
            parents = [p.strip() for p in parents_str.split() if p.strip()]
            try:
                m_epoch = int(epoch_str.strip())
            except ValueError:
                m_epoch = 0
            mc_info = {"sha": m_sha.strip(), "subject": subj.strip(), "epoch": m_epoch}
            for p_sha in parents[1:]:
                impl_merge_by_parent.setdefault(p_sha, mc_info)
                impl_merge_by_parent.setdefault(p_sha[:8], mc_info)
            bm = MERGE_BRANCH_SUBJECT_RE.match(subj.strip())
            if bm:
                impl_merge_by_branch.setdefault(bm.group(1), mc_info)

    spec_ids = {t["id"] for t in spec_tickets}
    pre_exec_ids = {
        "PRODUCT-MANAGER",
        "PM-COLD-REVIEW",
        "SOFTWARE-ARCHITECT",
        "ARCHITECT-COLD-REVIEW",
        "ORCHESTRATOR",
    }
    runs_by_ticket: dict[str, list[dict[str, Any]]] = {}
    all_runs: list[dict[str, Any]] = []
    for meta in raw_log_metas:
        tid = meta["ticket_id"]
        if not meta.get("is_dispatch_log") and (
            tid not in spec_ids
            and tid not in pre_exec_ids
            and tid not in active_meta
            and not match_post_impl_stage(tid, version)
        ):
            continue
        runs_by_ticket.setdefault(tid, []).append(meta)
        all_runs.append(meta)
    stage_ticket_ids: dict[str, list[str]] = {}
    extra_tickets: list[dict[str, Any]] = []
    seen_extra: set[str] = set()
    pipeline = (
        inspect_pipeline_config(effective_dir, list(active_meta.values()))
        if has_local
        else {
            "orchestrator_toolkit": False,
            "has_pipeline_runner": False,
            "has_uproject": False,
            "has_quality_gates": False,
            "has_art_review": False,
            "has_design_review": False,
            "has_code_review": False,
            "ue_step_chaining": False,
            "mirror_script": False,
            "mirror_configured": False,
            "mirror_enabled": False,
            "mirror_dir": "",
            "mirror_exists": False,
            "warm_intermediate": False,
            "warm_cooked": False,
            "warm_ddc": False,
            "ddc_dir": "",
            "playtest_config": "",
            "batch_playtest": False,
        }
    )

    available_stage_ids: set[str] = set()
    if (
        version
        and (
            pipeline.get("has_pipeline_runner")
            or pipeline_state
            or "PRODUCT-MANAGER" in runs_by_ticket
            or "SOFTWARE-ARCHITECT" in runs_by_ticket
            or "ORCHESTRATOR" in runs_by_ticket
            or "PRODUCT-MANAGER" in active_meta
            or "SOFTWARE-ARCHITECT" in active_meta
            or "ORCHESTRATOR" in active_meta
            or matching_pr
        )
    ):
        available_stage_ids.add("ORCHESTRATOR")
    if spec_tickets:
        if pipeline["has_quality_gates"]:
            available_stage_ids.add("STAGE1-GATES")
        if pipeline["has_design_review"]:
            available_stage_ids.add("REVIEW-DESIGN")
        if pipeline["has_art_review"]:
            available_stage_ids.add("REVIEW-ART")
        if pipeline["has_code_review"]:
            available_stage_ids.add("CODE-REVIEW")

    extra_parent_map: dict[str, str] = {}
    for tid in list(runs_by_ticket.keys()) + list(active_meta.keys()):
        if tid in spec_ids or tid in pre_exec_ids or tid in seen_extra:
            continue
        stage_key = match_post_impl_stage(tid, version)
        if stage_key:
            stage_ticket_ids.setdefault(stage_key, [])
            if tid not in stage_ticket_ids[stage_key]:
                stage_ticket_ids[stage_key].append(tid)
            continue
        seen_extra.add(tid)
        runs = runs_by_ticket.get(tid, [])
        last = runs[-1] if runs else {}
        act = active_meta.get(tid) or {}
        attached_parent = _infer_remediation_parent(
            tid,
            act,
            runs,
            spec_tickets,
            ticket_group_map,
            available_stage_ids,
            orch_dir,
            version,
            extra_parent_map=extra_parent_map,
        )
        if attached_parent:
            extra_parent_map[tid] = attached_parent
        if attached_parent and attached_parent in ticket_group_map:
            parent_grp = ticket_group_map[attached_parent]
            ticket_group_map[tid] = {
                "index": parent_grp["index"],
                "name": parent_grp["name"],
                "parallel": parent_grp["parallel"],
            }
        extra_tickets.append({
            "id": tid,
            "title": f"Task / Remediation ({tid})",
            "owner": act.get("role") or last.get("role") or "Agent",
            "scope": "Dispatched during orchestrator run.",
            "depends_on": [],
            "acs_count": 0,
            "checks": [],
            "owns": list(act.get("owns") or []),
            "shared_edits": list(act.get("shared_edits") or []),
            "hardware_notes": "",
            "verification_cmd": "",
            "attached_to": attached_parent,
        })

    # Second pass for chained remediations whose parent remediation appeared later in iteration order
    if extra_parent_map:
        for et in extra_tickets:
            if et.get("attached_to"):
                continue
            tid = et["id"]
            runs = runs_by_ticket.get(tid, [])
            act = active_meta.get(tid) or {}
            attached_parent = _infer_remediation_parent(
                tid,
                act,
                runs,
                spec_tickets,
                ticket_group_map,
                available_stage_ids,
                orch_dir,
                version,
                extra_parent_map=extra_parent_map,
            )
            if attached_parent:
                et["attached_to"] = attached_parent
                extra_parent_map[tid] = attached_parent
                if attached_parent in ticket_group_map:
                    parent_grp = ticket_group_map[attached_parent]
                    ticket_group_map[tid] = {
                        "index": parent_grp["index"],
                        "name": parent_grp["name"],
                        "parallel": parent_grp["parallel"],
                    }

    combined_tickets = spec_tickets + extra_tickets

    # Compute topological wave fallback for tickets not placed in an explicit Execution Plan group
    # (skipping remediation tickets attached to a parent ticket or post-impl stage).
    ungrouped_ids = [
        t["id"]
        for t in combined_tickets
        if t["id"] not in ticket_group_map and not t.get("attached_to")
    ]
    if ungrouped_ids:
        deps_by_id = {t["id"]: list(t.get("depends_on") or []) for t in combined_tickets}
        base_col = len(spec_groups) + 1
        computed_col: dict[str, int] = {}
        visiting: set[str] = set()

        def resolve_col(tid: str) -> int:
            if tid in ticket_group_map:
                return int(ticket_group_map[tid]["index"])
            if tid in computed_col:
                return computed_col[tid]
            if tid in visiting:
                return base_col
            visiting.add(tid)
            col_idx = base_col
            for dep in deps_by_id.get(tid, []):
                if dep in deps_by_id or dep in ticket_group_map:
                    col_idx = max(col_idx, resolve_col(dep) + 1)
            visiting.discard(tid)
            computed_col[tid] = col_idx
            return col_idx

        for tid in ungrouped_ids:
            resolve_col(tid)

        col_counts: dict[int, int] = {}
        for tid in ungrouped_ids:
            c = computed_col[tid]
            col_counts[c] = col_counts.get(c, 0) + 1
        distinct_cols = sorted(col_counts.keys())
        multi_wave = len(distinct_cols) > 1
        for tid in ungrouped_ids:
            c = computed_col[tid]
            wave_num = distinct_cols.index(c) + 1
            if not spec_groups and multi_wave:
                glabel = f"Wave {wave_num}"
            elif multi_wave:
                glabel = f"Tasks / Wave {wave_num}"
            else:
                glabel = "Tasks / Remediation"
            ticket_group_map[tid] = {
                "index": c,
                "name": glabel,
                "parallel": col_counts[c] > 1,
            }

    wt_by_branch = {w.get("branch", ""): w for w in worktrees}
    raw_status_tickets = status_json.get("tickets", {}) if isinstance(status_json, dict) else {}
    status_tickets: dict[str, Any] = {}
    if isinstance(raw_status_tickets, dict):
        for st_tid, st_val in raw_status_tickets.items():
            if not isinstance(st_val, dict):
                continue
            # Never bleed an active ticket from another version into the requested version
            if st_tid in other_version_active_tids:
                continue
            if not _meta_matches_version(st_val, version):
                continue
            # Ignore stale watchdog snapshots for tickets that were already stopped/exited
            if st_tid not in active_meta:
                if not watchdog_health["healthy"]:
                    continue
                st_pid = st_val.get("pid")
                if not (isinstance(st_pid, int) and st_pid > 0 and pid_alive(st_pid)):
                    continue
            status_tickets[st_tid] = st_val

    live_processes_raw = get_live_processes(project_name_override or effective_dir.name) if has_local else []

    def _has_live_stage_process(sid: str) -> bool:
        if not has_local or not version:
            return False
        pstate_dict = pipeline_state if isinstance(pipeline_state, dict) else None
        alias_ids = _stage_reset_id_set(sid, version)
        launched_pid = _get_live_launched_pid(orch_dir, version, alias_ids)
        if launched_pid is not None and not _is_runner_moved_past_stage(pstate_dict, sid, launched_pid):
            return True
        if _find_live_ps_stage_pid(
            effective_dir,
            version,
            sid,
            live_procs=live_processes_raw,
            pipeline_state=pstate_dict,
        ) is not None:
            return True
        return False

    live_processes = [{k: v for k, v in p.items() if k != "_full_cmd"} for p in live_processes_raw]

    nodes: list[dict[str, Any]] = []
    node_status_map: dict[str, str] = {}

    for t in combined_tickets:
        tid = t["id"]
        runs = runs_by_ticket.get(tid, [])
        latest_run = runs[-1] if runs else None
        act = active_meta.get(tid)
        live_stat = status_tickets.get(tid) if (watchdog_health["healthy"] or act is not None) else None

        branch_name = (
            (act or {}).get("branch")
            or (latest_run or {}).get("branch")
            or (f"{version}-impl-{tid}" if version != "default" else tid)
        )
        wt = wt_by_branch.get(branch_name)
        wt_path = Path(wt["path"]) if wt else (Path(act["worktree"]) if act and act.get("worktree") else None)
        run_base_sha = (act or {}).get("base_sha") or (latest_run or {}).get("base_sha") or ""
        base_sha = run_base_sha or impl_base_sha

        git_info = _cached_git_info(wt_path, branch_name, base_sha)
        branch_tip_sha = local_branches.get(branch_name) or ""
        merge_commit = (
            impl_merge_by_parent.get(branch_tip_sha)
            or (impl_merge_by_parent.get(branch_tip_sha[:8]) if branch_tip_sha else None)
            or impl_merge_by_branch.get(branch_name)
        )
        latest_commit_subject = (
            str(git_info["commits"][0].get("subject") or "")
            if git_info.get("commits")
            else ""
        )
        is_wip_tip = bool(WIP_COMMIT_RE.match(latest_commit_subject))

        is_running = bool(act or live_stat or _has_live_stage_process(tid))
        has_clean_exit = bool(latest_run and latest_run.get("exit_code") == 0)
        has_failed_exit = bool(
            latest_run
            and not is_running
            and (latest_run.get("exit_code") is None or latest_run.get("exit_code") != 0)
        )
        # Safeguard: only promote a ticket to merged when Git proves non-WIP work
        # from this run landed on <version>-impl with a clean working tree (blocks 0-commit
        # branches sitting at base_sha, unmerged truncated runs, WIP commits, and failed re-runs).
        has_zero_commit_branch = bool(
            run_base_sha
            and git_info.get("exists")
            and git_info.get("ahead_count", 0) == 0
            and branch_tip_sha not in impl_merge_by_parent
            and (not branch_tip_sha or branch_tip_sha[:8] not in impl_merge_by_parent)
        )
        has_verified_commits = bool(
            not is_wip_tip
            and (
                (bool(run_base_sha) and git_info.get("ahead_count", 0) > 0)
                or (
                    not run_base_sha
                    and bool(branch_tip_sha)
                    and (
                        branch_tip_sha in impl_merge_by_parent
                        or branch_tip_sha[:8] in impl_merge_by_parent
                    )
                )
            )
        )
        run_dispatch_ts = parse_iso_utc((latest_run or {}).get("dispatch_utc")) if latest_run else None
        deleted_branch_merged = bool(
            not git_info.get("exists")
            and branch_name not in local_branches
            and merge_commit is not None
            and run_dispatch_ts is not None
            and int(merge_commit.get("epoch") or 0) >= int(run_dispatch_ts) - 5
        )
        clean_merged = bool(
            has_clean_exit
            and not is_wip_tip
            and git_info.get("dirty_count", 0) == 0
            and (
                (branch_name in impl_merged_branches and not has_zero_commit_branch)
                or deleted_branch_merged
            )
        )
        merged_after_nonzero_exit = bool(
            has_failed_exit
            and git_info.get("dirty_count", 0) == 0
            and (
                (branch_name in impl_merged_branches and has_verified_commits)
                or deleted_branch_merged
            )
        )
        is_merged = clean_merged or merged_after_nonzero_exit

        if is_running:
            status = "running"
        elif is_merged:
            status = "merged"
        elif has_clean_exit and not is_wip_tip:
            status = "completed"
        elif has_failed_exit or is_wip_tip:
            status = "failed"
        elif git_info.get("ahead_count", 0) > 0 and not is_wip_tip:
            status = "completed"
        else:
            status = "pending"

        node_status_map[tid] = status
        grp = ticket_group_map.get(tid, {"index": len(spec_groups) + 1, "name": "Tasks / Remediation", "parallel": True})

        role = t["owner"] or (act or {}).get("role") or (latest_run or {}).get("role") or "Agent"
        role_key = t.get("role_key") or PIPELINE_ROLE_ALIASES.get(str(role).strip().lower(), "")
        eff_prov, eff_mod, eff_think, eff_src = resolve_stage_routing(role_key)
        provider = (latest_run or {}).get("provider") or eff_prov
        model = (latest_run or {}).get("model") or eff_mod
        thinking = (latest_run or {}).get("thinking") or eff_think
        runtime = (latest_run or {}).get("runtime") or ""
        owns = list((act or {}).get("owns") or t.get("owns") or [])
        shared_edits = list((act or {}).get("shared_edits") or t.get("shared_edits") or [])
        brief_rel, brief_bytes = find_brief_file(orch_dir, version, tid, act)

        nodes.append({
            "id": tid,
            "kind": "ticket",
            "title": t["title"],
            "owner": role,
            "role_key": role_key,
            "model_source": eff_src,
            "provider": provider,
            "model": model,
            "thinking": thinking,
            "runtime": runtime,
            "scope": t["scope"],
            "depends_on": t["depends_on"],
            "checks": t["checks"],
            "acs_count": t["acs_count"],
            "owns": owns,
            "shared_edits": shared_edits,
            "hardware_flag": (act or {}).get("hardware_flag") or "",
            "needs_hardware": False,
            "next_wave": False,
            "block_reason": "",
            "mirror_dir": (act or {}).get("mirror_dir") or "",
            "brief_rel_path": brief_rel,
            "brief_bytes": brief_bytes,
            "group_index": grp["index"],
            "group_name": grp["name"],
            "parallel": grp["parallel"],
            "attached_to": t.get("attached_to") or "",
            "status": status,
            "merged_with_warning": bool(merged_after_nonzero_exit),
            "output_truncated": bool(latest_run and latest_run.get("output_truncated")),
            "exit_reason": str((latest_run or {}).get("exit_reason") or ""),
            "stopped_by_user": bool(latest_run and latest_run.get("stopped_by_user")),
            "merge_commit": (
                {"sha": merge_commit["sha"], "subject": merge_commit["subject"]}
                if (is_merged and merge_commit)
                else None
            ),
            "branch": branch_name,
            "worktree": str(wt_path) if wt_path else "",
            "live": live_stat,
            "active_meta": act,
            "runs": runs,
            "git": git_info,
        })

    # Compute DAG streaming plan when project provides tools/orchestrator/dispatch.py
    done_states = {"completed", "merged"}
    dag_plan: dict[str, Any] = {
        "next_wave": [],
        "spec_same_group_overlaps": [],
        "spec_dag_incomparable_overlaps": [],
        "active_hardware_busy": False,
        "ready": [],
        "blocked": [],
    }
    if parsed_toolkit_specs and orch_mods:
        try:
            dispatch_mod = orch_mods["dispatch"]
            merged_ids = {tid for tid, st in node_status_map.items() if st in done_states}
            active_ids = {tid for tid, st in node_status_map.items() if st == "running"}
            active_bounds = {
                tid: list(meta.get("owns") or []) + list(meta.get("shared_edits") or [])
                for tid, meta in active_meta.items()
            }
            active_hw_busy = any(meta.get("hardware_flag") == "GRANTED" for meta in active_meta.values())
            dag_plan = dispatch_mod.compute_dag_plan(
                parsed_toolkit_specs,
                merged_ids=merged_ids,
                active_ids=active_ids,
                active_boundaries=active_bounds,
                active_hw_busy=active_hw_busy,
            )
        except Exception:
            pass

    next_wave_map = {item["ticket_id"]: item for item in dag_plan.get("next_wave", [])}
    ready_plan_map = {item["ticket_id"]: item for item in dag_plan.get("ready", [])}
    blocked_plan_map = {item["ticket_id"]: item for item in dag_plan.get("blocked", [])}

    for n in nodes:
        tid = n["id"]
        plan_entry = next_wave_map.get(tid) or ready_plan_map.get(tid)
        if plan_entry:
            n["needs_hardware"] = bool(plan_entry.get("needs_hardware"))
        if tid in next_wave_map:
            n["next_wave"] = True
            if not n["hardware_flag"]:
                n["hardware_flag"] = next_wave_map[tid].get("recommended_hardware_flag", "")

        if n["status"] == "pending":
            b_entry = blocked_plan_map.get(tid)
            if b_entry and b_entry.get("reason") == "active_boundary_overlap":
                n["status"] = "blocked"
                conflicts = [c.get("active_ticket", "?") for c in b_entry.get("conflicts", [])]
                n["block_reason"] = f"Owns overlap with {', '.join(conflicts)}"
            else:
                deps = n["depends_on"]
                if not deps or all(node_status_map.get(d) in done_states for d in deps):
                    n["status"] = "ready"
                else:
                    n["status"] = "blocked"
            node_status_map[tid] = n["status"]

    edges: list[dict[str, Any]] = []
    for n in nodes:
        for dep in n["depends_on"]:
            edges.append({
                "from": dep,
                "to": n["id"],
                "active": n["status"] in ("running", "ready") and node_status_map.get(dep) in done_states,
                "done": n["status"] in done_states and node_status_map.get(dep) in done_states,
            })

    # Pre-execution pipeline stages (Product Manager -> Software Architect -> Orchestrator)
    has_pre_exec = bool(
        version
        and (
            pipeline.get("has_pipeline_runner")
            or pipeline_state
            or "PRODUCT-MANAGER" in runs_by_ticket
            or "SOFTWARE-ARCHITECT" in runs_by_ticket
            or "ORCHESTRATOR" in runs_by_ticket
            or "PRODUCT-MANAGER" in active_meta
            or "SOFTWARE-ARCHITECT" in active_meta
            or "ORCHESTRATOR" in active_meta
            or matching_pr
        )
    )
    if has_pre_exec:
        group_shift = 3
        for n in nodes:
            n["group_index"] = int(n.get("group_index") or 1) + group_shift

        stages_state = pipeline_state.get("stages") or {}
        pm_state = stages_state.get("PRODUCT-MANAGER") or {}
        pm_cold_state = stages_state.get("PM-COLD-REVIEW") or {}
        arch_state = stages_state.get("SOFTWARE-ARCHITECT") or {}
        orch_state = stages_state.get("ORCHESTRATOR") or {}
        runner_pid = pipeline_state.get("runner_pid")
        runner_alive = bool(isinstance(runner_pid, int) and pid_alive(runner_pid))

        pm_cold_runs = runs_by_ticket.get("PM-COLD-REVIEW", [])
        pm_cold_active = active_meta.get("PM-COLD-REVIEW")
        pm_cold_live = status_tickets.get("PM-COLD-REVIEW") if (watchdog_health["healthy"] or status_json.get("state") == "RUNNING") else None
        pm_cold_pid = pm_cold_state.get("pid")
        pm_cold_running = bool(
            pm_cold_active
            or pm_cold_live
            or (str(pm_cold_state.get("status") or "") == "running" and isinstance(pm_cold_pid, int) and pid_alive(pm_cold_pid))
        )

        has_prod_spec_file = bool(
            (has_local and (effective_dir / "docs" / "specs" / f"{version}.md").is_file())
            or (matching_pr and matching_pr.get("has_product_spec"))
            or spec_path
        )

        def build_pre_stage(
            sid: str,
            title: str,
            owner: str,
            role_key: str,
            scope: str,
            deps: list[str],
            gidx: int,
            gname: str,
            stage_meta: dict[str, Any],
            default_branch: str,
            fallback_completed: bool,
            prereq_done: bool,
            extra_running: bool = False,
            extra_live: dict[str, Any] | None = None,
        ) -> dict[str, Any]:
            runs = runs_by_ticket.get(sid, [])
            latest = runs[-1] if runs else None
            act = active_meta.get(sid)
            live_stat = (status_tickets.get(sid) if (watchdog_health["healthy"] or act is not None) else None) or extra_live
            st_meta = str(stage_meta.get("status") or "")
            stage_pid = stage_meta.get("pid")
            stage_running = bool(
                act
                or live_stat
                or extra_running
                or (
                    st_meta == "running"
                    and (
                        (isinstance(stage_pid, int) and pid_alive(stage_pid))
                        or (stage_pid is None and runner_alive)
                    )
                )
            )

            if stage_running:
                st = "running"
            elif st_meta in ("completed", "skipped") or (latest and latest.get("exit_code") == 0) or fallback_completed:
                st = "completed"
            elif st_meta == "failed" or (latest and (latest.get("exit_code") is None or latest.get("exit_code") != 0)):
                st = "failed"
            elif prereq_done:
                st = "ready"
            else:
                st = "blocked"

            node_status_map[sid] = st
            eff_prov, eff_mod, eff_think, eff_src = resolve_stage_routing(role_key)
            prov = (latest or {}).get("provider") or stage_meta.get("provider") or eff_prov
            mod = (latest or {}).get("model") or stage_meta.get("model") or eff_mod
            think = (latest or {}).get("thinking") or stage_meta.get("thinking") or eff_think
            br = (act or {}).get("branch") or (latest or {}).get("branch") or default_branch
            wt = wt_by_branch.get(br)
            wt_path = Path(wt["path"]) if wt else (Path(act["worktree"]) if act and act.get("worktree") else None)
            git_info = _cached_git_info(wt_path, br, (act or {}).get("base_sha")) if (runs or act or wt) else {"exists": False}

            return {
                "id": sid,
                "kind": "pipeline",
                "title": title,
                "owner": owner,
                "role_key": role_key,
                "model_source": eff_src,
                "provider": prov,
                "model": mod,
                "thinking": think,
                "runtime": (latest or {}).get("runtime") or "pi-profile",
                "scope": scope,
                "depends_on": deps,
                "checks": [],
                "acs_count": 0,
                "owns": (
                    [f"docs/specs/{version}.md"]
                    if sid == "PRODUCT-MANAGER"
                    else ([f"docs/specs/{version}-technical-spec.md"] if sid == "SOFTWARE-ARCHITECT" else [])
                ),
                "shared_edits": [],
                "hardware_flag": "",
                "needs_hardware": False,
                "next_wave": False,
                "block_reason": "",
                "mirror_dir": "",
                "brief_rel_path": None,
                "brief_bytes": 0,
                "group_index": gidx,
                "group_name": gname,
                "parallel": False,
                "status": st,
                "output_truncated": bool(latest and latest.get("output_truncated")),
                "exit_reason": str((latest or {}).get("exit_reason") or ""),
                "stopped_by_user": bool(latest and latest.get("stopped_by_user")),
                "branch": br,
                "worktree": str(wt_path) if wt_path else "",
                "live": live_stat,
                "active_meta": act,
                "runs": runs,
                "git": git_info,
            }

        pm_title = (
            f"PR #{matching_pr['number']}: Cold Review & Gates ({version})"
            if matching_pr
            else (f"Product Spec, Cold Review & Gates ({version})" if has_prod_spec_file else f"Awaiting {version}-spec PR")
        )
        pm_scope = (
            f"Detects latest PR #{matching_pr['number']} ({matching_pr['branch']} — {matching_pr['url']}), spawns read-only independent cold reviewer (never writes) to analyze the product spec, returns findings to parent Product Manager to triage, review & implement only valid findings, runs product-spec & art-inventory quality gates, then hands off to Software Architect."
            if matching_pr
            else f"Detects latest {version}-spec PR, spawns read-only independent cold reviewer (never writes) to analyze the product spec, returns findings to parent Product Manager to triage, review & implement only valid findings, runs quality gates, then hands off to Software Architect."
        )
        pm_node = build_pre_stage(
            "PRODUCT-MANAGER",
            pm_title,
            "Product Manager",
            "product-manager",
            pm_scope,
            [],
            0,
            "Product Manager",
            pm_state,
            (matching_pr or {}).get("branch") or pipeline_state.get("branch") or f"{version}-spec",
            fallback_completed=bool((spec_tickets or arch_state.get("status") in ("running", "completed")) and not pm_state),
            prereq_done=bool(matching_pr or has_prod_spec_file),
            extra_running=pm_cold_running or _has_live_stage_process("PRODUCT-MANAGER"),
            extra_live=pm_cold_live if pm_cold_running else None,
        )
        pm_telemetry = parse_pm_substeps(
            orch_dir=orch_dir,
            pm_runs=runs_by_ticket.get("PRODUCT-MANAGER", []),
            pm_state=pm_state,
            pm_status=pm_node["status"],
            matching_pr=matching_pr,
            has_prod_spec_file=has_prod_spec_file,
            cold_runs=pm_cold_runs,
            cold_stage_running=pm_cold_running,
        )
        pm_node["substeps"] = pm_telemetry["substeps"]
        pm_node["stage_details"] = pm_telemetry
        pm_cold_prov, pm_cold_mod, pm_cold_think, pm_cold_src = resolve_stage_routing("pm-cold-review")
        pm_cold_st = (
            "running"
            if pm_cold_running
            else (
                str(pm_cold_state.get("status") or "")
                if str(pm_cold_state.get("status") or "") in ("completed", "failed")
                else (
                    pm_telemetry["cold_review"]["status"]
                    if pm_telemetry["cold_review"]["status"] in ("completed", "failed")
                    else ("ready" if (matching_pr or has_prod_spec_file) else "pending")
                )
            )
        )
        pm_node["cold_review_stage"] = {
            "id": "PM-COLD-REVIEW",
            "role_key": "pm-cold-review",
            "label": "Independent Cold Review (PM)",
            "status": pm_cold_st,
            "provider": pm_cold_prov,
            "model": pm_cold_mod,
            "thinking": pm_cold_think,
            "model_source": pm_cold_src,
            "runs": pm_cold_runs,
            "active_meta": pm_cold_active,
        }
        if pm_cold_runs:
            pm_node["runs"] = sorted(
                (pm_node.get("runs") or []) + pm_cold_runs,
                key=lambda r: str(r.get("dispatch_utc") or r.get("run_id") or ""),
            )

        pm_done = node_status_map.get("PRODUCT-MANAGER") in done_states
        cold_state = stages_state.get("ARCHITECT-COLD-REVIEW") or {}
        cold_runs = runs_by_ticket.get("ARCHITECT-COLD-REVIEW", [])
        cold_active = active_meta.get("ARCHITECT-COLD-REVIEW")
        cold_live = status_tickets.get("ARCHITECT-COLD-REVIEW") if (watchdog_health["healthy"] or status_json.get("state") == "RUNNING") else None
        cold_pid = cold_state.get("pid")
        cold_stage_running = bool(
            cold_active
            or cold_live
            or (str(cold_state.get("status") or "") == "running" and isinstance(cold_pid, int) and pid_alive(cold_pid))
        )
        arch_node = build_pre_stage(
            "SOFTWARE-ARCHITECT",
            f"Technical Spec, Gates & Cold Review ({version})",
            "Software Architect",
            "software-architect",
            f"Drafts docs/specs/{version}-technical-spec.md from {version}-spec PR, spawns read-only independent cold reviewer (never writes) to analyze the technical spec, returns findings to parent Software Architect to triage, review & implement only valid findings, runs requirements-architecture & security-privacy gates, then hands off directly to Orchestrator.",
            ["PRODUCT-MANAGER"],
            1,
            "Software Architect",
            arch_state,
            f"{version}-spec",
            fallback_completed=bool(spec_tickets and not arch_state),
            prereq_done=pm_done,
            extra_running=cold_stage_running or _has_live_stage_process("SOFTWARE-ARCHITECT"),
            extra_live=cold_live if cold_stage_running else None,
        )
        arch_telemetry = parse_architect_substeps(
            orch_dir=orch_dir,
            arch_runs=runs_by_ticket.get("SOFTWARE-ARCHITECT", []),
            arch_state=arch_state,
            arch_status=arch_node["status"],
            spec_text=spec_text,
            spec_tickets=spec_tickets,
            cold_runs=cold_runs,
            cold_stage_running=cold_stage_running,
        )
        arch_node["substeps"] = arch_telemetry["substeps"]
        arch_node["architect_details"] = arch_telemetry
        cold_prov, cold_mod, cold_think, cold_src = resolve_stage_routing("architect-cold-review")
        cold_st = (
            "running"
            if cold_stage_running
            else (
                str(cold_state.get("status") or "")
                if str(cold_state.get("status") or "") in ("completed", "failed")
                else (
                    arch_telemetry["cold_review"]["status"]
                    if arch_telemetry["cold_review"]["status"] in ("completed", "failed")
                    else ("ready" if (spec_text and spec_text.strip()) else "pending")
                )
            )
        )
        arch_node["cold_review_stage"] = {
            "id": "ARCHITECT-COLD-REVIEW",
            "role_key": "architect-cold-review",
            "label": "Independent Cold Review",
            "status": cold_st,
            "provider": cold_prov,
            "model": cold_mod,
            "thinking": cold_think,
            "model_source": cold_src,
            "runs": cold_runs,
            "active_meta": cold_active,
        }
        if cold_runs:
            arch_node["runs"] = sorted(
                (arch_node.get("runs") or []) + cold_runs,
                key=lambda r: str(r.get("dispatch_utc") or r.get("run_id") or ""),
            )
        any_ticket_activity = any(n["status"] in ("running", "completed", "merged", "failed") for n in nodes)
        all_tickets_done = bool(spec_tickets) and all(node_status_map.get(t["id"]) in done_states for t in spec_tickets)
        orch_node = build_pre_stage(
            "ORCHESTRATOR",
            f"Execution Pipeline Handoff ({version})",
            "Orchestrator",
            "orchestrator",
            f"Executes approved docs/specs/{version}-technical-spec.md on {version}-impl: DAG streaming, quality gates, visual & code review, Stage 3 merge & Win64 release.",
            ["SOFTWARE-ARCHITECT"],
            2,
            "Orchestrator",
            orch_state,
            f"{version}-impl",
            fallback_completed=all_tickets_done and not orch_state,
            prereq_done=(node_status_map.get("SOFTWARE-ARCHITECT") in done_states),
            extra_running=_has_live_stage_process("ORCHESTRATOR"),
        )
        if orch_node["status"] == "ready" and any_ticket_activity and not orch_state:
            orch_node["status"] = "running"
            node_status_map["ORCHESTRATOR"] = "running"

        pre_nodes = [pm_node, arch_node, orch_node]
        pre_edges = [
            {
                "from": "PRODUCT-MANAGER",
                "to": "SOFTWARE-ARCHITECT",
                "active": arch_node["status"] in ("running", "ready") and pm_done,
                "done": arch_node["status"] in done_states and pm_done,
            },
            {
                "from": "SOFTWARE-ARCHITECT",
                "to": "ORCHESTRATOR",
                "active": orch_node["status"] in ("running", "ready") and arch_node["status"] in done_states,
                "done": orch_node["status"] in done_states and arch_node["status"] in done_states,
            },
        ]
        # Connect Orchestrator to root execution tickets (skip remediation tasks attached to a parent)
        for n in nodes:
            if not n.get("depends_on") and not n.get("attached_to"):
                pre_edges.append({
                    "from": "ORCHESTRATOR",
                    "to": n["id"],
                    "active": n["status"] in ("running", "ready") and orch_node["status"] in ("running", "completed", "merged"),
                    "done": n["status"] in done_states and orch_node["status"] in ("running", "completed", "merged"),
                })

        nodes = pre_nodes + nodes
        edges = pre_edges + edges

    # Post-implementation review milestones (adapted dynamically to project capabilities)
    if nodes and spec_tickets and (
        pipeline["has_quality_gates"]
        or pipeline["has_design_review"]
        or pipeline["has_art_review"]
        or pipeline["has_code_review"]
    ):
        all_dep_targets = {d for t in spec_tickets for d in t["depends_on"]}
        leaf_ticket_ids = [t["id"] for t in spec_tickets if t["id"] not in all_dep_targets]
        if not leaf_ticket_ids:
            leaf_ticket_ids = [spec_tickets[-1]["id"]]
        impl_remediation_blocking = any(
            (not et.get("attached_to") or et.get("attached_to") in spec_ids or et.get("attached_to") == "ORCHESTRATOR")
            and node_status_map.get(et["id"]) not in done_states
            for et in extra_tickets
        )
        all_impl_done = (
            all(node_status_map.get(t["id"]) in done_states for t in spec_tickets)
            and not impl_remediation_blocking
        )

        def build_stage_node(
            stage_id: str,
            title: str,
            owner: str,
            scope: str,
            deps: list[str],
            group_idx: int,
            group_name: str,
            parallel: bool,
            default_branch: str,
            prereqs_done: bool,
        ) -> dict[str, Any]:
            mapped_tids = stage_ticket_ids.get(stage_id) or [stage_id]
            runs: list[dict[str, Any]] = []
            for mtid in mapped_tids:
                runs.extend(runs_by_ticket.get(mtid, []))
            runs.sort(key=lambda r: (float(r.get("mtime") or 0.0), str(r.get("dispatch_utc") or r.get("run_id") or "")))
            latest = runs[-1] if runs else None
            act = None
            live_stat = None
            primary_tid = mapped_tids[-1]
            for mtid in mapped_tids:
                if act is None and active_meta.get(mtid):
                    act = active_meta[mtid]
                    primary_tid = mtid
                if live_stat is None and (watchdog_health["healthy"] or active_meta.get(mtid) is not None):
                    ls = status_tickets.get(mtid)
                    if ls:
                        live_stat = ls
                        primary_tid = mtid
            br = (act or {}).get("branch") or (latest or {}).get("branch") or default_branch
            wt = wt_by_branch.get(br)
            wt_path = Path(wt["path"]) if wt else (Path(act["worktree"]) if act and act.get("worktree") else None)
            git_info = (
                _cached_git_info(wt_path, br, (act or {}).get("base_sha") or impl_base_sha)
                if (runs or act or wt)
                else {"exists": False}
            )
            brief_rel, brief_bytes = find_brief_file(orch_dir, version, primary_tid, act)
            stage_running = bool(act or live_stat or _has_live_stage_process(stage_id))
            release_tagged = bool(stage_id == "RELEASE-LOCK" and version and version in git_tags and prereqs_done)

            if stage_running:
                st = "running"
            elif latest and latest.get("exit_code") == 0:
                st = "completed"
            elif latest and (latest.get("exit_code") is None or latest.get("exit_code") != 0):
                st = "failed"
            elif release_tagged:
                st = "completed"
            elif prereqs_done:
                st = "ready"
            else:
                st = "blocked"

            stage_role_key = PIPELINE_ROLE_ALIASES.get(str(owner).strip().lower(), "")
            eff_prov, eff_mod, eff_think, eff_src = resolve_stage_routing(stage_role_key)
            node_obj: dict[str, Any] = {
                "id": stage_id,
                "kind": "milestone",
                "title": title,
                "owner": owner,
                "role_key": stage_role_key,
                "model_source": eff_src,
                "provider": (latest or {}).get("provider") or eff_prov,
                "model": (latest or {}).get("model") or eff_mod,
                "thinking": (latest or {}).get("thinking") or eff_think,
                "runtime": (latest or {}).get("runtime") or "",
                "scope": scope,
                "depends_on": deps,
                "checks": [],
                "acs_count": 0,
                "owns": list((act or {}).get("owns") or []),
                "shared_edits": list((act or {}).get("shared_edits") or []),
                "hardware_flag": (act or {}).get("hardware_flag") or "",
                "needs_hardware": False,
                "next_wave": False,
                "block_reason": "",
                "mirror_dir": (act or {}).get("mirror_dir") or "",
                "brief_rel_path": brief_rel,
                "brief_bytes": brief_bytes,
                "group_index": group_idx,
                "group_name": group_name,
                "parallel": parallel,
                "status": st,
                "output_truncated": bool(latest and latest.get("output_truncated")),
                "exit_reason": str((latest or {}).get("exit_reason") or ""),
                "stopped_by_user": bool(latest and latest.get("stopped_by_user")),
                "branch": br,
                "worktree": str(wt_path) if wt_path else "",
                "live": live_stat,
                "active_meta": act,
                "runs": runs,
                "git": git_info,
            }

            if stage_id in REVIEW_REMEDIATION_PASS_STAGES:
                node_obj["remediation_passes"] = get_stage_remediation_passes(stage_id)

            # Evaluate gate/review verdicts BEFORE marking downstream stages ready (prevents FAIL/BLOCKED auto-handoffs)
            md = parse_review_stage_substeps(effective_dir, orch_dir, version, node_obj, known_tags=git_tags)
            if st == "completed" and not stage_running:
                verdict_failed = False
                sub_by_id = {s["id"]: s for s in (md.get("substeps") or []) if isinstance(s, dict) and s.get("id")}
                if stage_id == "STAGE1-GATES":
                    verdict_failed = any(
                        isinstance(g, dict) and g.get("decision") in ("FAIL", "BLOCKED")
                        for g in (md.get("gates") or [])
                    )
                elif stage_id == "REVIEW-DESIGN":
                    verdict_failed = (sub_by_id.get("review-doc") or {}).get("status") == "failed"
                elif stage_id == "REVIEW-ART":
                    verdict_failed = (
                        (sub_by_id.get("likeness") or {}).get("status") == "failed"
                        or (sub_by_id.get("provenance") or {}).get("status") == "failed"
                    )
                elif stage_id == "CODE-REVIEW":
                    verdict_failed = (
                        (sub_by_id.get("verdict") or {}).get("status") == "failed"
                        or (sub_by_id.get("gates") or {}).get("status") == "failed"
                    )
                if verdict_failed:
                    st = "failed"
                    node_obj["status"] = st
                    md = parse_review_stage_substeps(effective_dir, orch_dir, version, node_obj, known_tags=git_tags)

            node_obj["substeps"] = md["substeps"]
            node_obj["stage_details"] = md
            node_status_map[stage_id] = st
            return node_obj

        next_group_idx = max(
            (int(n.get("group_index") or 0) for n in nodes if not n.get("attached_to")),
            default=len(spec_groups),
        ) + 1
        review_nodes: list[dict[str, Any]] = []
        stage1_ids: list[str] = []

        if pipeline["has_quality_gates"]:
            review_nodes.append(
                build_stage_node(
                    "STAGE1-GATES",
                    "Deterministic Quality Gates",
                    "Orchestrator",
                    f"Stage 1: deterministic quality gate sweep on integrated {version}-impl commit.",
                    leaf_ticket_ids,
                    next_group_idx,
                    "Stage 1: Gates & Visual Review" if (pipeline["has_design_review"] or pipeline["has_art_review"]) else "Stage 1: Quality Gates",
                    True,
                    f"{version}-impl",
                    all_impl_done,
                )
            )
            stage1_ids.append("STAGE1-GATES")

        if pipeline["has_design_review"]:
            review_nodes.append(
                build_stage_node(
                    "REVIEW-DESIGN",
                    "Designer Visual Review",
                    "Designer",
                    f"Stage 1 (Parallel): visual review of {version} candidate outputs.",
                    leaf_ticket_ids,
                    next_group_idx,
                    "Stage 1: Gates & Visual Review",
                    True,
                    f"{version}-impl",
                    all_impl_done,
                )
            )
            stage1_ids.append("REVIEW-DESIGN")

        if pipeline["has_art_review"]:
            review_nodes.append(
                build_stage_node(
                    "REVIEW-ART",
                    "Cold Art Reviewer",
                    "Art Reviewer",
                    "Stage 1 (Parallel, Read-Only): independent likeness, framing & provenance review.",
                    leaf_ticket_ids,
                    next_group_idx,
                    "Stage 1: Gates & Visual Review",
                    True,
                    f"{version}-impl",
                    all_impl_done,
                )
            )
            stage1_ids.append("REVIEW-ART")

        prev_ids = stage1_ids or leaf_ticket_ids
        stage1_remediation_blocking = any(
            et.get("attached_to") in set(stage1_ids)
            and node_status_map.get(et["id"]) not in done_states
            for et in extra_tickets
        )
        prev_done = (
            all(node_status_map.get(sid) in done_states for sid in prev_ids)
            and not stage1_remediation_blocking
        )
        if stage1_ids:
            next_group_idx += 1

        if pipeline["has_code_review"]:
            review_nodes.append(
                build_stage_node(
                    "CODE-REVIEW",
                    f"Independent Code Reviewer ({version})",
                    "Code Reviewer",
                    f"Stage 2: single-pass independent code review across integrated {version}-impl diff.",
                    prev_ids,
                    next_group_idx,
                    "Stage 2: Code Review",
                    False,
                    f"{version}-impl-code-review",
                    prev_done,
                )
            )
            prev_ids = ["CODE-REVIEW"]
            stage2_remediation_blocking = any(
                et.get("attached_to") == "CODE-REVIEW"
                and node_status_map.get(et["id"]) not in done_states
                for et in extra_tickets
            )
            prev_done = (
                node_status_map.get("CODE-REVIEW") in done_states
                and not stage2_remediation_blocking
            )
            next_group_idx += 1

        release_branch = str(pipeline_state.get("branch") or f"{version}-spec")
        if release_branch in ("main", "master"):
            release_branch = f"{version}-spec"
        review_nodes.append(
            build_stage_node(
                "RELEASE-LOCK",
                "Final Verification & Release Gate",
                "Orchestrator",
                f"Final verification sweep & baseline/release lock for {version}.",
                prev_ids,
                next_group_idx,
                "Release Gate",
                False,
                release_branch,
                prev_done,
            )
        )

        nodes.extend(review_nodes)
        for rn in review_nodes:
            for dep in rn["depends_on"]:
                edges.append({
                    "from": dep,
                    "to": rn["id"],
                    "active": rn["status"] in ("running", "ready") and node_status_map.get(dep) in done_states,
                    "done": rn["status"] in done_states and node_status_map.get(dep) in done_states,
                })

    # Ensure every attached remediation inherits its parent node's column group metadata
    parent_by_id = {pn["id"]: pn for pn in nodes}
    for n in nodes:
        parent_id = n.get("attached_to")
        if parent_id and parent_id in parent_by_id:
            pnode = parent_by_id[parent_id]
            n["group_index"] = pnode["group_index"]
            n["group_name"] = pnode["group_name"]
            n["parallel"] = pnode["parallel"]

    # Attach live gate/verification/review sub-steps to every pipeline stage node
    ticket_nodes_all = [n for n in nodes if n["kind"] == "ticket"]
    for n in nodes:
        if n["id"] == "SOFTWARE-ARCHITECT":
            continue
        if n["id"] == "ORCHESTRATOR":
            od = parse_orchestrator_substeps(watchdog_health, ticket_nodes_all, node_status_map, n["status"])
            n["substeps"] = od["substeps"]
            n["stage_details"] = od
        elif n["kind"] == "ticket":
            td = parse_ticket_substeps(orch_dir, n)
            n["substeps"] = td["substeps"]
            n["stage_details"] = td
        elif n["kind"] == "milestone" and not n.get("stage_details"):
            md = parse_review_stage_substeps(effective_dir, orch_dir, version, n, known_tags=git_tags)
            n["substeps"] = md["substeps"]
            n["stage_details"] = md

    # Activity timeline
    timeline: list[dict[str, Any]] = []
    for r in all_runs:
        if r.get("dispatch_utc"):
            att = f", attempt {r['attempt']}" if r.get("attempt") else ""
            timeline.append({
                "time": r["dispatch_utc"],
                "type": "dispatch",
                "ticket": r["ticket_id"],
                "role": r.get("role", ""),
                "model": r.get("model", ""),
                "message": f"Dispatched {r['ticket_id']} ({r.get('role') or 'agent'}{att})",
            })
        if r.get("completed_utc"):
            ok = r.get("exit_code") == 0
            dur = f" in {r['duration_sec']}s" if r.get("duration_sec") is not None else ""
            reason_note = " (output token limit)" if (not ok and r.get("output_truncated")) else ""
            latest_for_tid = (runs_by_ticket.get(r["ticket_id"]) or [None])[-1]
            merged_note = (
                " — verified merged"
                if (not ok and latest_for_tid is r and node_status_map.get(r["ticket_id"]) == "merged")
                else ""
            )
            timeline.append({
                "time": r["completed_utc"],
                "type": "complete" if (ok or bool(merged_note)) else "fail",
                "ticket": r["ticket_id"],
                "role": r.get("role", ""),
                "model": r.get("model", ""),
                "message": f"{r['ticket_id']} exited with code {r.get('exit_code')}{dur}{reason_note}{merged_note}",
            })
    timeline.sort(key=lambda e: e["time"], reverse=True)

    health_lines = [l for l in safe_read_tail(orch_dir / "health.log", max_lines=40).splitlines() if l.strip()]
    alert_lines = [l for l in safe_read_tail(orch_dir / "alerts.log", max_lines=40).splitlines() if l.strip()]

    ticks: list[dict[str, Any]] = []
    for hl in health_lines:
        m = TICK_LOG_RE.match(hl)
        if m:
            ticks.append({
                "time": m.group(1),
                "seq": int(m.group(2)),
                "active": int(m.group(3)),
                "win": int(m.group(4)),
                "crash": int(m.group(5)) if m.group(5) is not None else 0,
                "tick_ms": int(m.group(6)),
                "win_probe_ok": (m.group(7) != "False") if m.group(7) is not None else True,
            })

    previews: list[str] = []
    preview_dir = ver_log_dir / "previews"
    if preview_dir.is_dir():
        previews = [str(p.relative_to(orch_dir)) for p in sorted(preview_dir.glob("*.png"))]

    ticket_nodes = [n for n in nodes if n["kind"] == "ticket"]
    summary = {
        "total": len(ticket_nodes),
        "running": sum(1 for n in ticket_nodes if n["status"] == "running"),
        "completed": sum(1 for n in ticket_nodes if n["status"] in ("completed", "merged")),
        "ready": sum(1 for n in ticket_nodes if n["status"] == "ready"),
        "blocked": sum(1 for n in ticket_nodes if n["status"] == "blocked"),
        "failed": sum(1 for n in ticket_nodes if n["status"] == "failed"),
        "next_wave": len(dag_plan.get("next_wave", [])),
    }

    proj_name = project_name_override or (effective_dir.name if has_local else (gh_slug.split("/")[-1] if gh_slug else project_id))
    payload = {
        "server_time_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "projects": projects_list,
        "project": {
            "id": project_id,
            "name": proj_name,
            "display_name": gh_slug or proj_name,
            "path": str(effective_dir) if has_local else "",
            "orch_dir": str(orch_dir) if has_local else "",
            "github_slug": gh_slug or "",
            "github_url": github_url or (f"https://github.com/{gh_slug}" if gh_slug else ""),
            "local_cloned": has_local,
            "version": version,
            "versions": versions if version_source == "github" else (versions or [version]),
            "version_source": version_source,
            "version_meta": gh_snapshot.get("version_meta") or {},
            "spec_path": str(spec_path) if spec_path else None,
        },
        "summary": summary,
        "watchdog": status_json,
        "watchdog_health": watchdog_health,
        "pipeline": pipeline,
        "audits": collect_audit_pipeline_state(effective_dir, orch_dir, nodes) if has_local else {
            "has_perf_auditor": False,
            "has_art_auditor": False,
            "has_perf_harness": False,
            "perf_branch_hint": "",
            "reports": [],
            "latest_profile": None,
            "medium_debt": [],
            "total_medium_debt": 0,
            "recent_runs": [],
        },
        "pipeline_state": pipeline_state,
        "role_defaults": role_defaults,
        "run_overrides": run_overrides,
        "automation": get_automation_snapshot(),
        "overseer": get_overseer_snapshot(
            project_id=project_id,
            project_dir=effective_dir if has_local else None,
            orch_dir=orch_dir if has_local else None,
            version=version,
        ),
        "github_prs": gh_snapshot,
        "dag_plan": {
            "next_wave": [w.get("ticket_id") for w in dag_plan.get("next_wave", [])],
            "spec_same_group_overlaps": dag_plan.get("spec_same_group_overlaps", []),
            "spec_dag_incomparable_overlaps": dag_plan.get("spec_dag_incomparable_overlaps", []),
            "active_hardware_busy": dag_plan.get("active_hardware_busy", False),
        },
        "ticks": ticks,
        "alerts": alert_lines[-20:][::-1],
        "processes": live_processes,
        "worktrees": worktrees,
        "groups": spec_groups,
        "nodes": nodes,
        "edges": edges,
        "timeline": timeline[:40],
        "previews": previews,
    }

    with _CACHE_LOCK:
        _CACHE[cache_key] = (now, payload)
    return payload


class MonitorConfig:
    def __init__(
        self,
        explicit_projects: list[Path],
        scan_roots: list[Path],
        explicit_orch_rel: str | None = None,
        github_owner: str | None = None,
    ) -> None:
        self.explicit_projects = explicit_projects
        self.scan_roots = scan_roots
        self.explicit_orch_rel = explicit_orch_rel
        self.github_owner = github_owner

    def get_projects(self) -> list[dict[str, Any]]:
        owner = self.github_owner
        if owner is None and not self.explicit_projects:
            owner = detect_github_owner()
        return discover_projects(
            self.explicit_projects,
            self.scan_roots,
            self.explicit_orch_rel,
            github_owner=owner,
        )

    def resolve_project(self, requested_id: str | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        projects = self.get_projects()
        if requested_id:
            for item in projects:
                if item["id"] == requested_id or item.get("github_slug") == requested_id:
                    return item, projects
        return projects[0], projects

    def clone_github_project(self, proj: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        slug = str(proj.get("github_slug") or "").strip()
        if not slug:
            return HTTPStatus.BAD_REQUEST, {"error": "Project has no GitHub slug"}
        repo_name = slug.split("/")[-1]
        if not re.fullmatch(r"[A-Za-z0-9._-]+", repo_name):
            return HTTPStatus.BAD_REQUEST, {"error": f"Invalid repository name: {repo_name}"}
        target_root = self.scan_roots[0] if self.scan_roots else (Path.home() / "Projects")
        target_root.mkdir(parents=True, exist_ok=True)
        dest = (target_root / repo_name).resolve()
        if dest.exists():
            return HTTPStatus.CONFLICT, {"error": f"Destination already exists: {dest}"}
        gh_bin = shutil.which("gh")
        cmd = [gh_bin, "repo", "clone", slug, str(dest)] if gh_bin else ["git", "clone", f"https://github.com/{slug}.git", str(dest)]
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=180, check=False)
        if proc.returncode != 0:
            return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": proc.stderr.strip() or proc.stdout.strip() or "Clone failed"}
        with _CACHE_LOCK:
            _CACHE.clear()
        with _GH_REPOS_LOCK:
            _GH_REPOS_CACHE.clear()
        return HTTPStatus.OK, {"cloned": True, "path": str(dest), "slug": slug, "id": proj["id"]}


class MonitorHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64


class WorkflowHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    config: MonitorConfig = MonitorConfig([], [])

    def log_message(self, format: str, *args: Any) -> None:
        return

    def send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_file(self, path: Path, head_only: bool = False) -> None:
        if not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        mime, _ = mimetypes.guess_type(str(path))
        raw = path.read_bytes()
        if path.name == "index.html":
            html_str = raw.decode("utf-8", errors="replace")
            meta_tag = f'<meta name="csrf-token" content="{CSRF_TOKEN}" />'
            if "</head>" in html_str:
                html_str = html_str.replace("</head>", f"  {meta_tag}\n</head>", 1)
            raw = html_str.encode("utf-8")
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header(
                "Content-Type",
                f"{mime or 'application/octet-stream'}; charset=utf-8"
                if (mime or "").startswith("text/") or mime == "application/javascript"
                else (mime or "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            if not head_only:
                self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_shared_file(self, raw_rel: str, head_only: bool = False) -> None:
        rel = unquote(raw_rel)
        target = resolve_shared_file_path(rel)
        if target is None:
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        ext = target.suffix.lower()
        mime = SHARED_FILE_MIMES.get(ext) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        try:
            raw = target.read_bytes()
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND, "File unreadable")
            return
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Content-Disposition", "inline")
            self.send_header("X-Content-Type-Options", "nosniff")
            if ext in SHARED_SANDBOX_CSP_EXTS:
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            if not head_only:
                self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/files/"):
            self.send_shared_file(path[len("/files/"):], head_only=True)
            return
        if path.startswith("/images/"):
            self.send_shared_file(path[len("/images/"):], head_only=True)
            return
        if path in ("/", "/index.html"):
            self.send_file(APP_DIR / "index.html", head_only=True)
            return
        if path in ("/styles.css", "/app.js", "/office3d.js", "/office3d-nav.js"):
            self.send_file(APP_DIR / path.lstrip("/"), head_only=True)
            return
        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def _verify_post_security(self) -> tuple[bool, str]:
        token = (self.headers.get("X-CSRF-Token") or "").strip()
        if not token or not secrets.compare_digest(token, CSRF_TOKEN):
            return False, "Missing or invalid X-CSRF-Token"
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            parsed_o = urlparse(origin)
            o_host = (parsed_o.hostname or "").lower()
            allowed_hosts = {"localhost", "127.0.0.1", "::1"}
            for hdr_name in ("Host", "X-Forwarded-Host"):
                raw_h = (self.headers.get(hdr_name) or "").strip()
                if raw_h:
                    first_h = raw_h.split(",")[0].strip()
                    hp = urlparse(f"http://{first_h}")
                    if hp.hostname:
                        allowed_hosts.add(hp.hostname.lower())
            extra_env = os.environ.get("WORKFLOW_ALLOW_ORIGINS", "")
            for tok in extra_env.split(","):
                tok = tok.strip()
                if tok:
                    ep = urlparse(tok if "://" in tok else f"http://{tok}")
                    if ep.hostname:
                        allowed_hosts.add(ep.hostname.lower())
            if o_host not in allowed_hosts:
                return False, f"Forbidden Origin: {origin}"
        return True, ""

    def _read_json_body(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return None
        if length <= 0 or length > 262144:
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _resolve_orch_file(self, project_id: str | None, rel: str) -> Path | None:
        if not rel:
            return None
        proj, _ = self.config.resolve_project(project_id)
        orch_dir = Path(proj["orch_dir"]).resolve()
        target = (orch_dir / rel).resolve()
        if not str(target).startswith(str(orch_dir) + os.sep) or not target.is_file():
            return None
        return target

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        project_id = qs.get("project", [None])[0]

        if path in ("/api/files", "/api/images"):
            self.send_json(list_shared_files())
            return

        if path.startswith("/files/"):
            self.send_shared_file(path[len("/files/"):], head_only=False)
            return

        if path.startswith("/images/"):
            self.send_shared_file(path[len("/images/"):], head_only=False)
            return

        if path == "/api/projects":
            self.send_json({"projects": self.config.get_projects()})
            return

        if path == "/api/automation":
            self.send_json(get_automation_snapshot())
            return

        if path == "/api/pm-chat":
            proj, _ = self.config.resolve_project(project_id)
            p_dir = Path(proj["path"]) if proj.get("path") else None
            o_dir = Path(proj["orch_dir"]) if proj.get("orch_dir") else None
            self.send_json(get_pm_chat_state(proj["id"], p_dir, o_dir))
            return

        if path == "/api/overseer":
            proj, _ = self.config.resolve_project(project_id)
            version = qs.get("version", [""])[0] or ""
            p_dir = Path(proj["path"]) if proj.get("path") else None
            o_dir = Path(proj["orch_dir"]) if proj.get("orch_dir") else None
            self.send_json(get_overseer_snapshot(proj["id"], p_dir, o_dir, version))
            return

        if path == "/api/project-file":
            rel = qs.get("path", [""])[0]
            proj, _ = self.config.resolve_project(project_id)
            if not proj.get("path"):
                self.send_error(HTTPStatus.NOT_FOUND, "Project not cloned locally")
                return
            target = _resolve_safe_project_media(Path(proj["path"]), rel)
            if target is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Media file not found")
                return
            self.send_file(target)
            return

        if path == "/api/pm-chat/pdf":
            ver = qs.get("version", [""])[0]
            proj, _ = self.config.resolve_project(project_id)
            if not proj.get("path"):
                self.send_error(HTTPStatus.NOT_FOUND, "Project not cloned locally")
                return
            pdf_target = _resolve_look_lock_pdf(Path(proj["path"]), ver)
            if pdf_target is None:
                self.send_error(HTTPStatus.NOT_FOUND, "Look-lock PDF not found")
                return
            self.send_file(pdf_target)
            return

        if path == "/api/github/prs":
            proj, _ = self.config.resolve_project(project_id)
            refresh = (qs.get("refresh", ["0"])[0] or "0").lower() in ("1", "true", "yes")
            p_dir = Path(proj["path"]) if proj.get("path") else None
            o_dir = Path(proj["orch_dir"]) if proj.get("orch_dir") else None
            data = fetch_github_spec_prs(p_dir, o_dir, force_refresh=refresh, github_slug=proj.get("github_slug") or None)
            if get_automation_snapshot()["enabled"]:
                check_and_auto_start_new_prs(self.config, force_refresh=False)
            self.send_json(data)
            return

        if path == "/api/models" or path == "/api/defaults/models":
            proj, _ = self.config.resolve_project(project_id)
            p_dir = Path(proj["path"]) if proj.get("path") else Path.home()
            self.send_json(list_available_models(p_dir))
            return

        if path == "/api/usage":
            proj, _ = self.config.resolve_project(project_id)
            refresh = (qs.get("refresh", ["0"])[0] or "0").lower() in ("1", "true", "yes")
            p_dir = Path(proj["path"]) if proj.get("path") else Path.home()
            self.send_json(collect_usage_snapshot(p_dir, force_refresh=refresh))
            return

        if path == "/api/state":
            version = qs.get("version", [None])[0]
            proj, projects = self.config.resolve_project(project_id)
            p_dir = Path(proj["path"]) if proj.get("path") else None
            data = collect_state(
                p_dir,
                project_id=proj["id"],
                projects_list=projects,
                requested_version=version,
                explicit_orch_rel=self.config.explicit_orch_rel,
                github_slug=proj.get("github_slug") or None,
                local_cloned=bool(proj.get("local_cloned", True)),
                project_name_override=proj.get("name"),
                github_url=str(proj.get("github_url") or ""),
            )
            self.send_json(data)
            return

        if path == "/api/log":
            rel = qs.get("file", [""])[0]
            raw_tail = qs.get("tail", ["200"])[0] or "200"
            try:
                tail = max(1, min(int(raw_tail), 1000))
            except (TypeError, ValueError):
                self.send_json({"error": f"Invalid tail parameter: {raw_tail}"}, status=HTTPStatus.BAD_REQUEST)
                return
            target = self._resolve_orch_file(project_id, rel)
            if target is None:
                self.send_json({"error": "Log file not found"}, status=HTTPStatus.NOT_FOUND)
                return
            content = safe_read_tail(target, max_lines=tail)
            self.send_json({
                "file": rel,
                "size_bytes": target.stat().st_size,
                "content": content,
            })
            return

        if path == "/api/brief":
            rel = qs.get("file", [""])[0]
            target = self._resolve_orch_file(project_id, rel)
            if target is None:
                self.send_json({"error": "Brief file not found"}, status=HTTPStatus.NOT_FOUND)
                return
            content, truncated = safe_read_head(target, max_bytes=131072)
            self.send_json({
                "file": rel,
                "size_bytes": target.stat().st_size,
                "truncated": truncated,
                "content": content,
            })
            return

        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            return

        if path == "/" or path == "/index.html":
            self.send_file(APP_DIR / "index.html")
            return

        if path in ("/styles.css", "/app.js", "/office3d.js", "/office3d-nav.js"):
            self.send_file(APP_DIR / path.lstrip("/"))
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:
        ok, err = self._verify_post_security()
        if not ok:
            self.send_json({"error": err}, status=HTTPStatus.FORBIDDEN)
            return

        parsed = urlparse(self.path)
        path = parsed.path

        body = self._read_json_body()
        if body is None:
            self.send_json({"error": "Invalid JSON body"}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/automation":
            if body.get("stage"):
                stage_raw = str(body["stage"])
                handled = False
                if "remediation_passes" in body:
                    status_code, resp = set_stage_remediation_passes(stage_raw, body.get("remediation_passes"))
                    if status_code != HTTPStatus.OK:
                        self.send_json(resp, status=status_code)
                        return
                    handled = True
                if "enabled" in body or not handled:
                    status_code, resp = set_stage_auto_start(self.config, stage_raw, bool(body.get("enabled")))
                    self.send_json(resp, status=status_code)
                    return
                self.send_json(get_automation_snapshot())
                return
            if isinstance(body.get("stages"), dict) or isinstance(body.get("remediation_passes"), dict):
                if isinstance(body.get("stages"), dict):
                    for raw_st, val in body["stages"].items():
                        status_code, resp = set_stage_auto_start(self.config, str(raw_st), bool(val))
                        if status_code != HTTPStatus.OK:
                            self.send_json(resp, status=status_code)
                            return
                if isinstance(body.get("remediation_passes"), dict):
                    for raw_st, val in body["remediation_passes"].items():
                        status_code, resp = set_stage_remediation_passes(str(raw_st), val)
                        if status_code != HTTPStatus.OK:
                            self.send_json(resp, status=status_code)
                            return
                self.send_json(get_automation_snapshot())
                return
            enabled = bool(body.get("enabled"))
            snap = set_automation_enabled(self.config, enabled)
            self.send_json(snap)
            return

        if path in ("/api/files/delete", "/api/images/delete"):
            rel_path = str(body.get("rel_path") or "").strip()
            status_code, resp = delete_shared_file(rel_path)
            self.send_json(resp, status=status_code)
            return

        if path == "/api/defaults/models":
            project_id = body.get("project")
            proj, _ = self.config.resolve_project(str(project_id) if project_id else None)
            p_dir = Path(proj["path"]) if proj.get("path") else Path.home()
            reset_flag = bool(body.get("reset"))
            roles_updates = body.get("roles")
            if not reset_flag and not isinstance(roles_updates, dict) and body.get("role"):
                roles_updates = {
                    str(body["role"]): {
                        "provider": body.get("provider"),
                        "model": body.get("model"),
                        "thinking": body.get("thinking"),
                    }
                }
            status_code, resp = save_user_default_models(roles_updates, reset=reset_flag)
            if status_code == HTTPStatus.OK:
                catalog = list_available_models(p_dir)
                resp.update(
                    {
                        "defaults": catalog["defaults"],
                        "builtin_defaults": catalog["builtin_defaults"],
                        "saved_defaults": catalog["saved_defaults"],
                        "defaults_path": catalog["defaults_path"],
                        "providers": catalog["providers"],
                        "models": catalog["models"],
                        "model_thinking_levels": catalog["model_thinking_levels"],
                        "thinking_levels": catalog["thinking_levels"],
                    }
                )
            self.send_json(resp, status=status_code)
            return

        project_id = body.get("project")
        proj, _ = self.config.resolve_project(str(project_id) if project_id else None)

        if path == "/api/project/clone":
            status_code, resp = self.config.clone_github_project(proj)
            self.send_json(resp, status=status_code)
            return

        if not proj.get("local_cloned", True) or not proj.get("path"):
            self.send_json({"error": f"Project {proj.get('display_name') or proj['name']} is not cloned locally yet. Click 'Clone Locally' first."}, status=HTTPStatus.BAD_REQUEST)
            return

        project_dir = Path(proj["path"])
        orch_dir = Path(proj["orch_dir"])

        if path == "/api/pm-chat/send":
            status_code, resp = send_pm_chat_message(
                project_id=proj["id"],
                project_dir=project_dir,
                orch_dir=orch_dir,
                user_message=str(body.get("message") or ""),
                provider=str(body.get("provider") or ""),
                model=str(body.get("model") or ""),
                thinking=str(body.get("thinking") or ""),
            )
            self.send_json(resp, status=status_code)
            return

        if path == "/api/pm-chat/stop":
            status_code, resp = stop_pm_chat_turn(proj["id"])
            self.send_json(resp, status=status_code)
            return

        if path == "/api/pm-chat/reset":
            status_code, resp = reset_pm_chat(proj["id"], project_dir, orch_dir)
            self.send_json(resp, status=status_code)
            return

        if path == "/api/overseer/action":
            version = str(body.get("version") or "").strip()
            action = str(body.get("action") or "").strip().lower()
            branch = str(body.get("branch") or "").strip()
            reason = str(body.get("reason") or "").strip()
            pr_num = body.get("pr_number")
            pr_int: int | None = None
            if pr_num not in (None, ""):
                try:
                    pr_int = int(pr_num)
                except (TypeError, ValueError):
                    self.send_json({"error": f"Invalid pr_number: {pr_num}"}, status=HTTPStatus.BAD_REQUEST)
                    return
            if not version or not VERSION_DIR_RE.match(version):
                self.send_json({"error": f"Invalid version: {version}"}, status=HTTPStatus.BAD_REQUEST)
                return
            if action == "wake":
                st = wake_overseer(
                    project_id=proj["id"],
                    project_dir=project_dir,
                    orch_dir=orch_dir,
                    version=version,
                    pr_number=pr_int,
                    branch=branch,
                    reason=reason or "manual_wake",
                )
                self.send_json({"ok": True, "action": "wake", "overseer": get_overseer_snapshot(proj["id"], project_dir, orch_dir, version), "state": st})
                return
            if action == "sleep":
                st = sleep_overseer(orch_dir, version, reason=reason or "manual_sleep")
                self.send_json({"ok": True, "action": "sleep", "overseer": get_overseer_snapshot(proj["id"], project_dir, orch_dir, version), "state": st})
                return
            if action == "check":
                st_payload = collect_state(
                    project_dir=project_dir,
                    project_id=proj["id"],
                    projects_list=self.config.get_projects(),
                    requested_version=version,
                    explicit_orch_rel=self.config.explicit_orch_rel,
                    github_slug=proj.get("github_slug") or None,
                    local_cloned=True,
                    project_name_override=proj.get("name"),
                    github_url=str(proj.get("github_url") or ""),
                )
                status_code, resp = trigger_overseer_turn(
                    project_id=proj["id"],
                    project_dir=project_dir,
                    orch_dir=orch_dir,
                    version=version,
                    trigger=reason or "manual_check",
                    anomalies=[],
                    state_payload=st_payload,
                )
                self.send_json(resp, status=status_code)
                return
            if action == "stop":
                status_code, resp = stop_overseer_turn(orch_dir, version)
                self.send_json(resp, status=status_code)
                return
            if action == "reset":
                status_code, resp = reset_overseer_state(orch_dir, version)
                self.send_json(resp, status=status_code)
                return
            self.send_json({"error": f"Unsupported overseer action: {action}"}, status=HTTPStatus.BAD_REQUEST)
            return

        if path == "/api/pipeline/start":
            version = str(body.get("version") or "").strip()
            branch = str(body.get("branch") or f"{version}-spec").strip()
            pr_num = body.get("pr_number")
            pr_int: int | None = None
            if pr_num not in (None, ""):
                try:
                    pr_int = int(pr_num)
                except (TypeError, ValueError):
                    self.send_json({"error": f"Invalid pr_number: {pr_num}"}, status=HTTPStatus.BAD_REQUEST)
                    return
            head_sha = str(body.get("head_sha") or "").strip()
            overrides = body.get("overrides") if isinstance(body.get("overrides"), dict) else {}
            skip_arch = bool(body.get("skip_architect"))
            status_code, resp = start_pipeline_run(
                project_dir=project_dir,
                orch_dir=orch_dir,
                version=version,
                branch=branch,
                pr_number=pr_int,
                head_sha=head_sha,
                overrides=overrides,
                skip_architect=skip_arch,
            )
            self.send_json(resp, status=status_code)
            return

        if path == "/api/pipeline/stop":
            version = str(body.get("version") or "").strip()
            status_code, resp = stop_pipeline_run(project_dir=project_dir, version=version, orch_dir=orch_dir)
            self.send_json(resp, status=status_code)
            return

        if path == "/api/pipeline/overrides":
            version = str(body.get("version") or "").strip()
            roles_updates = body.get("roles")
            if not isinstance(roles_updates, dict) and body.get("role"):
                roles_updates = {
                    str(body["role"]): {
                        "provider": body.get("provider"),
                        "model": body.get("model"),
                        "thinking": body.get("thinking"),
                    }
                }
            status_code, resp = save_run_overrides(
                orch_dir,
                version,
                roles_updates if isinstance(roles_updates, dict) else {},
                role_defaults=get_role_defaults(project_dir),
            )
            self.send_json(resp, status=status_code)
            return

        if path == "/api/audit/run":
            kind = str(body.get("kind") or "").strip().lower()
            status_code, resp = start_audit_run(project_dir, orch_dir, kind)
            self.send_json(resp, status=status_code)
            return

        if path == "/api/stage/action":
            version = str(body.get("version") or "").strip()
            stage_id = str(body.get("stage_id") or "").strip()
            action = str(body.get("action") or "").strip().lower()
            branch = str(body.get("branch") or "").strip()
            pr_num = body.get("pr_number")
            pr_int: int | None = None
            if pr_num not in (None, ""):
                try:
                    pr_int = int(pr_num)
                except (TypeError, ValueError):
                    self.send_json({"error": f"Invalid pr_number: {pr_num}"}, status=HTTPStatus.BAD_REQUEST)
                    return
            status_code, resp = run_stage_action(
                project_dir=project_dir,
                orch_dir=orch_dir,
                version=version,
                stage_id=stage_id,
                action=action,
                branch=branch,
                pr_number=pr_int,
                role=str(body.get("role") or "").strip(),
                provider=str(body.get("provider") or "").strip(),
                model=str(body.get("model") or "").strip(),
                thinking=str(body.get("thinking") or "").strip(),
            )
            self.send_json(resp, status=status_code)
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not found")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Project-Agnostic Agent Workflow Monitor")
    parser.add_argument(
        "--project",
        action="append",
        default=[],
        help="Explicit project repository directory to monitor (repeatable). Falls back to PROJECT_DIR env var.",
    )
    parser.add_argument(
        "--scan-root",
        action="append",
        default=[],
        help="Directory to scan for Git repositories with orchestrator sessions (repeatable). Falls back to WORKFLOW_SCAN_ROOTS (colon-separated) or ~/projects.",
    )
    parser.add_argument(
        "--orch-dir",
        default=os.environ.get("WORKFLOW_ORCH_DIR") or None,
        help="Optional relative or absolute path override for the orchestrator runtime directory.",
    )
    parser.add_argument(
        "--github-owner",
        default=os.environ.get("WORKFLOW_GITHUB_OWNER") or None,
        help="GitHub user/org whose repositories populate the project selector (defaults to authenticated `gh` user).",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    return parser


def resolve_cli_paths(args: argparse.Namespace) -> tuple[list[Path], list[Path]]:
    explicit_projects = [Path(p).expanduser().resolve() for p in args.project if p]
    env_project = os.environ.get("WORKFLOW_PROJECT_DIR") or os.environ.get("PROJECT_DIR")
    if env_project and not explicit_projects:
        explicit_projects.append(Path(env_project).expanduser().resolve())

    scan_roots = [Path(r).expanduser().resolve() for r in args.scan_root if r]
    env_roots = os.environ.get("WORKFLOW_SCAN_ROOTS", "")
    if env_roots and not scan_roots:
        for tok in env_roots.split(os.pathsep):
            if tok.strip():
                scan_roots.append(Path(tok.strip()).expanduser().resolve())

    if not explicit_projects and not scan_roots:
        default_projects_dir = Path.home() / "projects"
        if default_projects_dir.is_dir():
            scan_roots.append(default_projects_dir.resolve())
        else:
            scan_roots.append(Path.cwd().resolve())

    return explicit_projects, scan_roots


def main() -> None:
    cleaned = _clean_pi_child_env()
    os.environ.clear()
    os.environ.update(cleaned)
    parser = build_arg_parser()
    args = parser.parse_args()
    explicit_projects, scan_roots = resolve_cli_paths(args)

    WorkflowHandler.config = MonitorConfig(
        explicit_projects=explicit_projects,
        scan_roots=scan_roots,
        explicit_orch_rel=args.orch_dir,
        github_owner=args.github_owner,
    )
    projects = WorkflowHandler.config.get_projects()
    clear_stale_run_overrides_on_startup(projects)
    watched_summary = ", ".join(f"{p['name']} ({p['path']})" for p in projects)

    stop_event = threading.Event()
    watcher_thread = threading.Thread(
        target=_automation_watcher_loop,
        args=(WorkflowHandler.config, stop_event),
        daemon=True,
    )
    watcher_thread.start()

    global _SERVER_BASE_URL
    _SERVER_BASE_URL = f"http://127.0.0.1:{args.port}"
    server = MonitorHTTPServer((args.host, args.port), WorkflowHandler)
    print(
        f"Agent Workflow Monitor listening on http://localhost:{args.port} (projects: {watched_summary})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
