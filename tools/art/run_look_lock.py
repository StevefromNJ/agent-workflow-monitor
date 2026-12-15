#!/usr/bin/env python3
"""Headless Designer Look-Lock launcher invoked by Product Manager.

Self-contained (Python stdlib only) and repo-agnostic: spawns `pi-profile designer`
(default: provider=openai-codex, model=gpt-6.3-astra, thinking=medium) in the target
repository to generate A/B/C look-lock mockups under `docs/references/<version>/`,
write a structured JSON manifest under `Saved/Logs/look-lock/<version>/manifest.json`,
and render `<version>-look-lock.pdf` via `build_look_lock_pdf.py`.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
MONITOR_ROOT = SCRIPT_DIR.parent.parent
ORCH_DIR = MONITOR_ROOT / "orchestrator"
if str(ORCH_DIR) not in sys.path:
    sys.path.insert(0, str(ORCH_DIR))

import agent_registry  # noqa: E402

DEFAULT_PROVIDER = "openai-codex"
DEFAULT_MODEL = "gpt-6.3-astra"
DEFAULT_THINKING = "medium"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _find_repo_root(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.expanduser().resolve()
    cur = Path.cwd().resolve()
    for p in (cur, *cur.parents):
        if (p / ".git").exists():
            return p
    return cur


def _load_designer_instructions(repo_root: Path) -> str:
    rendered = agent_registry.render_role_profile("designer", repo_root).get("rendered") or ""
    if rendered.strip():
        return rendered.strip()
    candidates = [
        repo_root / ".pi" / "profiles" / "designer.json",
        Path(os.environ.get("PI_PROFILE_SWITCH_DIR") or (Path.home() / ".pi-profile-switch")) / "profiles" / "designer.json",
    ]
    for prof_path in candidates:
        if not prof_path.is_file():
            continue
        try:
            data = json.loads(prof_path.read_text(encoding="utf-8"))
            instr = str(data.get("instructions") or "").strip()
            if instr:
                return instr
        except (OSError, json.JSONDecodeError):
            continue
    return ""


def _resolve_pdf_builder(repo_root: Path) -> Path:
    return SCRIPT_DIR / "build_look_lock_pdf.py"


def build_look_lock_prompt(
    repo_root: Path,
    version: str,
    spec_path: Path,
    manifest_path: Path,
    pdf_output: Path | None,
    notes: str = "",
) -> str:
    """Build the headless prompt for the upfront Designer Look-Lock pass."""
    instructions = _load_designer_instructions(repo_root)
    spec_rel = spec_path.relative_to(repo_root).as_posix() if spec_path.is_relative_to(repo_root) else str(spec_path)
    manifest_rel = (
        manifest_path.relative_to(repo_root).as_posix()
        if manifest_path.is_relative_to(repo_root)
        else str(manifest_path)
    )
    pdf_builder = _resolve_pdf_builder(repo_root)
    pdf_builder_arg = (
        pdf_builder.relative_to(repo_root).as_posix()
        if pdf_builder.is_relative_to(repo_root)
        else str(pdf_builder)
    )
    out_flag = f" --output {shlex.quote(str(pdf_output))}" if pdf_output else ""

    body = "\n".join(
        [
            "ROLE PROFILE: Follow designer role instructions (Mode: Upfront Look-Lock Visual Options Deck for Product Manager).",
            "",
            "ASSIGNMENT:",
            f"- Repository Root: {repo_root}",
            f"- Version: {version}",
            f"- Draft Product Spec: {spec_rel}",
            f"- Mockups Directory: docs/references/{version}/",
            f"- Look-Lock Manifest JSON: {manifest_rel}",
            f"- PDF Output: {str(pdf_output) if pdf_output else f'<Windows Desktop>/{version}-look-lock.pdf'}",
            "",
            "STEPS:",
            "1. Read the Draft Product Spec and any existing art-direction / decisions / project docs in this repository.",
            "2. Check Release Tier. If Tier 1 Greybox with only Reuse/Greybox Proxy ART-XXX items, report 'No look-dev required for Tier 1 Greybox' and stop.",
            f"3. For every New or Modify visual/UI/art item (or coherent asset family) needing owner visual lock, prepare distinct A/B/C options and generate labelled mockup PNGs under docs/references/{version}/ (e.g. docs/references/{version}/ART-001-A.png, ART-001-B.png, ART-001-C.png). Use project image-generation tools if present, or generate clean visual mockup PNGs / HTML-rendered screenshots.",
            f"4. Write a valid JSON manifest to {manifest_rel} with schema:",
            "   {",
            f'     "version": "{version}",',
            f'     "title": "{version} Look-Lock Visual Options",',
            '     "release_tier": "Tier 2: Production",',
            '     "summary": "<1-2 sentence overview>",',
            '     "items": [',
            "       {",
            '         "art_id": "ART-001",',
            '         "name": "<asset/family name>",',
            '         "feature_id": "F-01",',
            '         "disposition": "New",',
            '         "variants": "3",',
            '         "readability": "<visual readability target>",',
            '         "budget_notes": "<constraints>",',
            '         "recommendation": "B",',
            '         "options": [',
            f'           {{"label": "A", "title": "...", "image": "docs/references/{version}/ART-001-A.png", "summary": "...", "palette": "...", "tradeoffs": "..."}}',
            "         ]",
            "       }",
            "     ],",
            '     "proposed_defaults": [',
            '       {"id": "D1", "item": "...", "proposed_default": "...", "alternative": "..."}',
            "     ]",
            "   }",
            f"5. Run `python3 {shlex.quote(pdf_builder_arg)} --manifest {shlex.quote(manifest_rel)} --version {version}{out_flag}` (if browser/PDF generation is available) and verify the generated PNGs and manifest.",
            "6. Do NOT edit docs/specs/vX.Y.Z.md, docs/decisions.md, git branches, or commit/push—return the exact generated mockup relative paths (`docs/references/" + version + "/...png`), manifest path, PDF path (if built), and concise summary of A/B/C options + recommendations back to the Product Manager.",
        ]
    )
    if notes.strip():
        body += f"\n\nADDITIONAL PRODUCT MANAGER NOTES:\n{notes.strip()}"

    if instructions:
        return f"## Role Profile Instructions (designer)\n\n{instructions}\n\n---\n\n{body}"
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Spawn headless Designer sub-agent for upfront Look-Lock mockup & PDF generation")
    parser.add_argument("--version", required=True, help="Version label (e.g. v0.2.0)")
    parser.add_argument("--spec", type=Path, required=True, help="Path to draft product spec (docs/specs/vX.Y.Z.md)")
    parser.add_argument("--repo-root", type=Path, default=None)
    parser.add_argument("--provider", default=DEFAULT_PROVIDER)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking", default=DEFAULT_THINKING)
    parser.add_argument("--output", type=Path, default=None, help="Optional explicit PDF output path")
    parser.add_argument("--notes", default="", help="Optional extra instructions from Product Manager")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    repo_root = _find_repo_root(args.repo_root)
    spec_path = args.spec if args.spec.is_absolute() else (repo_root / args.spec).resolve()
    if not spec_path.is_file():
        print(f"ERROR: Product spec not found: {spec_path}", file=sys.stderr)
        return 2

    log_dir = repo_root / "Saved" / "Logs" / "look-lock" / args.version
    log_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = log_dir / "manifest.json"
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    log_path = log_dir / f"designer-look-lock-{ts}.log"

    prompt = build_look_lock_prompt(
        repo_root=repo_root,
        version=args.version,
        spec_path=spec_path,
        manifest_path=manifest_path,
        pdf_output=args.output,
        notes=args.notes,
    )

    if shutil.which("pi-profile"):
        cmd = [
            "pi-profile",
            "designer",
            "--",
            "-p",
            "--provider",
            args.provider,
            "--model",
            args.model,
            "--thinking",
            args.thinking,
            "--no-session",
            "--approve",
            "--exclude-tools",
            "subagent",
            "--",
            prompt,
        ]
    else:
        pi_bin = shutil.which("pi") or "pi"
        cmd = [
            pi_bin,
            "-p",
            "--provider",
            args.provider,
            "--model",
            args.model,
            "--thinking",
            args.thinking,
            "--no-session",
            "--approve",
            "--exclude-tools",
            "subagent",
            "--",
            prompt,
        ]

    if args.dry_run:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "repo_root": str(repo_root),
                    "version": args.version,
                    "provider": args.provider,
                    "model": args.model,
                    "thinking": args.thinking,
                    "manifest_path": str(manifest_path),
                    "log_path": str(log_path),
                    "prompt_bytes": len(prompt.encode("utf-8")),
                },
                indent=2,
            )
        )
        return 0

    env = os.environ.copy()
    if args.provider == "antigravity":
        env["ANTIGRAVITY_ACP_DANGEROUSLY_SKIP_PERMISSIONS"] = "1"
        env["ANTIGRAVITY_ACP_AUTO_APPROVE"] = "1"
        env["ANTIGRAVITY_ACP_MODE"] = "auto"

    header = (
        f"=== DESIGNER LOOK-LOCK DISPATCH ({_utc_now_iso()}) ===\n"
        f"Repo:     {repo_root}\n"
        f"Version:  {args.version}\n"
        f"Spec:     {spec_path}\n"
        f"Route:    provider={args.provider}, model={args.model}, thinking={args.thinking}\n"
        f"Manifest: {manifest_path}\n"
        f"=================================================\n\n"
    )
    _atomic_write_text(log_path, header)

    with log_path.open("a", encoding="utf-8", buffering=1) as fh:
        proc = subprocess.run(
            cmd,
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
            env=env,
            check=False,
        )
        fh.write(f"\n=== DESIGNER LOOK-LOCK EXIT code={proc.returncode} utc={_utc_now_iso()} ===\n")

    print(
        json.dumps(
            {
                "version": args.version,
                "exit_code": proc.returncode,
                "manifest_exists": manifest_path.is_file(),
                "manifest_path": str(manifest_path),
                "log_path": str(log_path),
            },
            indent=2,
        )
    )
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
