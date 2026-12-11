#!/usr/bin/env bash
# NewsRadar 开发环境一键启动
#
# 幂等:venv 缺失则创建,依赖缺失则安装,dist 缺失则构建,数据缺失则补种子。
# 用法:
#   ./run-dev.sh            # 后台启动(可脱离当前终端存活)
#   PORT=8001 ./run-dev.sh  # 换端口
#   ./run-dev.sh stop       # 停止
#   ./run-dev.sh fg         # 前台启动(看实时日志)
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON_BIN:-/root/.pyenv/versions/3.12.15/bin/python}"
PORT="${PORT:-8000}"
LOG="${LOG:-/tmp/newsradar.log}"
PID_FILE="/tmp/newsradar.pid"
WORK_DIR="${TRENDRADAR_WORK_DIR:-/workspace}"

stop_server() {
  if [ -f "$PID_FILE" ]; then
    kill "$(cat "$PID_FILE")" 2>/dev/null || true
    rm -f "$PID_FILE"
    echo "已停止"
  else
    pkill -f "uvicorn app.main:app.*--port $PORT" 2>/dev/null && echo "已停止" || echo "未在运行"
  fi
}

if [ "${1:-}" = "stop" ]; then stop_server; exit 0; fi

# ── 1. 依赖 ─────────────────────────────────────────
if [ ! -x .venv/bin/python ]; then
  echo "[1/4] 创建 venv (Python 3.12)..."
  "$PY" -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  echo "[2/4] 安装依赖(首次较慢,几分钟)..."
  .venv/bin/pip install -q -e ..
  # 版本必须显式锁定:psycopg 3.2.9 在 PyPI 不存在;
  # fastapi 0.118 要求 starlette<0.49,而 mcp 默认装 sse-starlette 3.4(要求 >=0.49.1)
  .venv/bin/pip install -q \
    "psycopg[binary]==3.2.13" "sse-starlette==3.0.2" "starlette==0.48.0" \
    "fastapi==0.118.0" "uvicorn[standard]==0.37.0" \
    "sqlalchemy==2.0.41" "alembic==1.16.1" \
    "pydantic==2.11.7" "pydantic-settings==2.10.1" "email-validator==2.3.0" \
    "python-jose[cryptography]==3.5.0" "passlib[bcrypt]==1.7.4" "bcrypt==4.0.1" \
    "cryptography==43.0.3" "trafilatura==2.0.0" "arq==0.26.1" "redis==5.2.1" \
    "aiosmtplib>=2.0" "pytest==8.4.1" "httpx==0.28.1" "ruff==0.13.0" "aiosqlite==0.21.0"
  .venv/bin/pip install -q -e . --no-deps
else
  echo "[1/4] venv 已存在"
fi

# ── 2. 前端产物 ──────────────────────────────────────
if [ ! -f frontend/dist/index.html ]; then
  echo "[3/4] 构建前端..."
  ( cd frontend && npm ci --no-audit --no-fund >/dev/null && npm run build )
else
  echo "[2/4] 前端产物已存在"
fi

# ── 3. 种子数据(建表 + demo 账号 + 全平台 + 关键词订阅) ──
echo "[3/4] 初始化数据..."
APP_ENV=dev DEBUG=true \
DATABASE_URL="sqlite+aiosqlite:///./local.db" \
TRENDRADAR_WORK_DIR="$WORK_DIR" \
.venv/bin/python scripts/dev_seed.py

# ── 4. 启动 ─────────────────────────────────────────
export APP_ENV=dev DEBUG=true
export DATABASE_URL="sqlite+aiosqlite:///./local.db"
export TRENDRADAR_WORK_DIR="$WORK_DIR"

if [ "${1:-}" = "fg" ]; then
  echo "[4/4] 前台启动 http://localhost:$PORT  (Ctrl-C 退出)"
  exec .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
fi

stop_server >/dev/null 2>&1 || true
echo "[4/4] 后台启动 http://localhost:$PORT  (日志 $LOG)"
setsid nohup .venv/bin/python -m uvicorn app.main:app \
  --host 0.0.0.0 --port "$PORT" >"$LOG" 2>&1 </dev/null &
echo $! >"$PID_FILE"

for _ in $(seq 1 40); do
  if curl -sf -m 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "就绪:http://localhost:$PORT"
    echo "账号:demo@example.com / demo12345"
    exit 0
  fi
  sleep 1
done

echo "启动失败,日志尾部:"
tail -40 "$LOG"
exit 1
