#!/usr/bin/env bash
# 运行全部单元 / 集成 / 端到端测试（仅需 Python 3，标准库）。
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
echo "== Python: $($PYTHON --version) =="
exec "$PYTHON" -m unittest discover -s tests -v
