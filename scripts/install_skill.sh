#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TARGET="${HOME}/.gemini/config/skills/toefl-doc2anki"
SKIP_TESTS=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      [[ $# -ge 2 ]] || { echo "Missing value for --target" >&2; exit 2; }
      TARGET="$2"
      shift 2
      ;;
    --skip-tests)
      SKIP_TESTS=1
      shift
      ;;
    -h|--help)
      echo "Usage: $(basename "$0") [--target PATH] [--skip-tests]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

echo "Deploying toefl-doc2anki from ${REPO_ROOT} -> ${TARGET}"

if [[ -L "${TARGET}" ]]; then
  echo "Refusing to overwrite symlink target: ${TARGET}" >&2
  exit 1
fi

python3 - "${REPO_ROOT}" "${TARGET}" <<'PY'
import hashlib
import shutil
import sys
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
target = Path(sys.argv[2]).resolve()

# Remove stale __pycache__ directories under target (never touch target/data)
if target.exists():
    for pc in target.rglob("__pycache__"):
        if pc.is_dir() and "data" not in pc.relative_to(target).parts:
            shutil.rmtree(pc)

payload = [
    repo / "SKILL.md",
    repo / "resources" / "template_base.anki2",
    repo / "resources" / "card_preview_templates.json",
]
for folder, patterns in [
    (repo / "references", ("*",)),
    (repo / "examples" / "reading", ("*",)),
    (repo / "scripts", ("*.py", "*.swift", "*.sh")),
]:
    if folder.is_dir():
        for pat in patterns:
            for p in sorted(folder.glob(pat)):
                if p.is_file() and p.name != ".DS_Store":
                    payload.append(p)

# Deduplicate while keeping stable order
seen = set()
files = []
for p in payload:
    rel = p.relative_to(repo)
    if rel not in seen:
        seen.add(rel)
        files.append((p, rel))

for src, rel in files:
    dst = target / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)

# Verify SHA-256 of every deployed file
for src, rel in files:
    dst = target / rel
    sh = hashlib.sha256(src.read_bytes()).hexdigest()
    dh = hashlib.sha256(dst.read_bytes()).hexdigest()
    if sh != dh:
        raise SystemExit(f"SHA-256 mismatch on {rel}: {sh} != {dh}")

print(f"Synced & SHA-256 verified {len(files)} file(s) (preserved any existing data/).")
PY

if [[ "${SKIP_TESTS}" -eq 1 ]]; then
  echo "Skipping tests (--skip-tests)."
  exit 0
fi

ANKI_PY="${HOME}/Library/Application Support/AnkiProgramFiles/.venv/bin/python3"
if [[ -x "${ANKI_PY}" ]]; then
  TEST_PY="${ANKI_PY}"
else
  TEST_PY="python3"
fi

echo "Running unit tests with ${TEST_PY}..."
(cd "${REPO_ROOT}" && "${TEST_PY}" -m unittest discover -s tests -v)

echo "Running installed-skill smoke test..."
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

python3 "${TARGET}/scripts/prepare_reading.py" \
  "${TARGET}/examples/reading/article.txt" \
  --mode intensive --scope marked-first --max-words 3 \
  --candidates "${TARGET}/examples/reading/candidates.json" \
  --output "${TMP_DIR}/plan.json"

python3 "${TARGET}/scripts/build_mcp_notes.py" \
  --reading-plan "${TMP_DIR}/plan.json" \
  --input "${TARGET}/examples/reading/words.json" \
  --output "${TMP_DIR}/mcp_payload.json" \
  --preview "${TMP_DIR}/mcp_preview.html" \
  --reverse A --cloze A

if [[ -x "${ANKI_PY}" ]]; then
  "${ANKI_PY}" "${TARGET}/scripts/build_batch_apkg.py" \
    --reading-plan "${TMP_DIR}/plan.json" \
    --input "${TARGET}/examples/reading/words.json" \
    --output "${TMP_DIR}/Word.apkg" \
    --preview "${TMP_DIR}/preview.html" \
    --reverse A --cloze A --verify
else
  echo "Note: Anki Python not found; skipped .apkg smoke test."
fi

echo "Deployment complete!"
