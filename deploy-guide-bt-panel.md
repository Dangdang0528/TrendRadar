# NewsRadar 宝塔面板部署攻略

> 面向 **宝塔 Linux 面板（BT Panel）** 的生产部署手册。
> 结论先行，步骤可复制执行；末尾回答「部署后能否自动采集并自动推送」。

---

## 0. 先看结论

| 问题 | 结论 |
|---|---|
| 能不能部署到宝塔？ | 可以。推荐 **Docker Compose** 方式；也可以原生部署（Python 项目管理器）。 |
| 部署后能不能**自动采集**新闻？ | ✅ **能**。`worker` 容器每分钟按 `cron_expr` 扫描，到点自动抓取。 |
| 部署后能不能**按用户设置自动推送**？ | ✅ **能**。按用户时区换算触发时间，到点走「抓取 → 并入外部推送 → 事件聚合 → AI 总结 → 渲染 → 多渠道投递」。 |
| 部署后能用什么？ | ✅ 自动/手动抓取、正文抽取、AI 深度总结、事件聚合、外部推送（扩信源）、渠道管理、真实投递测试、投递记录（含触发来源）。 |
| 外部系统怎么接入？ | ✅ `POST /api/v1/ingest/news`（请求头 `X-Ingest-Token`）。令牌在控制台「外部推送」页生成；条目在下一次定时流水线并入报告。 |
| 推送有频率限制吗？ | ✅ 默认每人 30 次/分，超限返回 `429 + Retry-After`；可通过 `INGEST_RATE_LIMIT_PER_MINUTE` 调整。 |
| 自动推送靠什么实现？ | Arq worker + `tick` 扫描循环（见 §7）；Redis 提供队列、去重与 per-user 互斥锁。 |

> 一句话：**部署后即可自动跑**。`docker compose up` 会同时拉起 api / worker / db / redis 四个容器。

---

## 1. 部署前检查项（本仓库已全部修复，勿回退）

排查中发现 **5 个**会导致部署失败的阻断项，仓库里已修好。如果你部署的是旧版本或其它分支，按此对照处理。

### 1.1 依赖版本解析失败（构建必挂）

已修复：`psycopg[binary]` 由不存在的 `3.2.9` 改为 `3.2.13`，并显式钉住 `starlette==0.48.0` 与 `sse-starlette==3.0.2`。

| 原值 | 问题 |
|---|---|
| `psycopg[binary]==3.2.9` | PyPI 不存在该版本（最低 3.2.10），`pip install` 直接报 `No matching distribution found` |
| 未钉 `starlette` / `sse-starlette` | `fastapi 0.118` 要求 `starlette<0.49`，上游 `mcp` 默认拉 `sse-starlette 3.4.x`（要求 `starlette>=0.49.1`），二者互斥 |

### 1.2 镜像里没有前端产物（页面 404）

已修复：`Dockerfile` 增加 `node:20-slim` 构建阶段，并把 `dist` 复制进运行镜像。

否则 `app/main.py` 检测不到 `frontend/dist`，只挂 API 不挂 SPA，访问 `/` 会返回一段 JSON 提示。

### 1.3 生产启动带 `--reload`

已修复：`Dockerfile` 的 `CMD` 与 `docker-compose.yml` 的 `command` 均改为 `--workers 1`。

### 1.4 `docker-compose.yml` 不是合法 YAML（解析即失败）

已修复：原文件以 Python 风格的 `"""..."""` 文档字符串开头，`docker compose` 解析时报
`yaml: line 2: could not find expected ':'`，**连容器都起不来**。已改为 `#` 注释。

### 1.5 `.dockerignore` 与 `Dockerfile` 冲突

已修复，两处：

| 问题 | 后果 |
|---|---|
| `.dockerignore` 里有 `version`，而 Dockerfile 要 `COPY version` | 源文件被忽略，构建报 `not found` |
| 未排除 `.venv/`、`node_modules/` | 构建上下文约 **530 MB**（本机实测 `.venv` 457 MB + `node_modules` 72 MB），构建极慢；且宿主 `node_modules` 会覆盖容器内刚装好的依赖，可能架构不匹配 |

---

## 2. 服务器与环境准备

| 项 | 要求 | 宝塔位置 |
|---|---|---|
| 系统 | CentOS 7+ / Ubuntu 20.04+ / Debian 11+ | — |
| Docker | 24+ 与 Compose v2 | 软件商店 → Docker管理器 |
| 端口 | 80 / 443 对外；8000 **不对公网开放** | 安全 → 放行规则 |
| 域名 | 已解析到服务器 IP | 网站 → 添加站点 |
| 内存 | ≥ 2 GB（构建镜像时 litellm/boto3 较重，1 GB 容易 OOM） | — |

安装 Docker（若软件商店版本过旧）：

```sh
curl -fsSL https://get.docker.com | sh
systemctl enable --now docker
docker compose version
```

---

## 3. 目录结构（关键）

`Dockerfile` 的 `build context` 是 `..`，所以 **`trendradar/` 与 `newsradar/` 必须同级**：

```
/www/wwwroot/newsradar-project/
├── trendradar/        # 上游核心（抓取/筛选/渲染/通知）
├── config/            # 平台清单与提示词配置
├── mcp_server/
├── pyproject.toml
└── newsradar/         # 本应用
    ├── Dockerfile
    ├── docker-compose.yml
    ├── app/
    └── .env
```

```sh
cd /www/wwwroot
# 整个仓库克隆到 newsradar-project（仓库根目录就是 Dockerfile 的 build context）
git clone <仓库地址> newsradar-project
cd newsradar-project
# 克隆完应能看到与下面树状图一致的结构
ls
```

---

## 4. 配置 .env

```sh
cd /www/wwwroot/newsradar-project/newsradar
cp .env.example .env
chmod 600 .env
```

生成两个必须强随机的密钥：

```sh
openssl rand -base64 48
python3 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())" 2>/dev/null \
  || docker run --rm python:3.12-slim sh -c 'pip -q install cryptography && python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"'
```

`.env` 生产必改项：

```ini
APP_ENV=prod
DEBUG=false
SECRET_KEY=<openssl 生成值>
CREDENTIAL_ENCRYPTION_KEY=<Fernet key,必须是 32 字节 base64>
DATABASE_URL=postgresql+psycopg://newsradar:<强密码>@db:5432/newsradar
TRENDRADAR_WORK_DIR=/app/vendor
APP_BASE_URL=https://news.example.com
```

可选调优（不写则使用默认值，推荐显式写上便于日后排查）：

```ini
# 外部推送限流：每人每分钟最多推送次数
INGEST_RATE_LIMIT_PER_MINUTE=30
# 报告编排：同一来源在单个分组里最多保留几条
REPORT_MAX_PER_SOURCE=2
# 报告编排：单个分组最多保留几条
REPORT_MAX_ITEMS_PER_GROUP=15
```

四个易踩的坑：

| 坑 | 说明 |
|---|---|
| `docker-compose.yml` 覆盖 `.env` 的 `DATABASE_URL` | compose 的 `environment` 优先级高于 `env_file`，仓库里写死了 `newsradar:newsradar`。生产改数据库密码时，要同时改 api/worker 的 `DATABASE_URL` 与 db 服务的 `POSTGRES_PASSWORD`，否则只改 `.env` 不生效。 |
| `APP_ENV=prod` 但密钥没换 | 服务会**拒绝启动**并报「禁止使用默认密钥」。这是有意的保护（`app/config.py` 的 `model_validator`），不是 bug。 |
| `CREDENTIAL_ENCRYPTION_KEY` 必须是合法 Fernet key | 随便填字符串会启动失败；旧版本会静默派生，现已改为 fail-fast。 |
| 该 key 一经启用**不可更换** | 更换后所有已存渠道凭证解不开（表现为「凭证不完整」）。**务必先备份该值**。 |

---

## 5. 方案 A：Docker Compose 部署（推荐）

### 5.1 启动

在**父目录**执行：

```sh
cd /www/wwwroot/newsradar-project
docker compose -f newsradar/docker-compose.yml up --build -d
```

启动顺序由 `depends_on` 保证：db（healthy）→ redis → api。api 启动命令会自动执行 `alembic upgrade head`。

> 构建已默认使用国内镜像（apt/pip 走阿里云，npm 走 npmmirror），无需额外配置。
> 若在海外或镜像不可用，可在命令末尾覆盖：
> `--build-arg PIP_INDEX_URL=https://pypi.org/simple --build-arg PIP_TRUSTED_HOST=pypi.org --build-arg NPM_REGISTRY=https://registry.npmjs.org --build-arg APT_MIRROR=deb.debian.org`。

### 5.2 校验

```sh
docker compose -f newsradar/docker-compose.yml ps
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/health/ready   # db/redis 均为 ok
curl -sI http://127.0.0.1:8000/ | head -1    # 200 且 content-type: text/html(SPA 已挂载)
```

> 若最后一条返回 `application/json`，说明前端产物没进镜像 → 回到 §1.2。

### 5.3 数据持久化（重要，别漏）

抓取结果写在 `TRENDRADAR_WORK_DIR/output/news/*.db`。容器内路径是 `/app/vendor/output`，**必须挂卷**，否则每次重建镜像历史数据全丢。

在 `docker-compose.yml` 的 `api` 服务下加：

```yaml
    volumes:
      - newsradar_output:/app/vendor/output
```

并在文件末尾的 `volumes:` 里声明：

```yaml
volumes:
  newsradar_output:
```

### 5.4 四个容器各做什么

| 容器 | 作用 |
|---|---|
| `api` | FastAPI + 前端 SPA，启动前自动 `alembic upgrade head` |
| `worker` | Arq worker，每分钟扫描调度；到点执行「抓取 → 外部推送并入 → 事件聚合 → AI → 投递」 |
| `db` | PostgreSQL 16，存用户/订阅/渠道/调度/投递记录 |
| `redis` | 任务队列、`job_id` 去重、per-user 互斥锁 |

`api` 与 `worker` 共用一个镜像（`newsradar:dev`），只是入口不同。

---

## 6. 方案 B：原生部署（不用 Docker）

适合已有宝塔 PHP/Python 环境、希望少一层容器的场景。

### 6.1 安装运行时

宝塔「软件商店」安装：

- **Python 项目管理器** → 安装 Python **3.12**（3.13 亦可；**不要用 3.14**，`pydantic 2.11.7` 没有 3.14 轮子，会要求本地编译 Rust）
- **PostgreSQL 管理器** → 安装 PG 16，建库 `newsradar` 与同名用户
- **Redis** → 安装并设密码
- **Node.js 版本管理器** → 安装 Node 20（用于构建前端）

### 6.2 装 Python 依赖

```sh
cd /www/wwwroot/newsradar-project
python3.12 -m venv venv
source venv/bin/activate

# 先装上游:仓库根目录的 pyproject.toml(trendradar 是其中的包目录,不能单独装)
pip install -U pip
pip install -e .

# 再装本应用:注意版本必须钉住,原因见 §1.1
pip install \
  "psycopg[binary]==3.2.13" "sse-starlette==3.0.2" "starlette==0.48.0" \
  "fastapi==0.118.0" "uvicorn[standard]==0.37.0" \
  "sqlalchemy==2.0.41" "alembic==1.16.1" \
  "pydantic==2.11.7" "pydantic-settings==2.10.1" "email-validator==2.3.0" \
  "python-jose[cryptography]==3.5.0" "passlib[bcrypt]==1.7.4" "bcrypt==4.0.1" \
  "cryptography==43.0.3" "trafilatura==2.0.0" "arq==0.26.1" "redis==5.2.1" \
  "croniter==6.0.0" \
  "aiosmtplib>=2.0"

cd newsradar
pip install -e . --no-deps      # 只装本包,依赖已在上一步钉好
```

### 6.3 构建前端

```sh
cd /www/wwwroot/newsradar-project/newsradar/frontend
npm ci --no-audit --no-fund
npm run build          # 产出 dist/,缺它页面就是 404
```

### 6.4 迁移与启动

```sh
cd /www/wwwroot/newsradar-project/newsradar
source ../venv/bin/activate
alembic upgrade head

uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

守护进程：宝塔「Python 项目管理器」→ 添加项目，启动命令填上面的 `uvicorn ...`，或直接用 `supervisorctl` 托管。

### 6.5 Nginx 反向代理

宝塔「网站」→ 添加站点（纯静态）→「反向代理」：

| 项 | 值 |
|---|---|
| 代理名称 | newsradar-api |
| 目标 URL | `http://127.0.0.1:8000` |
| 发送域名 | `$host` |

在同一站点的「配置文件」里补两行（AI 总结可能耗时较长）：

```nginx
proxy_read_timeout 300s;
proxy_send_timeout 300s;
```

然后「SSL」→ Let's Encrypt → 开启「强制 HTTPS」。

---

## 7. 自动采集与自动推送

### 7.1 结论：能，由 `worker` 容器负责

| 检查项 | 结果 |
|---|---|
| `app/worker.py` | ✅ Arq `WorkerSettings`，注册 `tick` + `run_user_pipeline` |
| worker 容器做什么 | ✅ `arq app.worker.WorkerSettings`，已去掉 `profiles`，`docker compose up` 即随起 |
| `cron_expr` 谁读 | ✅ `tick` 每分钟扫描，按用户时区换算到期时间 |
| `next_run_at` 谁写 | ✅ 保存调度时预计算；`tick` 执行后推进到下一次 |
| `enabled` 谁读 | ✅ 关闭后 `next_run_at` 置空，worker 不再处理该用户 |
| Redis 用在哪 | ✅ 任务队列 + 按 `job_id` 去重 + per-user 互斥锁 |

### 7.2 运行机制

```
每分钟 ──► tick(扫描 user_schedules.enabled=true 且 next_run_at <= now)
              ├─ 未到期        → 跳过
              ├─ 到点在窗口内   → enqueue_job(run_user_pipeline, job_id=run:{uid}:{到点时间})
              │                   └─► 抓取 → 并入外部推送 → 事件聚合 → AI 深度总结 → 渲染 → 多渠道投递
              └─ 上次是空的     → 只补算 next_run_at(不立刻打扰)
            └─ 同批提交:把 next_run_at 推进到下一次
```

三个保证幂等的设计：

| 机制 | 作用 |
|---|---|
| `job_id = run:{uid}:{到点时间}` | 同一次到点重复扫描只入队一次（arq 按 job_id 去重） |
| `next_run_at` 与入队同批提交 | 正常路径下不会重复；提交失败也只会被 job_id 拦下 |
| Redis `SET NX` per-user 锁 | 上一个用户的抓取还没跑完时不会再叠一个 |

**补跑窗口**（`SCHEDULE_CATCHUP_SECONDS`，默认 3600 秒）：worker 重启时 `run_at_startup=True` 会立刻扫一次；错过时间在窗口内就补跑一次，超出则放弃本次只推下次——避免停机一整天后一上线就把用户集中轰炸。

**不重试**（`ARQ_MAX_TRIES` 默认 1）：投递不幂等，重试会让用户收到重复报告。投递阶段异常被收敛进结果并写日志，单渠道失败会写进 `notification_logs`。

### 7.3 部署与自检

`docker compose up -d --build` 后应有 4 个容器，其中 `newsradar-worker` 日志应出现：

```
worker 就绪:队列=redis://redis:6379/0 并发=4 补跑窗口=3600s
```

常用排查命令（在宝塔终端执行）：

```sh
docker compose -f newsradar/docker-compose.yml logs -f worker       # 看调度日志
docker compose -f newsradar/docker-compose.yml ps                   # 4 个容器都应 Up
docker exec -it newsradar-redis redis-cli keys 'arq:*'              # 队列里有任务说明 tick 生效
```

前端「调度」页的「下一次运行」不再是「待调度器计算」，而是真实时间；「投递记录」页会出现 `trigger=schedule` 的记录，与手工测试（`trigger=test`）区分开。

> 注意：worker 与 api 必须共用同一个 `newsradar_output` 卷、并都设置 `TRENDRADAR_WORK_DIR=/app/vendor`。本仓库 compose 已配好，若自行改过请核对——否则 worker 抓的数据 api 读不到。

### 7.4 不要再叠一层「宝塔计划任务」

`worker` 自己就是调度器（内含每分钟的 cron），**不需要**在宝塔「计划任务」里再定时调接口。若两边都配，同一时间段会被触发两次；虽然有 `job_id` 去重与 per-user 锁兜底，但没必要引入这种不确定性。

---

## 8. 事件聚合与外部推送（新增能力）

### 8.1 事件聚合：同一事件只推一条

同一件事会被微博/百度/头条等多个平台重复收录，流水线在投递前先聚合：

- 多平台报道合并为一条代表条目，报告标题追加「（N家媒体报道）」
- 热度 = 独立来源数按 24 小时半衰期衰减（同一来源只计一次）
- 判定是确定性的（标题归一化 + 相似度 + 数字/否定词冲突否决），不调用模型、零额外成本
- 控制台「事件聚合」页可看「原始条目 / 聚合后事件 / 多来源事件」统计，按「最少来源数」筛选、按热度排序、展开各媒体报道

聚合之后还有一层**报告编排**，用于控制篇幅与来源配比：

| 规则 | 默认值 | 配置项 |
|---|---|---|
| 同一来源在单个分组内最多几条 | 2 | `REPORT_MAX_PER_SOURCE` |
| 单个分组最多几条 | 15 | `REPORT_MAX_ITEMS_PER_GROUP` |

> 所以报告条目数少于抓取条数是**预期行为**（去重 + 编排），不是抓取失败。

### 8.2 外部推送（扩信源）

内置平台与 RSS 之外，自建爬虫、自动化工具等长尾来源可以通过 HTTP 把新闻推进来，进入同一个聚合与投递流程。

**第一步：在控制台生成令牌**

「外部推送」页 →「生成令牌」。明文只显示一次（服务端只存 SHA-256），**重新生成会立即作废旧令牌**。

**第二步：调用推送接口**

接口与网页同域，经 Nginx 走 HTTPS，无需额外开放端口：

```sh
curl -X POST https://news.example.com/api/v1/ingest/news \
  -H "X-Ingest-Token: nr_xxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{
        "items": [
          {
            "title": "某地发布寒潮预警",
            "url": "https://example.com/news/a",
            "source": "我的爬虫",
            "summary": "可选摘要",
            "published_at": "2026-12-13T09:00:00+08:00"
          }
        ]
      }'
```

返回：`{"accepted":1,"duplicates":0}`。

| 约束 | 说明 |
|---|---|
| 单次条数 | 最多 50 条，超出返回 422 |
| 去重 | 按「归一化标题 + URL」判重，重复条目计入 `duplicates`，不重复入库 |
| 限流 | 每人每分钟最多 `INGEST_RATE_LIMIT_PER_MINUTE`（默认 30）次，超限 `429` + `Retry-After` |
| 鉴权 | `X-Ingest-Token` 无效/已轮换/缺失均返回 `401` |

**第三步：等待下一次定时流水线并入报告**

- 条目先以 `pending` 入库，下一次 worker 定时触发的流水线把它并入「外部推送」分组，参与事件聚合、AI 总结与投递
- 投递成功后置为 `consumed`；投递失败则保持 `pending`，留给下一次
- ⚠️ 控制台「立即抓取」只跑抓取，**不消费**推送条目；没有启用调度的话，条目会一直停在 `pending`
- 「外部推送」页可查看最近条目、来源与 `pending/consumed` 状态

---

## 9. 上线检查清单

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | 镜像构建 | `docker compose build` 无报错 |
| 2 | 迁移 | `alembic current` 显示 `0007_inbound_news`（HEAD） |
| 3 | 健康 | `/health/ready` 的 db/redis 均 ok |
| 4 | 首页 | `/` 返回 `text/html`（不是 JSON 提示） |
| 5 | 注册登录 | 能注册并登录，JWT 正常 |
| 6 | 平台清单 | 「订阅」页显示 11 个平台及其最近更新时间 |
| 7 | 抓取 | 点「立即抓取」30–60 秒内出结果，条数 > 0 |
| 8 | 渠道 | 建渠道 → 点「测试」→ 真实渠道收到**当前榜单**（非测试文案） |
| 9 | 记录 | 「投递记录」页能看到 status/items/detail，且能区分 `schedule` / `test` |
| 10 | 自动调度 | worker 日志出现「worker 就绪」；「调度」页「下一次运行」显示为具体时间（非「待调度器计算」） |
| 11 | 自动推送 | 把 cron 改成 2 分钟后 → 等待 → 投递记录里出现 `trigger=schedule`，且渠道真实收到 |
| 12 | 安全 | `DEBUG=false`；`/api/v1/debug/*` 返回 404；CORS 已收敛为自有域名 |
| 13 | 持久化 | 重启容器后 `output/news/` 数据仍在 |
| 14 | 备份 | 有 PG 定时备份 + `.env` 的 `CREDENTIAL_ENCRYPTION_KEY` 异地留存 |
| 15 | 事件聚合 | 「事件聚合」页显示三张统计卡与事件列表；多来源事件可展开 N 家媒体 |
| 16 | 外部推送 | 控制台生成令牌 → 按 §8.2 curl 推送返回 `accepted ≥ 1` → 页面显示 `pending` → 下一次调度投递后变 `consumed` |
| 17 | 推送限流 | 连续超量推送返回 `429` 且带 `Retry-After`（可临时调小 `INGEST_RATE_LIMIT_PER_MINUTE` 验证后改回） |

---

## 10. 运维手册

```sh
cd /www/wwwroot/newsradar-project
C="docker compose -f newsradar/docker-compose.yml"

$C ps                          # 状态
$C logs -f --tail=100 api      # 日志
$C restart api                 # 重启
$C exec api alembic upgrade head   # 手动迁移

# 数据库备份(建议宝塔计划任务每天跑)
$C exec -T db pg_dump -U newsradar newsradar | gzip > /www/backup/nr_$(date +%F).sql.gz

# 升级
cd /www/wwwroot/newsradar-project
git pull
$C up --build -d
```

**回滚**：镜像保留上一版 tag（如 `newsradar:20261211`），`docker compose.yml` 里改 `image:` 后 `up -d`；数据库回滚用 `alembic downgrade -1`。

---

## 11. 常见故障对照表

| 现象 | 原因 | 处理 |
|---|---|---|
| 构建报 `No matching distribution found for psycopg-binary==3.2.9` | PyPI 无此版本 | 见 §1.1 |
| 构建卡在 pip/npm 下载、报 `ReadTimeoutError`（可能几十分钟后失败） | 服务器访问官方源不稳定 | 已默认国内镜像，重试构建即可；仍失败换源：`docker compose ... build --no-cache api --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple --build-arg PIP_TRUSTED_HOST=pypi.tuna.tsinghua.edu.cn` |
| 容器反复重启，日志报 `No module named 'alembic.config'` | 镜像的 `PYTHONPATH` 含 `/app/newsradar`，该目录下 `alembic/` 迁移目录遮蔽了 alembic 包 | 已修复（`PYTHONPATH=/app/vendor`）；重新构建镜像即可，无需改 `.env` |
| 构建报 `starlette` 版本冲突 | fastapi 与 mcp 约束互斥 | 见 §1.1 钉版本 |
| 首页返回一段 JSON `{"hint": ...}` | 镜像缺 `frontend/dist` | 见 §1.2 |
| 启动即退出，日志提示「禁止使用默认密钥」 | `APP_ENV=prod` 但未换密钥 | 换 `SECRET_KEY` 与 `CREDENTIAL_ENCRYPTION_KEY` |
| 渠道测试提示「凭证不完整」 | 换过 `CREDENTIAL_ENCRYPTION_KEY`，旧密文解不开 | 换回原 key，或重建渠道 |
| 渠道测试提示「暂无已抓取的热榜数据」 | 当天还没抓过 | 先去「订阅」页点「立即抓取」 |
| 反代 502 | api 没起来或端口不对 | 本机 `curl 127.0.0.1:8000/health` 排障 |
| 用 IP 访问 403，用 localhost 正常 | 服务器/本机设了 `HTTP_PROXY` 且 `NO_PROXY` 不含该 IP | 给该地址加代理例外，或直连内网端口 |
| 重启后历史抓取数据消失 | 未挂载 `/app/vendor/output` | 见 §5.3 |
| 定时任务不生效 | worker 没起 / cron 未保存 / 超出补跑窗口 | 看 `logs -f worker` 是否有「调度扫描」输出；核对「调度」页 `next_run_at` |
| 自动推送把同一份报告发了两次 | 宝塔计划任务与 worker 重复触发 | 只保留 worker，见 §7.4 |
| worker 抓到了数据但 api 看不到 | 两个容器没共用 `newsradar_output` 卷 | 见 §5.3 与 §7.3 |
| 推送接口返回 401 | 令牌缺失/写错/已轮换 | 「外部推送」页确认前缀，重新生成后用新令牌 |
| 推送接口返回 429 | 超过每分钟推送次数上限 | 降低推送频率，或调大 `INGEST_RATE_LIMIT_PER_MINUTE` |
| 推送返回 `accepted` 但报告里没有 | 条目仍是 `pending`：未到下一次定时流水线，或未启用调度；投递失败也会保留 `pending` | 看「外部推送」页状态与 `logs -f worker`，见 §8.2 |
| 报告里同一来源只剩 2 条 / 条目变少 | 命中报告编排上限（同来源 2 条、单组 15 条），属预期行为 | 需要更多时调 `REPORT_MAX_PER_SOURCE` / `REPORT_MAX_ITEMS_PER_GROUP` |

---

## 12. 上线后的安全收尾（强烈建议）

以下问题已确认存在，部署前修掉成本很低：

| 优先级 | 问题 | 处理 |
|---|---|---|
| P0 | CORS 为 `allow_origins=["*"]` + `allow_credentials=True` | 改为环境变量白名单，且当前用 Bearer 头，可直接关掉 credentials |
| P0 | 登录接口无限流 | 加 IP+邮箱 维度限流（Redis 计数） |
| P1 | 渠道测试可被用来请求任意地址（SSRF） | 出站请求统一做私网/回环地址拦截 |
| P1 | JWT 无吊销机制，24h 有效 | 缩短有效期 + `jti` 黑名单 |
| P1 | `.env` 与数据库文件权限 | `chmod 600 .env`；不要把 `*.db` 提交进仓库 |
| P1 | 推送令牌等同「写入权限」，且限流为进程内计数 | 令牌泄露立即在控制台轮换；多副本部署时限流按实例计，必要时在 Nginx 层再加一层 `limit_req` |

---

## 附：本次修复的验证记录

| 检查 | 方式 | 结果 |
|---|---|---|
| 依赖可解析 | 全新 venv 按 Dockerfile 顺序：先 `pip install -e /workspace`（上游），再 `pip install -e newsradar` | 成功；pip 自动把 `starlette 1.3.1 → 0.48.0`、`sse-starlette 3.4.3 → 3.0.2` 降级 |
| 依赖组合可用 | 该 venv 内 import 应用 | starlette / sse-starlette / fastapi 均正常 |
| `docker-compose.yml` | YAML 解析 + 字段校验 | 通过；`api.command` 无 `--reload`，`volumes` 含 `newsradar_output` |
| Dockerfile COPY 源 | 逐个检查 12 个源路径 | 全部存在，且不再被 `.dockerignore` 排除 |
| 后端回归 | `pytest` | 138 passed（含调度/worker、事件聚合、外部推送、报告编排、推送限流用例） |
| 迁移到最新 | `alembic upgrade head` | 成功到 `0007_inbound_news`（新增外部推送两表） |
| 外部推送 | 真实 curl：正常推送 / 重复推送 / 超限推送 | `accepted`/`duplicates` 正确；限流临时调为 2 后第 3 次返回 `429` + `Retry-After: 60` |
| 报告编排 | 注入 6 条（微博 4 / 百度 2）跑流水线 | `before=6 after=4`，`dropped_per_source=2` |
| 运行态 | 重启后探活 | `/health` 200，`/` 返回 `text/html` |
| 调度 API | PUT 合法 cron / 非法 cron / 关闭 / 重开 | 合法→`next_run_at=2026-12-12T01:00:00Z`（= 次日 09:00 北京）；非法→422；关闭→`null`；重开→重算 |
| 自动推送全链路 | 真实 DB：置 `next_run_at` 过期 → `tick` → 执行任务 → 本地 Webhook 接收 | `due=1 queued=1`，job_id `run_user_pipeline:1:20261211T1315`；执行 45.1s；抓取 255 条；投递 `webhook=True`；记录 `trigger=schedule status=success items=11`，接收端收到真实报告正文 |
| 去重 | 同一触发时刻连续两次 `tick` | 第二次 `duplicate` 命中，未重复入队 |
| 补跑 | 把 `next_run_at` 设为 1 天前 | 判定 `skip`，只推进下次时间，不补跑 |

**未覆盖**：本机无 Docker 守护进程，**未实际执行 `docker build`**；本机也没有 Redis，队列层用与 arq 语义一致的入队桩验证（`job_id` 去重、`SET NX` 锁行为）。

**未覆盖 · 队列传输**：真正的 `arq` worker 进程未在本地拉起过，线上首次启动请按 §7.3 确认「worker 就绪」日志与 `arq:*` key。

---

## 附：CORS / 限流等上线前建议

见 §12，不阻塞部署，但建议同时处理。

---

## 附：与 README 现有章节的差异

README「部署 · 宝塔 Linux 面板 + Docker」整体思路正确，但缺少 §1 列出的 5 个阻断项，且未提 `output/` 需挂卷（否则重建镜像即丢历史抓取数据）。本攻略已补齐。

