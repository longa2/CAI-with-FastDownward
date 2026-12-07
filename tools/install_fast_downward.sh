#!/usr/bin/env bash
#
# install_fast_downward.sh — build Fast Downward for CAI's planner orchestration.
#
# Fast Downward is the classical planner that acts as CAI's orchestration /
# decision layer (see src/cai/planning/). This script clones and builds it into
# a vendored directory that cai.planning.fast_downward discovers automatically:
#
#     <repo>/.vendor/fast-downward/fast-downward.py
#
# Requirements: git, python3, cmake, and a C++ compiler (g++/clang++).
#
# Usage:
#   tools/install_fast_downward.sh            # build into <repo>/.vendor
#   FD_DEST=~/.cache/cai/fast-downward tools/install_fast_downward.sh
#   FD_REV=release-24.06.1 tools/install_fast_downward.sh   # pin a release/tag
#
# After it finishes, verify with:  cai  ->  /plan status
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FD_DEST="${FD_DEST:-$REPO_ROOT/.vendor/fast-downward}"
FD_URL="${FD_URL:-https://github.com/aibasel/downward.git}"
FD_REV="${FD_REV:-main}"

echo "==> Fast Downward install"
echo "    source : $FD_URL ($FD_REV)"
echo "    dest   : $FD_DEST"

for tool in git python3 cmake; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "ERROR: required tool '$tool' not found on PATH." >&2
    exit 1
  fi
done
if ! command -v g++ >/dev/null 2>&1 && ! command -v clang++ >/dev/null 2>&1; then
  echo "ERROR: a C++ compiler (g++ or clang++) is required." >&2
  exit 1
fi

mkdir -p "$(dirname "$FD_DEST")"

if [ -d "$FD_DEST/.git" ]; then
  echo "==> Updating existing checkout"
  git -C "$FD_DEST" fetch --depth 1 origin "$FD_REV"
  git -C "$FD_DEST" checkout -q FETCH_HEAD
else
  echo "==> Cloning Fast Downward"
  rm -rf "$FD_DEST"
  git clone --depth 1 --branch "$FD_REV" "$FD_URL" "$FD_DEST" 2>/dev/null \
    || git clone --depth 1 "$FD_URL" "$FD_DEST"
fi

echo "==> Building (this can take a few minutes)"
( cd "$FD_DEST" && python3 build.py )

DRIVER="$FD_DEST/fast-downward.py"
if [ ! -f "$DRIVER" ]; then
  echo "ERROR: build finished but $DRIVER is missing." >&2
  exit 1
fi

echo "==> Smoke test"
TMPD="$(mktemp -d)"
trap 'rm -rf "$TMPD"' EXIT
cat > "$TMPD/d.pddl" <<'PDDL'
(define (domain d) (:requirements :strips :typing)
 (:types t) (:predicates (a ?x - t) (b ?x - t))
 (:action go :parameters (?x - t) :precondition (a ?x) :effect (b ?x)))
PDDL
cat > "$TMPD/p.pddl" <<'PDDL'
(define (problem p) (:domain d) (:objects o - t) (:init (a o)) (:goal (b o)))
PDDL
( cd "$TMPD" && python3 "$DRIVER" --plan-file plan.out d.pddl p.pddl \
    --search "lazy_greedy([ff()])" >/dev/null )
if grep -q "(go o)" "$TMPD/plan.out"; then
  echo "==> OK: Fast Downward is working."
else
  echo "ERROR: smoke test did not produce the expected plan." >&2
  exit 1
fi

echo
echo "Fast Downward installed at: $DRIVER"
echo "CAI will discover it automatically. You can also set:"
echo "    export CAI_FAST_DOWNWARD=\"$DRIVER\""
