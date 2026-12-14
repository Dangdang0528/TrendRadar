# NewsRadar Dockerfile
# 构建默认走国内镜像源(apt/pip/npm),避免访问官方源超时;
# 海外部署可用 --build-arg 覆盖,例如:
#   --build-arg PIP_INDEX_URL=https://pypi.org/simple
#   --build-arg PIP_TRUSTED_HOST=pypi.org
#   --build-arg NPM_REGISTRY=https://registry.npmjs.org
#   --build-arg APT_MIRROR=deb.debian.org
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/
ARG PIP_TRUSTED_HOST=mirrors.aliyun.com
ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG APT_MIRROR=mirrors.aliyun.com

# 阶段 0:前端构建(产出 dist,供 FastAPI 托管 SPA)
# 注意:不在这里 build,镜像里就没有 frontend/dist,/ 只会返回 JSON 提示
FROM node:20-slim AS web
ARG NPM_REGISTRY
WORKDIR /src
COPY newsradar/frontend/package.json newsradar/frontend/package-lock.json ./
RUN npm config set registry "$NPM_REGISTRY" \
    && npm ci --no-audit --no-fund --fetch-retries=5 --fetch-timeout=180000
COPY newsradar/frontend/ ./
RUN npm run build

# 阶段 1:运行镜像
FROM python:3.12-slim AS base
ARG PIP_INDEX_URL
ARG PIP_TRUSTED_HOST
ARG APT_MIRROR

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120 \
    PIP_RETRIES=10 \
    PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_TRUSTED_HOST=${PIP_TRUSTED_HOST}

# 系统依赖(bcrypt/cryptography/psycopg 编译需要);apt 同样走镜像并加重试
RUN sed -i "s|deb.debian.org|${APT_MIRROR}|g; s|security.debian.org|${APT_MIRROR}|g" \
        /etc/apt/sources.list.d/debian.sources 2>/dev/null || true
RUN apt-get -o Acquire::Retries=5 update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# === 步骤 1:把 trendradar 源码拷进来(从平级目录)===
# 在 docker build context = /workspace 时,trendradar/ 目录可见
COPY trendradar/ /app/vendor/trendradar/
COPY config/ /app/vendor/config/
COPY mcp_server/ /app/vendor/mcp_server/
COPY pyproject.toml /app/vendor/pyproject.toml
COPY version /app/vendor/version

# === 步骤 2:安装 trendradar ===
RUN pip install -e /app/vendor

# === 步骤 3:把 newsradar 自身拷进来 ===
COPY newsradar/pyproject.toml newsradar/README.md /app/newsradar/
COPY newsradar/app/ /app/newsradar/app/
COPY newsradar/alembic.ini /app/newsradar/alembic.ini
COPY newsradar/alembic/ /app/newsradar/alembic/
# 前端产物:来自阶段 0(app/main.py 检测到该目录才会挂载 SPA)
COPY --from=web /src/dist /app/newsradar/frontend/dist

WORKDIR /app/newsradar

# === 步骤 4:安装 newsradar 自身(含所有依赖)===
RUN pip install -e .

# 注意:不要把 /app/newsradar 加进来。该目录下的 alembic/ 是迁移脚本目录(含 __init__.py),
# 一旦进入 PYTHONPATH 会遮蔽 site-packages 里的 alembic 包,启动时报
# ModuleNotFoundError: No module named 'alembic.config'。
# newsradar 已通过 `pip install -e .` 安装,app 包无需额外路径。
ENV PYTHONPATH=/app/vendor

EXPOSE 8000

# 默认启动 API;worker 用同样镜像、不同 entrypoint
# 生产不开 --reload(文件监听会浪费 CPU,且异常重启会掩盖状态问题)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
