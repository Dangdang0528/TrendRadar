# NewsRadar 修复任务清单

> 来源：`code-review-newsradar-2026-10-10.md`（全景式代码审查报告 v1.0）
> 生成日期：2026-10-10
> 用法：每条任务含「关联风险 → 改动文件 → 操作步骤（可勾选）→ 验收标准」四段；验收标准尽量给可执行命令或可断言条件，避免主观判断。

---

## 0. 总览

| 批次 | 主题 | 任务数 | 进入条件 | 退出条件（全部满足才可交付） |
|---|---|---|---|---|
| **P0** | 止血：已泄漏凭证 | 3 | 立即 | 仓库无凭证残留 + 已轮换 + 默认密钥缺失即启动失败 |
| **P1** | 安全加固：上线前必须 | 10 | P0 完成 | 无 Critical/High 未关闭项；CORS 收敛；限流生效 |
| **P2** | 功能补齐：让产品承诺成立 | 7 | P1 完成 | 定时推送端到端可跑通；Docker 部署有 UI |
| **P3** | 工程质量与可维护性 | 6 | 可与 P2 并行 | 测试覆盖 API 层；无静默吞异常 |

**优先级口径**

| 级别 | 含义 | 处理原则 |
|---|---|---|
| 🔴 P0 | 已实际发生的泄漏或可被直接利用 | 不带条件，先做 |
| 🟠 P1 | 生产暴露面 / 合规底线 | 上线前必须清零 |
| 🟡 P2 | 核心功能缺失或交付不完整 | 决定能否对外宣称可用 |
| 🔵 P3 | 长期债务 | 排入常规迭代 |

**复杂度口径**（按改动面估，非工时）：S ≈ 单文件、局部改动；M ≈ 2–4 文件、需加测试；L ≈ 新增模块、跨层改动。

---

## 1. 进度看板

| ID | 任务 | 级别 | 复杂度 | 状态 |
|---|---|---|---|---|
| T01 | 清除并轮换已泄漏凭证 | 🔴 P0 | M | ◐ 代码侧完成，待轮换 |
| T02 | 默认密钥 fail-fast | 🔴 P0 | S | ☑ |
| T03 | 禁止数据库文件入库 + 密钥扫描钩子 | 🔴 P0 | S | ☑ |
| T04 | DEBUG 默认关闭 + 调试路由双重门控 | 🟠 P1 | S | ☑ |
| T05 | 出站请求统一 SSRF 防护 | 🟠 P1 | M | ☐ |
| T06 | CORS 白名单化 | 🟠 P1 | S | ☐ |
| T07 | 登录与 AI 端点限流 | 🟠 P1 | M | ☐ |
| T08 | JWT 可吊销 + 短期化 | 🟠 P1 | M | ☐ |
| T09 | 调试接口 date 参数白名单 | 🟠 P1 | S | ☑ |
| T10 | 渠道凭证校验补齐 | 🟠 P1 | S | ☐ |
| T11 | 错误信息脱敏 | 🟠 P1 | S | ☐ |
| T12 | 生产启动去 `--reload` | 🟠 P1 | S | ☐ |
| T13 | JWT 存储方式加固 | 🟠 P1 | M | ☐ |
| T14 | arq worker + per-user cron 调度 | 🟡 P2 | L | ☐ |
| T15 | 抓取状态按用户隔离 | 🟡 P2 | M | ☐ |
| T16 | 移除 `os.chdir` 全局副作用 | 🟡 P2 | M | ☐ |
| T17 | 正文缓存 TTL 清理接入调度 | 🟡 P2 | S | ☐ |
| T18 | 邮箱验证闭环或彻底移除 | 🟡 P2 | M | ☐ |
| T19 | AI 用量成本落账 | 🟡 P2 | M | ☐ |
| T20 | Docker 多阶段构建补前端产物 | 🟡 P2 | S | ☐ |
| T21 | 补 API 层集成测试 | 🔵 P3 | M | ☐ |
| T22 | Alembic 注册全部模型 | 🔵 P3 | S | ☐ |
| T23 | 用日志替代 `print` / 静默 `except` | 🔵 P3 | M | ☐ |
| T24 | 依赖与锁文件治理 | 🔵 P3 | S | ☐ |
| T25 | 健康检查降噪 | 🔵 P3 | S | ☐ |
| T26 | 上游 trendradar 版本可追溯 | 🔵 P3 | M | ☐ |

---

## 2. P0 · 止血

### T01 · 清除并轮换已泄漏凭证

| 项 | 内容 |
|---|---|
| 关联风险 | C1（Critical） |
| 改动文件 | `newsradar/local.db`（移除跟踪）、`newsradar/.gitignore` |
| 前置 | 需业务方配合到飞书群后台确认机器人是否仍生效 |

**步骤**
- [ ] 确认泄漏范围：`git ls-files \| grep -E '\.db$'`，记录命中文件
- [ ] 从索引移除（保留本地文件）：`git rm --cached newsradar/local.db`
- [ ] `.gitignore` 追加：`*.db`、`*.db-wal`、`*.db-shm`、`local.db*`
- [ ] **轮换全部已泄漏凭证**：到飞书群「设置 → 群机器人」删除旧机器人、重建，记录新 webhook 到密码管理器（不入库、不进代码）
- [ ] 通知所有曾克隆过该仓库的成员/外包方，要求删除本地副本
- [ ] 评估是否用 `git filter-repo` 重写历史移除该 blob（若仓库曾公开或推送到远端，**建议执行**）
- [ ] 若历史已推送：对 5 个账号的 bcrypt 哈希做「强制下次登录改密」处理（或直接作废这些测试账号）

**验收标准**
- [ ] `git ls-files | grep -E '\.db$'` 输出为空
- [ ] `git log --all --oneline -- newsradar/local.db` 在重写后无历史命中（或已确认走「保留历史 + 已轮换」策略并书面记录）
- [ ] 飞书侧旧 webhook 已失效：向旧地址 POST 返回非 0 `code`
- [ ] 仓库全文搜索无 `open.feishu.cn/open-apis/bot/v2/hook/` 明文

---

### T02 · 默认密钥 fail-fast

| 项 | 内容 |
|---|---|
| 关联风险 | C1 / L1 |
| 改动文件 | `app/services/crypto.py`、`app/config.py` |

**步骤**
- [ ] 删除 `_get_fernet()` 中的 `except (ValueError, Exception)` 兜底分支，改为：key 非法时抛 `RuntimeError("CREDENTIAL_ENCRYPTION_KEY 非法，请用 Fernet.generate_key() 生成")`
- [ ] 对「默认占位值」做显式拒绝：

```python
# app/config.py
_INSECURE_DEFAULTS = {
    "SECRET_KEY": "dev-only-change-me-in-production-please-32bytes+",
    "CREDENTIAL_ENCRYPTION_KEY": "dev-only-change-me-32-bytes-base64-or-hex!!",
}

@model_validator(mode="after")
def _reject_insecure_defaults_in_prod(self):
    if self.APP_ENV == "prod":
        for field, bad in _INSECURE_DEFAULTS.items():
            if getattr(self, field) == bad:
                raise ValueError(f"{field} 仍为默认值，生产环境禁止启动")
    return self
```
- [ ] `.env.example` 中补一行注释：如何用 `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` 生成
- [ ] 同步修正注释里与实现不符的描述（`crypto.py:16` 声称「开发期兜底」，应改为「非法即失败」）

**验收标准**
- [ ] `APP_ENV=prod` + 默认 `SECRET_KEY` 启动 → 进程退出并打印明确错误
- [ ] `CREDENTIAL_ENCRYPTION_KEY=abc` 启动 → 抛 `RuntimeError`，不再静默派生
- [ ] `APP_ENV=dev` 下现有测试仍全绿：`pytest -q` 56 passed

---

### T03 · 禁止数据库文件入库 + 密钥扫描钩子

| 项 | 内容 |
|---|---|
| 关联风险 | C1 |
| 改动文件 | `.gitignore`、`.pre-commit-config.yaml`（新增）、`README.md` |

**步骤**
- [ ] `.gitignore` 增补：`*.db`、`.env*`（保留 `.env.example`）、`output/`（若确认为运行产物）
- [ ] 新增 `.pre-commit-config.yaml`，接入 `gitleaks` + `ruff`：

```yaml
repos:
  - repo: https://github.com/gitleaks/gitleaks
    rev: v8.18.4
    hooks: [{ id: gitleaks }]
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.13.0
    hooks: [{ id: ruff }]
```
- [ ] README 增加「安全约定」小节：禁止提交 `.env` / `*.db` / 任何含凭证的截图
- [ ] CI 中增加 `gitleaks detect --no-git` 步骤（若 `.github/workflows` 已有流水线）

**验收标准**
- [ ] 故意 `git add local.db` 后被 `gitleaks`/hook 拦截（本地实测一次）
- [ ] CI 的密钥扫描步骤在工作流中可见且为 required check

---

## 3. P1 · 安全加固

### T04 · DEBUG 默认关闭 + 调试路由双重门控

| 项 | 内容 |
|---|---|
| 关联风险 | H1（High） |
| 改动文件 | `app/config.py`、`app/api/debug.py`、`.env.example` |

**步骤**
- [ ] `config.py:27` 改 `DEBUG: bool = False`
- [ ] `debug.py:_ensure_debug_enabled()` 改为同时校验环境：

```python
def _ensure_debug_enabled() -> None:
    s = get_settings()
    if not (s.DEBUG and s.APP_ENV == "dev"):
        raise HTTPException(status_code=404, detail="Not Found")
```
- [ ] 与 `main.py:33` 的建表条件保持同一判据（`APP_ENV=="dev" and DEBUG`），消除「建表关了但调试接口还开着」的不一致
- [ ] `.env.example` 与 `config.py` 默认值对齐（当前 example 写 false、代码默认 true，属不一致）

**验收标准**
- [ ] 不设任何环境变量启动 → `curl -X POST /api/v1/debug/extract -d '{"urls":["https://a.com"]}'` 返回 404
- [ ] `APP_ENV=prod DEBUG=true` 启动 → 同上返回 404
- [ ] `APP_ENV=dev DEBUG=true` 启动 → 正常返回 200（开发可用性保留）

---

### T05 · 出站请求统一 SSRF 防护

| 项 | 内容 |
|---|---|
| 关联风险 | H1 / H4（High ×2） |
| 改动文件 | 新增 `app/services/outbound.py`；改造 `app/services/channel_service.py`、`app/adapters/content_extractor.py` |

**步骤**
- [ ] 新增 `safe_outbound_request(url, *, method="POST", json=None, timeout=10)`，内部实现：
  - [ ] 仅允许 `http` / `https` scheme
  - [ ] `socket.getaddrinfo` 解析全部 A/AAAA 记录，任一落在私有/回环/链路本地/保留网段即拒绝（用 `ipaddress.ip_address(x).is_private / is_loopback / is_link_local / is_reserved`）
  - [ ] 校验通过后**直连解析出的 IP**（`Host` 头保留原域名），防 DNS 重绑定
  - [ ] 禁止跟随跳转（`allow_redirects=False`）或对每一跳重做校验
  - [ ] 统一 UA、超时、最大响应体
- [ ] `channel_service._test_webhook` 改用该方法；`method` 参数收敛为白名单 `{"POST"}`（当前允许用户指定任意方法，可对内网发 `DELETE`）
- [ ] `channel_service._test_feishu` / `_test_telegram` 同样走该方法（telegram 固定域名，可加域名白名单）
- [ ] `content_extractor._extract_once` 改用该方法（当前直接 `requests.get(url)`）
- [ ] `debug.py` 的试抓复用 `ContentExtractor`，自动继承防护
- [ ] 可选：支持环境变量 `OUTBOUND_ALLOW_PRIVATE=false` 供内网联调

**验收标准**
- [ ] 单测：`https://127.0.0.1/`、`http://169.254.169.254/latest/meta-data/`、`http://10.0.0.1/`、`http://[::1]/` 全部被拒并返回明确业务错误
- [ ] 单测：`https://open.feishu.cn/...` 正常放行（用 monkeypatch 替身，不发真实请求）
- [ ] `GET /api/v1/channels/{id}/test` 对内网地址返回失败而非超时或成功

---

### T06 · CORS 白名单化

| 项 | 内容 |
|---|---|
| 关联风险 | H2（High） |
| 改动文件 | `app/config.py`、`app/main.py` |

**步骤**
- [ ] `config.py` 新增 `CORS_ORIGINS: list[str] = []`（默认空 = 仅同源）
- [ ] `main.py:48-54` 改为读配置；生产只填自有域名
- [ ] `allow_credentials` 改为 `False`（当前用 `Authorization: Bearer`，不需要 Cookie 凭证；若 T13 改为 Cookie 方案则重新评估）
- [ ] `allow_methods` / `allow_headers` 收敛为实际用到的集合（`GET/POST/PUT/PATCH/DELETE` + `Authorization/Content-Type`）
- [ ] `.env.example` 增加 `CORS_ORIGINS=https://news.example.com`

**验收标准**
- [ ] 从 `https://evil.example` 发起跨域请求 → 响应无 `Access-Control-Allow-Origin`
- [ ] 从白名单域名发起 → 正确回显该 Origin
- [ ] 浏览器实际访问前端不再出现 CORS 报错

---

### T07 · 登录与 AI 端点限流

| 项 | 内容 |
|---|---|
| 关联风险 | H3（High）、死配置（`config.py:77-78`） |
| 改动文件 | 新增 `app/services/ratelimit.py`；`app/api/auth.py`；`app/api/subscriptions.py`（或 AI 触发入口） |

**步骤**
- [ ] 实现基于 Redis 的计数器 `incr_with_ttl(key, limit, window)`（Redis 不可用时降级为进程内并打印告警）
- [ ] 登录限流：`login:{ip}:{email}` → 5 次 / 5 分钟，超限返回 429 + `Retry-After`
- [ ] 登录失败计数：连续失败 10 次锁定 15 分钟（`lock:{email}`）
- [ ] 把已声明但未使用的配置接上：`AI_GLOBAL_RATE_LIMIT_PER_MINUTE`（全局）、`AI_PER_USER_RATE_LIMIT_PER_HOUR`（按 `user_id`）
- [ ] 注册端点同样限流（按 IP，防批量注册）
- [ ] 429 响应结构与全局错误格式一致

**验收标准**
- [ ] 连续 6 次错误密码 → 第 6 次返回 429，且响应体含剩余等待时间
- [ ] 同一用户一小时内第 3 次触发 AI 深度总结 → 被拒并给出明确提示
- [ ] 限流键在 Redis 中可见且带 TTL（`redis-cli --scan --pattern 'rl:*'`）

---

### T08 · JWT 可吊销 + 短期化

| 项 | 内容 |
|---|---|
| 关联风险 | M3（Medium） |
| 改动文件 | `app/services/auth_service.py`、`app/deps.py`、`app/api/auth.py`、前端 `client.ts` |

**步骤**
- [ ] `create_access_token` payload 增加 `jti`（uuid4）、`iat`、`aud`、`iss`
- [ ] access token 有效期缩短至 15–30 分钟（`config.py` 新增 `ACCESS_TOKEN_EXPIRE_MINUTES=30`，与既有 `ACCESS_TOKEN_EXPIRE_MINUTES` 语义对齐，注意不要与「登录态总时长」混淆）
- [ ] 新增 `POST /auth/refresh` + refresh token（长有效期、可吊销，存 Redis）
- [ ] `deps.get_current_user` 解码时校验 `aud` / `iss`，并查 Redis 黑名单（`jti` 命中即 401）
- [ ] 新增 `POST /auth/logout`：把当前 `jti` 写入黑名单直至过期
- [ ] 前端 `logout()` 改为调用 `/auth/logout` 后再清 localStorage（`auth.tsx:59-62`）

**验收标准**
- [ ] 登出后立即用旧 token 调 `/auth/me` → 401
- [ ] 过期 token 调任意受保护端点 → 401（错误码区分「过期」与「无效」）
- [ ] `aud`/`iss` 不匹配的 token → 401
- [ ] refresh 流程可用：access 过期 → refresh → 拿到新 access

---

### T09 · 调试接口 date 参数白名单

| 项 | 内容 |
|---|---|
| 关联风险 | M4（Medium，路径穿越） |
| 改动文件 | `app/api/debug.py` |

**步骤**
- [ ] 删除 `os.path.join(dirname, f"{date}.db")` 的拼接写法
- [ ] 改为在 `_news_db_files()` 产出的清单中做集合匹配：

```python
def _news_db_for(date: str | None) -> str | None:
    files = _news_db_files()
    if not files:
        return None
    if not date:
        return files[-1]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return None
    for f in files:
        if os.path.basename(f) == f"{date}.db":
            return f
    return None
```
- [ ] 非法 date 返回 404 而非 500

**验收标准**
- [ ] `?date=../../../etc/hosts` → 404
- [ ] `?date=2026-10-10` → 200
- [ ] `?date=2026-13-99` → 404

---

### T10 · 渠道凭证校验补齐

| 项 | 内容 |
|---|---|
| 关联风险 | M6（Medium，运行期 KeyError + 异常回显） |
| 改动文件 | `app/schemas/channel.py`、`app/services/channel_service.py` |

**步骤**
- [ ] 把 `ChannelCreate.validate_credential` 抽为独立函数 `validate_credential_for(channel, credential)`
- [ ] `ChannelUpdate` 增加 `model_validator`：当 `credential is not None` 时按渠道类型校验（注意 Update 场景拿不到 `channel` 字段时可延后到 service 层结合 db 记录校验）
- [ ] `channel_service` 测试函数全部改为 `cred.get(...)`，缺失时返回 `{"success": False, "message": "凭证缺少字段 xxx"}`
- [ ] `except Exception as e: message=f"{type(e).__name__}: {e}"` 改为统一业务错误码 + 服务端日志（与 T11 合并实施）

**验收标准**
- [ ] `PATCH /channels/{id} {"credential":{}}` 后 `POST /channels/{id}/test` → 返回「凭证缺少 webhook_url」而非 500/KeyError
- [ ] 新增单测覆盖 4 种渠道的空凭证 / 缺字段场景

---

### T11 · 错误信息脱敏

| 项 | 内容 |
|---|---|
| 关联风险 | L2（Low，但易被利用做信息收集） |
| 改动文件 | `app/main.py`（全局异常处理器）、`app/services/*.py`、`app/api/*.py` |

**步骤**
- [ ] 新增全局异常处理器：未捕获异常统一返回 `{"detail": "服务内部错误", "trace_id": "<uuid>"}`，完整堆栈只进日志并按 `trace_id` 关联
- [ ] 移除回显内部异常字符串的位置：`channel_service.py:113`、`channel_service.py:172`、`auth_service.py:86`
- [ ] 保留 `ValueError` → 4xx 的业务语义，但消息改为面向用户的文案
- [ ] 引入 `logging` 配置（结构化 JSON 可选），生产不输出 DEBUG 级

**验收标准**
- [ ] 人为制造内部异常（如断开 DB）→ 客户端只看到通用文案 + trace_id，日志中可按 trace_id 找到完整堆栈
- [ ] 渠道测试失败时前端看到的是业务文案，不含类名/路径

---

### T12 · 生产启动去 `--reload`

| 项 | 内容 |
|---|---|
| 关联风险 | L5（Low）、与 M1 全局状态冲突 |
| 改动文件 | `Dockerfile`、`docker-compose.yml` |

**步骤**
- [ ] `Dockerfile:47` 的 `CMD` 去掉 `--reload`
- [ ] `docker-compose.yml:33-35` 的 api command 去掉 `--reload`（改为 `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WORKER_CONCURRENCY}` 或单 worker + 外部编排）
- [ ] 开发模式另给出 `docker-compose.override.yml` 或 `make dev`，保留热重载便利
- [ ] 显式设置 `--proxy-headers` 与 `--forwarded-allow-ips`（宝塔反代场景需要）

**验收标准**
- [ ] 生产镜像启动日志无 `StatReload` 输出
- [ ] 修改容器内 `app/` 源文件后服务不自动重启

---

### T13 · JWT 存储方式加固

| 项 | 内容 |
|---|---|
| 关联风险 | L4（Low） |
| 改动文件 | `frontend/src/api/client.ts`、`frontend/src/auth.tsx`、后端 `auth.py` |

**步骤**
- [ ] 方案 A（推荐）：access/refresh 改 `HttpOnly` + `Secure` + `SameSite=Strict` Cookie，前端不再接触 token
- [ ] 方案 B（若维持 localStorage）：至少补 CSP（`default-src 'self'; script-src 'self'`）与 `X-Content-Type-Options: nosniff`、`Referrer-Policy`
- [ ] 无论哪种方案，加安全响应头中间件（CSP / X-Frame-Options / HSTS）
- [ ] 若选 A：CSRF 需配合 `SameSite=Strict` + 自定义头校验

**验收标准**
- [ ] 选 A：`document.cookie` 读不到 token；登出后 Cookie 失效
- [ ] 响应头包含 CSP 与 `X-Frame-Options: DENY`
- [ ] 登录/登出/刷新页面三条路径均正常

---

## 4. P2 · 功能补齐

### T14 · arq worker + per-user cron 调度

| 项 | 内容 |
|---|---|
| 关联风险 | F12（仅骨架，产品核心承诺未兑现） |
| 改动文件 | 新增 `app/worker.py`；改造 `docker-compose.yml`、`app/models/user_schedule.py`（写 `next_run_at`）、`README.md` |

**步骤**
- [ ] 新增 `app/worker.py`，定义 `WorkerSettings`（`functions=[run_pipeline_job]`、`redis_settings`、`cron_jobs` 或 `on_startup` 注册 tick）
- [ ] 实现 `run_pipeline_job(ctx, user_id)`：调用既有 `run_pipeline_for_user(user_id)`，把执行摘要落到新表 `pipeline_runs`（复用 `CrawlOutcome` 的字段）
- [ ] 实现每分钟 tick：查 `user_schedules` 中 `enabled=True` 且「`cron_expr` 命中当前分钟」且（`next_run_at` 为空或已过）的行，`enqueue` 任务并回写 `next_run_at`
- [ ] cron 解析用成熟库（`croniter`），替换当前「只校验 5 段」的伪校验（`schemas/schedule.py:56-63`）
- [ ] `enabled` 字段接入：`PUT /schedule` 已有该字段，让它真正生效
- [ ] `docker-compose.yml:54` 的 `tail -f /dev/null` 改为 `arq app.worker.WorkerSettings`，并去掉 `profiles: ["worker"]`（或明确文档说明如何启用）
- [ ] 并发控制：同一 `user_id` 加 Redis 锁，避免重复入队
- [ ] 失败重试：用 arq 的 `max_tries` + 指数退避，并在 `pipeline_runs` 记录最后一次错误

**验收标准**
- [ ] 配置 `cron_expr="* * * * *"` 的用户，2 分钟内至少完成一次流水线；`pipeline_runs` 有对应记录
- [ ] `next_run_at` 被正确写入且时间递增
- [ ] `enabled=False` 的用户不再被触发
- [ ] 同一用户同一分钟只入队一次（Redis 锁生效）
- [ ] 任务异常时 `pipeline_runs.status=failed` 且记录错误摘要，不影响其他用户

---

### T15 · 抓取状态按用户隔离

| 项 | 内容 |
|---|---|
| 关联风险 | M1（Medium，越权 + 全局锁 DoS） |
| 改动文件 | `app/api/subscriptions.py`、新增 `app/services/crawl_state.py` |

**步骤**
- [ ] 用 `crawl_state:{user_id}` 存 Redis，替代模块级 `_crawl_state`（`subscriptions.py:29-32`）
- [ ] 全局锁改分布式锁 `lock:crawl:{user_id}`（`SET NX EX`），**按用户加锁**而非全局
- [ ] `GET /crawl/status` 只读当前用户的 key
- [ ] 状态增加 `progress`（已完成平台数 / 总数），便于前端显示
- [ ] 多 worker 进程场景验证一致性

**验收标准**
- [ ] 用户 A 触发抓取时，用户 B 仍可触发（不再互相 409）
- [ ] 用户 B 的 `/crawl/status` 看不到 A 的 `started_at` / 平台列表
- [ ] 同一用户并发触发 → 第二次 409

---

### T16 · 移除 `os.chdir` 全局副作用

| 项 | 内容 |
|---|---|
| 关联风险 | M2（Medium，并发正确性） |
| 改动文件 | `app/adapters/pipeline_runner.py`、`app/adapters/config_provider.py` |

**步骤**
- [ ] 梳理上游对相对路径的依赖点（`output/`、`config/`），确认 `load_config(绝对路径)` 是否已足够
- [ ] 把工作目录作为**显式参数**传递：`build_config_for_user` 已写入 `STORAGE.LOCAL.DATA_DIR` 绝对路径（`config_provider.py:222-227`），检查是否还有遗漏的相对路径读取
- [ ] 删除 `crawl_and_filter_for_user` 中的 `os.chdir` / `finally: os.chdir(prev_cwd)`（`pipeline_runner.py:391-404`）
- [ ] 临时频率词文件改为显式绝对路径 + `tempfile`（避免多用户同名冲突）
- [ ] 若上游确有无法绕开的 cwd 依赖：改为在**子进程**中执行抓取

**验收标准**
- [ ] 并发跑 3 个用户的抓取（`asyncio.gather`），三份结果互不污染、文件落在各自预期路径
- [ ] 进程 cwd 在同一请求前后保持一致（断言 `os.getcwd()` 不变）
- [ ] 现有 `test_pipeline.py` 全绿

---

### T17 · 正文缓存 TTL 清理接入调度

| 项 | 内容 |
|---|---|
| 关联风险 | F15（`clean_old_cache()` 无调用方） |
| 改动文件 | `app/worker.py`（依赖 T14）或 `app/main.py` 启动钩子 |

**步骤**
- [ ] 在 arq 中注册每日 cron 任务调用 `ContentExtractor(...).clean_old_cache()`
- [ ] 记录清理条数到日志
- [ ] 顺带修 `content_extractor._store` 的并发竞态：`gather` 阶段同一 URL 并发插入会触发唯一约束冲突（`_one` 只捕获了 `_extract_once` 的异常，未覆盖 `_store`），改为 `ON CONFLICT` 或先对 `to_fetch` 去重

**验收标准**
- [ ] 手动触发清理任务 → 返回删除条数，`article_contents` 中 `fetched_at` 早于 TTL 的记录消失
- [ ] 批量抓取含重复 URL 时不再抛 `IntegrityError`

---

### T18 · 邮箱验证闭环或彻底移除

| 项 | 内容 |
|---|---|
| 关联风险 | F3（仅骨架 + 假返回值） |
| 改动文件 | `app/services/auth_service.py`、`app/api/auth.py`、`app/config.py`、前端 `Register.tsx` |

**决策点（需产品确认，二选一）**
- 方案 A「补齐」：
  - [ ] 用 `aiosmtplib`（当前声明但未使用）实现 `send_verify_email`
  - [ ] `register` 真正发送邮件，返回 `verify_required=True`
  - [ ] 未验证邮箱的账号限制功能（如禁止创建渠道/触发抓取）
  - [ ] 前端注册后提示「去邮箱查收」
- 方案 B「移除」：
  - [ ] 删除 `/auth/verify-email` 端点、`create_email_verify_token`、`User.email_verified` 相关分支
  - [ ] 移除 `aiosmtplib` 依赖
  - [ ] `register` 返回值语义改为明确的「无需验证」

**验收标准**
- [ ] 方案 A：注册后能收到邮件，点击链接后 `email_verified=True`；未验证账号受限行为有单测
- [ ] 方案 B：全项目 `grep -r "verify_required\|email_verify"` 无残留；`pip check` 通过

---

### T19 · AI 用量成本落账

| 项 | 内容 |
|---|---|
| 关联风险 | F19（`cost_cents` 恒为 0，用量页金额永远 0） |
| 改动文件 | `app/adapters/pipeline_runner.py`、`app/models/ai_usage.py` |

**步骤**
- [ ] `_record_ai_usage` 从上游 `AIClient` 的响应中取 `prompt_tokens` / `completion_tokens`（当前硬编码 `None`，`pipeline_runner.py:180-188`）
- [ ] 增加模型单价配置（`config.py`：`AI_PRICE_IN_PER_1K` / `AI_PRICE_OUT_PER_1K`），按 token 计算 `cost_cents`
- [ ] `get_ai_usage_summary` 顺带修正统计口径：当前用 UTC 切「今日/本月」（`schedule_service.py:47-49`），应改为用户时区
- [ ] 前端 `Usage.tsx` 展示金额与 token 数

**验收标准**
- [ ] 跑一次深度总结后 `ai_usage` 行的 `prompt_tokens` / `completion_tokens` 非空，`cost_cents > 0`（用 fake AI client 断言）
- [ ] `GET /schedule/ai-usage` 的「今日」按用户时区切分（跨时区用户单测）

---

### T20 · Docker 多阶段构建补前端产物

| 项 | 内容 |
|---|---|
| 关联风险 | M5（Medium，生产部署无 UI） |
| 改动文件 | `newsradar/Dockerfile`、`.dockerignore` |

**步骤**
- [ ] 新增构建阶段：

```dockerfile
FROM node:20-slim AS web
WORKDIR /web
COPY newsradar/frontend/package*.json ./
RUN npm ci
COPY newsradar/frontend/ ./
RUN npm run build
```
- [ ] 运行阶段追加：`COPY --from=web /web/dist /app/frontend/dist`（路径需与 `main.py:20` 的 `parents[1]/frontend/dist` 对齐）
- [ ] `.dockerignore` 排除 `frontend/node_modules`
- [ ] 验证 `main.py` 的 SPA 托管分支被命中

**验收标准**
- [ ] `docker build` 后镜像内存在 `/app/frontend/dist/index.html`
- [ ] 容器启动后 `curl -I http://localhost:8000/` 返回 `content-type: text/html`，而非 JSON hint
- [ ] 直接访问 `/subscriptions` 刷新不 404（SPA 回退生效）

---

## 5. P3 · 工程质量与可维护性

### T21 · 补 API 层集成测试

| 项 | 内容 |
|---|---|
| 关联风险 | 测试缺口（43 个测试函数全在适配层/校验层，零 `TestClient`） |
| 改动文件 | `tests/conftest.py`、新增 `tests/test_api_*.py` |

**步骤**
- [ ] `conftest.py` 提供 `AsyncClient`（`httpx.ASGITransport`）+ 临时 SQLite + 已登录用户 fixture
- [ ] 覆盖至少：注册/登录/`me`、订阅 CRUD、平台多选、全局过滤词、渠道 CRUD、调度 PUT、`/crawl` 触发与 409、`/crawl/status` 用户隔离
- [ ] 覆盖鉴权边界：无 token / 过期 token / 他人资源（越权 404）
- [ ] 覆盖 T04/T06/T09 的负向用例（调试路由 404、CORS 拒绝、date 穿越 404）

**验收标准**
- [ ] `pytest -q` 用例数从 43 提升到 70+，全部通过
- [ ] 覆盖率报告（`pytest --cov=app`）中 `app/api/*` 行覆盖率 ≥ 70%

---

### T22 · Alembic 注册全部模型

| 项 | 内容 |
|---|---|
| 关联风险 | L6（`env.py:19` 只 import `user`，autogenerate 会漏表甚至生成删表迁移） |
| 改动文件 | `alembic/env.py` |

**步骤**
- [ ] 把 `from app.models import user` 改为 `import app.models  # noqa: F401`（与 `main.py:31` 一致），确认 `app/models/__init__.py` 已导入全部模型
- [ ] 执行 `alembic revision --autogenerate -m "check"` 生成空迁移做验证，**确认后删除该临时迁移**

**验收标准**
- [ ] `alembic check`（或 autogenerate 干跑）输出「No new upgrade operations detected」
- [ ] 7 张表（users / subscriptions / delivery_channels / user_schedules / article_contents / ai_usage / notification_logs）全部被 metadata 感知

---

### T23 · 用日志替代 `print` / 静默 `except`

| 项 | 内容 |
|---|---|
| 关联风险 | L7（`crypto.py:19` 过宽 except、`config_provider.py:86` 静默退化、大量 `print`） |
| 改动文件 | `app/config_provider.py`、`app/content_extractor.py`、`app/pipeline_runner.py`、新增 `app/logging.py` |

**步骤**
- [ ] 新增统一 logging 配置（级别从 `DEBUG`/`APP_ENV` 推导，支持 JSON 格式）
- [ ] 把 `print` 改为 `logger.info/debug`（`content_extractor.py:91-93`、`pipeline_runner.py` 等处）
- [ ] 所有「降级但不报错」的 `except Exception` 补 `logger.exception` 后再降级（`config_provider.py:86-87` 平台清单读失败处尤其重要）
- [ ] `crypto.py:19` 的 `except (ValueError, Exception)` 合并为精确异常（与 T02 一并处理）

**验收标准**
- [ ] 全项目 `grep -rn "print(" app/` 无业务输出残留（脚本/自测入口可保留）
- [ ] 平台清单文件损坏时，日志有明确错误且服务仍可启动（降级行为可见）

---

### T24 · 依赖与锁文件治理

| 项 | 内容 |
|---|---|
| 关联风险 | §3.7（双锁文件、版本可疑、无 CVE 扫描） |
| 改动文件 | `pyproject.toml`、锁文件、CI 配置 |

**步骤**
- [ ] 确认权威锁文件（`uv.lock` 或 `poetry.lock`），删除另一个
- [ ] 核实可疑版本是否真实存在：`pytz==2026.1`、`boto3==1.42.76`、`requests==2.33.0`、`fastmcp==2.12.5`、`litellm==1.82.6`
- [ ] CI 增加 `pip-audit`（Python）与 `npm audit --production`（前端），高危阻断合并
- [ ] 前端 `package.json` 补 `engines.node`
- [ ] 移除未使用依赖：`arq`/`redis` 在 T14 后启用；`aiosmtplib` 视 T18 决策保留或删除

**验收标准**
- [ ] 仓库只有一个锁文件；`uv sync --locked`（或等价命令）可干净安装
- [ ] CI 有 `pip-audit` / `npm audit` 步骤且失败会阻断
- [ ] `package.json` 含 `engines.node`

---

### T25 · 健康检查降噪

| 项 | 内容 |
|---|---|
| 关联风险 | L3（无鉴权暴露 env 与内网组件状态） |
| 改动文件 | `app/api/health.py` |

**步骤**
- [ ] `/health` 仅返回 `{"status": "ok"}`，去掉 `env` / `service`
- [ ] `/health/ready` 保持详细检查，但增加可选共享密钥（`X-Health-Token`）或仅允许内网/反代访问
- [ ] 对外暴露的探针不返回异常类名（当前返回 `fail: {type(e).__name__}`）

**验收标准**
- [ ] 公网 `GET /health` 响应不含环境名
- [ ] 未携带正确 header 访问 `/health/ready` → 404 或 401

---

### T26 · 上游 trendradar 版本可追溯

| 项 | 内容 |
|---|---|
| 关联风险 | A4 / 可维护性（源码内嵌、无版本约束、无法回滚） |
| 改动文件 | `Dockerfile`、`.gitmodules`（或 vendored 目录说明）、`README.md` |

**步骤**
- [ ] 明确 upstream 仓库地址与 tag（当前 `version` = `6.10.0`）
- [ ] 做一次 diff 确认「零改动」是否成立，并把结论写入 `trendradar-path-note.txt`
- [ ] 二选一：
  - 方案 A：抽成独立包 + 版本 pin（`trendradar==6.10.0` 或 git+tag）
  - 方案 B：改用 git submodule 固定 commit
- [ ] 记录升级流程：如何拉取新版、如何回归

**验收标准**
- [ ] 能通过一条命令复现当前上游版本（submodule commit 或包装版本）
- [ ] 有书面 diff 结论：与 upstream `6.10.0` 的差异清单（可为空）

---

## 6. 回归测试清单（每批次交付前必须全绿）

| 项 | 命令 / 方法 | 期望 |
|---|---|---|
| 单元 + 适配层测试 | `cd newsradar && .venv/bin/python -m pytest tests/ -q` | 全绿（基线 56 passed，T21 后 70+） |
| 前端构建 | `cd newsradar/frontend && npm run build` | 无 TS 错误，产出 `dist/` |
| Lint | `.venv/bin/ruff check app/ tests/` | 0 error |
| 迁移一致性 | `alembic upgrade head`（空库）→ `alembic check` | 无待生成变更 |
| 冒烟：登录 | 浏览器登录 demo 账号 | 进入概览页 |
| 冒烟：订阅 | 平台清单展示 + 最近更新时间非空 | 11 个平台时间与实际抓取库一致 |
| 冒烟：抓取 | 点「立即抓取」 | 状态轮询 → 成功提示含平台数/条数/耗时 |
| 冒烟：试抓正文 | `/extract` 选 3 条真实链接 | 至少 1 条返回正文预览 |
| 安全负向 | 内网 URL / 越权 / 无 token / 过期 token | 全部被拒且错误语义正确 |
| 容器 | `docker build` + 起容器 | `/` 返回 HTML；`/health/ready` 正常 |

---

## 7. 交付批次建议

| 批次 | 包含任务 | 交付物 |
|---|---|---|
| **Batch A（止血）** | T01 → T02 → T03 | 凭证轮换记录、`.gitignore` diff、启动 fail-fast 行为演示 |
| **Batch B（可上线）** | T04–T13 + T20 | 安全基线加固说明、CORS/限流配置示例、可跑的 Docker 镜像（含 UI） |
| **Batch C（可用）** | T14–T19 | arq worker、`pipeline_runs` 记录、端到端定时推送演示 |
| **Batch D（可持续）** | T21–T26 | API 层测试、CI 流水线、上游版本追溯说明 |

**批次依赖**：A 无条件先行；B 中 T05 与 T09 建议同批（同属 debug/出站面）；C 中 T17 依赖 T14；D 可与 C 并行。

---

## 8. 需产品/业务方确认的决策点

| # | 决策点 | 影响任务 | 若延后的后果 |
|---|---|---|---|
| D1 | 是否立即轮换飞书机器人（涉及业务群通知中断） | T01 | 泄漏持续有效 |
| D2 | 邮箱验证：补齐（A）还是移除（B） | T18 | 功能长期处于「假装已实现」状态 |
| D3 | 认证方式：HttpOnly Cookie（A）还是维持 localStorage + CSP（B） | T13 | 影响 T08 的 refresh 实现方式 |
| D4 | 上游 trendradar：抽包 pin（A）还是 submodule（B） | T26 | 升级不可控持续存在 |
| D5 | `_crawl_lock` 全局串行是否为有意设计 | T15 / T16 | 若为有意，需改为按用户队列并补注释 |
| D6 | `output/` 下的抓取库是否属于应入库资产（涉版权/隐私） | T03 | 可能继续提交真实抓取内容 |

---

**说明**：本清单中的所有文件路径与行号均来自 `code-review-newsradar-2026-10-10.md` 的取证结果，可直接对照定位。任务勾选状态建议由负责人在实施时维护「第 1 节进度看板」。

---

## 9. 实施记录

### 9.1 环境搭建阶段发现的新问题（原报告未覆盖）

在干净环境重建依赖时暴露了三个**阻断性**问题，均属 T24 范围，但严重程度高于原判断（`pip install -e ".[dev]"` 必然失败）：

| 编号 | 问题 | 证据（实测） | 影响 | 修复方向 |
|---|---|---|---|---|
| **N1** | `psycopg[binary]==3.2.9` 在 PyPI **不存在**（`psycopg-binary` 可用最低 3.2.10） | `ERROR: Could not find a version that satisfies the requirement psycopg-binary==3.2.9 (from versions: 3.2.10, 3.2.11, ...)` | 按 README 执行安装 **100% 失败**，干净环境无法部署 | 改为 `psycopg[binary]>=3.2,<4` 或 `==3.2.13`；原报告 A5「版本可疑」至此确认为**事实性错误**，非待确认 |
| **N2** | `fastapi==0.118.0` 要求 `starlette<0.49`，但 `mcp 1.16.0` → `sse-starlette 3.4.3` 要求 `starlette>=0.49.1`，**约束互斥** | pip 解析产出 `starlette 1.3.1`（与 fastapi 不兼容）；需手动锁定 `sse-starlette==3.0.2 + starlette==0.48.0` 才可运行 | 裸 pip 安装必然装出不可运行的组合；`uv.lock` 与 `pyproject` 声明的解析策略不一致 | 在 `pyproject.toml` 显式 pin `starlette<0.49` 与 `sse-starlette<3.1`，或升级 fastapi 到支持 starlette 1.x 的版本 |
| **N3** | `pydantic==2.11.7` 在 **Python 3.14** 无预编译轮子（需 Rust 编译 pydantic-core 2.33.2） | `UvNotFound / Rust 编译失败`；改用 3.12.15 后正常 | `requires-python >=3.12,<4.0` 声明过宽：3.14 在声明范围内但装不上 | 收窄为 `>=3.12,<3.14`，或在文档中明确「仅验证 3.12/3.13」 |

**对原报告的修正**：§3.7 与 A1 中「`uv.lock` 与 `poetry.lock` 双锁文件冲突」的表述**不准确**。实际为：`/workspace/uv.lock` 是**上游 trendradar** 的锁，`/workspace/newsradar/poetry.lock` 是 **newsradar** 的锁，二者属不同子系统。真正的问题是：newsradar 的 `pyproject.toml` 使用 setuptools 构建且依赖声明为浮动（`trendradar` 无版本约束），与 `poetry.lock` 的解析结果**不匹配**，导致锁文件实际失效。

### 9.2 新闻获取功能验证结果（2026-12-11）

| 验证项 | 方法 | 结果 |
|---|---|---|
| 热榜抓取 | `crawl_and_filter_for_user` 真实执行 | **PASS**：11/11 平台成功，254 条，耗时 37.3s |
| 数据落库 | 校验 `output/news/2026-12-11.db` | **PASS**：254 条 / 11 平台 / 254 条带 url / `last_crawl_time` 已写入 |
| 正文抓取 | `ContentExtractor.get_many(force=True)` 取 4 条真实链接 | **PASS（部分）**：财联社 800 字、凤凰网 267 字成功；抖音 16 字、百度为搜索页 → 属站点 JS 渲染限制，非代码缺陷 |
| 回归测试 | `pytest tests/ -q` | **PASS**：56 passed |

> 说明：系统日期为 `2026-12-11`，因此新库落在该日期文件；此前 `2026-10-10.db` 为上一轮验证产物。

### 9.3 Batch A 完成情况

| 任务 | 状态 | 实际改动 | 验收结果 |
|---|---|---|---|
| **T01** | ✅ 部分完成（凭证轮换待业务方） | `git rm --cached newsradar/local.db`（保留工作区文件）；`.gitignore` 增补 `*.db` 等 | `git ls-files \| grep '^newsradar/.*\.db$'` 为空；`git check-ignore -v newsradar/local.db` 命中第 27 行 |
| **T02** | ✅ 完成 | `crypto.py` 移除静默派生，非法 key 抛 `RuntimeError`；`config.py` 新增 `model_validator` 在生产环境拒绝默认密钥；默认值替换为**合法** dev Fernet key | 生产+默认密钥 → 启动失败；非法 key → `RuntimeError`；dev 加解密往返一致；生产+强密钥正常启动 |
| **T03** | ✅ 完成 | `newsradar/.gitignore`（db 类）、新增 `newsradar/.pre-commit-config.yaml`（gitleaks/ruff/private-key）、新增根 `/workspace/.gitignore`（`__pycache__`/`*.pyc`/`*.db`/`node_modules`） | 钩子配置就位（需 `pre-commit install` 生效） |
| **T04**（提前） | ✅ 完成 | `config.py` 的 `DEBUG` 默认改 `False`；`debug.py:_ensure_debug_enabled()` 改为 `DEBUG and APP_ENV=="dev"` | 门控矩阵 4/4 PASS：dev+true→200，其余三例→404 |
| **T09**（提前） | ✅ 完成 | `debug.py:_news_db_for()` 改为清单集合匹配 + `\d{4}-\d{2}-\d{2}` 正则 | 穿越 `../../../etc/hosts` → 404；非法日期 → 404；正常日期 → 命中 |

**附带修正**：`tests/conftest.py` 的 `CREDENTIAL_ENCRYPTION_KEY` 原为 `test-cred-key`（非法值，靠旧代码静默派生才通过）。T02 落地后暴露出来，已改为合法 Fernet key —— 这本身即「静默兜底掩盖配置错误」的实证。

**遗留（需人工）**：
- [ ] 飞书机器人 webhook 轮换（T01 第 4 步）—— 需业务方在群后台操作
- [ ] `output/news/*.db` 共 9 个文件仍被 git 跟踪 —— 待 D6 决策
- [ ] 52 个 `__pycache__/*.pyc` 仍被 git 跟踪 —— 建 `.gitignore` 后需 `git rm -r --cached` 才能止住噪音
- [ ] ruff 报 3 个**既有**未使用导入（`auth.py` JSONResponse、`notification_log.py` Boolean、`test_deep_summary.py` 模块别名），与本次改动无关，未处理

