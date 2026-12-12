# coding=utf-8
"""事件聚合(Story Clustering):把同一事件的多篇报道合并为一条。

为什么需要:同一件事会被微博/百度/头条等多个平台重复收录,推送里会刷屏。
这里借鉴 AIHOT 的 story 设计,但**不依赖模型判定**(确定性、零额外成本):

1. 标题归一化:全角转半角、去掉【】/() 标签、去掉来源尾巴、去标点、去数字;
2. 相似度 = max(0.6*字符 bigram Jaccard + 0.4*序列相似, 最长公共子序列包含度);
   包含度能覆盖"换语序/加修饰"的同一事件(如"郑钦文首进中网决赛"与
   "郑钦文首次晋级中网女单决赛"),单纯 Jaccard 对长度差很敏感;
3. 直接合并:URL 相同、归一化标题相同;
4. 拒绝合并:数字冲突(3-1 vs 3-2)、否定词冲突(回应 vs 否认);
5. 时间窗:只合并 48 小时内的报道;
6. 热度 = Σ 独立来源 0.5^(距今天数)(24h 半衰期),同一来源只计一次。

聚合结果写回 stats:同一事件只保留代表条目,并附加 event_* 字段供前端/报告使用。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

# 事件判定阈值:偏高更保守(宁可漏合并,不可把两件事错并成一条)
DEFAULT_SIMILARITY = 0.7
# 只合并 48 小时内的报道
DEFAULT_WINDOW_HOURS = 48.0
# 热度半衰期(小时)
HEAT_HALF_LIFE_HOURS = 24.0

# 【突发】/（视频）这类标签不参与相似度
_BRACKET_RE = re.compile(r"[【\[（(][^】\]）)]{0,12}[】\]）)]")
# 标题尾部的来源后缀:" - 微博" / "｜36氪"(分隔符后不能以数字开头,避免吃掉 "2-0")
_SOURCE_TAIL_RE = re.compile(r"\s*[-–—_|｜]\s*(?=[^\d\s])[^-–—_|｜\s]{2,12}$")
_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fa5]+")
_DIGITS_RE = re.compile(r"\d+")
_HHMM_RE = re.compile(r"^(\d{1,2})[-:](\d{2})$")
_DATE_HHMM_RE = re.compile(r"^(\d{2})-(\d{2})\s+(\d{1,2}):(\d{2})$")
# 立场相反的措辞:同一话题但不同事件("小鹏回应降价" vs "小鹏否认降价")
_NEGATION_WORDS = ("否认", "辟谣", "不实", "谣言", "系假", "假的")


@dataclass
class EventMember:
    """事件中的一篇报道"""

    title: str
    url: str = ""
    source_name: str = ""
    count: int = 1
    ranks: list[int] = field(default_factory=list)
    time: datetime | None = None
    raw: dict = field(default_factory=dict)
    base: str = ""  # 归一化标题(保留数字)
    form: str = ""  # 去掉数字后的匹配串


@dataclass
class NewsEvent:
    """一条聚合后的事件"""

    event_id: str
    title: str
    url: str
    source_name: str
    members: list[EventMember]
    sources: list[str]
    source_count: int
    heat: float
    first_time: datetime | None = None
    last_time: datetime | None = None
    group: str = ""
    rep_index: int = -1  # 代表条目在输入中的下标(内部用于写回 stats)


@dataclass
class AggregateResult:
    """一次聚合的产出"""

    stats: list[dict]
    events: list[NewsEvent]
    total_titles: int = 0  # 聚合前条目数
    removed: int = 0  # 被合并掉的重复条目数
    merged_events: int = 0  # 由 2 篇及以上报道合并成的事件数


# ══════════════════════════════════════════════════════════════
# 标题归一化与相似度
# ══════════════════════════════════════════════════════════════


def normalize_title(title: Any) -> str:
    """归一化标题:去标签/来源尾巴/标点,保留数字(数字用于冲突判定)"""
    text = unicodedata.normalize("NFKC", str(title or ""))
    text = _BRACKET_RE.sub("", text)
    text = _SOURCE_TAIL_RE.sub("", text)
    text = _PUNCT_RE.sub("", text)
    return text.lower()


def _match_form(base: str) -> str:
    """相似度比较用的串:去掉数字(比分/数量/日期在事件标题里高度易变)"""
    return _DIGITS_RE.sub("", base) or base


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def _lcs_length(a: str, b: str) -> int:
    """公共子序列长度(SequenceMatcher 的匹配块之和,短标题上足够准)"""
    matcher = SequenceMatcher(None, a, b, autojunk=False)
    return sum(block.size for block in matcher.get_matching_blocks())


def title_similarity(a: Any, b: Any) -> float:
    """两个标题的相似度(0~1),已做归一化与数字剥离"""
    base_a, base_b = normalize_title(a), normalize_title(b)
    return _similarity_of(_match_form(base_a), _match_form(base_b))


def _similarity_of(form_a: str, form_b: str) -> float:
    if not form_a or not form_b:
        return 0.0
    set_a, set_b = _bigrams(form_a), _bigrams(form_b)
    union = set_a | set_b
    jaccard = len(set_a & set_b) / len(union) if union else 0.0
    ratio = SequenceMatcher(None, form_a, form_b, autojunk=False).ratio()
    mixed = 0.6 * jaccard + 0.4 * ratio
    contained = _lcs_length(form_a, form_b) / min(len(form_a), len(form_b))
    return max(mixed, contained)


def _digit_conflict(base_a: str, base_b: str) -> bool:
    """数字互相矛盾(如 3-1 与 3-2)则视为不同事件;子集关系放行(日期补充信息)"""
    nums_a = set(_DIGITS_RE.findall(base_a))
    nums_b = set(_DIGITS_RE.findall(base_b))
    if not nums_a or not nums_b:
        return False
    return not (nums_a <= nums_b or nums_b <= nums_a)


def _negation_conflict(base_a: str, base_b: str) -> bool:
    """一方是否认/辟谣口径而另一方不是 → 不合并"""
    flag_a = any(w in base_a for w in _NEGATION_WORDS)
    flag_b = any(w in base_b for w in _NEGATION_WORDS)
    return flag_a != flag_b


# ══════════════════════════════════════════════════════════════
# 时间解析
# ══════════════════════════════════════════════════════════════


def parse_event_time(raw: Any, now: datetime) -> datetime | None:
    """解析 trendradar 的 first_time/time_display(RSS 可能是 ISO 时间)

    支持:"09:12"、"09:12~10:30"、"10-10 21:25"、"2026-10-10 21:25:38"。
    无法解析返回 None(按"刚发生"处理,不阻断合并)。
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    text = text.split("~", 1)[0].strip()

    match = _HHMM_RE.match(text)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        if not (0 <= hour < 24 and 0 <= minute < 60):
            return None
        parsed = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        # 凌晨看到的 "23:50" 属于昨天
        if parsed > now + timedelta(hours=2):
            parsed -= timedelta(days=1)
        return parsed

    match = _DATE_HHMM_RE.match(text)
    if match:
        month, day, hour, minute = (int(g) for g in match.groups())
        try:
            parsed = now.replace(
                month=month, day=day, hour=hour, minute=minute, second=0, microsecond=0
            )
        except ValueError:
            return None
        if parsed > now + timedelta(days=1):
            parsed = parsed.replace(year=parsed.year - 1)
        return parsed

    try:
        parsed = datetime.fromisoformat(text.replace("T", " ").split(".")[0])
    except ValueError:
        return None
    if now.tzinfo is None:
        return parsed.replace(tzinfo=None)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=now.tzinfo)
    return parsed.astimezone(now.tzinfo)


def _age_hours(moment: datetime | None, now: datetime) -> float:
    if moment is None:
        return 0.0
    return max(0.0, (now - moment).total_seconds() / 3600.0)


# ══════════════════════════════════════════════════════════════
# 聚类
# ══════════════════════════════════════════════════════════════


def _make_member(item: dict, now: datetime) -> EventMember:
    title = str(item.get("title") or "").strip()
    url = str(item.get("url") or item.get("mobileUrl") or item.get("mobile_url") or "").strip()
    source = str(item.get("source_name") or item.get("source") or "").strip()
    raw_time = item.get("first_time") or item.get("time_display") or item.get("last_time")
    ranks = [r for r in (item.get("ranks") or []) if isinstance(r, int)]
    base = normalize_title(title)
    return EventMember(
        title=title,
        url=url,
        source_name=source,
        count=int(item.get("count") or 1),
        ranks=ranks,
        time=parse_event_time(raw_time, now),
        raw=item,
        base=base,
        form=_match_form(base),
    )


def _min_rank(member: EventMember) -> int:
    return min(member.ranks) if member.ranks else 999


def _pair_score(a: EventMember, b: EventMember) -> float:
    """两篇报道属于同一事件的可信度;0 表示不合并"""
    if a.url and a.url == b.url:
        return 1.0
    if not a.form or not b.form:
        return 0.0
    # 先做否决判定,再比相似度:数字/口径冲突时即使剥掉数字后一字不差也不合并
    if _digit_conflict(a.base, b.base) or _negation_conflict(a.base, b.base):
        return 0.0
    if a.form == b.form:
        return 1.0
    return _similarity_of(a.form, b.form)


def _fits_window(span: list[datetime], moment: datetime | None, window_hours: float) -> bool:
    """新报道加入后事件时间跨度仍不超过窗口"""
    if moment is None:
        return True
    start = min(span[0], moment)
    end = max(span[1], moment)
    return (end - start).total_seconds() <= window_hours * 3600.0


def _cluster_indices(
    members: list[EventMember],
    *,
    threshold: float,
    window_hours: float,
) -> list[list[int]]:
    """贪心单链聚类:按输入顺序把每条报道并入最相似的事件簇"""
    clusters: list[list[int]] = []
    spans: list[list[datetime]] = []

    for idx, member in enumerate(members):
        reference = member.time or datetime.min
        best_cluster, best_score = -1, 0.0
        for cluster_idx, member_indices in enumerate(clusters):
            if not _fits_window(spans[cluster_idx], member.time, window_hours):
                continue
            score = max(_pair_score(member, members[j]) for j in member_indices)
            if score >= threshold and score > best_score:
                best_cluster, best_score = cluster_idx, score
        if best_cluster < 0:
            clusters.append([idx])
            spans.append([reference, reference])
            continue
        clusters[best_cluster].append(idx)
        span = spans[best_cluster]
        if member.time is not None:
            span[0] = min(span[0], member.time)
            span[1] = max(span[1], member.time)
    return clusters


def _source_of(member: EventMember) -> str:
    if member.source_name:
        return member.source_name
    if member.url:
        try:
            return member.url.split("/")[2]
        except IndexError:
            return member.url
    return "未知来源"


def _build_event(entries: list[tuple[int, EventMember]], *, now: datetime) -> NewsEvent:
    # 代表条目:优先有链接、被重复收录次数多、排名靠前的
    rep_index, representative = max(
        entries, key=lambda pair: (1 if pair[1].url else 0, pair[1].count, -_min_rank(pair[1]))
    )
    # 同一篇报道可能在多个关键词组里各出现一次,按(标题,链接,来源)去重
    members: list[EventMember] = []
    seen_reports: set[tuple[str, str, str]] = set()
    for _idx, member in entries:
        report_key = (member.title, member.url, member.source_name)
        if report_key in seen_reports:
            continue
        seen_reports.add(report_key)
        members.append(member)
    sources: list[str] = []
    for member in members:
        name = _source_of(member)
        if name not in sources:
            sources.append(name)

    # 每个独立来源只计一次,并按发生时间做 24h 半衰期衰减
    total, seen = 0.0, set()
    for member in members:
        name = _source_of(member)
        if name in seen:
            continue
        seen.add(name)
        total += 0.5 ** (_age_hours(member.time, now) / HEAT_HALF_LIFE_HOURS)

    known_times = [m.time for m in members if m.time is not None]
    seed = representative.form or representative.title
    event_id = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]

    return NewsEvent(
        event_id=event_id,
        title=representative.title,
        url=representative.url,
        source_name=representative.source_name,
        members=members,
        sources=sources,
        source_count=len(sources),
        heat=round(total, 2),
        first_time=min(known_times) if known_times else None,
        last_time=max(known_times) if known_times else None,
        rep_index=rep_index,
    )


def cluster_items(
    items: list[dict],
    *,
    now: datetime | None = None,
    threshold: float = DEFAULT_SIMILARITY,
    window_hours: float = DEFAULT_WINDOW_HOURS,
) -> list[NewsEvent]:
    """把标题条目聚成事件(不修改入参)"""
    now = now or datetime.now()
    members = [_make_member(item, now) for item in items if str(item.get("title") or "").strip()]
    clusters = _cluster_indices(members, threshold=threshold, window_hours=window_hours)
    return [
        _build_event([(i, members[i]) for i in cluster], now=now)
        for cluster in clusters
    ]


# ══════════════════════════════════════════════════════════════
# 写回 stats
# ══════════════════════════════════════════════════════════════


def _annotate(title_data: dict, event: NewsEvent, *, annotate_title: bool) -> dict:
    """给保留的代表条目附加事件信息(报告渲染仍读原字段,新增字段不影响上游)"""
    out = dict(title_data)
    out["event_id"] = event.event_id
    out["event_source_count"] = event.source_count
    out["event_sources"] = list(event.sources)
    out["event_heat"] = event.heat
    out["event_members"] = [
        {"title": m.title, "url": m.url, "source_name": m.source_name}
        for m in event.members
    ]
    if annotate_title and event.source_count > 1:
        # 上游只渲染 title 字段,写成"（N家媒体报道）"才能在推送里体现聚合
        out["title"] = f"{title_data.get('title', '')}（{event.source_count}家媒体报道）"
    return out


def aggregate_stats(
    stats: list[dict] | None,
    *,
    now: datetime | None = None,
    threshold: float = DEFAULT_SIMILARITY,
    window_hours: float = DEFAULT_WINDOW_HOURS,
    annotate_title: bool = True,
) -> AggregateResult:
    """聚合热榜/RSS 的 stats:同一事件只保留一条代表,并附加 event_* 字段。

    Args:
        stats: trendradar 统计结果([{word, count, titles:[{title, url, ...}]}])
        now: 计算时间衰减的基准时刻(测试可注入)
        threshold: 相似度阈值
        window_hours: 事件时间窗
        annotate_title: 是否在代表标题后追加"（N家媒体报道）"

    Returns:
        AggregateResult: stats 为去重后的新结构(不修改入参),events 为全部事件
    """
    groups = list(stats or [])
    now = now or datetime.now()

    occurrences: list[tuple[int, int, dict, str]] = []
    for group_idx, group in enumerate(groups):
        for title_idx, title in enumerate(group.get("titles") or []):
            if isinstance(title, dict) and str(title.get("title") or "").strip():
                occurrences.append((group_idx, title_idx, title, str(group.get("word") or "")))
    if not occurrences:
        return AggregateResult(stats=groups, events=[], total_titles=0, removed=0, merged_events=0)

    members = [_make_member(occ[2], now) for occ in occurrences]
    clusters = _cluster_indices(members, threshold=threshold, window_hours=window_hours)

    labels: list[NewsEvent | None] = [None] * len(members)
    events: list[NewsEvent] = []
    for cluster in clusters:
        event = _build_event([(i, members[i]) for i in cluster], now=now)
        event.group = occurrences[event.rep_index][3]
        events.append(event)
        for idx in cluster:
            labels[idx] = event

    occ_index = {(g, t): k for k, (g, t, _d, _w) in enumerate(occurrences)}
    new_stats: list[dict] = []
    kept_occurrences = 0

    for group_idx, group in enumerate(groups):
        kept_titles: list[dict] = []
        for title_idx, title in enumerate(group.get("titles") or []):
            key = occ_index.get((group_idx, title_idx))
            if key is None:  # 空标题等异常条目原样保留
                kept_titles.append(title)
                continue
            event = labels[key]
            if event is None:
                kept_titles.append(title)
                continue
            # 一个事件只保留代表条目(排序/链接最好的一条),其余报道(含跨关键词组)全部去掉
            if event.rep_index != key:
                continue
            kept_titles.append(_annotate(title, event, annotate_title=annotate_title))
            kept_occurrences += 1
        if not kept_titles:
            continue
        new_stats.append({**group, "titles": kept_titles, "count": len(kept_titles)})

    return AggregateResult(
        stats=new_stats,
        events=events,
        total_titles=len(occurrences),
        removed=len(occurrences) - kept_occurrences,
        merged_events=sum(1 for event in events if event.source_count > 1),
    )
