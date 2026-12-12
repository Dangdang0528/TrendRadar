# coding=utf-8
"""应用配置:从环境变量加载,12-factor 风格"""

from functools import lru_cache
from typing import Optional

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 开发期占位密钥(合法 but 公开)。生产必须替换,否则启动即失败。
DEV_SECRET_KEY = "dev-only-change-me-in-production-please-32bytes+"
DEV_CREDENTIAL_ENCRYPTION_KEY = "uUyXkoUCn2tTJsLvtMR2T_P4cYAYYOwLJqP6eR_Wyho="


class Settings(BaseSettings):
    """全局配置

    所有配置通过环境变量或 .env 文件注入,见 .env.example
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # === 应用 ===
    APP_NAME: str = "NewsRadar"
    APP_ENV: str = Field(default="dev", description="dev / prod")
    DEBUG: bool = False
    SECRET_KEY: str = DEV_SECRET_KEY
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24h

    # === 数据库 ===
    DATABASE_URL: str = "postgresql+psycopg://newsradar:newsradar@db:5432/newsradar"
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20

    # === Redis / 队列 ===
    REDIS_URL: str = "redis://redis:6379/0"
    # 默认不重试:投递不幂等,重试会让用户收到重复报告。
    # 单次失败的原因会写入 notification_logs,需要重试时可调大。
    ARQ_MAX_TRIES: int = 1
    ARQ_TIMEOUT_SECONDS: int = 600
    WORKER_CONCURRENCY: int = 4

    # === 调度 ===
    # 错过多久之内仍补跑一次。worker 停了一整天再启动时,
    # 超过该窗口的调度不再补跑,避免一上线就集中轰炸用户。
    SCHEDULE_CATCHUP_SECONDS: int = 3600
    # 仅本地开发:没有 Redis 时在 API 进程内跑 tick(见 app/dev_scheduler.py)。
    # 生产必须为 false,由 worker 容器负责调度。
    DEV_INLINE_SCHEDULER: bool = False

    # === 邮件(注册激活) ===
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 465
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_FROM: Optional[str] = None
    APP_BASE_URL: str = "http://localhost:8000"

    # === 凭证加密 ===
    CREDENTIAL_ENCRYPTION_KEY: str = DEV_CREDENTIAL_ENCRYPTION_KEY

    # === AI 全局 key(方案 B:per-user 开关,全局一个 key)===
    AI_API_KEY: Optional[str] = None
    AI_MODEL: str = "gpt-4o-mini"
    AI_API_BASE: Optional[str] = None
    AI_TIMEOUT: int = 120
    AI_MAX_TOKENS: int = 5000

    # === 正文抓取(正文级 AI 深度总结) ===
    # 正文抓取并发数(过多易触发反爬/被限速)
    CONTENT_EXTRACT_MAX_WORKERS: int = 4
    # 单篇正文截断后的最大字符数(控 token 成本)
    CONTENT_EXTRACT_MAX_CHARS: int = 800
    # 抓取 HTTP 超时(秒)
    CONTENT_EXTRACT_TIMEOUT: int = 10
    # 正文缓存保留时长(天),到期的缓存会被清理任务删除
    CONTENT_CACHE_TTL_DAYS: int = 30
    # 最小正文字数:低于它的结果视为没抓到正文(登录页/JS 墙/只有导航)
    CONTENT_MIN_CHARS: int = 160
    # 同一链接最多尝试几次(永久性失败如 404/登录页只算一次)
    CONTENT_MAX_ATTEMPTS: int = 2
    # 可重试失败(超时/5xx/正文过短)隔多久再试(分钟)
    CONTENT_RETRY_MINUTES: int = 60
    # 同域名在窗口内失败这么多次就熔断,暂停抓取一段时间(避免对反爬站点持续打)
    CONTENT_DOMAIN_FAILURE_THRESHOLD: int = 3
    CONTENT_DOMAIN_COOLDOWN_MINUTES: int = 30

    # === TrendRadar 核心 ===
    # trendradar 的工作目录(读取 config/*.txt prompt、写入 output/news/*.db)
    TRENDRADAR_WORK_DIR: str = "/workspace"
    # trendradar 抓取用的平台 API(参考 config.yaml)
    PLATFORMS_API_URL: Optional[str] = None

    # === 速率限制 ===
    AI_GLOBAL_RATE_LIMIT_PER_MINUTE: int = 30
    AI_PER_USER_RATE_LIMIT_PER_HOUR: int = 2
    # 外部推送接口:同一用户每分钟最多推送次数,超限返回 429 + Retry-After
    INGEST_RATE_LIMIT_PER_MINUTE: int = 30

    # === 报告编排 ===
    # 同一来源在单个分组里最多保留几条(防止单一平台刷屏)
    REPORT_MAX_PER_SOURCE: int = 2
    # 单个分组最多保留几条(控制报告长度与 AI token 成本)
    REPORT_MAX_ITEMS_PER_GROUP: int = 15

    @model_validator(mode="after")
    def _reject_insecure_defaults_in_prod(self) -> "Settings":
        """生产环境禁止使用仓库内的开发占位密钥

        这两个默认值写在源码里,任何拿到代码的人都能伪造 JWT / 解密渠道凭证。
        与其在文档里提醒,不如让配置出错时启动即失败。
        """
        if self.APP_ENV != "prod":
            return self
        insecure = []
        if self.SECRET_KEY == DEV_SECRET_KEY:
            insecure.append("SECRET_KEY")
        if self.CREDENTIAL_ENCRYPTION_KEY == DEV_CREDENTIAL_ENCRYPTION_KEY:
            insecure.append("CREDENTIAL_ENCRYPTION_KEY")
        if insecure:
            raise ValueError(
                f"生产环境(APP_ENV=prod)禁止使用默认密钥:{', '.join(insecure)}。"
                "请用 openssl rand -base64 48 生成 SECRET_KEY,"
                "用 Fernet.generate_key() 生成 CREDENTIAL_ENCRYPTION_KEY"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
