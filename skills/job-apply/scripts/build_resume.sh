#!/usr/bin/env bash
# Build a resume .tex file to PDF with MiKTeX pdflatex.
# The workspace root is JOB_AUTOMATION_ROOT if set, otherwise the current working directory.
# Usage:
#   bash <skill_dir>/scripts/build_resume.sh                         # main.tex -> build/main.pdf
#   bash <skill_dir>/scripts/build_resume.sh resumes/x/resume.tex build/x.pdf
set -euo pipefail

WORKSPACE_ROOT="${JOB_AUTOMATION_ROOT:-$PWD}"
CALL_DIR="$(pwd)"
TEX_IN="${1:-$WORKSPACE_ROOT/main.tex}"
OUT_PDF="${2:-$WORKSPACE_ROOT/build/$(basename "${TEX_IN%.tex}").pdf}"
# Resolve relative paths against the caller's cwd before changing into the .tex directory.
if [[ "$TEX_IN" != /* && ! "$TEX_IN" =~ ^[A-Za-z]:[/\\] ]]; then TEX_IN="$CALL_DIR/$TEX_IN"; fi
if [[ "$OUT_PDF" != /* && ! "$OUT_PDF" =~ ^[A-Za-z]:[/\\] ]]; then OUT_PDF="$CALL_DIR/$OUT_PDF"; fi
TEX_DIR="$(cd "$(dirname "$TEX_IN")" && pwd)"
TEX_FILE="$(basename "$TEX_IN")"
mkdir -p "$(dirname "$OUT_PDF")"
OUT_DIR="$(cd "$(dirname "$OUT_PDF")" && pwd)"
OUT_PDF="$OUT_DIR/$(basename "$OUT_PDF")"
BASE="$(basename "${TEX_IN%.tex}")"

# Locate pdflatex (PATH first, then the scoop MiKTeX install)
PDFLATEX="$(command -v pdflatex || true)"
if [ -z "$PDFLATEX" ]; then
  for cand in \
    "$HOME/scoop/apps/miktex/current/texmfs/install/miktex/bin/x64/pdflatex.exe" \
    "$HOME/scoop/shims/pdflatex.exe" \
    "/c/Program Files/MiKTeX/miktex/bin/x64/pdflatex.exe"; do
    if [ -x "$cand" ]; then PDFLATEX="$cand"; break; fi
  done
fi
if [ -z "$PDFLATEX" ]; then
  echo "pdflatex not found. Install MiKTeX: scoop install miktex" >&2
  exit 1
fi

# Two passes so hyperref outlines / refs settle.
for pass in 1 2; do
  (cd "$TEX_DIR" && "$PDFLATEX" -interaction=nonstopmode -halt-on-error -enable-installer \
    -output-directory="$OUT_DIR" "$TEX_FILE" > "$OUT_DIR/${BASE}.pass${pass}.log" 2>&1) || {
      echo "pdflatex failed on pass $pass. Tail of log:" >&2
      tail -40 "$OUT_DIR/${BASE}.pass${pass}.log" >&2
      exit 1
    }
done

if [ "$OUT_DIR/$BASE.pdf" != "$OUT_PDF" ]; then
  cp "$OUT_DIR/$BASE.pdf" "$OUT_PDF"
fi
echo "Built: $OUT_PDF"
