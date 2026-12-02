#!/usr/bin/env bash
# 一键演示：启动 HTTP 桩模型服务 → 经 HTTP 调用六段史书样例 →
# 五道闸门核对 → 生成 out/ 下的 JSON / HTML 报告与变异拦截报告 → 关闭服务。
#
# 若 8765 端口被占用，可换端口：STUB_PORT=8791 ./run_demo.sh
# 想跳过 HTTP、直接走进程内桩：python3 -m ancient_punct.cli demo
set -euo pipefail
cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
PORT="${STUB_PORT:-8765}"
BASE="http://127.0.0.1:${PORT}"

echo "[run_demo] 启动古文标点桩服务 ${BASE} ..."
"$PYTHON" -m ancient_punct.cli serve --host 127.0.0.1 --port "$PORT" \
    >"${TMPDIR:-/tmp}/guwen_stub_${PORT}.log" 2>&1 &
SRV_PID=$!
cleanup() { kill "$SRV_PID" 2>/dev/null || true; wait "$SRV_PID" 2>/dev/null || true; }
trap cleanup EXIT

# 等待健康检查通过（最多约 10 秒）
ready=0
for _ in $(seq 1 50); do
  if "$PYTHON" -c "import urllib.request,sys; urllib.request.urlopen('${BASE}/health', timeout=1)" 2>/dev/null; then
    ready=1; break
  fi
  sleep 0.2
done
if [ "$ready" -ne 1 ]; then
  echo "[run_demo] 桩服务未能就绪，日志见 ${TMPDIR:-/tmp}/guwen_stub_${PORT}.log" >&2
  cat "${TMPDIR:-/tmp}/guwen_stub_${PORT}.log" >&2 || true
  exit 1
fi

echo "[run_demo] 服务就绪，运行核对管线（HTTP 链路）..."
"$PYTHON" -m ancient_punct.cli demo --http "$BASE" "$@"
echo "[run_demo] 完成，报告见 out/核对报告.html"
