# NewsRadar 宝塔面板部署攻略

> 面向 **宝塔 Linux 面板（BT Panel）** 的生产部署手册。
> 结论先行，步骤可复制执行；末尾回答「部署后能否自动采集并自动推送」。

---

## 0. 先看结论

| 问题 | 结论 |
|---|---|
| 能不能部署到宝塔？ | 可以。推荐 **Docker Compose** 方式；也可以原生部署（Python 项目管理器）。 |
| 部署后能不能**自动采集**新闻？ | ❌ **不能**。定时调度（worker）尚未实现，只有「手动点立即抓取」。 |
| 部署后能不能**按用户设置自动推送**？ | ❌ **不能**。`cron_expr` / `enabled` / `next_run_at` 三个字段没有任何代码读取。 |
| 部署后能用什么？ | ✅ 抓取（手动触发）、正文抽取、AI 深度总结、渠道管理、**单渠道真实投递测试**、投递记录。 |
| 想上线就有自动推送，需要先做什么？ | 补 Arq worker + cron 扫描循环（见 §7）。这是**功能缺口**，不是部署配置问题。 |

> 一句话：**部署解决「跑起来」，不解决「自动跑」**。这两件事要分开排期。

---

## 1. 部署前必须修掉的 3 个阻断项

按当前仓库代码，`docker build` 会**直接失败**；即使构建成功，页面也打不开。上线前务必先处理：

### 1.1 依赖版本解析失败（构建必挂）

`newsradar/pyproject.toml` 里 `psycopg[binary]==3.2.9` **在 PyPI 不存在**（最低 3.2.10），`pip install -e .` 会报 `No matching distribution found`。

```diff
- "psycopg[binary]==3.2.9",
+ "psycopg[binary]==3.2.13",
```

同时 `fastapi==0.118.0` 要求 `starlette<0.49`，而上游 `mcp` 会拉 `sse-starlette 3.4.x`（要求 `starlette>=0.49.1`），两者互斥。必须显式钉住：

```diff
+ "starlette==0.48.0",
+ "sse-starlette==3.0.2",
```

### 1.2 镜像里没有前端产物（页面 404）

`Dockerfile` 只 COPY 了 `app/`、`alembic/`、`pyproject.toml`，**没有 `frontend/dist`**。而 `app/main.py` 只有在检测到 `frontend/dist` 时才挂载 SPA，否则 `/` 返回一段 JSON 提示。

在 `Dockerfile` 里加多阶段构建：

```dockerfile
# 放在文件最前面
FROM node:20-slim AS web
WORKDIR /src
COPY newsradar/frontend/package.json newsradar/frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY newsradar/frontend/ ./
RUN npm run build

# 放到 newsradar 自身 COPY 之后
COPY --from=web /src/dist /app/newsradar/frontend/dist
```

### 1.3 生产启动带 `--reload`

`Dockerfile` 的 `CMD` 与 `docker-compose.yml` 的 `command` 都带 `--reload`。生产环境应去掉：

```diff
- uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
+ uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2
```

> 注：`--workers >1` 时，应用内有进程内状态（抓取锁/状态），多进程会各算各的。单用户压测没问题，但更稳妥的写法是先 `--workers 1` 配合外部多实例，或等 §7 的 worker 落地后再横向扩。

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
mkdir -p newsradar-project && cd newsradar-project
git clone <trendradar 仓库> trendradar
git clone <newsradar 仓库> newsradar
# 若 trendradar 是主仓库的子目录,按实际结构调整到同级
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

三个易踩的坑：

| 坑 | 说明 |
|---|---|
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

### 5.4 单进程说明

`worker` 服务当前命令是 `tail -f /dev/null`（空跑），且需要 `--profile worker` 才会启动。**不用启动它**，启动了也不干活。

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

# 先装上游(它是 path 依赖,必须先就位)
pip install -U pip
pip install -e ./trendradar

# 再装本应用:注意版本必须钉住,原因见 §1.1
pip install \
  "psycopg[binary]==3.2.13" "sse-starlette==3.0.2" "starlette==0.48.0" \
  "fastapi==0.118.0" "uvicorn[standard]==0.37.0" \
  "sqlalchemy==2.0.41" "alembic==1.16.1" \
  "pydantic==2.11.7" "pydantic-settings==2.10.1" "email-validator==2.3.0" \
  "python-jose[cryptography]==3.5.0" "passlib[bcrypt]==1.7.4" "bcrypt==4.0.1" \
  "cryptography==43.0.3" "trafilatura==2.0.0" "arq==0.26.1" "redis==5.2.1" \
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

## 7. 回答：部署后能自动采集与自动推送吗？

### 7.1 现状：不能

| 检查项 | 结果 |
|---|---|
| `arq` 是否被 import | ❌ 全项目零引用（仅在 pyproject 声明） |
| worker 容器做什么 | ❌ `tail -f /dev/null` 空跑 |
| `user_schedules.cron_expr` 谁读 | ❌ 无人读取，只做过「5 段」字符串校验 |
| `next_run_at` 谁写 | ❌ 从未写入 |
| `enabled` 谁读 | ❌ 无人读取 |
| Redis 用在哪 | 仅 `/health/ready` 探活 |

所以：**部署完成后，用户配的推送时间不会生效，也不会自动抓取**。所有采集/推送都必须人工点按钮。

### 7.2 要补什么（最小闭环）

1. `app/worker.py`：定义 Arq `WorkerSettings`，注册两个任务
   - `run_user_pipeline(user_id)`：调 `pipeline_runner.run_pipeline_for_user()`
   - `tick()`：每分钟扫 `user_schedules`，按 `cron_expr` 判断是否到期，命中则 `enqueue_job`，并回写 `next_run_at`
2. 把 `docker-compose.yml` 的 worker 命令改成 `arq app.worker.WorkerSettings`，去掉 `profiles`
3. 加一个启动时补跑的补偿逻辑（服务重启期间错过的时段）
4. 前端「调度」页增加「下次执行时间」的真实展示（现在恒为「待调度器计算」）

预估：`tick` 扫描 + 入队 + 回写是主体工作量，任务本身已有的 `run_pipeline_for_user` 可直接复用。

### 7.3 临时替代方案（不改代码，能先跑起来）

用**宝塔「计划任务」**定时调接口，按分钟粒度触发「抓取 + 投递」：

1. 先给后端加一个服务级令牌端点（现有 `/subscriptions/crawl` 需要用户 JWT，不适合外部调用）；
2. 宝塔 → 计划任务 → Shell 脚本，每分钟执行一次：

```sh
curl -s -X POST http://127.0.0.1:8000/internal/tick \
  -H "X-Internal-Token: $INTERNAL_TOKEN"
```

缺点：绕过了用户级 `cron_expr` 语义（只能全量统一跑），且需要新增端点。**只适合单人自用的过渡期**，不建议作为最终形态。

---

## 8. 上线检查清单

| # | 检查 | 通过标准 |
|---|---|---|
| 1 | 镜像构建 | `docker compose build` 无报错 |
| 2 | 迁移 | `alembic current` 显示 `0005_sqlite_pk_autoincrement`（HEAD） |
| 3 | 健康 | `/health/ready` 的 db/redis 均 ok |
| 4 | 首页 | `/` 返回 `text/html`（不是 JSON 提示） |
| 5 | 注册登录 | 能注册并登录，JWT 正常 |
| 6 | 平台清单 | 「订阅」页显示 11 个平台及其最近更新时间 |
| 7 | 抓取 | 点「立即抓取」30–60 秒内出结果，条数 > 0 |
| 8 | 渠道 | 建渠道 → 点「测试」→ 真实渠道收到**当前榜单**（非测试文案） |
| 9 | 记录 | 「投递记录」页能看到 status/items/detail |
| 10 | 安全 | `DEBUG=false`；`/api/v1/debug/*` 返回 404；CORS 已收敛为自有域名 |
| 11 | 持久化 | 重启容器后 `output/news/` 数据仍在 |
| 12 | 备份 | 有 PG 定时备份 + `.env` 的 `CREDENTIAL_ENCRYPTION_KEY` 异地留存 |

---

## 9. 运维手册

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
git -C trendradar pull && git -C newsradar pull
$C up --build -d
```

**回滚**：镜像保留上一版 tag（如 `newsradar:20261211`），`docker compose.yml` 里改 `image:` 后 `up -d`；数据库回滚用 `alembic downgrade -1`。

---

## 10. 常见故障对照表

| 现象 | 原因 | 处理 |
|---|---|---|
| 构建报 `No matching distribution found for psycopg-binary==3.2.9` | PyPI 无此版本 | 见 §1.1 |
| 构建报 `starlette` 版本冲突 | fastapi 与 mcp 约束互斥 | 见 §1.1 钉版本 |
| 首页返回一段 JSON `{"hint": ...}` | 镜像缺 `frontend/dist` | 见 §1.2 |
| 启动即退出，日志提示「禁止使用默认密钥」 | `APP_ENV=prod` 但未换密钥 | 换 `SECRET_KEY` 与 `CREDENTIAL_ENCRYPTION_KEY` |
| 渠道测试提示「凭证不完整」 | 换过 `CREDENTIAL_ENCRYPTION_KEY`，旧密文解不开 | 换回原 key，或重建渠道 |
| 渠道测试提示「暂无已抓取的热榜数据」 | 当天还没抓过 | 先去「订阅」页点「立即抓取」 |
| 反代 502 | api 没起来或端口不对 | 本机 `curl 127.0.0.1:8000/health` 排障 |
| 用 IP 访问 403，用 localhost 正常 | 服务器/本机设了 `HTTP_PROXY` 且 `NO_PROXY` 不含该 IP | 给该地址加代理例外，或直连内网端口 |
| 重启后历史抓取数据消失 | 未挂载 `/app/vendor/output` | 见 §5.3 |
| 定时任务不生效 | **功能未实现** | 见 §7 |

---

## 11. 上线后的安全收尾（强烈建议）

以下问题已确认存在，部署前修掉成本很低：

| 优先级 | 问题 | 处理 |
|---|---|---|
| P0 | CORS 为 `allow_origins=["*"]` + `allow_credentials=True` | 改为环境变量白名单，且当前用 Bearer 头，可直接关掉 credentials |
| P0 | 登录接口无限流 | 加 IP+邮箱 维度限流（Redis 计数） |
| P1 | 渠道测试可被用来请求任意地址（SSRF） | 出站请求统一做私网/回环地址拦截 |
| P1 | JWT 无吊销机制，24h 有效 | 缩短有效期 + `jti` 黑名单 |
| P1 | `.env` 与数据库文件权限 | `chmod 600 .env`；不要把 `*.db` 提交进仓库 |

---

## 附：与 README 现有章节的差异

README「部署 · 宝塔 Linux 面板 + Docker」整体思路正确，但有三处会让人卡住：

1. 未提 `psycopg==3.2.9` 与 `starlette` 的版本问题 → 构建必失败；
2. 未提镜像缺前端产物 → 部署成功但页面打不开；
3. 未提 `output/` 需挂卷 → 重建即丢历史数据。

本攻略已把这三处补齐。
