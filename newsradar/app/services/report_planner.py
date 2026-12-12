# coding=utf-8
"""报告编排:事件聚合后的"排序 + 配比"规则。

事件聚合解决"同一件事被多平台重复收录",这里解决"少数平台/少数事件刷屏":

1. 组内按事件热度降序;没有热度的条目按最好排名(数字越小越靠前)排在热度之后;
2. 同一来源在一个分组里最多保留 max_per_source 条;
3. 单个分组总量不超过 max_per_group 条;
4. 保留条目沿用聚合阶段附加的 event_* 字段,重算组的 count。

纯函数:不修改入参,返回新结构 + 丢弃统计,供流水线写入执行摘要。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ReportPlan:
    """一次编排的产出"""

    stats: list[dict]
    total_before: int = 0  # 编排前条目数
    total_after: int = 0  # 编排后保留条目数
    dropped_per_source: int = 0  # 因单来源上限被丢弃
    dropped_per_group: int = 0  # 因分组总量上限被丢弃


def _source_key(title: dict) -> str:
    """来源标识:优先 source_name,其次 URL 域名,最后归到「未知来源」"""
    name = str(title.get("source_name") or title.get("source") or "").strip()
    if name:
        return name
    url = str(title.get("url") or "")
    if "//" in url:
        return url.split("/")[2]
    return "未知来源"


def _heat_key(title: dict) -> tuple[float, int]:
    """排序键:热度高的在前;热度相同(或缺失)时排名靠前的在前"""
    try:
        heat = float(title.get("event_heat") or 0.0)
    except (TypeError, ValueError):
        heat = 0.0
    ranks = [r for r in (title.get("ranks") or []) if isinstance(r, int)]
    return (-heat, min(ranks) if ranks else 999)


def _plan_group(
    group: dict, max_per_source: int, max_per_group: int
) -> tuple[dict, int, int, int, int]:
    """编排一个分组,返回(新分组, 保留数, 编排前数, 来源上限丢弃, 分组上限丢弃)"""
    raw_titles = list(group.get("titles") or [])
    # 空标题等异常条目无法排序,原样保留在末尾
    valid = [
        t for t in raw_titles if isinstance(t, dict) and str(t.get("title") or "").strip()
    ]
    invalid = [t for t in raw_titles if not (isinstance(t, dict) and str(t.get("title") or "").strip())]

    ordered = sorted(valid, key=_heat_key)
    source_cap = max_per_source if max_per_source > 0 else len(ordered)
    group_cap = max_per_group if max_per_group > 0 else len(ordered)

    per_source: dict[str, int] = {}
    kept: list[dict] = []
    dropped_per_source = 0
    for title in ordered:
        if len(kept) >= group_cap:
            break
        key = _source_key(title)
        if per_source.get(key, 0) >= source_cap:
            dropped_per_source += 1
            continue
        per_source[key] = per_source.get(key, 0) + 1
        kept.append(title)

    dropped_per_group = len(ordered) - len(kept) - dropped_per_source
    titles = kept + invalid
    return (
        {**group, "titles": titles, "count": len(titles)},
        len(titles),
        len(raw_titles),
        dropped_per_source,
        dropped_per_group,
    )


def plan_stats(
    stats: list[dict] | None,
    *,
    max_per_source: int = 2,
    max_per_group: int = 15,
) -> ReportPlan:
    """按热度排序并限制单来源/单分组条数(不修改入参)

    Args:
        stats: trendradar 统计结果([{word, count, titles:[...]}])
        max_per_source: 同一来源在单个分组内的条数上限(<=0 表示不限)
        max_per_group: 单个分组的条数上限(<=0 表示不限)

    Returns:
        ReportPlan: 编排后的新 stats 与丢弃统计
    """
    plan = ReportPlan(stats=[])
    for group in stats or []:
        if not isinstance(group, dict):
            continue
        new_group, after, before, drop_source, drop_group = _plan_group(
            group, max_per_source, max_per_group
        )
        plan.total_before += before
        plan.total_after += after
        plan.dropped_per_source += drop_source
        plan.dropped_per_group += drop_group
        if new_group["titles"]:
            plan.stats.append(new_group)
    return plan
