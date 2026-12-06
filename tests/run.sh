#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

bash -n \
  "$ROOT/hooks/session-start.sh" \
  "$ROOT/tools/pipeline-pointer-valid.sh" \
  "$ROOT/tools/resolve-feature-doc.sh" \
  "$ROOT/tools/resolve-traceability-specs.sh" \
  "$ROOT/tests/pipeline-pointer-valid.test.sh" \
  "$ROOT/tests/resolve-feature-doc.test.sh" \
  "$ROOT/tests/resolve-traceability-specs.test.sh" \
  "$ROOT/tests/session-start-tracked-handoff.test.sh" \
  "$ROOT/tests/recipes.test.sh" \
  "$ROOT/tests/learning-watcher.test.sh" \
  "$ROOT/tests/sync-agents.test.sh" \
  "$ROOT/tools/learning-watcher/install.sh" \
  "$ROOT/tools/learning-watcher/uninstall.sh" \
  "$ROOT/tools/learning-watcher/consolidate.sh" \
  "$ROOT/tools/learning-watcher/git-hooks/pre-push-privacy"

"$ROOT/tests/resolve-feature-doc.test.sh"
"$ROOT/tests/session-start-tracked-handoff.test.sh"
"$ROOT/tests/pipeline-pointer-valid.test.sh"
"$ROOT/tests/resolve-traceability-specs.test.sh"
"$ROOT/tests/recipes.test.sh"
"$ROOT/tests/learning-watcher.test.sh"
"$ROOT/tests/sync-agents.test.sh"

echo "PASS: all dev-pipeline shell tests"