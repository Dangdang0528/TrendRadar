# coding=utf-8
"""正文抓取适配器:抓取热搜链接正文,带质量闸门与失败治理

定位:在不改上游 trendradar 的前提下,为"正文级 AI 深度总结"提供正文来源。

流水线:网络抓取 → 正文化判定 → 截断 → 缓存

质量闸门(与 AIHOT 的 content/extract 同思路,按本项目规模精简):
1. 网络层区分超时 / HTTP 错误 / 连接失败,不再一律当成"没有正文";
2. 正文化判定:最小字数 + 登录页 / 验证码 / "请开启 JS" 识别,避免把导航、
   弹窗或登录框当正文交给模型;
3. 逐域名熔断:同一域名在窗口内连续失败达到阈值就暂停抓取一段时间,避免
   对反爬站点反复重试;
4. 失败不再永久跳过:永久性失败(404/403/登录页)只试一次,可恢复失败
   (超时/5xx/正文过短)按退避窗口重试,累计到上限才放弃;
5. 结果分类与失败原因落库(status/error/attempts/last_attempt_at),便于
   在「试抓正文」与数据库中定位问题。
"""

import asyncio
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

import requests
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.models.article_content import ArticleContent

settings = get_settings()

# trafilatura 缺依赖时给出友好提示(保持可 import,便于测试分层)
try:
    from trafilatura import extract
    HAS_TRAFILATURA = True
except ImportError:  # pragma: no cover
    HAS_TRAFILATURA = False
    extract = None  # type: ignore

# 抓取结果分类
STATUS_OK = "ok"
STATUS_EMPTY = "empty"
STATUS_TOO_SHORT = "too_short"
STATUS_BLOCKED = "blocked"
STATUS_HTTP_ERROR = "http_error"
STATUS_TIMEOUT = "timeout"
STATUS_NETWORK_ERROR = "network_error"
STATUS_ERROR = "error"

# 判定为永久性失败的状态:再试也是同样结果
_PERMANENT_STATUSES = frozenset({STATUS_BLOCKED, "failed"})
# 触发登录墙/反爬页的 HTTP 状态码
_PERMANENT_HTTP = frozenset({400, 401, 403, 404, 410, 451})
# 正文过短时,出现这些词更像登录/验证页而不是短新闻
_SHORT_BLOCK_HINTS = (
    "扫码登录", "请先登录", "登录后查看", "登录后继续", "验证码", "人机验证",
    "安全验证", "滑动验证", "sign in to continue", "enable javascript",
)
_BLOCK_TITLE_HINTS = (
    "just a moment", "attention required", "access denied", "captcha",
    "验证码", "人机验证", "安全验证", "滑动验证", "请开启 javascript",
    "enable javascript", "sign in", "log in", "登录",
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SENTENCE_ENDS = "。！？!?\n"
_ERROR_MAX_CHARS = 200


@dataclass(frozen=True)
class ExtractResult:
    """单篇抓取的结果与分类"""

    text: str | None
    status: str
    error: str | None = None
    elapsed_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status == STATUS_OK and bool(self.text)


class DomainCircuit:
    """逐域名熔断器(进程内)

    同一域名在窗口内失败达到阈值即暂停,冷却期内直接跳过;
    成功一次即清空该域名的失败计数。
    """

    def __init__(
        self,
        *,
        threshold: int,
        window_minutes: int,
        cooldown_minutes: int,
        clock=time.monotonic,
        max_domains: int = 512,
    ) -> None:
        self._threshold = max(1, threshold)
        self._window = window_minutes * 60
        self._cooldown = cooldown_minutes * 60
        self._clock = clock
        self._max_domains = max_domains
        self._failures: dict[str, list[float]] = {}
        self._paused_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def skip_reason(self, domain: str) -> str | None:
        """冷却期内返回原因,否则返回 None"""
        if not domain:
            return None
        now = self._clock()
        with self._lock:
            until = self._paused_until.get(domain)
            if until is None:
                return None
            if until > now:
                return f"域名熔断中(剩余 {int(until - now)}s)"
            self._paused_until.pop(domain, None)
            self._failures.pop(domain, None)
            return None

    def record(self, domain: str, *, ok: bool) -> None:
        if not domain:
            return
        now = self._clock()
        with self._lock:
            if ok:
                self._failures.pop(domain, None)
                return
            hits = [t for t in self._failures.get(domain, []) if now - t <= self._window]
            hits.append(now)
            self._failures[domain] = hits
            if len(hits) >= self._threshold:
                self._paused_until[domain] = now + self._cooldown
                self._failures.pop(domain, None)
                print(f"[正文抓取] 域名 {domain} 连续失败 {len(hits)} 次,暂停抓取")
            self._evict(now)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._paused_until.clear()

    def _evict(self, now: float) -> None:
        """防止长时间运行后字典无限增长"""
        if len(self._failures) <= self._max_domains:
            return
        for domain in list(self._failures)[: len(self._failures) - self._max_domains]:
            self._failures.pop(domain, None)


# 进程级单例:同一 worker 内的所有抓取共享熔断状态
# 失败统计窗口与冷却期用同一时长(见 CONTENT_DOMAIN_COOLDOWN_MINUTES)
_domain_circuit = DomainCircuit(
    threshold=settings.CONTENT_DOMAIN_FAILURE_THRESHOLD,
    window_minutes=settings.CONTENT_DOMAIN_COOLDOWN_MINUTES,
    cooldown_minutes=settings.CONTENT_DOMAIN_COOLDOWN_MINUTES,
)


class ContentExtractor:
    """正文抓取器:带并发、单篇失败隔离、数据库缓存与质量闸门"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self.session_factory = session_factory

    async def get(self, url: str) -> str | None:
        """获取单个链接正文:先查缓存,未命中则按重试策略抓取"""
        return (await self.get_many([url])).get(url)

    async def get_many(
        self,
        urls: list[str],
        concurrency: int | None = None,
        force: bool = False,
    ) -> dict[str, str]:
        """批量获取;返回 {url: 正文},没拿到可用正文的 url 不在结果中。

        - 命中缓存的直接取,避免重复抓取
        - 未命中用信号量限并发,单篇失败不影响整体
        - force=True 时跳过缓存与重试策略(仍受域名熔断约束之外),用于调试预览
        """
        concurrency = concurrency or settings.CONTENT_EXTRACT_MAX_WORKERS
        sem = asyncio.Semaphore(concurrency)

        cached, to_fetch = await self._plan(urls, force=force)
        results = dict(cached)

        async def _one(url: str) -> None:
            domain = _domain_of(url) or ""
            if not force:
                reason = _domain_circuit.skip_reason(domain)
                if reason:
                    print(f"[正文抓取] skip {url} ({reason})")
                    return
            async with sem:
                result = await asyncio.to_thread(_extract_once, url)
            _domain_circuit.record(domain, ok=result.ok)
            await self._store(url, result)
            if result.ok:
                results[url] = result.text or ""
                print(f"[正文抓取] ok {url} ({len(result.text or '')}字)")
            else:
                print(f"[正文抓取] skip {url} ({result.status}: {result.error or '-'})")

        if to_fetch:
            await asyncio.gather(*(_one(u) for u in to_fetch))
        return results

    async def _plan(self, urls: list[str], *, force: bool) -> tuple[dict[str, str], list[str]]:
        """决定哪些 url 直接命中缓存、哪些需要抓取、哪些应当跳过"""
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            rows = (
                await session.scalars(
                    select(ArticleContent).where(ArticleContent.url.in_(urls))
                )
            ).all()
        by_url = {r.url: r for r in rows}

        cached: dict[str, str] = {}
        to_fetch: list[str] = []
        for url in urls:
            row = by_url.get(url)
            if row is None:
                to_fetch.append(url)
                continue

            status = row.status or ("ok" if row.success else "failed")
            if row.content and status == STATUS_OK:
                cached[url] = row.content
                continue
            if force:
                to_fetch.append(url)
                continue
            if _is_permanent(status, row.error):
                continue
            if (row.attempts or 0) >= settings.CONTENT_MAX_ATTEMPTS:
                continue
            last = _as_utc(row.last_attempt_at)
            retry_after = timedelta(minutes=settings.CONTENT_RETRY_MINUTES)
            if last is not None and now - last < retry_after:
                continue
            to_fetch.append(url)
        return cached, to_fetch

    async def _store(self, url: str, result: ExtractResult) -> None:
        """写入/更新缓存:成功与失败都落库,失败带分类、原因与尝试次数"""
        domain = _domain_of(url) or ""
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            row = await session.scalar(
                select(ArticleContent).where(ArticleContent.url == url)
            )
            if row:
                row.content = result.text
                row.domain = domain
                row.success = result.ok
                row.status = result.status
                row.error = result.error
                row.elapsed_ms = result.elapsed_ms
                row.attempts = (row.attempts or 0) + 1
                row.last_attempt_at = now
            else:
                session.add(
                    ArticleContent(
                        url=url,
                        content=result.text,
                        domain=domain,
                        success=result.ok,
                        status=result.status,
                        error=result.error,
                        attempts=1,
                        last_attempt_at=now,
                        elapsed_ms=result.elapsed_ms,
                    )
                )
            await session.commit()

    async def clean_old_cache(self, ttl_days: int | None = None) -> int:
        """删除超过 TTL 的过期正文缓存。返回删除条数。

        供定时任务(如每日)调用;ttl_days 默认取配置 CONTENT_CACHE_TTL_DAYS。
        """
        ttl = ttl_days or settings.CONTENT_CACHE_TTL_DAYS
        cutoff = datetime.now(UTC) - timedelta(days=ttl)
        async with self.session_factory() as session:
            res = await session.execute(
                delete(ArticleContent).where(ArticleContent.fetched_at < cutoff)
            )
            await session.commit()
            return res.rowcount or 0


# ---- 模块级同步函数(便于独立单元测试)----


def _domain_of(url: str) -> str | None:
    """提取 url 域名"""
    try:
        return urlparse(url).hostname or None
    except Exception:  # noqa: BLE001 - 非法 URL 不应中断批量抓取
        return None


def _as_utc(dt: datetime | None) -> datetime | None:
    """SQLite 读回来是 naive,统一按 UTC 处理后再比较"""
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def _is_permanent(status: str, error: str | None) -> bool:
    """永久性失败:登录页/验证码,或 4xx(429 除外)"""
    if status in _PERMANENT_STATUSES:
        return True
    if status == STATUS_HTTP_ERROR and error:
        match = re.match(r"HTTP (\d{3})", error)
        if match:
            return int(match.group(1)) in _PERMANENT_HTTP
    return False


def detect_block(html: str) -> str | None:
    """识别登录墙/验证码/"请开启 JS" 页面,返回命中特征(用于日志)"""
    match = _TITLE_RE.search(html[:200_000])
    if not match:
        return None
    title = re.sub(r"\s+", " ", match.group(1)).strip().lower()
    for hint in _BLOCK_TITLE_HINTS:
        if hint in title:
            return f"标题命中拦截特征:{hint}"
    return None


def looks_like_login(text: str) -> bool:
    """正文极短且含登录/验证提示时,判定为登录墙"""
    lowered = text.lower()
    return any(hint in lowered for hint in _SHORT_BLOCK_HINTS)


def truncate_at_sentence(text: str, max_chars: int) -> str:
    """按句子边界截断,避免把半句话交给模型"""
    if len(text) <= max_chars:
        return text.strip()
    head = text[:max_chars]
    cut = max(head.rfind(ch) for ch in _SENTENCE_ENDS)
    # 截点太靠前说明这段几乎没有句读,退化为硬截断
    if cut >= max_chars // 2:
        return head[: cut + 1].strip()
    return head.strip()


def _extract_once(url: str) -> ExtractResult:
    """单篇抓取(同步、阻塞),返回带分类的结果"""
    started = time.monotonic()

    def done(text: str | None, status: str, error: str | None = None) -> ExtractResult:
        return ExtractResult(
            text=text,
            status=status,
            error=error[:_ERROR_MAX_CHARS] if error else None,
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )

    if not HAS_TRAFILATURA:
        return done(None, STATUS_ERROR, "trafilatura 未安装,请执行 pip install trafilatura")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        ),
    }
    try:
        resp = requests.get(url, headers=headers, timeout=settings.CONTENT_EXTRACT_TIMEOUT)
    except requests.Timeout as e:
        return done(None, STATUS_TIMEOUT, str(e))
    except requests.RequestException as e:
        return done(None, STATUS_NETWORK_ERROR, f"{type(e).__name__}: {e}")

    if resp.status_code >= 400:
        return done(None, STATUS_HTTP_ERROR, f"HTTP {resp.status_code}")

    html = resp.text
    blocked = detect_block(html)
    if blocked:
        return done(None, STATUS_BLOCKED, blocked)

    # favor_precision:宁可漏,也不混入导航/评论等噪声(供正文级总结)
    text = extract(
        html,
        favor_precision=True,
        include_links=False,
        include_formatting=False,
        include_comments=False,
    )
    text = (text or "").strip()
    if not text:
        return done(None, STATUS_EMPTY, "未解析出正文")

    if len(text) < settings.CONTENT_MIN_CHARS:
        if looks_like_login(text):
            return done(None, STATUS_BLOCKED, "正文为登录/验证提示")
        return done(
            None, STATUS_TOO_SHORT,
            f"正文仅 {len(text)} 字(阈值 {settings.CONTENT_MIN_CHARS})",
        )

    return done(truncate_at_sentence(text, settings.CONTENT_EXTRACT_MAX_CHARS), STATUS_OK)


async def run_extraction_for_test() -> str:
    """端到端自测入口:抓取示意 url,验证流程可用"""
    from app.db import AsyncSessionLocal

    urls = [
        "https://www.bbc.com/news",
        "https://news.ycombinator.com/",
    ]
    extractor = ContentExtractor(AsyncSessionLocal)
    t0 = time.monotonic()
    result = await extractor.get_many(urls)
    elapsed = round(time.monotonic() - t0, 2)
    rows_desc = [f"{k}:{len(v)}字" for k, v in result.items()]
    return (
        f"ok: 抓取 {len(result)}/{len(urls)} 篇正文,"
        f"结果={rows_desc or '无'}, 耗时={elapsed}s"
    )
