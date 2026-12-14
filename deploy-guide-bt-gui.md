# NewsRadar 宝塔面板 · 图形界面部署（不用命令行）

> 全程在宝塔面板里点鼠标完成，只有「粘贴 YAML / 填输入框」需要键盘。
> 适用：宝塔 9.x + Docker 管理器插件。
> 命令行版（含原理与排障）见 [deploy-guide-bt-panel.md](deploy-guide-bt-panel.md)。

---

## 0. 准备

| 项 | 说明 |
|---|---|
| 宝塔版本 | 建议升级到 **9.x 最新版**（旧版 Docker 管理器没有「编排/Compose」功能） |
| Docker | 软件商店 → 搜索「Docker」→ 安装「Docker 管理器」→ 打开后按提示安装 Docker 服务 |
| 端口 | 安全/防火墙只放行 **80、443**；8000 不对外开放（本方案只绑定本机） |
| 内存 | ≥ 2 GB（首次构建镜像较吃内存） |
| 域名 | 已解析到服务器 IP |

---

## 1. 上传并解压代码

1. 宝塔左侧「文件」→ 进入 `/www/wwwroot/`
2. 点「新建目录」，建 `newsradar-project`
3. 进入该目录 → 点「上传」→ 选择 `newsradar-project-20261213.tar.gz`
4. 上传完成后，对着压缩包点右键 →「解压」→ 解压到当前目录
5. 确认目录里能看到：`trendradar/`、`config/`、`mcp_server/`、`pyproject.toml`、`newsradar/`

> 如果解压后多出一层同名文件夹，把里面的内容全部剪切到 `newsradar-project` 根目录即可。

---

## 2. 准备 .env（密钥已预生成）

1. 进入 `newsradar/` 目录
2. 找到文件 `.env.btpanel` → 右键「重命名」→ 改成 `.env`
3. 右键 `.env` →「编辑」，只改这两项（其余保持原样）：
   - `APP_BASE_URL=https://你的域名`（例如 `https://news.example.com`）
   - 需要 AI 深度总结时，取消 `AI_API_KEY` 前面的 `#` 并填入 Key（不填也能正常抓取推送）
4. 保存

> `SECRET_KEY` 与 `CREDENTIAL_ENCRYPTION_KEY` 已经是随机生成值，**不要修改**。
> 其中 `CREDENTIAL_ENCRYPTION_KEY` 一旦启用后再换，已保存的渠道凭证会解不开。

---

## 3. 用「编排（Compose）」一键起 4 个容器

左侧「Docker」→「编排」（部分版本叫 **Compose**）→「添加」：

- 名称：`newsradar`
- YAML：粘贴下面内容

**粘贴后先改数据库密码**：把下面 3 处 `Nr_ChangeMe_2026` 换成你自己的强密码（`api`、`worker` 的 `DATABASE_URL` 各一处，`db` 的 `POSTGRES_PASSWORD` 一处），三处必须完全一致。

```yaml
services:
  api:
    build:
      context: /www/wwwroot/newsradar-project
      dockerfile: newsradar/Dockerfile
    image: newsradar:prod
    container_name: newsradar-api
    env_file: /www/wwwroot/newsradar-project/newsradar/.env
    environment:
      - DATABASE_URL=postgresql+psycopg://newsradar:Nr_ChangeMe_2026@db:5432/newsradar
      - REDIS_URL=redis://redis:6379/0
      - TRENDRADAR_WORK_DIR=/app/vendor
    ports:
      - "127.0.0.1:8000:8000"
    volumes:
      - newsradar_output:/app/vendor/output
    depends_on:
      db:
        condition: service_healthy
      redis:
        condition: service_started
    restart: unless-stopped
    command: >
      sh -c "alembic upgrade head &&
             uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1"

  worker:
    image: newsradar:prod
    container_name: newsradar-worker
    env_file: /www/wwwroot/newsradar-project/newsradar/.env
    environment:
      - DATABASE_URL=postgresql+psycopg://newsradar:Nr_ChangeMe_2026@db:5432/newsradar
      - REDIS_URL=redis://redis:6379/0
      - TRENDRADAR_WORK_DIR=/app/vendor
    volumes:
      - newsradar_output:/app/vendor/output
    depends_on:
      - api
      - db
      - redis
    restart: unless-stopped
    command: ["arq", "app.worker.WorkerSettings"]

  db:
    image: postgres:16-alpine
    container_name: newsradar-db
    environment:
      - POSTGRES_USER=newsradar
      - POSTGRES_PASSWORD=Nr_ChangeMe_2026
      - POSTGRES_DB=newsradar
    volumes:
      - newsradar_pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U newsradar -d newsradar"]
      interval: 5s
      timeout: 3s
      retries: 10
    restart: unless-stopped

  redis:
    image: redis:7-alpine
    container_name: newsradar-redis
    volumes:
      - newsradar_redisdata:/data
    restart: unless-stopped

volumes:
  newsradar_pgdata:
  newsradar_redisdata:
  newsradar_output:
```

点「部署 / 启动」。首次会构建镜像并安装前后端依赖，**需要等几分钟**，构建日志可在编排详情里查看。

> 构建已默认使用国内镜像（apt/pip 阿里云、npm npmmirror）。如果长时间卡在下载并报超时，直接再点一次「重建 / 重新部署」重试即可。

> 若面板没有「编排/Compose」入口：先在软件商店把「Docker 管理器」和宝塔本体升级到最新版；
> 仍没有则只能用终端版，见 [deploy-guide-bt-panel.md](deploy-guide-bt-panel.md) §5。

---

## 4. 确认容器状态

左侧「Docker」→「容器」，应看到 4 个都在运行：

| 容器名 | 作用 |
|---|---|
| `newsradar-api` | 网站 + 接口（首次启动自动建表/迁移） |
| `newsradar-worker` | 每分钟检查调度，到点抓取并推送 |
| `newsradar-db` | PostgreSQL 数据库 |
| `newsradar-redis` | 任务队列 |

看日志（点容器右侧「日志」）：

- `newsradar-api`：看到 `Uvicorn running`，且上面有 `alembic` 迁移日志
- `newsradar-worker`：出现「worker 就绪」即调度已启动
- 若容器反复重启，先看日志：多为 `.env` 文件名不对或数据库密码三处不一致

---

## 5. 域名 + 反向代理

1. 左侧「网站」→「添加站点」→ 填域名（如 `news.example.com`）→ PHP 版本选「纯静态」→ 提交
2. 点该站点 →「反向代理」→「添加反向代理」：
   - 代理名称：`newsradar`
   - 目标 URL：`http://127.0.0.1:8000`
   - 发送域名：`$host`
   - 提交
3. 在同一页面点「配置文件」，在 `location /` 里补两行（AI 总结可能耗时较长）：

```nginx
proxy_read_timeout 300s;
proxy_send_timeout 300s;
```

4. 站点 →「SSL」→「Let's Encrypt」→ 申请证书 → 开启「强制 HTTPS」

---

## 6. 安全设置（都在面板里点）

- 「安全」：只放行 80、443。本方案 8000 已绑定 `127.0.0.1`，外网访问不到；**不要**放行 5432/6379（数据库/Redis 未对外映射）
- 「文件」→ `newsradar/.env` 右键「权限」→ 设为 `600`
- 数据库密码只在第 3 步的 YAML 里改（3 处同步），改完在编排页点「重建/重新部署」

---

## 7. 上线验收（浏览器完成）

1. 打开 `https://你的域名/health/ready` → 显示 `{"status":"ok",...}`
2. 打开 `https://你的域名/` → 注册账号并登录
3. 「订阅」页 → 点「立即抓取」→ 等待出结果
4. 「渠道」页 → 添加飞书/邮箱/Webhook → 点「测试」→ 能收到当前榜单
5. 「调度」页 → 设一个 2 分钟后的时间 → 等待 →「投递记录」出现 `schedule` 记录
6. 「事件聚合」页有统计；「外部推送」页可生成令牌（给自建爬虫用）

---

## 8. 日常运维（图形界面）

| 操作 | 位置 |
|---|---|
| 启停 / 重启 | Docker → 容器 → 对应容器右侧操作按钮 |
| 看实时日志 | Docker → 容器 → 「日志」 |
| 升级代码 | 文件上传新压缩包覆盖解压 → Docker → 编排 → 该项目「重建」 |
| 改配置 | 文件 → `newsradar/.env` 编辑 → 编排页「重建」 |
| 备份 | 文件 → 对 `/www/wwwroot/newsradar-project` 右键「压缩」下载；`.env` 单独留存 |
| 恢复 | 上传备份包解压 → 编排页「部署」 |

> 不需要在「计划任务」里加定时任务：`worker` 容器自己每分钟扫描调度，重复配置会重复推送。

---

## 9. 常见问题

| 现象 | 处理 |
|---|---|
| 编排部署报 `build context` / 文件不存在 | 核对 YAML 里 3 处 `/www/wwwroot/newsradar-project` 与实际解压目录完全一致 |
| 构建时卡在 pip/npm 下载、最终报超时 | 已默认国内镜像，点「重建 / 重新部署」重试；多次失败再检查服务器出网 |
| api 启动即退出，日志提示「禁止使用默认密钥」 | `.env` 没生效：确认文件名叫 `.env`（不是 `.env.btpanel`），且与 YAML 的 `env_file` 路径一致 |
| api 反复重启，日志报 `No module named 'alembic.config'` | 旧版镜像的路径问题，已修复；用最新代码包「重建」一次即可 |
| api 日志提示数据库连接失败 | YAML 里数据库密码 3 处不一致；改完点「重建」 |
| 首页返回一段 JSON `{"hint": ...}` | 镜像里前端没构建成功：看构建日志里 `npm run build`，修复后「重建」 |
| 反代 502 | `newsradar-api` 未运行，或目标端口不是 8000 |
| 收不到推送 | 看 `newsradar-worker` 日志是否有「worker 就绪」；「调度」页确认已启用且时间已到 |
| 报告条目比抓取条数少 | 正常：事件聚合去重 + 每来源最多 2 条、每组最多 15 条 |
| 外部推送返回 429 | 每分钟推送次数超限，等 1 分钟或调大 `.env` 的 `INGEST_RATE_LIMIT_PER_MINUTE` |
