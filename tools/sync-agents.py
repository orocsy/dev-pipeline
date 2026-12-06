#!/usr/bin/env python3
"""Sync dev-pipeline (single source of truth) to multiple coding agents.

Supported targets:
  * claude       - verify canonical recipe tables (native .claude-plugin source)
  * antigravity  - generate/update Antigravity plugin (~/.gemini/config/plugins/dev-pipeline)
                   with adapted rules, 11 subagents, skills, dp-* commands, references,
                   and Antigravity-native hooks.json + scripts
  * codex        - generate/update managed dev-pipeline skills in ~/.codex/skills
                   plus ~/.codex/dev-pipeline/AGENTS.dev-pipeline.md

Managed-manifest safety:
  Only files recorded in `.dev-pipeline-sync-manifest.json` are pruned on update,
  so unrelated skills/files in target directories are never touched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
HOME = pathlib.Path.home()

DEFAULT_ANTIGRAVITY_DIR = HOME / ".gemini/config/plugins/dev-pipeline"
DEFAULT_CODEX_SKILLS_DIR = HOME / ".codex/skills"
DEFAULT_CODEX_RULES_DIR = HOME / ".codex/dev-pipeline"
DEFAULT_SHARED_SKILLS_DIR = HOME / ".agents/skills"

RESERVED_AGENTS = {"self", "browser", "research", "deepagent", "review-agent", "image-generator"}
MANIFEST_NAME = ".dev-pipeline-sync-manifest.json"
ALL_TARGETS = ("claude", "antigravity", "codex")


def parse_frontmatter(text: str):
    m = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n?(.*)\Z", text, re.S)
    if not m:
        return None, text
    return m.group(1), m.group(2)


def extract_yaml_scalar(fm: str | None, key: str) -> str | None:
    if not fm:
        return None
    lines = fm.splitlines()
    for i, line in enumerate(lines):
        m = re.match(rf"^{re.escape(key)}:\s*(.*)$", line)
        if m:
            val = m.group(1).strip()
            if val in ("|", ">", "|-", ">-", "|+", ">+"):
                block = []
                for nxt in lines[i + 1:]:
                    if re.match(r"^[ \t]+", nxt):
                        block.append(nxt.strip())
                    elif nxt.strip() == "":
                        block.append("")
                    else:
                        break
                return " ".join(b for b in block if b).strip()
            return val.strip("\"'")
    return None


def first_meaningful_line(body: str, fallback: str) -> str:
    for line in body.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("<!--") or s.startswith("---"):
            continue
        s = re.sub(r"[`*_]", "", s)
        if len(s) > 10:
            return s[:180]
    return fallback


def yaml_quote(s: str) -> str:
    s = " ".join(s.replace("\r", " ").replace("\n", " ").split())
    return json.dumps(s, ensure_ascii=False)


def map_claude_tools_to_antigravity(tools_raw: str | None) -> list[str]:
    if not tools_raw:
        return ["read_file", "edit_file", "write_file", "run_command", "manage_task", "search_web"]
    cleaned = tools_raw.strip().strip("[]")
    items = [t.strip().strip("\"'") for t in re.split(r"[,\s]+", cleaned) if t.strip()]
    mapped: list[str] = []
    for t in items:
        tl = t.lower()
        if tl in ("read", "glob", "grep", "ls"):
            mapped.append("read_file")
        elif tl in ("edit", "multiedit"):
            mapped.append("edit_file")
        elif tl == "write":
            mapped.append("write_file")
        elif tl in ("bash", "shell"):
            mapped.extend(["run_command", "manage_task"])
        elif tl in ("websearch", "webfetch"):
            mapped.append("search_web")
    out: list[str] = []
    for x in mapped:
        if x not in out:
            out.append(x)
    return out or ["read_file"]


def shared_skill_names(shared_dir: pathlib.Path | None) -> set[str]:
    if not shared_dir or not shared_dir.is_dir():
        return set()
    return {p.name for p in shared_dir.iterdir() if not p.name.startswith(".") and (p.is_dir() or p.is_symlink())}


def normalize_skill_md(text: str, folder_name: str) -> str:
    fm, body = parse_frontmatter(text)
    desc = extract_yaml_scalar(fm, "description") if fm else None
    if not desc:
        desc = first_meaningful_line(body, f"Workflow skill: {folder_name}.")
    return f"---\nname: {folder_name}\ndescription: {yaml_quote(desc)}\n---\n\n{body.lstrip()}"


def convert_command_skill(cmd_text: str, skill_name: str, source_rel: str, target: str,
                          rules_dir: pathlib.Path | None = None) -> str:
    fm, body = parse_frontmatter(cmd_text)
    desc = extract_yaml_scalar(fm, "description") if fm else None
    if not desc:
        desc = first_meaningful_line(body, f"dev-pipeline workflow: {skill_name}.")
    body = body.replace("$ARGUMENTS", "the user's current request")
    body = re.sub(r"\$1\b", "the user's target", body)
    body = body.replace("{{args}}", "the user's current request")
    if target == "antigravity":
        note = (
            f"> Synced from `dev-pipeline/{source_rel}` by `tools/sync-agents.py`. "
            "Use Antigravity native tools (`read_file`, `edit_file`, `write_file`, `run_command`, `invoke_subagent`) "
            "where Claude Code tool names appear."
        )
        craft_runner = "${PLUGIN_ROOT:-$HOME/.gemini/config/plugins/dev-pipeline}/tools/run-craft-gates.sh"
        docs_prefix = "../../references/docs"
        sibling_prefix = ".."
    else:
        note = (
            f"> Synced from `dev-pipeline/{source_rel}` by `tools/sync-agents.py`. "
            "Use Codex native tools where Claude Code tool names appear."
        )
        resolved_rules = str(rules_dir) if rules_dir else "$HOME/.codex/dev-pipeline"
        craft_runner = f"{resolved_rules}/tools/run-craft-gates.sh"
        docs_prefix = f"{resolved_rules}/docs"
        sibling_prefix = ".."
    if "run-craft-gates.sh" in body:
        body = body.replace(
            '  "${CLAUDE_PLUGIN_ROOT:-}/tools/run-craft-gates.sh" \\',
            f'  "{craft_runner}" \\\n  "${{CLAUDE_PLUGIN_ROOT:-}}/tools/run-craft-gates.sh" \\',
        )
    # Rewrite relocated relative doc & sibling command links
    body = body.replace("(../docs/WORKFLOW_ROUTES.md)", f"({docs_prefix}/WORKFLOW_ROUTES.md)")
    body = body.replace("(../docs/DELIVERY_EVIDENCE.md)", f"({docs_prefix}/DELIVERY_EVIDENCE.md)")
    body = body.replace("(perf.md)", f"({sibling_prefix}/dp-perf/SKILL.md)")
    body = body.replace("(seo.md)", f"({sibling_prefix}/dp-seo/SKILL.md)")
    return f"---\nname: {skill_name}\ndescription: {yaml_quote(desc)}\n---\n\n{note}\n\n{body.lstrip()}"


def convert_agent_for_antigravity(agent_text: str, stem: str) -> str:
    fm, body = parse_frontmatter(agent_text)
    name = extract_yaml_scalar(fm, "name") or stem
    if name in RESERVED_AGENTS:
        name = f"dp-{name}"
    desc = extract_yaml_scalar(fm, "description") or first_meaningful_line(body, f"Subagent: {name}")
    tools = map_claude_tools_to_antigravity(extract_yaml_scalar(fm, "tools"))
    return (
        f"---\n"
        f"name: {name}\n"
        f"description: {yaml_quote(desc)}\n"
        f"subagent: true\n"
        f"mainAgent: false\n"
        f"tools: [{', '.join(tools)}]\n"
        f"---\n\n"
        f"{body.lstrip()}"
    )


def antigravity_session_start_script() -> str:
    return """#!/usr/bin/env bash
# Antigravity-adapted dev-pipeline SessionStart hook (generated by tools/sync-agents.py).
# Resolves tracked execution handoffs first via tools/resolve-feature-doc.sh and validates
# .claude/pipeline-state.json via tools/pipeline-pointer-valid.sh before trusting it.
# Always fail-open (exit 0 with JSON on stdout).

set +e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLS_DIR="$(cd "$SCRIPT_DIR/../tools" 2>/dev/null && pwd || true)"

INPUT="$(cat 2>/dev/null)"
CWD=""
if command -v python3 >/dev/null 2>&1; then
  CWD="$(printf '%s' "$INPUT" | python3 -c 'import json,sys
try:
    d=json.load(sys.stdin)
    cwd=d.get("cwd") or (d.get("workspacePaths") or [""])[0]
    print(cwd or "")
except Exception:
    print("")' 2>/dev/null)"
fi

if [[ -z "$CWD" || ! -d "$CWD" ]]; then
  echo '{}'
  exit 0
fi

MSGS=()

# 1. Tracked execution handoff takes precedence over local pointer (fail-closed on ambiguity)
TRACKED_DOC=""
RESOLVE_RC=1
if [[ -n "$TOOLS_DIR" && -x "$TOOLS_DIR/resolve-feature-doc.sh" ]]; then
  TRACKED_DOC="$(cd "$CWD" && bash "$TOOLS_DIR/resolve-feature-doc.sh" execution 2>/dev/null)"
  RESOLVE_RC=$?
fi

if [[ "$RESOLVE_RC" == "0" && -n "$TRACKED_DOC" ]]; then
  MSGS+=("[dev-pipeline] ACTIVE TRACKED HANDOFF: ${TRACKED_DOC} — read this tracked document first and resume from it (Rule 5).")
elif [[ "$RESOLVE_RC" != "1" ]]; then
  MSGS+=("[dev-pipeline] AMBIGUOUS TRACKED HANDOFF (resolve-feature-doc exit ${RESOLVE_RC}) — multiple execution docs claim the current branch; resolve ambiguity before resuming (do not trust .claude/pipeline-state.json).")
elif [[ -f "$CWD/.claude/pipeline-state.json" ]]; then
  POINTER_OK=0
  if [[ -n "$TOOLS_DIR" && -x "$TOOLS_DIR/pipeline-pointer-valid.sh" ]]; then
    if (cd "$CWD" && bash "$TOOLS_DIR/pipeline-pointer-valid.sh" .claude/pipeline-state.json >/dev/null 2>&1); then
      POINTER_OK=1
    fi
  else
    POINTER_OK=1
  fi
  if [[ "$POINTER_OK" == "1" ]] && command -v python3 >/dev/null 2>&1; then
    STATE="$(python3 - "$CWD/.claude/pipeline-state.json" <<'PY' 2>/dev/null
import json, sys
try:
    d = json.load(open(sys.argv[1]))
    task = d.get("task") or "?"
    branch = d.get("branch") or "?"
    phase = d.get("phase") or "?"
    miu = d.get("currentMiu") or "none"
    status = d.get("currentMiuStatus") or "-"
    if not (task == "?" and branch == "?"):
        print(f"task={task} branch={branch} phase={phase} miu={miu}({status})")
except Exception:
    pass
PY
)"
    if [[ -n "$STATE" ]]; then
      MSGS+=("[dev-pipeline] ACTIVE PIPELINE: ${STATE} — resume it (Rule 5); verify against tracked docs/<task>/*-execution.md if stale.")
    fi
  fi
fi

# 2. Pending auto-review check
if [[ -f "$CWD/.claude/.auto-review-pending" ]]; then
  PENDING_SHA="$(awk '{print $2}' "$CWD/.claude/.auto-review-pending" 2>/dev/null | head -c 12)"
  BLESSED=""
  [[ -f "$CWD/.claude/.last-reviewed-sha" ]] && BLESSED="$(tr -d '[:space:]' < "$CWD/.claude/.last-reviewed-sha" 2>/dev/null | head -c 12)"
  HEAD_SHA="$(git -C "$CWD" rev-parse HEAD 2>/dev/null | head -c 12)"
  if [[ -n "$PENDING_SHA" && -n "$HEAD_SHA" && "$BLESSED" != "$HEAD_SHA" ]]; then
    MSGS+=("[dev-pipeline] AUTO-REVIEW PENDING for commit ${PENDING_SHA} — run dp-review before other work (Rule 2/8).")
  fi
fi

if (( ${#MSGS[@]} == 0 )); then
  echo '{}'
  exit 0
fi

COMBINED="$(printf '%s\\n' "${MSGS[@]}")"
python3 - "$COMBINED" <<'PY' 2>/dev/null || echo '{}'
import json, sys
print(json.dumps({
    "injectSteps": [
        {"systemMessage": {"systemMessage": sys.argv[1].strip()}}
    ]
}, ensure_ascii=False))
PY
exit 0
"""


def antigravity_stop_guard_script() -> str:
    return """#!/usr/bin/env bash
# Antigravity-adapted dev-pipeline Stop hook (generated by tools/sync-agents.py).
# Blocks turn-end once (decision: "continue") when .claude/pipeline-state.json AND
# .claude/.auto-review-pending exist in cwd and HEAD is not blessed.
# Respects continuationActive == true so it never loops. Always fail-open.

set +e

INPUT="$(cat 2>/dev/null)"
if ! command -v python3 >/dev/null 2>&1; then
  echo '{}'
  exit 0
fi

PARSED="$(printf '%s' "$INPUT" | python3 -c 'import json,sys
try:
    d=json.load(sys.stdin)
    cont = "1" if d.get("continuationActive") else "0"
    cwd = d.get("cwd") or (d.get("workspacePaths") or [""])[0] or ""
    print(cont + "\\t" + cwd)
except Exception:
    print("0\\t")' 2>/dev/null)"

CONT="${PARSED%%	*}"
CWD="${PARSED#*	}"

if [[ "$CONT" == "1" || -z "$CWD" || ! -d "$CWD" ]]; then
  echo '{}'
  exit 0
fi

if [[ ! -f "$CWD/.claude/pipeline-state.json" || ! -f "$CWD/.claude/.auto-review-pending" ]]; then
  echo '{}'
  exit 0
fi

HEAD_SHA="$(git -C "$CWD" rev-parse HEAD 2>/dev/null)"
if [[ -z "$HEAD_SHA" ]]; then
  echo '{}'
  exit 0
fi

BLESSED=""
[[ -f "$CWD/.claude/.last-reviewed-sha" ]] && BLESSED="$(tr -d '[:space:]' < "$CWD/.claude/.last-reviewed-sha" 2>/dev/null)"
if [[ "$BLESSED" == "$HEAD_SHA" ]]; then
  rm -f "$CWD/.claude/.auto-review-pending"
  echo '{}'
  exit 0
fi

PENDING_SHA="$(awk '{print $2}' "$CWD/.claude/.auto-review-pending" 2>/dev/null | head -c 12)"
python3 - "$PENDING_SHA" <<'PY' 2>/dev/null || echo '{}'
import json, sys
sha = sys.argv[1] or "HEAD"
print(json.dumps({
    "decision": "continue",
    "reason": f"dev-pipeline Stop guard: commit {sha} has a pending AUTO-REVIEW DIRECTIVE and HEAD is not blessed (.claude/.last-reviewed-sha mismatch). Run dp-review to bless HEAD before ending the turn."
}, ensure_ascii=False))
PY
exit 0
"""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect_skill_files(src_dir: pathlib.Path, folder_name: str, rel_prefix: str) -> dict[str, tuple[bytes, int]]:
    files: dict[str, tuple[bytes, int]] = {}
    for p in sorted(src_dir.rglob("*")):
        if not p.is_file():
            continue
        if any(part in (".git", ".DS_Store", "node_modules", "__pycache__") for part in p.parts):
            continue
        rel = p.relative_to(src_dir).as_posix()
        key = f"{rel_prefix}/{rel}"
        if rel == "SKILL.md":
            content = normalize_skill_md(p.read_text(encoding="utf-8", errors="replace"), folder_name).encode("utf-8")
            files[key] = (content, 0o644)
        else:
            mode = 0o755 if os.access(p, os.X_OK) else 0o644
            files[key] = (p.read_bytes(), mode)
    return files


def build_antigravity_plan(shared: set[str]) -> dict[str, tuple[bytes, int]]:
    plan: dict[str, tuple[bytes, int]] = {}

    plugin_json = {
        "name": "dev-pipeline",
        "displayName": "Dev Pipeline (Engineering Combo)",
        "version": "1.1.0",
        "description": "Multi-agent development pipeline synced from orocsy/dev-pipeline: recipe routing, 11 engineering subagents, verification skills, and Antigravity lifecycle hooks.",
        "suggestedPrompts": [
            "Pick the right dev-pipeline recipe for this task and start Phase 1",
            "Run validator and review-analyzer on my current branch diff",
            "Verify API contract, blast radius, and traceability before opening a PR",
        ],
    }
    plan["plugin.json"] = ((json.dumps(plugin_json, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), 0o644)

    claude_md = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    rules_md = (
        "---\n"
        "trigger: always_on\n"
        "---\n\n"
        "<!-- Synced from dev-pipeline/CLAUDE.md by tools/sync-agents.py -->\n"
        "> **Antigravity Mapping Note**: Commands written as `/x` or `/dev-pipeline:x` correspond to the `dp-<x>` skills in this plugin (e.g., `/plan` -> `dp-plan`, `/review` -> `dp-review`, `/validate` -> `dp-validate`). Reference copies of `docs/RULES.md` and `recipes/recipes.json` live under this plugin's `references/` folder.\n\n"
        + claude_md
    )
    plan["rules/dev-pipeline.md"] = (rules_md.encode("utf-8"), 0o644)

    for rel in ("docs/RULES.md", "docs/WORKFLOW_ROUTES.md", "docs/DELIVERY_EVIDENCE.md",
                "recipes/recipes.json", "recipes/CHANGES.md", "CHANGELOG.md"):
        src = ROOT / rel
        if src.is_file():
            plan[f"references/{rel}"] = (src.read_bytes(), 0o644)

    for rel in ("tools/run-craft-gates.sh", "tools/resolve-feature-doc.sh",
                "tools/pipeline-pointer-valid.sh", "tools/resolve-traceability-specs.sh"):
        src = ROOT / rel
        if src.is_file():
            plan[rel] = (src.read_bytes(), 0o755)

    for af in sorted((ROOT / "agents").glob("*.md")):
        plan[f"agents/{af.name}"] = (
            convert_agent_for_antigravity(af.read_text(encoding="utf-8"), af.stem).encode("utf-8"),
            0o644,
        )

    for sd in sorted((ROOT / "skills").iterdir()):
        if not sd.is_dir() or sd.name.startswith(".") or sd.name in shared:
            continue
        if (sd / "SKILL.md").is_file():
            plan.update(collect_skill_files(sd, sd.name, f"skills/{sd.name}"))

    for cf in sorted((ROOT / "commands").glob("*.md")):
        sname = f"dp-{cf.stem}"
        plan[f"skills/{sname}/SKILL.md"] = (
            convert_command_skill(cf.read_text(encoding="utf-8"), sname, f"commands/{cf.name}", "antigravity").encode("utf-8"),
            0o644,
        )

    hooks_json = {
        "dev-pipeline-guards": {
            "SessionStart": [{"type": "command", "command": "./hooks/session-start.sh", "timeout": 10}],
            "Stop": [{"type": "command", "command": "./hooks/stop-review-guard.sh", "timeout": 10}],
        }
    }
    plan["hooks.json"] = ((json.dumps(hooks_json, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), 0o644)
    plan["hooks/session-start.sh"] = (antigravity_session_start_script().encode("utf-8"), 0o755)
    plan["hooks/stop-review-guard.sh"] = (antigravity_stop_guard_script().encode("utf-8"), 0o755)
    return plan


def build_codex_plan(shared: set[str], codex_rules_dir: pathlib.Path | None = None) -> tuple[dict[str, tuple[bytes, int]], dict[str, tuple[bytes, int]]]:
    skills_plan: dict[str, tuple[bytes, int]] = {}
    for sd in sorted((ROOT / "skills").iterdir()):
        if not sd.is_dir() or sd.name.startswith(".") or sd.name in shared:
            continue
        if (sd / "SKILL.md").is_file():
            skills_plan.update(collect_skill_files(sd, sd.name, sd.name))

    for cf in sorted((ROOT / "commands").glob("*.md")):
        sname = f"dp-{cf.stem}"
        skills_plan[f"{sname}/SKILL.md"] = (
            convert_command_skill(
                cf.read_text(encoding="utf-8"), sname, f"commands/{cf.name}", "codex",
                rules_dir=codex_rules_dir,
            ).encode("utf-8"),
            0o644,
        )

    claude_md = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    rules_plan: dict[str, tuple[bytes, int]] = {
        "AGENTS.dev-pipeline.md": (
            (
                "<!-- Synced from dev-pipeline/CLAUDE.md by tools/sync-agents.py -->\n"
                "> **Codex Mapping Note**: Commands written as `/x` or `/dev-pipeline:x` correspond to the synced `dp-<x>` skills in `~/.codex/skills/`.\n\n"
                + claude_md
            ).encode("utf-8"),
            0o644,
        )
    }
    for rel in ("docs/RULES.md", "docs/WORKFLOW_ROUTES.md", "docs/DELIVERY_EVIDENCE.md", "recipes/recipes.json"):
        src = ROOT / rel
        if src.is_file():
            rules_plan[rel] = (src.read_bytes(), 0o644)
    for rel in ("tools/run-craft-gates.sh", "tools/resolve-feature-doc.sh",
                "tools/pipeline-pointer-valid.sh", "tools/resolve-traceability-specs.sh"):
        src = ROOT / rel
        if src.is_file():
            rules_plan[rel] = (src.read_bytes(), 0o755)
    return skills_plan, rules_plan


def apply_managed_plan(dest_root: pathlib.Path, plan: dict[str, tuple[bytes, int]],
                       check: bool, dry_run: bool, adopt: bool = False) -> tuple[int, int, int, list[str]]:
    """Write/check managed files and prune obsolete files listed in previous manifest.

    Existing files not owned by the previous manifest whose contents differ are never
    overwritten unless adopt=True; they are reported as conflicts instead.
    """
    manifest_path = dest_root / MANIFEST_NAME
    prev_files: set[str] = set()
    if manifest_path.is_file():
        try:
            prev_files = set(json.loads(manifest_path.read_text(encoding="utf-8")).get("files", []))
        except (ValueError, OSError):
            prev_files = set()

    created = updated = removed = 0
    conflicts: list[str] = []
    managed_now: set[str] = set()

    for rel, (data, mode) in sorted(plan.items()):
        target = dest_root / rel
        if not target.exists():
            created += 1
            managed_now.add(rel)
            if not check and not dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                target.chmod(mode)
        else:
            existing = target.read_bytes()
            if existing == data and (target.stat().st_mode & 0o777) == mode:
                managed_now.add(rel)
                continue
            if rel not in prev_files and not adopt:
                conflicts.append(str(target))
                continue
            updated += 1
            managed_now.add(rel)
            if not check and not dry_run:
                target.write_bytes(data)
                target.chmod(mode)

    obsolete = sorted(prev_files - set(plan.keys()))
    for rel in obsolete:
        target = dest_root / rel
        if target.exists():
            removed += 1
            if not check and not dry_run:
                target.unlink()
                parent = target.parent
                while parent != dest_root and parent.is_dir():
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent

    if not check and not dry_run:
        dest_root.mkdir(parents=True, exist_ok=True)
        manifest = {
            "version": 1,
            "source": str(ROOT),
            "files": sorted(managed_now),
            "hashes": {k: sha256_bytes(plan[k][0]) for k in sorted(managed_now)},
        }
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    return created, updated, removed, conflicts


def check_claude_target() -> bool:
    r = subprocess.run([sys.executable, str(ROOT / "tools/render-recipes.py"), "--check"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print(f"[claude] STALE: {r.stderr.strip() or r.stdout.strip()}", file=sys.stderr)
        return False
    print("[claude] OK (native .claude-plugin source; recipe tables up to date)")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sync dev-pipeline to Claude Code, Antigravity, and Codex.")
    ap.add_argument("--targets", default="claude,antigravity,codex",
                    help="comma-separated subset of: claude,antigravity,codex")
    ap.add_argument("--check", action="store_true", help="exit non-zero if any target is out of sync")
    ap.add_argument("--dry-run", action="store_true", help="report planned changes without writing")
    ap.add_argument("--adopt", action="store_true",
                    help="adopt and overwrite existing differing files not yet owned by the sync manifest")
    ap.add_argument("--antigravity-dir", default=os.environ.get("DP_ANTIGRAVITY_DIR", str(DEFAULT_ANTIGRAVITY_DIR)))
    ap.add_argument("--codex-skills-dir", default=os.environ.get("DP_CODEX_SKILLS_DIR", str(DEFAULT_CODEX_SKILLS_DIR)))
    ap.add_argument("--codex-rules-dir", default=os.environ.get("DP_CODEX_RULES_DIR", str(DEFAULT_CODEX_RULES_DIR)))
    ap.add_argument("--shared-skills-dir", default=os.environ.get("DP_SHARED_SKILLS_DIR", str(DEFAULT_SHARED_SKILLS_DIR)))
    args = ap.parse_args(argv)

    targets = [t.strip().lower() for t in args.targets.split(",") if t.strip()]
    unknown = [t for t in targets if t not in ALL_TARGETS]
    if unknown:
        print(f"unknown target(s): {', '.join(unknown)}", file=sys.stderr)
        return 2

    shared = shared_skill_names(pathlib.Path(args.shared_skills_dir)) if args.shared_skills_dir else set()
    stale = False
    all_conflicts: list[str] = []

    if "claude" in targets:
        if not check_claude_target():
            stale = True

    if "antigravity" in targets:
        ag_dir = pathlib.Path(args.antigravity_dir)
        plan = build_antigravity_plan(shared)
        c, u, r, conflicts = apply_managed_plan(ag_dir, plan, check=args.check, dry_run=args.dry_run, adopt=args.adopt)
        all_conflicts.extend(conflicts)
        if c or u or r or conflicts:
            stale = True
        mode = "CHECK" if args.check else ("DRY-RUN" if args.dry_run else "SYNCED")
        print(f"[antigravity] {mode} {ag_dir}: +{c} ~{u} -{r} conflicts={len(conflicts)} ({len(plan)} planned files)")

    if "codex" in targets:
        cs_dir = pathlib.Path(args.codex_skills_dir)
        cr_dir = pathlib.Path(args.codex_rules_dir)
        s_plan, r_plan = build_codex_plan(shared, codex_rules_dir=cr_dir)
        c1, u1, r1, cf1 = apply_managed_plan(cs_dir, s_plan, check=args.check, dry_run=args.dry_run, adopt=args.adopt)
        c2, u2, r2, cf2 = apply_managed_plan(cr_dir, r_plan, check=args.check, dry_run=args.dry_run, adopt=args.adopt)
        all_conflicts.extend(cf1 + cf2)
        if c1 or u1 or r1 or c2 or u2 or r2 or cf1 or cf2:
            stale = True
        mode = "CHECK" if args.check else ("DRY-RUN" if args.dry_run else "SYNCED")
        print(f"[codex] {mode} skills={cs_dir} (+{c1} ~{u1} -{r1} conflicts={len(cf1)}), rules={cr_dir} (+{c2} ~{u2} -{r2} conflicts={len(cf2)})")

    if all_conflicts:
        print("CONFLICT: refusing to overwrite unmanaged existing file(s) (re-run with --adopt to claim):", file=sys.stderr)
        for cf in all_conflicts[:20]:
            print(f"  - {cf}", file=sys.stderr)
        return 1

    if args.check and stale:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
