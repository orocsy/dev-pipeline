#!/usr/bin/env bash
# Verify tools/sync-agents.py generates valid Claude, Antigravity, and Codex outputs,
# preserves unrelated files, prunes obsolete managed entries, and emits working Antigravity hooks.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

AG_DIR="$TMP/ag-plugin"
CODEX_SKILLS="$TMP/codex-skills"
CODEX_RULES="$TMP/codex-rules"
SHARED_SKILLS="$TMP/shared-skills"

mkdir -p "$SHARED_SKILLS/excalidraw-diagram-generator"
printf -- '---\nname: excalidraw-diagram-generator\ndescription: shared\n---\n' > "$SHARED_SKILLS/excalidraw-diagram-generator/SKILL.md"

# Unrelated pre-existing skill in Codex must remain untouched
mkdir -p "$CODEX_SKILLS/unrelated-user-skill"
printf 'keep me\n' > "$CODEX_SKILLS/unrelated-user-skill/SKILL.md"

# 1. Initial sync succeeds
python3 "$ROOT/tools/sync-agents.py" \
  --targets claude,antigravity,codex \
  --antigravity-dir "$AG_DIR" \
  --codex-skills-dir "$CODEX_SKILLS" \
  --codex-rules-dir "$CODEX_RULES" \
  --shared-skills-dir "$SHARED_SKILLS"

# 2. --check passes immediately after sync
python3 "$ROOT/tools/sync-agents.py" \
  --check \
  --targets claude,antigravity,codex \
  --antigravity-dir "$AG_DIR" \
  --codex-skills-dir "$CODEX_SKILLS" \
  --codex-rules-dir "$CODEX_RULES" \
  --shared-skills-dir "$SHARED_SKILLS"

# 3. Validate Antigravity & Codex structure + behavioral hook tests
python3 - "$AG_DIR" "$CODEX_SKILLS" "$CODEX_RULES" <<'PY'
import json, pathlib, subprocess, tempfile, sys

ag = pathlib.Path(sys.argv[1])
cs = pathlib.Path(sys.argv[2])
cr = pathlib.Path(sys.argv[3])

# Antigravity plugin manifest, hooks, rules, agents, skills, tools
pj = json.loads((ag / "plugin.json").read_text())
assert pj["name"] == "dev-pipeline"
hj = json.loads((ag / "hooks.json").read_text())
assert "dev-pipeline-guards" in hj
assert (ag / "rules/dev-pipeline.md").stat().st_size < 24576
assert (ag / "skills/dp-seo/SKILL.md").is_file()
assert (ag / "tools/run-craft-gates.sh").is_file()
assert (ag / "tools/resolve-feature-doc.sh").is_file()
assert (ag / "tools/pipeline-pointer-valid.sh").is_file()
assert "tools/run-craft-gates.sh" in (ag / "skills/dp-validate/SKILL.md").read_text()
assert "tools/run-craft-gates.sh" in (ag / "skills/dp-review/SKILL.md").read_text()
assert not (ag / "skills/excalidraw-diagram-generator").exists(), "shared skill should be skipped"
agents = list((ag / "agents").glob("*.md"))
assert len(agents) == 11, f"expected 11 agents, got {len(agents)}"
for a in agents:
    txt = a.read_text()
    assert "subagent: true" in txt and "mainAgent: false" in txt and "tools: [" in txt, a.name

# Codex managed skills & untouched unrelated skill + exported craft runner
assert (cs / "unrelated-user-skill/SKILL.md").read_text() == "keep me\n"
assert (cs / "dp-seo/SKILL.md").is_file()
assert not (cs / "excalidraw-diagram-generator").exists(), "shared skill should be skipped in codex"
assert (cr / "AGENTS.dev-pipeline.md").is_file()
assert (cr / "tools/run-craft-gates.sh").is_file()
assert (cr / "docs/WORKFLOW_ROUTES.md").is_file()
assert (cr / "docs/DELIVERY_EVIDENCE.md").is_file()
assert f"{cr}/tools/run-craft-gates.sh" in (cs / "dp-validate/SKILL.md").read_text()
assert f"{cr}/docs/WORKFLOW_ROUTES.md" in (cs / "dp-seo/SKILL.md").read_text()
assert "../dp-perf/SKILL.md" in (cs / "dp-seo/SKILL.md").read_text()

# Behavioral test of generated Antigravity hooks
def run_hook(name, payload):
    r = subprocess.run([str(ag / "hooks" / name)], input=json.dumps(payload), text=True, capture_output=True)
    assert r.returncode == 0, f"{name} failed: {r.stderr}"
    return json.loads(r.stdout)

with tempfile.TemporaryDirectory() as td:
    assert run_hook("session-start.sh", {"cwd": td}) == {}
    assert run_hook("stop-review-guard.sh", {"cwd": td, "continuationActive": False}) == {}

    subprocess.run(["git", "init", "-q", "-b", "feat/x", td], check=True)
    subprocess.run(["git", "-C", td, "config", "user.email", "test-bot"], check=True)
    subprocess.run(["git", "-C", td, "config", "user.name", "t"], check=True)
    (pathlib.Path(td) / "f.txt").write_text("x\n")
    subprocess.run(["git", "-C", td, "add", "f.txt"], check=True)
    subprocess.run(["git", "-C", td, "commit", "-q", "-m", "init"], check=True)
    sha = subprocess.check_output(["git", "-C", td, "rev-parse", "HEAD"], text=True).strip()

    # Stale pointer from another branch must NOT be injected as active pipeline
    cdir = pathlib.Path(td) / ".claude"
    cdir.mkdir()
    (cdir / "pipeline-state.json").write_text(json.dumps({"task": "old", "branch": "feat/other", "phase": "7"}))
    assert run_hook("session-start.sh", {"cwd": td}) == {}, "stale wrong-branch pointer should be ignored"

    # Tracked execution handoff takes precedence even without a valid local pointer
    ddir = pathlib.Path(td) / "docs/demo"
    ddir.mkdir(parents=True)
    (ddir / "EXECUTION.md").write_text("# Execution\n\nBranch: `feat/x`\n")
    subprocess.run(["git", "-C", td, "add", "docs/demo/EXECUTION.md"], check=True)
    subprocess.run(["git", "-C", td, "commit", "-q", "-m", "add execution handoff"], check=True)
    sha = subprocess.check_output(["git", "-C", td, "rev-parse", "HEAD"], text=True).strip()
    (cdir / ".auto-review-pending").write_text(f"pending {sha}\n")

    ss = run_hook("session-start.sh", {"cwd": td})
    msg = ss["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "ACTIVE TRACKED HANDOFF" in msg and "docs/demo/EXECUTION.md" in msg
    assert "AUTO-REVIEW PENDING" in msg

    st = run_hook("stop-review-guard.sh", {"cwd": td, "continuationActive": False})
    assert st.get("decision") == "continue"
    assert run_hook("stop-review-guard.sh", {"cwd": td, "continuationActive": True}) == {}
PY

# 4. Unmanaged existing file collision must be preserved and fail unless --adopt is passed
CONFLICT_DIR="$TMP/codex-conflict"
mkdir -p "$CONFLICT_DIR/skill-router"
printf 'custom user skill\n' > "$CONFLICT_DIR/skill-router/SKILL.md"
if python3 "$ROOT/tools/sync-agents.py" --targets codex --codex-skills-dir "$CONFLICT_DIR" --codex-rules-dir "$TMP/codex-conflict-rules" --shared-skills-dir "$SHARED_SKILLS" >/dev/null 2>&1; then
  echo "FAIL: sync should refuse to overwrite unmanaged existing skill without --adopt" >&2
  exit 1
fi
[[ "$(cat "$CONFLICT_DIR/skill-router/SKILL.md")" == "custom user skill" ]]

# 5. Simulate drift -> --check must fail
printf '# drifted\n' >> "$AG_DIR/rules/dev-pipeline.md"
if python3 "$ROOT/tools/sync-agents.py" --check --targets antigravity --antigravity-dir "$AG_DIR" --shared-skills-dir "$SHARED_SKILLS" >/dev/null 2>&1; then
  echo "FAIL: --check should have detected drift" >&2
  exit 1
fi

echo "PASS: sync-agents"
