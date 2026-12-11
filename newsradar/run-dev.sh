#!/usr/bin/env bash
# NewsRadar 开发环境一键启动
#
# 幂等:依赖缺失则补齐,前端产物过期则重建,数据缺失则补种子。
# 用法:
#   ./run-dev.sh            # 后台启动(可脱离当前终端存活)
#   PORT=8001 ./run-dev.sh  # 换端口
#   ./run-dev.sh stop       # 停止
#   ./run-dev.sh fg         # 前台启动(看实时日志)
#   ./run-dev.sh check      # 只做依赖自检,不启动
set -euo pipefail
cd "$(dirname "$0")"

PY="${PYTHON_BIN:-/root/.pyenv/versions/3.12.15/bin/python}"
PORT="${PORT:-8000}"
LOG="${LOG:-/tmp/newsradar.log}"
PID_FILE="/tmp/newsradar.pid"
WORK_DIR="${TRENDRADAR_WORK_DIR:-/workspace}"

# 版本必须显式锁定:psycopg 3.2.9 在 PyPI 不存在;
# fastapi 0.118 要求 starlette<0.49,而 mcp 默认装 sse-starlette 3.4(要求 >=0.49.1)
PY_PINS=(
  "psycopg[binary]==3.2.13" "sse-starlette==3.0.2" "starlette==0.48.0"
  "fastapi==0.118.0" "uvicorn[standard]==0.37.0"
  "sqlalchemy==2.0.41" "alembic==1.16.1"
  "pydantic==2.11.7" "pydantic-settings==2.10.1" "email-validator==2.3.0"
  "python-jose[cryptography]==3.5.0" "passlib[bcrypt]==1.7.4" "bcrypt==4.0.1"
  "cryptography==43.0.3" "trafilatura==2.0.0" "arq==0.26.1" "redis==5.2.1"
  "croniter==6.0.0"
  "aiosmtplib>=2.0" "pytest==8.4.1" "httpx==0.28.1" "ruff==0.13.0" "aiosqlite==0.21.0"
)

stop_server() {
  if [ -f "$PID_FILE" ]; then
    kill "$(cat "$PID_FILE")" 2>/dev/null || true
    rm -f "$PID_FILE"
    echo "已停止"
  else
    pkill -f "uvicorn app.main:app.*--port $PORT" 2>/dev/null && echo "已停止" || echo "未在运行"
  fi
}

# ── 自检探针 ─────────────────────────────────────────
# 不能只看文件在不在:环境重置会留下残缺的 .venv / node_modules,
# 表现为「导入失败」或 tsc 报一堆 TS7026,看起来像代码坏了。
py_deps_ok() {
  [ -x .venv/bin/python ] && .venv/bin/python -c "import app.main, trendradar" >/dev/null 2>&1
}

fe_deps_ok() {
  # @types/react 缺失时 tsc 会报 "no interface JSX.IntrinsicElements"
  [ -d frontend/node_modules/react ] && [ -d frontend/node_modules/@types/react ] \
    && [ -d frontend/node_modules/vite ]
}

fe_build_stale() {
  [ ! -f frontend/dist/index.html ] && return 0
  # 源码或配置比产物新 → 需要重建(改完代码忘记 build 会看到旧页面)
  [ -n "$(find frontend/src frontend/index.html frontend/package.json \
            -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]
}

report() {
  printf '  %-28s %s\n' "Python venv"  "$(py_deps_ok && echo OK || echo 缺失)"
  printf '  %-28s %s\n' "前端依赖"      "$(fe_deps_ok && echo OK || echo 缺失)"
  printf '  %-28s %s\n' "前端产物"      "$([ -f frontend/dist/index.html ] && echo OK || echo 缺失)"
  printf '  %-28s %s\n' "产物是否过期"  "$(fe_build_stale && echo 是 || echo 否)"
  printf '  %-28s %s\n' "种子库 local.db" "$([ -f local.db ] && echo OK || echo 缺失)"
}

if [ "${1:-}" = "stop" ]; then stop_server; exit 0; fi
if [ "${1:-}" = "check" ]; then
  echo "依赖自检:"
  report
  exit 0
fi

# ── 1. Python 依赖 ───────────────────────────────────
if ! py_deps_ok; then
  if [ ! -x .venv/bin/python ]; then
    echo "[1/4] 创建 venv (Python 3.12)..."
    "$PY" -m venv .venv
    .venv/bin/pip install -q --upgrade pip
  else
    echo "[1/4] venv 存在但依赖不完整,补齐中..."
  fi
  echo "      安装 Python 依赖(首次较慢,几分钟)..."
  .venv/bin/pip install -q -e .. || true
  .venv/bin/pip install -q "${PY_PINS[@]}"
  .venv/bin/pip install -q -e . --no-deps
  py_deps_ok || { echo "Python 依赖安装后仍无法导入,请检查上面的报错"; exit 1; }
else
  echo "[1/4] Python 依赖 OK"
fi

# ── 2. 前端依赖 ──────────────────────────────────────
if ! fe_deps_ok; then
  echo "[2/4] 安装前端依赖..."
  ( cd frontend && npm ci --no-audit --no-fund >/dev/null )
  fe_deps_ok || { echo "前端依赖安装后仍不完整,请检查 npm 报错"; exit 1; }
else
  echo "[2/4] 前端依赖 OK"
fi

# ── 3. 前端产物(缺失或过期则重建) ────────────────────
if fe_build_stale; then
  echo "[3/4] 构建前端(dist 缺失或源码有更新)..."
  ( cd frontend && npm run build )
else
  echo "[3/4] 前端产物 OK"
fi

# ── 4. 种子数据 + 启动 ───────────────────────────────
echo "[4/4] 初始化数据..."
APP_ENV=dev DEBUG=true \
DATABASE_URL="sqlite+aiosqlite:///./local.db" \
TRENDRADAR_WORK_DIR="$WORK_DIR" \
.venv/bin/python scripts/dev_seed.py

export APP_ENV=dev DEBUG=true
export DATABASE_URL="sqlite+aiosqlite:///./local.db"
export TRENDRADAR_WORK_DIR="$WORK_DIR"
# 本机通常没有 Redis:用进程内调度器代替 arq worker,
# 保证「到点自动推送」在本地也能跑通。生产由 worker 容器负责。
export DEV_INLINE_SCHEDULER=1

if [ "${1:-}" = "fg" ]; then
  echo "前台启动 http://localhost:$PORT  (Ctrl-C 退出)"
  exec .venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
fi

stop_server >/dev/null 2>&1 || true
echo "后台启动 http://localhost:$PORT  (日志 $LOG)"
setsid nohup .venv/bin/python -m uvicorn app.main:app \
  --host 0.0.0.0 --port "$PORT" >"$LOG" 2>&1 </dev/null &
echo $! >"$PID_FILE"

for _ in $(seq 1 40); do
  if curl -sf -m 2 --noproxy '*' "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "就绪:http://localhost:$PORT"
    echo "账号:demo@example.com / demo12345"
    exit 0
  fi
  sleep 1
done

echo "启动失败,日志尾部:"
tail -40 "$LOG"
exit 1
