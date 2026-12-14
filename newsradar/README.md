# coding=utf-8
# NewsRadar

多租户新闻订阅 SaaS,基于 [TrendRadar](../trendradar) 核心构建。

## 目标(MVP 范围)

注册 → 订阅平台/RSS → 绑定飞书/邮箱 → 在指定时间收到推送;可选启用 AI 总结。

## 仓库结构(单仓库 · trendradar 是根目录下的包)

```
/workspace                        # 仓库根(Dockerfile 的 build context)
├── trendradar/                   # 上游核心包(抓取/筛选/渲染/通知)
├── config/                       # 平台清单与提示词配置
├── mcp_server/
├── pyproject.toml                # 上游打包入口(不能单独装 trendradar/ 目录)
└── newsradar/                    # 本应用
    ├── app/
    │   ├── main.py
    │   ├── config.py
    │   ├── db.py
    │   ├── deps.py
    │   ├── worker.py             # Arq worker:tick 扫描 + 流水线任务
    │   ├── api/                  # health/auth/subscriptions/channels/schedule/events/ingest
    │   ├── models/
    │   ├── services/             # event_cluster / report_planner / inbound_service 等
    │   └── adapters/             # config_provider / pipeline_runner / content_extractor 等
    ├── alembic/versions/         # 0001 ~ 0007(HEAD = 0007_inbound_news)
    ├── docker-compose.yml
    ├── Dockerfile
    ├── pyproject.toml
    ├── alembic.ini
    └── .env.example
```

## 快速启动(Docker)

> 所有命令在 `/workspace` 目录下执行,因为 docker-compose 的 build context 是 `/workspace`,
> 这样 Dockerfile 能同时 `COPY trendradar/` 与 `COPY newsradar/`。

### 1. 准备 .env

```sh
cd /workspace/newsradar
cp .env.example .env
# 按需修改 SECRET_KEY / CREDENTIAL_ENCRYPTION_KEY / AI_API_KEY
```

### 2. 拉起 api + worker + db + redis

```sh
cd /workspace
docker compose -f newsradar/docker-compose.yml up --build
```

启动后:
- API:`http://localhost:8000`
- OpenAPI:`http://localhost:8000/docs`
- 健康检查:`http://localhost:8000/health/ready`
- worker 日志出现「worker 就绪」即代表每分钟调度扫描已启动

### 3. 验证适配层

```sh
docker compose -f newsradar/docker-compose.yml exec api \
  python -c "from app.adapters.pipeline_runner import run_pipeline_once_for_test; print(run_pipeline_once_for_test())"
```

预期输出:`{"ok": true, "config_keys": [...], "ctx_class": "AppContext", "user_email": "test@local"}`,
证明 trendradar 核心已成功 import 且 config dict 结构正确。

## 功能概览(已实现)

- 用户/认证、订阅(平台/RSS/关键词)、投递渠道 CRUD
- Arq worker + per-user 调度(按 cron 与时区到点触发)
- 正文级 AI 深度总结(带正文抓取质量闸门与缓存)
- 事件聚合:多平台同一事件合并为一条,按独立来源数计算热度
- 报告编排:组内按热度排序,限制单来源与单分组条数
- 外部推送(扩信源):令牌鉴权 + 去重入库 + 每分钟限流
- 多渠道投递(飞书/邮箱/Webhook 等)与投递记录

## 前端 · Web 控制台(frontend/)

React + TypeScript + Vite 的单页应用,覆盖:登录/注册、订阅管理、调度与 AI 设置、投递渠道、事件聚合、外部推送、AI 用量。

### 开发模式(热更新)

```sh
cd frontend
npm install
npm run dev        # http://localhost:5173,/api 与 /health 自动代理到 8000
```

先另开一个终端把后端跑起来(见「快速启动」或本地 venv 方式)。

### 生产模式(由 FastAPI 托管)

```sh
cd frontend && npm run build          # 产物输出到 frontend/dist
```

`app/main.py` 检测到 `frontend/dist` 存在时,会:

- 挂载 `/assets` 静态资源;
- 对非 API 路径(如 `/subscriptions`)做 SPA 回退,返回 `index.html`(前端刷新不 404)。

此时访问 `http://localhost:8000/` 即是控制台,`/docs` 仍是 API 文档。

### 本地免 Docker 运行(venv + SQLite)

```sh
cd newsradar
python -m venv .venv
.venv/bin/pip install -e ..            # 本地 trendradar(path 依赖)
.venv/bin/pip install -e ".[dev]"      # 应用 + 依赖 + 测试
cp .env.example .env                   # 改 DATABASE_URL 为 sqlite+aiosqlite:///./local.db
.venv/bin/pytest -q                    # 跑适配层测试
.venv/bin/uvicorn app.main:app --port 8000
```

## 部署 · 宝塔 Linux 面板 + Docker

> 本章针对**宝塔(BT)Linux 面板**环境。核心思路:代码与 Docker 都在服务器上,
> 通过宝塔的「终端/SSH」执行 `docker compose`,再在宝塔「网站」里做反向代理与域名绑定。

### 1. 目录结构(单仓库)

Dockerfile 的 `build context` 是 `..`(仓库根目录),根目录下同时有 `trendradar/`、
`config/`、`mcp_server/`、`pyproject.toml` 与 `newsradar/`。在宝塔建议放:

```
/www/wwwroot/newsradar-project/     # 仓库根
├── trendradar/     # 上游核心包
├── config/         # 平台清单与提示词配置
├── mcp_server/
├── pyproject.toml  # 上游打包入口
└── newsradar/      # 本应用
```

### 2. 上传代码

- 宝塔「文件」→ 进入 `/www/wwwroot/`
- 把整个仓库克隆为 `newsradar-project`(newsradar 已包含在仓库内)
  ```sh
  cd /www/wwwroot
  git clone <仓库地址> newsradar-project
  cd newsradar-project && ls   # 应看到 trendradar/ config/ mcp_server/ pyproject.toml newsradar/
  ```

### 3. 准备 .env

```sh
cd /www/wwwroot/newsradar-project/newsradar
cp .env.example .env
```

生产环境务必修改并强随机生成密钥:

```sh
# 生成强密钥
openssl rand -base64 48   # 用于 SECRET_KEY
openssl rand -base64 48   # 用于 CREDENTIAL_ENCRYPTION_KEY
```

编辑 `.env`:

```ini
APP_ENV=prod
DEBUG=false
SECRET_KEY=<上面生成的值1>
CREDENTIAL_ENCRYPTION_KEY=<上面生成的值2>
# 换掉数据库密码(并同步到 docker-compose.yml 的 postgres 环境)
DATABASE_URL=postgresql+psycopg://newsradar:<强密码>@db:5432/newsradar
```

可选调优(不写则用默认值):

```ini
# 外部推送:每人每分钟最多推送次数
INGEST_RATE_LIMIT_PER_MINUTE=30
# 报告编排:同一来源在单个分组里最多保留几条
REPORT_MAX_PER_SOURCE=2
# 报告编排:单个分组最多保留几条
REPORT_MAX_ITEMS_PER_GROUP=15
```

> 注意:compose 的 `environment` 会覆盖 `.env` 的同名项——仓库里 `api`/`worker` 的
> `DATABASE_URL` 与 `db` 的 `POSTGRES_PASSWORD` 当前写死为 `newsradar`,生产改密码需
> 三处同步改,只改 `.env` 不生效。`@host` 在容器内必须是 `db`,不是 `localhost`(Compose 服务名)。
> `CREDENTIAL_ENCRYPTION_KEY` 一旦启用不要变,否则已存凭证无法解密。

### 4. 构建并启动(docker 服务全量)

宝塔面板左上角「终端」或 SSH 进入,在**父目录**执行:

```sh
cd /www/wwwroot/newsradar-project
docker compose -f newsradar/docker-compose.yml up --build -d
```

- `-d` 后台运行;第一次会构建镜像,耗时较长。
- 构建默认使用国内镜像源(pip/apt 阿里云、npm npmmirror);海外部署可用 `--build-arg` 覆盖,见 Dockerfile 头部注释。
- 共 4 个容器:db → redis → api(api 命令自动执行 `alembic upgrade head`,HEAD 为 `0007_inbound_news`),worker 随后启动负责每分钟调度。

检查状态与日志:

```sh
docker compose -f newsradar/docker-compose.yml ps
docker compose -f newsradar/docker-compose.yml logs -f api
docker compose -f newsradar/docker-compose.yml logs -f worker   # 出现「worker 就绪」即调度已启动
```

验证接口(服务器本机):

```sh
curl http://localhost:8000/health/ready
# 期望 {"status":"ok","checks":{"db":"ok","redis":"ok"}}
```

### 5. 宝塔「网站」反向代理 + 域名绑定

1. 宝塔「网站」→「添加站点」,填你的域名(如 `news.example.com`),PHP 版选「纯静态」。
2. 进入该站点 →「反向代理」→「添加反向代理」:
   - 代理名称:`newsradar-api`
   - 目标 URL:`http://127.0.0.1:8000`
   - 发送域名:保持 `$host`
3. 到「SSL」→ 申请 Let's Encrypt 证书,并开启「强制 HTTPS」。

> 可选:若用宝塔「Docker 管理器」插件,可视化管理容器/镜像/网络,但推荐直接用
> 终端 `docker compose`,配置文件更清晰、可追溯。

### 6. 常用运维命令(在父目录执行)

```sh
# 重启 API(改代码后)
docker compose -f newsradar/docker-compose.yml restart api

# 查看所有服务日志
docker compose -f newsradar/docker-compose.yml logs --tail=100 -f

# 手动跑数据库迁移(通常 api 启动已自动执行)
docker compose -f newsradar/docker-compose.yml exec api alembic upgrade head

# 备份数据库
docker compose -f newsradar/docker-compose.yml exec db \
  pg_dump -U newsradar newsradar > backup_$(date +%F).sql

# 升级:先拉代码再重建
cd /www/wwwroot/newsradar-project
git pull
docker compose -f newsradar/docker-compose.yml up --build -d
```

### 7. 常见问题

| 现象 | 原因 / 解法 |
|---|---|
| 端口被占 | 把 docker-compose.yml 的 `8000:8000` 改成 `8001:8000` 之类 |
| `/health/ready` 显示 db/redis fail | 检查 db/redis 容器是否启动:`docker compose ps` |
| 反代 502 | 反代目标写错端口,或 api 容器未起来;先本机 `curl localhost:8000` 排障 |
| 变更密钥后旧渠道失效 | `CREDENTIAL_ENCRYPTION_KEY` 变了导致凭证无法解密;该值须持久、稳定 |
| 构建卡在 pip/npm 下载、报 `ReadTimeoutError` | 已默认国内镜像,重试构建;仍失败用 `--build-arg PIP_INDEX_URL=...` 换源 |
| 容器反复重启,日志报 `No module named 'alembic.config'` | 镜像 `PYTHONPATH` 遮蔽了 alembic 包,已修复;重新构建镜像 |
| 外部推送返回 401 | 令牌缺失/写错/已轮换;到「外部推送」页重新生成 |
| 外部推送返回 429 | 超过每分钟次数上限;降低频率或调大 `INGEST_RATE_LIMIT_PER_MINUTE` |
| 推送成功但报告里没有 | 条目仍是 `pending`:未到下一次定时流水线,或未启用调度;投递失败也会保留 |
| 报告条目变少 | 事件聚合去重 + 报告编排上限(同来源 2 条、单组 15 条),属预期行为 |

更完整的部署步骤、上线检查清单与排障手册见 [deploy-guide-bt-panel.md](../deploy-guide-bt-panel.md)。

## 技术栈

FastAPI · SQLAlchemy 2.0 · Alembic · PostgreSQL 16 · Redis 7 · Arq · pydantic-settings ·
trendradar(core,以 path 依赖引入)
