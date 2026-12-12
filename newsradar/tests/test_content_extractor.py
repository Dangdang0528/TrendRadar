# coding=utf-8
"""正文抽取质量闸门测试

覆盖三层:
- 纯函数:拦截页识别、句子边界截断、永久/可重试判定
- 单篇抓取:HTTP 错误、超时、拦截页、空正文、过短、正常
- 缓存决策:命中缓存、永久失败不重试、退避窗口、尝试次数上限
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import requests

from app.adapters import content_extractor as ce


class FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "") -> None:
        self.status_code = status_code
        self.text = text


def _patch_requests(monkeypatch, *, response=None, exc=None) -> dict[str, int]:
    calls = {"n": 0}

    def fake_get(url, **kwargs):
        calls["n"] += 1
        if exc is not None:
            raise exc
        return response

    monkeypatch.setattr(ce.requests, "get", fake_get)
    return calls


def _patch_extract(monkeypatch, text: str | None) -> None:
    monkeypatch.setattr(ce, "extract", lambda *a, **k: text)


# ══════════════════════════════════════════════════════════════
# 纯函数
# ══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("html", "blocked"),
    [
        ("<title>Just a moment...</title>", True),
        ("<title>安全验证</title>", True),
        ("<title>请开启 JavaScript</title>", True),
        ("<title>某公司发布新一代芯片</title>", False),
    ],
)
def test_detect_block_by_title(html: str, blocked: bool) -> None:
    assert (ce.detect_block(html) is not None) is blocked


def test_detect_block_without_title() -> None:
    assert ce.detect_block("<html><body>正文</body></html>") is None


def test_looks_like_login() -> None:
    assert ce.looks_like_login("扫码登录后查看全文")
    assert not ce.looks_like_login("公司今天发布了新产品")


def test_truncate_keeps_sentence_boundary() -> None:
    text = "第一句内容。" * 20
    out = ce.truncate_at_sentence(text, 50)
    assert len(out) <= 50
    assert out.endswith("。")


def test_truncate_hard_cuts_without_punctuation() -> None:
    text = "无标点" * 100
    out = ce.truncate_at_sentence(text, 30)
    assert len(out) == 30


@pytest.mark.parametrize(
    ("status", "error", "permanent"),
    [
        (ce.STATUS_BLOCKED, None, True),
        ("failed", None, True),
        (ce.STATUS_HTTP_ERROR, "HTTP 404", True),
        (ce.STATUS_HTTP_ERROR, "HTTP 403", True),
        (ce.STATUS_HTTP_ERROR, "HTTP 429", False),
        (ce.STATUS_HTTP_ERROR, "HTTP 500", False),
        (ce.STATUS_TIMEOUT, "Read timed out", False),
        (ce.STATUS_TOO_SHORT, "正文仅 10 字", False),
    ],
)
def test_permanent_failure_classification(status: str, error: str | None, permanent: bool) -> None:
    assert ce._is_permanent(status, error) is permanent


def test_domain_circuit_opens_and_recovers() -> None:
    now = [0.0]
    circuit = ce.DomainCircuit(
        threshold=3, window_minutes=30, cooldown_minutes=30, clock=lambda: now[0]
    )

    circuit.record("a.com", ok=False)
    circuit.record("a.com", ok=False)
    assert circuit.skip_reason("a.com") is None

    circuit.record("a.com", ok=False)
    assert circuit.skip_reason("a.com") is not None

    now[0] += 31 * 60
    assert circuit.skip_reason("a.com") is None


def test_domain_circuit_success_resets() -> None:
    now = [0.0]
    circuit = ce.DomainCircuit(
        threshold=2, window_minutes=30, cooldown_minutes=30, clock=lambda: now[0]
    )
    circuit.record("a.com", ok=False)
    circuit.record("a.com", ok=True)
    circuit.record("a.com", ok=False)
    assert circuit.skip_reason("a.com") is None


# ══════════════════════════════════════════════════════════════
# 单篇抓取分类
# ══════════════════════════════════════════════════════════════


def test_extract_once_http_error(monkeypatch) -> None:
    _patch_requests(monkeypatch, response=FakeResponse(403, "forbidden"))
    result = ce._extract_once("https://example.com/a")
    assert result.status == ce.STATUS_HTTP_ERROR
    assert result.error == "HTTP 403"
    assert not result.ok


def test_extract_once_timeout(monkeypatch) -> None:
    _patch_requests(monkeypatch, exc=requests.Timeout("read timeout"))
    result = ce._extract_once("https://example.com/a")
    assert result.status == ce.STATUS_TIMEOUT
    assert not result.ok


def test_extract_once_blocked(monkeypatch) -> None:
    _patch_requests(monkeypatch, response=FakeResponse(200, "<title>Just a moment...</title>"))
    result = ce._extract_once("https://example.com/a")
    assert result.status == ce.STATUS_BLOCKED


def test_extract_once_empty(monkeypatch) -> None:
    _patch_requests(monkeypatch, response=FakeResponse(200, "<html></html>"))
    _patch_extract(monkeypatch, None)
    result = ce._extract_once("https://example.com/a")
    assert result.status == ce.STATUS_EMPTY


def test_extract_once_too_short(monkeypatch) -> None:
    _patch_requests(monkeypatch, response=FakeResponse(200, "<html></html>"))
    _patch_extract(monkeypatch, "太短")
    result = ce._extract_once("https://example.com/a")
    assert result.status == ce.STATUS_TOO_SHORT


def test_extract_once_ok_and_truncated(monkeypatch) -> None:
    monkeypatch.setattr(ce.settings, "CONTENT_EXTRACT_MAX_CHARS", 100)
    _patch_requests(monkeypatch, response=FakeResponse(200, "<html></html>"))
    _patch_extract(monkeypatch, "正文内容。" * 100)  # 500 字,超过阈值
    result = ce._extract_once("https://example.com/a")
    assert result.status == ce.STATUS_OK
    assert result.ok
    assert len(result.text or "") <= 100
    assert result.text.endswith("。")


# ══════════════════════════════════════════════════════════════
# 缓存与重试决策
# ══════════════════════════════════════════════════════════════


@pytest.fixture(autouse=True)
def _prepare_db():
    import app.models  # noqa: F401 - 触发模型注册
    from app.db import Base, engine
    from app.models.article_content import ArticleContent
    from sqlalchemy import delete

    async def _reset():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(delete(ArticleContent))

    asyncio.run(_reset())
    yield


def _url() -> str:
    return f"https://example.com/{uuid.uuid4().hex}"


async def _insert(**kwargs) -> str:
    from app.db import AsyncSessionLocal
    from app.models.article_content import ArticleContent

    url = kwargs.pop("url", None) or _url()
    async with AsyncSessionLocal() as s:
        s.add(ArticleContent(url=url, domain="example.com", **kwargs))
        await s.commit()
    return url


def _case_cached_content_is_reused(monkeypatch) -> None:
    calls = _patch_requests(monkeypatch, response=FakeResponse(200, "should not fetch"))

    async def _run():
        from app.db import AsyncSessionLocal

        url = await _insert(content="缓存正文", success=True, status=ce.STATUS_OK, attempts=1)
        got = await ce.ContentExtractor(AsyncSessionLocal).get_many([url])
        assert got == {url: "缓存正文"}
        assert calls["n"] == 0

    asyncio.run(_run())


def test_cached_content_is_reused(monkeypatch) -> None:
    _case_cached_content_is_reused(monkeypatch)


def _case_permanent_failure_is_not_retried(monkeypatch) -> None:
    calls = _patch_requests(monkeypatch, response=FakeResponse(200, "x"))

    async def _run():
        from app.db import AsyncSessionLocal

        url = await _insert(
            content=None, success=False, status=ce.STATUS_BLOCKED, attempts=1,
            last_attempt_at=datetime.now(UTC) - timedelta(days=1),
        )
        got = await ce.ContentExtractor(AsyncSessionLocal).get_many([url])
        assert got == {}
        assert calls["n"] == 0

    asyncio.run(_run())


def test_permanent_failure_is_not_retried(monkeypatch) -> None:
    _case_permanent_failure_is_not_retried(monkeypatch)


def _case_retryable_failure_waits_for_window(monkeypatch) -> None:
    calls = _patch_requests(monkeypatch, response=FakeResponse(200, "x"))

    async def _run():
        from app.db import AsyncSessionLocal

        url = await _insert(
            content=None, success=False, status=ce.STATUS_TIMEOUT, attempts=1,
            last_attempt_at=datetime.now(UTC) - timedelta(minutes=5),
        )
        got = await ce.ContentExtractor(AsyncSessionLocal).get_many([url])
        assert got == {}
        assert calls["n"] == 0

    asyncio.run(_run())


def test_retryable_failure_waits_for_window(monkeypatch) -> None:
    _case_retryable_failure_waits_for_window(monkeypatch)


def _case_retryable_failure_retries_after_window(monkeypatch) -> None:
    calls = {"n": 0}

    def fake_extract_once(url: str) -> ce.ExtractResult:
        calls["n"] += 1
        return ce.ExtractResult(text="重试后正文", status=ce.STATUS_OK)

    monkeypatch.setattr(ce, "_extract_once", fake_extract_once)

    async def _run():
        from app.db import AsyncSessionLocal

        url = await _insert(
            content=None, success=False, status=ce.STATUS_TIMEOUT, attempts=1,
            last_attempt_at=datetime.now(UTC) - timedelta(hours=2),
        )
        got = await ce.ContentExtractor(AsyncSessionLocal).get_many([url])
        assert got == {url: "重试后正文"}
        assert calls["n"] == 1

        from sqlalchemy import select
        from app.models.article_content import ArticleContent

        async with AsyncSessionLocal() as s:
            row = (await s.scalars(select(ArticleContent).where(ArticleContent.url == url))).one()
            assert row.attempts == 2
            assert row.status == ce.STATUS_OK

    asyncio.run(_run())


def test_retryable_failure_retries_after_window(monkeypatch) -> None:
    _case_retryable_failure_retries_after_window(monkeypatch)


def _case_attempts_exhausted_skips(monkeypatch) -> None:
    monkeypatch.setattr(ce.settings, "CONTENT_MAX_ATTEMPTS", 2)
    calls = {"n": 0}
    monkeypatch.setattr(
        ce, "_extract_once", lambda url: calls.__setitem__("n", calls["n"] + 1)
    )

    async def _run():
        from app.db import AsyncSessionLocal

        url = await _insert(
            content=None, success=False, status=ce.STATUS_TIMEOUT, attempts=2,
            last_attempt_at=datetime.now(UTC) - timedelta(days=1),
        )
        got = await ce.ContentExtractor(AsyncSessionLocal).get_many([url])
        assert got == {}
        assert calls["n"] == 0

    asyncio.run(_run())


def test_attempts_exhausted_skips(monkeypatch) -> None:
    _case_attempts_exhausted_skips(monkeypatch)
