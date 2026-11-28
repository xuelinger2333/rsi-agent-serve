#!/usr/bin/env bash
# 统一入口。./run.sh setup [--gpu] | test | traces | check <策略> | sim <策略> | exp <ID> [--seed N] [--smoke] | report
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in
  setup) shift; exec bash scripts/bootstrap.sh "$@" ;;
  test)  shift; exec uv run pytest -q "$@" ;;
  "")    exec uv run python -m rsi --help ;;
  *)     exec uv run python -m rsi "$@" ;;
esac
