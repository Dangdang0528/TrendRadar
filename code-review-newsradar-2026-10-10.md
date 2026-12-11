# NewsRadar 全景式代码审查报告

| 项 | 内容 |
|---|---|
| 审查对象 | `/workspace`（`trendradar` / `mcp_server` / `newsradar` 三子系统） |
| 审查日期 | 2026-10-10 |
| 审查方式 | 只读静态审查（Read / Grep / Glob / `git ls-files`、`git log` / 只读 sqlite 查询），未发起业务网络请求，未修改任何文件 |
| 报告版本 | v1.0 |
| 结论摘要 | 功能可演示、生产不可直接交付；安全债集中在「配置默认值」与「缺失的运维护栏」 |

---

## 目录

- [执行摘要](#执行摘要)
- [0. 边界与清单](#0-边界与清单)
- [1. 项目基本情况](#1-项目基本情况)
- [2. 功能清单与数据流](#2-功能清单与数据流)
- [3. 安全性检查](#3-安全性检查)
- [4. 数据流全景](#4-数据流全景)
- [5. 总体评估与优先修复项](#5-总体评估与优先修复项)
- [6. 本报告局限性与未覆盖范围](#6-本报告局限性与未覆盖范围)
- [7. 假设与待人工确认清单](#7-假设与待人工确认清单)

---

## 执行摘要

1. **技术栈一句话**：FastAPI 0.118 + SQLAlchemy 2.0（异步）+ Alembic + PostgreSQL/Redis（声明）/ SQLite（实跑）+ React 18/TS/Vite 5，核心抓取与投递能力**整体内嵌**了一个上游项目 TrendRadar（约 3.4 万行 Python，未抽成可版本化的依赖）。
2. **功能数量**：后端 14 组 API 能力 + 前端 8 个页面；其中 **已完成 8 项、基本可用 4 项、半成品 3 项、仅骨架 2 项**。
3. **最关键的完成度缺口**：产品核心卖点「按 cron 定时抓取并推送」**没有任何实现**——`arq` / `redis` 是已声明依赖，worker 容器命令是 `tail -f /dev/null`，`cron_expr` / `next_run_at` / `enabled` 三个字段没有任何代码读取（详见 §2.4）。
4. **安全风险计数**：Critical **1**、High **4**、Medium **6**、Low **7**、Info **4**（详见 §3）。
5. **最需关注的 3 个问题**：
   - **C1**：仓库内提交的 `newsradar/local.db` 含 5 个账号的 bcrypt 口令哈希 + 4 条渠道凭证密文，其中至少 1 条可用**仓库内的默认密钥**成功解密（实测通过）。等于把飞书 webhook 明文随代码分发。
   - **H1**：`DEBUG` 默认 `True`，`/api/v1/debug/*` 只校验 `DEBUG` 不校验 `APP_ENV`。生产只设 `APP_ENV=prod` 而漏设 `DEBUG=false` 时，任意登录用户可获得一个**可访问任意 URL 的服务端请求代理**（SSRF）。
   - **H2**：CORS 为 `allow_origins=["*"]` 且 `allow_credentials=True`；配合 JWT 无 `jti` / 无吊销，跨站可直接携带凭证调用全部 API。
6. **未发现**：SQL 注入、命令注入、`pickle` / 不安全反序列化、`verify=False` 关闭 TLS 校验、前端 `dangerouslySetInnerHTML`。
7. **测试**：43 个测试函数（56 passed 实测），但**全部集中在校验层与适配层，零 API 层测试**（无 `TestClient` / `httpx` 引用）。
8. **结论**：当前形态是「**功能可演示、生产不可直接交付**」的 MVP。要做的最小闭环是：先修 C1 / H1，再补 worker。

---

## 0. 边界与清单

### 0.1 扫描范围与忽略项

| 项 | 内容 | 证据 |
|---|---|---|
| 项目根目录 | `/workspace` | `ls` 输出 |
| 实际包含 | 3 个子系统：`trendradar/`(106 文件)、`mcp_server/`(19 文件)、`newsradar/`(83 文件) | `find` 统计 |
| 忽略 | `node_modules/`、`dist/`、`.venv/`、`__pycache__/`、`.pytest_cache/`、`.git/`、`_image/` | 目录列举 |
| 语言体量 | Python ≈ 38,974 行（`newsradar` 5,166 + `trendradar` 22,930 + `mcp_server` 10,878）；TS/TSX 2,191 行；CSS 796 行 → **Python 约 92%** | `find -exec cat \| wc -l` |
| 版本标识 | `trendradar` = `6.10.0`；`newsradar` = `0.1.0`；`version_mcp` = `4.1.0` | `version`、`version_mcp`、`pyproject.toml:3` |

### 0.2 实际读取的关键文件

| 类别 | 文件 |
|---|---|
| 清单 | `pyproject.toml`、`newsradar/pyproject.toml`、`frontend/package.json`、`uv.lock`（41 万字节，未逐条审计）、`poetry.lock`、`package-lock.json`（存在，未逐条审计） |
| 入口 | `app/main.py`、`trendradar/__main__.py`、`mcp_server/server.py`、`frontend/src/App.tsx` |
| 配置 | `app/config.py`、`.env.example`、`docker-compose.yml`、`Dockerfile`、`config/config.yaml`、`vite.config.ts` |
| 文档 | `newsradar/README.md`、根 `README.md`（157KB，仅抽样） |
| 业务代码 | `app/api/*`(6)、`app/services/*`(5)、`app/models/*`(7)、`app/adapters/*`(6)、`app/schemas/*`(4)、`alembic/env.py` + 3 个迁移版本 |

---

## 1. 项目基本情况

### 1.1 运行时与语言

| 项 | 结论 | 证据 |
|---|---|---|
| 主语言 | Python（约 92%）、TypeScript/TSX（约 5%）、CSS（约 2%） | 行数统计见 §0.1 |
| Python 版本 | `>=3.12,<4.0`（newsradar）、`>=3.12`（trendradar） | `newsradar/pyproject.toml:5`、`pyproject.toml:5` |
| Node 版本 | **未声明** JS/Node 版本要求 → **[待确认]** | `package.json` 无 `engines` 字段 |
| 基础镜像 | `python:3.12-slim` | `Dockerfile:3` |
| 数据库 | 生产 `PostgreSQL 16`（compose），开发/当前实跑 `SQLite`（`sqlite+aiosqlite`） | `docker-compose.yml:58`、`app/db.py:28-32` |

### 1.2 框架与核心库

| 层 | 技术 | 证据 |
|---|---|---|
| 后端框架 | FastAPI + Uvicorn（ASGI） | `newsradar/pyproject.toml:8-9` |
| ORM/迁移 | SQLAlchemy 2.0.41（`Mapped` 声明式）+ Alembic 1.16.1 + `psycopg[binary]` 3.2.9 | 同上 11-13 |
| 鉴权 | `python-jose`（HS256 JWT）+ `passlib[bcrypt]` | 15-16；`deps.py:33` |
| 队列/缓存 | `arq 0.26.1` + `redis 5.2.1`（**声明但无实现**） | 19-20 |
| 校验/配置 | Pydantic 2.11.7 + pydantic-settings 2.10.1 | 22-23 |
| 加密 | `cryptography` 43.0.3（Fernet 对称加密凭证） | 28；`app/services/crypto.py` |
| 正文抽取 | `trafilatura 2.0.0` + `requests` | 30；`content_extractor.py:171-185` |
| 上游核心 | `trendradar`（本地 path 依赖，**非版本化包**） | 31-32；`Dockerfile:22-29` |
| 上游内部技术 | `fastmcp 2.12.5`(MCP 服务)、`litellm 1.82.6`(多模型 AI)、`boto3`(S3 备份)、`feedparser`(RSS)、`tenacity`(重试) | 根 `pyproject.toml:6-17` |
| 前端 | React 18.3 + react-router-dom 6.26 + Vite 5.4 + TS 5.6 | `package.json:11-22` |

> **事实**：不存在移动端代码（无 React Native / Flutter / 原生工程目录）。
> **事实**：`trendradar` 以**同仓库源码**形式存在（`git ls-files` 可见），而非 PyPI 固定版本；`uv.lock` 41 万字节说明依赖树较大。

### 1.3 构建工具、包管理器、测试框架

| 项 | 结论 | 证据 |
|---|---|---|
| newsradar 包管理 | `setuptools` 后端 + `uv`（`uv.lock` 存在）+ 亦保留 `poetry.lock`（**双锁文件并存**，属不一致） | `newsradar/pyproject.toml:39-49` |
| trendradar 包管理 | `hatchling` 后端，wheel 打包 `trendradar` + `mcp_server` | 根 `pyproject.toml:26-31` |
| 前端构建 | `vite build`（`build` 脚本先 `tsc` 再 `vite build`） | `package.json:8` |
| 测试框架 | pytest 8.4.1（+ `httpx`、`aiosqlite`、`ruff 0.13.0`） | `newsradar/pyproject.toml:43-49` |
| Lint | ruff（line-length 100，py312） | `newsradar/pyproject.toml:51-53` |
| CI | 存在 `.github/` 目录（4 文件），**未逐条审计** → **[待确认]** | `find` 结果 |

### 1.4 依赖清单（区隔生产/开发）

**生产依赖（newsradar，全部 `==` 精确锁定）**

| 包 | 约束 | 位置 |
|---|---|---|
| fastapi / uvicorn[standard] | `==0.118.0` / `==0.37.0` | pyproject.toml:8-9 |
| sqlalchemy / alembic / psycopg[binary] | `==2.0.41` / `==1.16.1` / `==3.2.9` | 11-13 |
| python-jose[cryptography] / passlib[bcrypt] / bcrypt | `==3.5.0` / `==1.7.4` / `==4.0.1`（注释说明 4.1+ 有兼容告警） | 15-17 |
| arq / redis | `==0.26.1` / `==5.2.1`（**未被任何代码 import**） | 19-20 |
| pydantic / pydantic-settings / email-validator | `==2.11.7` / `==2.10.1` / `==2.3.0` | 22-24 |
| aiosmtplib | `>=2.0`（**未被 import**，实际用标准库 `smtplib`） | 26；对照 `channel_service.py:148` |
| cryptography / trafilatura | `==43.0.3` / `==2.0.0` | 28-30 |
| trendradar | 无版本约束（path 依赖） | 31-32 |

**生产依赖（trendradar，全部 `==` 精确锁定）**：`requests==2.33.0`、`pytz==2026.1`、`PyYAML==6.0.3`、`fastmcp==2.12.5`、`websockets==13.1`、`feedparser==6.0.12`、`boto3==1.42.76`、`litellm==1.82.6`、`json-repair==0.58.6`、`tenacity==8.5.0`（根 `pyproject.toml:6-17`）。

**开发依赖**：`pytest==8.4.1`、`httpx==0.28.1`、`ruff==0.13.0`、`aiosqlite==0.21.0`（optional-dependencies.dev）。

**前端**：生产 `react ^18.3.1`、`react-dom ^18.3.1`、`react-router-dom ^6.26.2`；开发 `@types/*`、`@vitejs/plugin-react ^4.3.2`、`typescript ^5.6.2`、`vite ^5.4.8` —— **全部用 `^` 浮动范围**，但有 `package-lock.json` 兜底（`package.json:11-22`）。

> ⚠️ **事实**：`pytz==2026.1`、`boto3==1.42.76`、`requests==2.33.0` 等版本号高于当前公开稳定版区间，**依赖是否真实可解析无法离线验证** → **[待确认]**（本环境网络受限，未执行 `pip index` / `npm audit`）。

### 1.5 顶层目录职责

| 目录 | 一句话职责 | 证据/体量 |
|---|---|---|
| `trendradar/` | 上游热点聚合核心：抓取、频率词筛选、AI 分析、报告渲染、多渠道通知、SQLite/S3 存储、定时调度 | 106 文件 / 22,930 行 |
| `mcp_server/` | 上游的 MCP（Model Context Protocol）服务端，把 trendradar 数据暴露为 8 类工具给 AI 客户端 | 19 文件 / 10,878 行；`server.py:14-43` |
| `newsradar/` | 本次开发主体：多租户 SaaS 外壳（鉴权、订阅、渠道、调度、前端 SPA）+ 三个适配器 | 83 文件 / 5,166 行 |
| `newsradar/app/adapters/` | **全部业务粘合层**：config 翻译、正文抽取、AI 深度总结、报告渲染、投递、流水线编排 | 6 文件 |
| `config/` | TrendRadar 运行时配置与提示词模板（平台清单、频率词、AI 画像、timeline） | 14 文件；`config.yaml` |
| `output/` | 运行时产物：按日期分库的抓取数据（`news/YYYY-MM-DD.db`） | 9 文件，含 `2026-10-10.db` |
| `docker/` | 上游的容器管理辅助脚本（`manage.py`，含 `subprocess`） | 7 文件 |
| `docs/`、`_image/` | 文档与截图资源 | 5 / 30 文件 |
| 根目录散件 | `index.html`(26KB 上游单页)、`setup-*.sh/bat`、`start-http.sh`、`README*.md`(4 份，最大 157KB) | `ls` 输出 |

> 📌 **结构性问题（事实）**：SaaS 外壳（`newsradar`）与被包裹的上游（`trendradar` + `mcp_server` + `config` + `output` + `docker`）**混在同一个 git 仓库与同一个 Docker 构建上下文**中，且 `trendradar` 无版本锁定（`Dockerfile:22` 直接 `COPY ../trendradar`），无法做到「上游升级可回滚」。

---

## 2. 功能清单与数据流

### 2.0 功能总览表

| # | 功能 | 入口 | 主要数据来源 | 完成度 |
|---|---|---|---|---|
| F1 | 注册 | `auth.py:21` | 数据库（PG/SQLite） | ✅ 已完成 |
| F2 | 登录（JWT） | `auth.py:42` | 数据库 | ✅ 已完成 |
| F3 | 邮箱验证 | `auth.py:60` | 数据库 | 🟡 仅骨架（不发信） |
| F4 | 当前用户 | `auth.py:73` | 数据库 | ✅ 已完成 |
| F5 | 平台清单+更新时间 | `subscriptions.py:35` | **本地文件**（扫描 `output/news/*.db`）+ 配置文件 | ✅ 已完成 |
| F6 | 平台多选 | `subscriptions.py:43` | 数据库 | ✅ 已完成 |
| F7 | 全局过滤词 | `subscriptions.py:53-64` | 数据库 | ✅ 已完成 |
| F8 | 订阅 CRUD（RSS/AI 兴趣） | `subscriptions.py:67-104` | 数据库 | ✅ 已完成 |
| F9 | 手动触发抓取（异步+轮询） | `subscriptions.py:67-125` | **真实外部 API**（trendradar 平台接口） | ✅ 已完成（实测 37.4s/255 条） |
| F10 | 渠道 CRUD + 测试推送 | `channels.py` | 数据库 + **第三方 SDK/HTTP**（飞书/TG/Webhook/SMTP） | 🟢 基本可用 |
| F11 | 调度配置 + AI 用量 | `schedule.py` | 数据库 | 🟠 半成品（存得下，不执行） |
| F12 | 定时调度执行 | — | — | ❌ 仅骨架（无代码） |
| F13 | 健康检查 | `health.py:12-46` | 数据库 + Redis | ✅ 已完成 |
| F14 | 调试：热榜/试抓正文 | `debug.py:87`、`debug.py:131` | 本地文件 + **真实外网抓取** | 🟢 基本可用（含路径穿越，见 §3） |
| F15 | 正文抓取+缓存 | `content_extractor.py` | 真实外网 + 数据库缓存 | 🟢 基本可用 |
| F16 | 正文级 AI 深度总结 | `deep_summary.py:147` | 真实 LLM（litellm） | 🟢 基本可用（无 key 自动跳过） |
| F17 | 报告渲染 + 多渠道路由投递 | `delivery.py:197` | 内存数据 + 第三方 HTTP | 🟠 半成品 |
| F18 | 前端 SPA 托管 | `main.py:69-88` | 本地文件 | ✅ 已完成（Docker 镜像内缺产物，见 §3-M5） |
| F19 | 计费/用量统计 | `schedule_service.py:42-79` | 数据库 | 🟠 半成品（成本恒为 0） |

### 2.1 认证域

**F1 注册** · 描述：邮箱+密码建号，口令 bcrypt 哈希入库
- 入口：`app/api/auth.py:21-39`
- 数据来源：**数据库**（`users` 表，`app/models/user.py:12-32`）
- 数据链路：`POST /api/v1/auth/register` → `UserRegister` 校验（email 格式 + 密码 8–128 位）→ `hash_password`(bcrypt) → `INSERT users` → 返回 `{user_id, email, verify_required: false}`
- 完成度：**已完成**，依据：有 ORM、有唯一约束、有完整性冲突转 409（`auth_service.py:57-62`）。**但**无 API 层测试。
- 模拟数据：**否**

**F2 登录** · 描述：校验口令后签发 HS256 JWT
- 入口：`app/api/auth.py:42-57`
- 数据来源：**数据库**；令牌签发用配置项 `SECRET_KEY`
- 数据链路：`POST /auth/login` → `authenticate`（`auth_service.py:67-75`）→ 比对 bcrypt → `jwt.encode({sub, exp})`（`auth_service.py:27-33`）→ 前端写 `localStorage`（`frontend/src/api/client.ts:25-27`）
- 完成度：**已完成**；缺刷新令牌、缺失败锁定（见 §3-M3、§3-H3）
- 模拟数据：**否**

**F3 邮箱验证** · 描述：设计为「注册→发激活链接→点链激活」
- 入口：`app/api/auth.py:60-70`、token 生成 `auth_service.py:36-40`
- 数据来源：**数据库**
- 数据链路：`register_user` 生成 `purpose=email_verify` 的 JWT（`auth_service.py:63`）→ **随后被丢弃**（`_token` 未使用，`auth.py:29`）；`verify-email` 端点存在但前端无入口
- 完成度：**仅骨架**。依据：① 注释自述「MVP 阶段不强制邮箱验证，验证邮件后续阶段补」（`auth.py:25`）② 全项目 `grep aiosmtplib` 零命中，声明的邮件依赖从未使用 ③ `register` 硬编码返回 `verify_required: False`
- 模拟数据：**是** —— `verify_required: False` 为硬编码常量（`auth.py:39`），对调用方谎称「无需验证」

### 2.2 订阅与抓取域

**F5 平台清单 + 最近更新时间**
- 入口：`subscriptions.py:35-40` → `subscription_service.py:103-143`
- 数据来源：**本地文件**（扫描 `{TRENDRADAR_WORK_DIR}/output/news/*.db`，只读 sqlite 连接）+ **配置文件**（`config/config.yaml` 的 `platforms.sources`，进程内缓存 `config_provider.py:67-95`）
- 数据链路：`GET /subscriptions/platforms` → `asyncio.to_thread` 执行文件扫描 → 每平台取首个命中库里 `max(last_crawl_time)` → 拼 `YYYY-MM-DD HH:MM` → 与平台目录合并返回
- 完成度：**已完成**（实测 11 个平台时间正确刷新）
- 模拟数据：**否**

**F9 手动触发抓取**
- 入口：`subscriptions.py:67-125`
- 数据来源：**真实外部 API**。平台抓取地址来自 `config/config.yaml` 的 crawler 配置，经 `config_provider.py:158-273` 组装成 trendradar config dict，最终由上游 `trendradar/crawler/fetcher.py:120` 发起 HTTP
- 数据链路：
  `POST /subscriptions/crawl` → `_load_user_ctx`（DB 读订阅/渠道/调度）→ 取进程内 `asyncio.Lock` → `create_task(_run_crawl)` → 立即返回 `{running:true}`
  → 后台：`crawl_and_filter_for_user` → 临时 `os.chdir(工作目录)` → 写临时频率词文件 `output/.user_freq_{uid}.txt` → `NewsAnalyzer._crawl_data()` 抓取并落 **SQLite**（`output/news/<日期>.db`）→ `_load_analysis_data()` + `count_frequency()` 按关键词筛选 → `finally` 删临时文件/清理/恢复 cwd
  → 前端每 2s `GET /subscriptions/crawl/status`（`Subscriptions.tsx:161-214`）
- 完成度：**已完成**。判据：实测 11/11 平台成功、255 条入库、37.4s；重复触发返回 409（`_crawl_lock.locked()`）
- 模拟数据：**否**。**但**存在进程级共享状态缺陷（§3-M1）

**F14 调试：热榜 / 试抓正文**
- 入口：`debug.py:87-128`、`debug.py:131-169`
- 数据来源：**本地文件**（热榜 db）+ **真实外部网页**（trafilatura 抓任意 URL）
- 完成度：**基本可用**；含路径穿越（§3-M4）与 SSRF（§3-H1 联动）

**F15 正文抓取 + 缓存**
- 入口：`content_extractor.py:42-137`
- 数据来源：**真实外网**（`requests.get`，`content_extractor.py:171`）+ **数据库缓存**（`article_contents`）
- 数据链路：`get_many(urls)` → 批量查缓存 → 未命中用 `Semaphore(4)` 并发 `asyncio.to_thread(_extract_once)` → `trafilatura.extract(favor_precision=True)` → 截断到 800 字 → upsert 缓存（含失败标记 `success=False`）
- 完成度：**基本可用**。判据：实测 4 个新闻站中 2 个正文质量好、1 个抓到页脚、1 个为空（抓取质量受站点结构限制，非代码缺陷）；`clean_old_cache()` 存在但**无任何调用方**（无定时任务，见 F12）
- 模拟数据：**否**（仅 `run_extraction_for_test()` 里硬编码了 bbc/hn 两个 URL，`content_extractor.py:195-198`，属自测入口）

**F16 正文级 AI 深度总结**
- 入口：`deep_summary.py:147-233`
- 数据来源：**真实 LLM** —— 复用上游 `trendradar.ai.client.AIClient`（内部 litellm），Key 来自全局 `AI_API_KEY`
- 数据链路：`collect_candidates`（Top-N，按词组权重顺序）→ 抓正文 → 填 prompt 模板 `app/adapters/prompts/deep_summary_prompt.txt` → `AIClient.chat()` → 剥 markdown 代码块 + `json_repair` 兜底解析 → `DeepSummaryResult`
- 完成度：**基本可用**。判据：有 6 个单测（`tests/test_deep_summary.py`）；无 key 时静默跳过（`pipeline_runner.py:210-211`）
- 模拟数据：**否**（测试中 mock AIClient）

**F17 报告渲染 + 多渠道投递**
- 入口：`delivery.py:197-280`
- 数据来源：**内存数据**（上游 stats）+ **第三方 HTTP**（飞书/TG/Webhook/SMTP，经上游 `notification/senders.py`）
- 数据链路：`channel_filter` 白/黑名单筛选 → 凭证完整性检查 → 渲染 HTML（仅邮件渠道）→ `NotificationDispatcher.dispatch_all` → 写 `notification_logs`
- 完成度：**半成品**。依据：① 逻辑完整且有 10 个单测 ② **但只在「手动抓取」里被调用，且被「无匹配内容」短路**（实测返回 `"reason": "无匹配内容,跳过投递"`）③ 真正的定时投递链路不存在（F12）
- 模拟数据：**否**（测试 mock dispatcher）

### 2.3 调度域

**F11 调度配置 + AI 用量**
- 入口：`schedule.py:13-36`
- 数据来源：**数据库**（`user_schedules`、`ai_usage`）
- 数据链路：`PUT /schedule` → 字段级 `setattr`（`schedule_service.py:23-34`）→ 落库；`GET /schedule/ai-usage` → 两条聚合 SQL 按 UTC 今日/本月统计
- 完成度：**半成品**。依据：能存能读，但 `cron_expr` 仅被「5 段」字符串校验（`schemas/schedule.py:56-63`），**无任何执行者**；`next_run_at` 从未被写入；`enabled` 字段从未被读取
- 模拟数据：**否**

### 2.4 关键缺失：定时调度（F12）

| 检查项 | 结果 | 证据 |
|---|---|---|
| `arq` 是否被 import | **否**（全项目仅 pyproject 声明） | `grep -rn "arq"` 无代码命中 |
| worker 容器做什么 | `tail -f /dev/null`（空跑），且需显式 `profiles: ["worker"]` 才启动 | `docker-compose.yml:53-55` |
| `cron_expr` 消费者 | **不存在** | `grep cron_expr` 仅 schema/model/api 赋值 |
| `next_run_at` 消费者 | **不存在** | `grep next_run_at` 仅在 model/schema 中定义 |
| `schedule.enabled` 消费者 | **不存在** | 同上 |
| Redis 除健康检查外用在哪 | 无 | `health.py:35-43` 是唯一使用点 |
| README 自述 | 「worker: Arq worker（**后续阶段启用**）」、「阶段 2 启用 arq worker；阶段 0 先空跑」 | `docker-compose.yml:9`、`README.md:74` |

> **结论**：产品的核心承诺（「在指定时间收到推送」，`README.md:8`）**当前不可用**。用户能配置 cron，系统会存下来，但永不触发。这是**功能层面的最大风险**，且前端 `SchedulePage` 会让用户误以为已生效。

### 2.5 前端页面与数据来源

| 页面 | 路由 | 数据来源 | 证据 |
|---|---|---|---|
| 登录 / 注册 | `/login` `/register` | 真实 API | `App.tsx:27-28` |
| 概览 | `/` | 真实 API（`/auth/me` 等） | `App.tsx:30` |
| 订阅 | `/subscriptions` | 真实 API + 轮询 | `App.tsx:31` |
| 调度 | `/schedule` | 真实 API（但后端不执行） | `App.tsx:32` |
| 渠道 | `/channels` | 真实 API + 第三方推送 | `App.tsx:33` |
| 用量 | `/usage` | 真实 API（金额恒 0） | `App.tsx:34` |
| 试抓正文 | `/extract` | 真实 API（DEBUG 门控） | `App.tsx:35` |
| 鉴权态 | 全局 | **浏览器存储**（JWT 存 `localStorage`） | `client.ts:19-29` |

> 前端**无任何 mock 数据层**：`grep dangerouslySetInnerHTML/innerHTML/eval` 零命中，无 `msw` / `fixtures` / 假数据文件。

---

## 3. 安全性检查

### 3.1 汇总

| 级别 | 数量 | 编号 |
|---|---|---|
| Critical | 1 | C1 |
| High | 4 | H1–H4 |
| Medium | 6 | M1–M6 |
| Low | 7 | L1–L7 |
| Info | 4 | I1–I4 |

### 3.2 严重（Critical）

#### C1 · 凭证与口令哈希随代码提交，且可用仓库内默认密钥解密

| 项 | 内容 |
|---|---|
| 风险类型 | 密钥硬编码 + 敏感数据泄漏 + 缺失 `.gitignore` |
| 描述 | `newsradar/local.db` **被 git 跟踪**（`git ls-files` 命中），`.gitignore` 只忽略 `.env`，**未忽略 `*.db`**。该库含 5 个账号的 bcrypt 哈希 + 4 条 `delivery_channels.credential` 密文。默认加密密钥 `dev-only-change-me-32-bytes-base64-or-hex!!` 直接写在源码里，且 `_get_fernet()` 的 `except (ValueError, Exception)` 会把非法 key **静默降级**为 sha256 派生（不报错）。 |
| 证据 | `.gitignore:18-21`（无 `*.db`）；`app/config.py:51`；`app/services/crypto.py:13-24`；`git ls-files newsradar/local.db` → 命中 |
| 实测 | 用仓库内默认 key 复现 `_get_fernet()` 分支，**`channel#4` 解密成功**，得到 `webhook_url=https://open.feishu.cn/open-apis/bot/v2/hook/<REDACTED>`（仅脱敏输出）。另 3 条因曾用自定义 key 而失败。 |
| 影响 | 任何拿到仓库的人可：① 离线爆破 5 个 bcrypt 哈希 ② 直接还原飞书机器人 webhook 明文并向真实群聊发消息（飞书 webhook 即「凭证即权限」）。若该仓库曾被推送/分享/交付外包，**视为已泄漏**。 |
| 修复建议 | ① `git rm --cached newsradar/local.db` 并把 `*.db`、`local.db*` 加入 `.gitignore` ② **轮换**已泄漏的飞书 webhook（在群设置里重建机器人）③ 让默认 key 缺失时**启动即失败**而非兜底：`if not raw: raise RuntimeError(...)`；`except (ValueError, Exception)` 改成 `except ValueError` ④ 引入 `git-secrets` / `gitleaks` 预提交钩子 ⑤ 用 `git filter-repo` 清理历史（可选但推荐） |

### 3.3 高（High）

#### H1 · DEBUG 默认开启 + 调试端点成为 SSRF 代理

| 项 | 内容 |
|---|---|
| 风险类型 | 不安全默认值 / SSRF / 缺失鉴权边界 |
| 描述 | `Settings.DEBUG` 默认 `True`；`_ensure_debug_enabled()` **只检查 `DEBUG`，不检查 `APP_ENV`**。部署者按 README 只设 `APP_ENV=prod` 而漏设 `DEBUG=false` 时，`/api/v1/debug/extract` 仍对任意登录用户开放，可让服务器请求**任意 URL**（含内网 `http://db:5432`、云元数据 `http://169.254.169.254/`）。 |
| 证据 | `app/config.py:27`（默认 True，`.env.example` 却写 false，两者不一致）；`debug.py:62-65`；`debug.py:131-152`；`content_extractor.py:171` |
| 可触发 | `POST /api/v1/debug/extract {"urls":["http://169.254.169.254/latest/meta-data/"]}` |
| 影响 | 内网拓扑探测、云凭证窃取、把服务当匿名代理（配合响应回显 `content` 字段，等于**盲 SSRF 变成全回显 SSRF**）。 |
| 修复建议 | ① `DEBUG` 默认改 `False` ② 门控改为 `APP_ENV == "dev" and DEBUG`，与建表逻辑保持一致 ③ 出口强制校验：解析 URL → 拒绝私有/回环/链路本地网段（`ipaddress.ip_address(host).is_private / is_loopback / is_link_local`）④ 对抓取目标加域名白名单 |

#### H2 · CORS 通配 + 允许携带凭证

| 项 | 内容 |
|---|---|
| 风险类型 | CORS 配置不当 / CSRF 面扩大 |
| 证据 | `app/main.py:48-54`：`allow_origins=["*"]` + `allow_credentials=True` + `allow_methods=["*"]` + `allow_headers=["*"]`（旁边注释自述「MVP 阶段放开」） |
| 影响 | Starlette 在 `credentials=True` 时会**回显请求 Origin** 而非返回 `*`，即「任意站点携带凭证访问 API 均被放行」。任何用户访问的恶意页面都能以其身份调用全部业务 API（读订阅、建渠道、触发抓取、调用付费 AI）。 |
| 修复建议 | 从环境变量读白名单：`allow_origins=settings.CORS_ORIGINS`（生产只填自己域名），`allow_credentials` 仅在需要 Cookie 时开启；当前用 `Authorization: Bearer`，**可直接关掉 credentials**。 |

#### H3 · 登录无速率限制、无失败锁定、无审计

| 项 | 内容 |
|---|---|
| 风险类型 | 缺失速率限制 / 暴力破解 |
| 证据 | `auth.py:42-51` 无任何限流；全项目 `grep RATE_LIMIT` 只在 `app/config.py:77-78` **声明了配置项，无一处使用** |
| 影响 | 可对 `POST /auth/login` 无限次撞库；bcrypt cost=12 单次约 200ms，属可接受成本，无法形成有效防护。同时 `AI_GLOBAL_RATE_LIMIT_PER_MINUTE` / `AI_PER_USER_RATE_LIMIT_PER_HOUR` 是**死配置**，AI 调用（含费用）无上限。 |
| 修复建议 | 引入 `slowapi` 或 Redis 计数器：登录按 IP+邮箱 5 次/5 分钟；AI 相关端点按 `user_id` 实现配置里的两个阈值；失败计数落 Redis 并做指数退避。 |

#### H4 · 服务端可被诱导向任意地址发起出站请求（渠道测试）

| 项 | 内容 |
|---|---|
| 风险类型 | SSRF（第二处，独立于 H1） |
| 证据 | `channel_service.py:116-143`（`requests.post(cred["webhook_url"])`）、`channel_service.py:189-199`（`requests.request(method=cred.get("method"), url=cred["url"])` —— **方法也可由用户指定**，可打 `DELETE`/`PUT` 到内网）、`channel_service.py:175-182`（token 直接拼进 URL） |
| 可触发 | 用户建 `webhook` 渠道并 `POST /api/v1/channels/{id}/test`，URL 填内网地址 |
| 影响 | 用户级 SSRF，因端点需登录，危害略低于 H1，但**在生产 DEBUG=false 时依然可用** —— 是更现实的攻击面。 |
| 修复建议 | 统一的 `safe_outbound_request()`：① 仅允许 `http/https` ② 解析并拒绝私有网段（含 DNS 重绑定：先解析再连 IP，校验 `peer` 地址）③ `method` 白名单限定 `POST` ④ 出站网关/代理集中管控 |

### 3.4 中（Medium）

#### M1 · 进程内全局可变状态承载多租户数据（越权 + 可用性）

| 项 | 内容 |
|---|---|
| 风险类型 | 多租户数据隔离缺失 / 竞态 |
| 证据 | `subscriptions.py:29-32`（模块级单例 `_crawl_state`、`_crawl_lock`、`_crawl_task`）；`subscriptions.py:90-93` 的 `GET /crawl/status` **不按用户区分** |
| 问题 | ① 用户 A 可读到用户 B 的抓取结果摘要（平台列表、条数）—— 轻量越权 ② 全局锁意味着**任意一人的抓取会阻塞所有人的抓取**（409），构成低成本 DoS ③ 多 uvicorn worker 进程时状态不共享，行为不一致 |
| 修复建议 | 状态按 `user_id` 存 Redis（天然跨进程），锁改为 `SET NX EX` 分布式锁；`status` 按 key 隔离。 |

#### M2 · `os.chdir` 修改进程级工作目录

| 项 | 内容 |
|---|---|
| 风险类型 | 全局副作用 / 并发正确性 |
| 证据 | `pipeline_runner.py:391-404`：`os.chdir(work_dir)` → `asyncio.to_thread(...)` → `finally: os.chdir(prev_cwd)` |
| 问题 | `chdir` 影响**整个进程**。当前靠 M1 的全局锁串行化侥幸避免，但任何新增并发入口（定时任务、多用户批量）都会让两个抓取互相污染相对路径，可能把用户 A 的数据写进 B 的上下文，或写入错误目录。 |
| 修复建议 | 不再依赖 cwd：把 `TRENDRADAR_WORK_DIR` 作为显式参数贯穿（上游 `load_config(path)` 已支持绝对路径），或在独立子进程中执行抓取。 |

#### M3 · JWT 无吊销 / 无刷新 / 长期有效

| 项 | 内容 |
|---|---|
| 证据 | 有效期默认 1440 分钟（`.env.example:15`）与代码默认 24h（`config.py:29`）；payload 仅 `{sub, exp}`（`auth_service.py:31`），无 `jti` / `iat` / `aud` / `iss`；解码不校验 audience（`deps.py:33`） |
| 影响 | 登出仅前端删 localStorage，**服务端令牌仍有效**；令牌泄漏后 24h 内无法止损；账号被禁用后已有令牌在下一次 `db.get` 时才会失效（这点做得对，`deps.py:42`）。 |
| 修复建议 | 引入 `jti` + Redis 黑名单，缩短 access token（15–30 分钟）+ 增加 refresh token；解码时校验 `aud` / `iss`。 |

#### M4 · 调试接口 `date` 参数存在路径穿越

| 项 | 内容 |
|---|---|
| 证据 | `debug.py:76-84`：`candidate = os.path.join(dirname, f"{date}.db")`，`date` 直接来自 query 参数 |
| 可触发 | `GET /api/v1/debug/hotlist?date=../../../etc/hosts`（拼成 `.../etc/hosts.db`）—— 必须目标为 `.db` 且存在才能通过 `os.path.exists` |
| 影响 | 受后缀与存在性限制，实际危害为「越权读取工作区/宿主任意 `.db` 文件的 `news_items` 表」；若存在同名库可能读到其他租户/环境数据。属**受限路径穿越**。 |
| 修复建议 | 用白名单正则 `^\d{4}-\d{2}-\d{2}$` 校验 `date`，或改为从 `_news_db_files()` 生成的列表里做集合匹配（而非拼路径）。 |

#### M5 · Docker 镜像内不含前端产物 → 生产部署无 UI

| 项 | 内容 |
|---|---|
| 风险类型 | 功能可用性（非安全，但影响交付） |
| 证据 | `Dockerfile:31-40` 只 `COPY newsradar/app/`、`alembic/`、`pyproject.toml`、`README.md` —— **未 COPY `frontend/` 或 `frontend/dist`**；而 `main.py:20` 以 `parents[1]/frontend/dist` 判断是否托管 SPA |
| 影响 | 按 README 的宝塔/Docker 流程部署后，`/` 返回的是 JSON `hint`（`main.py:91-99`），用户拿不到控制台。README 的「生产模式（由 FastAPI 托管）」与容器镜像实际行为**不一致**。 |
| 修复建议 | 多阶段构建：`node:20-slim` 阶段跑 `npm ci && npm run build`，`COPY --from=web /app/frontend/dist /app/frontend/dist`。 |

#### M6 · 渠道更新不做凭证校验 → 运行期 KeyError

| 项 | 内容 |
|---|---|
| 证据 | `ChannelCreate` 有按渠道类型的凭证必填校验（`schemas/channel.py:21-40`），但 **`ChannelUpdate.credential` 是完全自由的 `dict \| None`**（`schemas/channel.py:43-47`）。而测试函数直接下标取值：`cred["webhook_url"]`（`channel_service.py:120`）、`cred["to_email"]`（:158）、`cred["bot_token"]`（:177）、`cred["url"]`（:193） |
| 影响 | `PATCH /channels/{id} {"credential":{}}` 后，再测试该渠道 → `KeyError`，被 `except Exception` 捕获后**把内部异常字符串原样返回前端**（`channel_service.py:112-113`），既破坏体验又泄漏实现细节。 |
| 修复建议 | 把 `ChannelCreate.validate_credential` 抽成可复用的校验器，`ChannelUpdate` 传入 credential 时先按 `channel` 类型校验；测试函数改用 `cred.get()` 并对缺失返回明确业务错误。 |

### 3.5 低（Low）

| 编号 | 风险 | 证据 | 说明 / 建议 |
|---|---|---|---|
| L1 | 默认密钥硬编码在源码（多处） | `config.py:28`（`SECRET_KEY`）、`config.py:51`；`.env.example:14`、`.env.example:38` | 若部署者忘记覆盖，JWT 可被任意伪造（攻击者自签 `sub=任意uid`）。建议 `APP_ENV=prod` 时对默认值做**启动断言**。 |
| L2 | 异常信息回显给调用方 | `channel_service.py:113`、`channel_service.py:172`、`auth_service.py:86`（`token 无效: {e}`） | 泄漏类名/内部路径。建议统一错误码 + 服务端日志留存细节。 |
| L3 | 健康检查泄漏环境名与内网组件状态 | `health.py:15`（返回 `env`）、`health.py:45-46`（暴露 db/redis 连通性） | 无鉴权。建议 readiness 只对反代内网开放，或降低详情。 |
| L4 | JWT 存 `localStorage` | `client.ts:25-27` | 任何 XSS 即可窃取。当前无 `dangerouslySetInnerHTML`（已 grep 确认），风险暂低；建议改 `HttpOnly` Cookie + `SameSite=Strict`，或在 CSP 上加限。 |
| L5 | 生产启动带 `--reload` | `Dockerfile:47`、`docker-compose.yml:33-35` | 开发参数进生产：文件监听浪费 CPU、异常时自动重启掩盖状态问题、多进程 reload 与 M1 的全局状态冲突。 |
| L6 | Alembic `env.py` 只注册了 `user` 模型 | `alembic/env.py:19` | 后续 `--autogenerate` 会**漏掉** `subscriptions` / `delivery_channels` / `article_contents` 等表，可能生成「删表」迁移。应改为 `import app.models  # noqa`（`main.py:31` 已是正确写法）。 |
| L7 | 静默吞异常导致配置错误不可见 | `crypto.py:19`（`except (ValueError, Exception)` 冗余且过宽）、`config_provider.py:86-87`（`except Exception` 退化为空清单） | 平台清单读不到时**静默返回空列表**，前端只显示「未读取到平台清单」，运维难以定位。建议 `logger.exception` 后再降级。 |

### 3.6 信息（Info）

| 编号 | 内容 | 证据 |
|---|---|---|
| I1 | **未发现 SQL 注入**：全部查询走 SQLAlchemy 表达式或 `text()` 常量（`SELECT 1`）；唯一的原生 `sqlite3` 查询也用固定 SQL（`_news_db_for` 里的路径是唯一变量，见 M4） | `health.py:29`、`subscription_service.py:126-129` |
| I2 | **未发现命令注入 / 不安全反序列化**：全项目无 `os.system` / `shell=True` / `pickle.loads` / `yaml.load(`（无 Loader）；`yaml.safe_load` 使用正确；唯一 `subprocess` 在运维脚本 `docker/manage.py:25`（列表参数、非 shell） | 全局 grep |
| I3 | **未发现 TLS 校验关闭**：无 `verify=False` | 全局 grep |
| I4 | **未发现前端 XSS 汇聚点**：无 `dangerouslySetInnerHTML` / `innerHTML` / `eval` | 全局 grep |

### 3.7 依赖与供应链

| 项 | 结论 |
|---|---|
| 锁定情况 | Python 侧**全部 `==` 精确锁定**（优于常见 `^`），前端为 `^` + `package-lock.json` |
| 双锁文件 | `uv.lock`(414KB) 与 `poetry.lock` 并存 → **[待确认]** 哪个是权威，构建可复现性存疑 |
| 版本可疑 | `pytz==2026.1`、`boto3==1.42.76`、`requests==2.33.0` 等版本号需联网核实 → **[待确认]** |
| CVE 扫描 | **未执行**（环境无网络，不能 `pip-audit` / `npm audit`）→ 见 §6 局限 |
| 内嵌上游 | `trendradar` 是**源码内嵌且无版本约束**，无法通过依赖升级获得安全修复；`git log -- trendradar` 显示本地提交对上游的改动统计为 `0 insertions(+)`（多为文件模式变更）→ 「零改动」说法**基本可信但仍属 [待确认]**，因本机无可比对的 upstream 快照 |

---

## 4. 数据流全景

```
[浏览器 SPA] --(JWT/Bearer)--> [FastAPI app.main]
        │                            │
        │                            ├─► PostgreSQL/SQLite : users / subscriptions /
        │                            │      delivery_channels / user_schedules /
        │                            │      article_contents / ai_usage / notification_logs
        │                            │
        │                            ├─► adapters/config_provider ──► trendradar config dict
        │                            │             ▲
        │                            │             └── config/config.yaml（平台清单，进程内缓存）
        │                            │
        │                            ├─► adapters/pipeline_runner
        │                            │      ├─ crawl_and_filter_for_user（os.chdir + 线程池）
        │                            │      │     └─► trendradar NewsAnalyzer
        │                            │      │            ├─ crawler/fetcher ──HTTP──► 各平台热榜 API  【真实外部】
        │                            │      │            └─ storage/local ──写入──► output/news/<日期>.db 【本地文件】
        │                            │      ├─ run_ai_deep_summary_for_user
        │                            │      │     ├─ content_extractor ──HTTP──► 新闻正文页  【真实外部】
        │                            │      │     └─ trendradar.ai.client ──► LLM  【真实外部 API】
        │                            │      └─ deliver_report_for_user
        │                            │            └─ trendradar NotificationDispatcher ──► 飞书/TG/Webhook/SMTP 【第三方】
        │                            │
        │                            └─► api/debug（DEBUG 门控）──读 output/news/*.db + 抓任意 URL
        │
        └── localStorage: newsradar_token（JWT）  【浏览器存储】

[缺失环节] user_schedules.cron_expr ──✗──► 无消费者（本应由 arq worker + Redis 触发上述流水线）
```

---

## 5. 总体评估与优先修复项

### 5.1 总体评估

| 维度 | 评级 | 依据 |
|---|---|---|
| 架构清晰度 | 🟢 良好 | 分层干净（api / services / adapters / models / schemas），适配器模式把上游完全隔离在 `adapters/` 之下，可读性高 |
| 功能完成度 | 🟡 60% | 19 项能力中 8 项已完成，但**最核心的定时调度为 0%**；邮箱验证为骨架；计费恒为 0 |
| 代码质量 | 🟢 良好 | 类型注解完整、注释密度高且解释「为什么」、`try/finally` 资源清理到位、单测 43 个全绿 |
| 安全性 | 🔴 不合格 | 1 Critical + 4 High，其中 C1（凭证入库并随代码分发）**已实际发生** |
| 生产就绪度 | 🔴 不合格 | Docker 镜像无前端产物、`--reload` 进生产、worker 空跑、无速率限制、CORS 全开 |
| 可维护性 | 🟡 中等 | 上游源码内嵌且无版本约束，升级/回滚不可控；双锁文件 |

**一句话**：代码写得比多数 MVP 干净，但**安全债集中在「配置默认值」和「缺失的运维护栏」上**，而且这些恰恰是最容易在演示阶段被忽略、上线第一天就出事的点。

### 5.2 Top 3 优先修复项（按投入产出比排序）

| 排序 | 修复项 | 投入 | 产出 | 具体动作 |
|---|---|---|---|---|
| **1** | **止血 C1：清库 + 轮换凭证 + 默认密钥 fail-fast** | 极小（半小时级） | 极高（消除唯一 Critical） | ① `git rm --cached newsradar/local.db`，`.gitignore` 加 `*.db` ② 立刻重建泄漏的飞书机器人 webhook ③ `_get_fernet()` 删掉 `except (ValueError, Exception)` 兜底，改为缺失即抛错 ④ 加 `gitleaks` pre-commit |
| **2** | **收紧默认值与 CORS（H1 + H2）** | 小（1 小时级） | 高（关掉两个 High 的直接入口） | ① `DEBUG: bool = False` ② debug 路由门控改 `APP_ENV=="dev" and DEBUG` ③ CORS 白名单走环境变量、关闭 `allow_credentials` ④ 出站请求统一加私有网段拦截（同时覆盖 H4） |
| **3** | **补最小可用的调度闭环（F12）** | 中（1–2 天级） | 高（让产品承诺成立） | ① 新增 `app/worker.py` 定义 arq `WorkerSettings` ② 每分钟扫 `user_schedules` 中 `enabled=True` 且 `cron_expr` 命中的行，`enqueue run_pipeline_for_user` ③ 回写 `next_run_at` ④ compose 的 worker 命令改为 `arq app.worker.WorkerSettings` ⑤ 补齐 `CrawlOutcome` 式的执行摘要落库，便于排障 |

> 补充（建议紧随其后，半天量级）：M5（多阶段构建补前端产物）+ H3（登录与 AI 限流，配置项已在 `config.py:77-78` 声明，接上即可）。

---

## 6. 本报告局限性与未覆盖范围

| 未覆盖项 | 原因 | 影响 |
|---|---|---|
| 依赖 CVE 实扫（`pip-audit` / `npm audit`） | 环境无外网，且任务要求禁止网络请求 | 无法确认已知漏洞；`pytz==2026.1` 等可疑版本号未核实 |
| 锁文件逐条比对（`uv.lock` 414KB、`poetry.lock`、`package-lock.json`） | 体量与收益比不划算 | 传递依赖的实际解析版本未验证；双锁一致性未验证 |
| `trendradar/` 与 `mcp_server/` 全量审计（33,808 行） | 本报告聚焦 `newsradar` 外壳；上游仅做**抽样 + 关键词全扫**（`subprocess` / `eval` / `verify=False` / `yaml.load` / `requests`） | 上游内部业务逻辑漏洞（如 RSS 解析、S3 备份、通知模板注入）**可能存在但未逐行审查** |
| 「trendradar 零改动」核验 | 本机无 upstream 基线快照 | 仅依据 `git log --stat` 的 `0 insertions` 推断为**基本可信**，非确证 |
| 运行时/渗透验证 | 只读约束，未发起攻击性请求 | SSRF / 越权结论均为**代码路径推理**，非实测可利用性验证 |
| `.github/` CI 配置（4 文件） | 未读取 | CI 是否跑测试/扫描未知 |
| 前端 8 个页面的逐页交互审计 | 仅读 `App.tsx` / `client.ts` / `auth.tsx` / `Subscriptions.tsx` / `types.ts` + 全局 grep | `Dashboard` / `Channels` / `SchedulePage` / `Usage` / `Login` / `Register` / `ExtractPreview` 的 UI 逻辑未逐行审查 |
| 性能/容量评估 | 未做压测 | 抓取串行化（全局锁）、SQLite 单文件、`_news_db_for` 全目录扫描的容量上限未量化 |

---

## 7. 假设与待人工确认清单

| # | 假设/待确认 | 需要什么信息 |
|---|---|---|
| A1 | 假设 `newsradar/pyproject.toml` 是部署权威清单，`uv.lock` 为主要锁文件 | 团队确认实际使用的安装命令（`uv sync` 还是 `pip install -e`）；`poetry.lock` 是否可删 |
| A2 | 假设 `APP_ENV=prod` 时运维会显式设 `DEBUG=false` | 生产 `.env` 实际内容（本机不存在 `newsradar/.env`） |
| A3 | 假设 `local.db` 中 4 条渠道凭证对应的 webhook 仍在生效 | 需业务方到飞书后台核对并**主动轮换** |
| A4 | **[待确认]** `trendradar` 相对 upstream 是否真的零改动 | 需要 upstream 仓库 URL + 对应 tag（`6.10.0`）做 diff |
| A5 | **[待确认]** 依赖版本（`pytz==2026.1`、`boto3==1.42.76`、`requests==2.33.0`）是否真实存在于索引 | 需联网 `pip download --no-deps` 验证或提供内网源说明 |
| A6 | **[待确认]** 前端 Node 版本要求 | `package.json` 无 `engines`；需 CI/文档说明 |
| A7 | **[待确认]** `.github/` 中是否已有 lint/test/scan 流水线 | 需读取 `.github/workflows/*` |
| A8 | 推测（标注为推测）：`_crawl_lock` 的全局串行设计可能是有意的「保护上游非线程安全实现」，而非疏忽 | 需作者确认；若是，则应改为「按用户队列」而非全局锁，并写入注释 |
| A9 | **[待确认]** `output/news/*.db`（含 2025-12 示例数据、2026-10 真实数据）是否属于应入库资产 | 当前 `output/` 在 git 中（9 文件），若含真实抓取内容可能涉及版权/隐私 |
| A10 | 推测：`verify_required: False` 是刻意的阶段性简化 | 需产品确认邮箱验证的优先级；若不做，应删除 `/verify-email` 端点与 `aiosmtplib` 依赖，避免误导 |

---

### 附录 A · 证据索引（按文件）

| 文件 | 相关结论 |
|---|---|
| `newsradar/local.db` | C1（凭证入库，git 跟踪） |
| `newsradar/.gitignore` | C1（缺 `*.db`） |
| `newsradar/app/config.py` | C1 / H1 / H3 / L1（默认值与死配置） |
| `newsradar/app/services/crypto.py` | C1 / L7（静默降级） |
| `newsradar/app/main.py` | H2 / M5 / F18 |
| `newsradar/app/api/debug.py` | H1 / M4 / F14 |
| `newsradar/app/api/subscriptions.py` | M1 / F5 / F6 / F9 |
| `newsradar/app/services/channel_service.py` | H4 / M6 / L2 |
| `newsradar/app/schemas/channel.py` | M6 |
| `newsradar/app/adapters/pipeline_runner.py` | M2 / F9 / F16 / F17 |
| `newsradar/app/adapters/content_extractor.py` | F15 / H1（SSRF 落地实现） |
| `newsradar/app/models/user_schedule.py` | F11 / F12（死字段） |
| `newsradar/alembic/env.py` | L6 |
| `newsradar/docker-compose.yml` | F12 / M5 / L5 |
| `newsradar/Dockerfile` | M5 / L5 |
| `newsradar/frontend/src/api/client.ts` | L4 |
| `newsradar/frontend/src/pages/Subscriptions.tsx` | F9（轮询实现） |

---

**审查方式声明**：全程只读（`Read` / `Grep` / `Glob` 及无副作用的 `git ls-files`、`git log`、行数统计、以 `mode=ro` 打开的 sqlite 查询）。审查期间未创建、修改、删除任何被审查文件，未安装依赖，未向外部业务系统发起请求；涉及凭证处一律以 `<REDACTED>` 或主机名部分展示。
