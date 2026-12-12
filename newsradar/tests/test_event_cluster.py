# coding=utf-8
"""事件聚合测试:标题归一化、相似度、时间窗、热度与 stats 写回"""

from datetime import datetime, timedelta

import pytest

from app.services.event_cluster import (
    aggregate_stats,
    cluster_items,
    normalize_title,
    parse_event_time,
    title_similarity,
)

NOW = datetime(2026, 12, 12, 12, 0)


def _item(
    title: str,
    *,
    url: str = "",
    source: str = "微博",
    first_time: str = "10:00",
    count: int = 1,
    rank: int = 1,
) -> dict:
    return {
        "title": title,
        "url": url,
        "source_name": source,
        "first_time": first_time,
        "time_display": first_time,
        "count": count,
        "ranks": [rank],
    }


def test_normalize_title_strips_tags_and_source_suffix():
    assert normalize_title("【突发】郑钦文首进中网决赛 - 微博") == "郑钦文首进中网决赛"
    assert normalize_title("人社部：全面推进“退休预服务”") == "人社部全面推进退休预服务"
    # 比分里的连字符不能被当成来源尾巴吃掉
    assert normalize_title("国足2-0日本") == "国足20日本"


def test_similarity_merges_reworded_same_event():
    assert title_similarity("郑钦文首进中网决赛", "郑钦文首次晋级中网女单决赛") >= 0.7
    assert title_similarity("葡萄牙足协：对C罗停赛+调查", "葡萄牙足协：对C罗停赛 启动调查") >= 0.7


def test_similarity_keeps_distinct_events_apart():
    assert title_similarity("王曼昱一天内双杀张本美和", "王曼昱：决赛打佐藤瞳会很艰苦") < 0.7
    assert title_similarity("国足2-0日本", "国足2-0越南") < 0.7


def test_cluster_merges_same_event_and_keeps_url_duplicates():
    items = [
        _item("郑钦文首进中网决赛", url="https://a/1", source="微博"),
        _item("郑钦文首次晋级中网女单决赛", url="https://b/2", source="百度"),
        _item("郑钦文打丢高压向观众喊：不要说话", url="https://c/3", source="头条"),
    ]
    events = cluster_items(items, now=NOW)
    assert len(events) == 2
    merged = max(events, key=lambda e: e.source_count)
    assert merged.source_count == 2
    assert merged.sources == ["微博", "百度"]


def test_same_url_always_same_event():
    items = [
        _item("标题甲", url="https://same/1", source="微博"),
        _item("标题乙", url="https://same/1", source="百度"),
    ]
    events = cluster_items(items, now=NOW)
    assert len(events) == 1
    assert events[0].source_count == 2


def test_digit_conflict_blocks_merge():
    # 比分不同 → 即便剥掉数字后完全一致,也视为不同事件
    items = [
        _item("樊振东3-1战胜马龙", source="微博"),
        _item("樊振东3-2战胜马龙", source="百度"),
    ]
    assert len(cluster_items(items, now=NOW)) == 2


def test_negation_conflict_blocks_merge():
    items = [
        _item("小鹏汽车回应降价", source="微博"),
        _item("小鹏汽车否认降价", source="百度"),
    ]
    assert len(cluster_items(items, now=NOW)) == 2


def test_window_keeps_old_reports_apart():
    items = [
        _item("郑钦文首进中网决赛", source="微博", first_time="2026-12-09 10:00:00"),
        _item("郑钦文首次晋级中网女单决赛", source="百度", first_time="2026-12-12 10:30:00"),
    ]
    # 事件跨度 3 天 → 超出 48 小时窗口,不合并
    events = cluster_items(items, now=NOW, window_hours=48)
    assert len(events) == 2


def test_heat_counts_independent_sources_with_decay():
    items = [
        _item("郑钦文首进中网决赛", source="微博", first_time="12:00"),
        _item("郑钦文首进中网决赛", source="百度", first_time="12:00"),
        # 同一来源的第二篇只算一次
        _item("郑钦文首次晋级中网女单决赛", source="微博", first_time="12:00"),
        # 24 小时前的老报道,权重衰减到 1/2
        _item("郑钦文晋级中网决赛", source="头条", first_time="2026-12-11 12:00:00"),
    ]
    events = cluster_items(items, now=NOW)
    assert len(events) == 1
    event = events[0]
    assert event.source_count == 3
    assert event.heat == pytest.approx(2.5, abs=0.05)


def test_parse_event_time_handles_hhmm_and_cross_day():
    assert parse_event_time("09:12", NOW) == datetime(2026, 12, 12, 9, 12)
    # 凌晨 01:00 看到的 23:50 属于前一天
    early = datetime(2026, 12, 12, 1, 0)
    assert parse_event_time("23:50", early) == datetime(2026, 12, 11, 23, 50)
    # 区间取起点
    assert parse_event_time("09:12~10:30", NOW) == datetime(2026, 12, 12, 9, 12)
    assert parse_event_time("2026-12-12 09:12:00", NOW) == datetime(2026, 12, 12, 9, 12)
    assert parse_event_time("", NOW) is None


def test_aggregate_stats_annotates_and_dedupes():
    stats = [
        {
            "word": "郑钦文",
            "count": 3,
            "titles": [
                _item("郑钦文首进中网决赛", source="微博"),
                _item("郑钦文首次晋级中网女单决赛", source="百度"),
                _item("郑钦文打丢高压向观众喊：不要说话", source="头条"),
            ],
        },
        {
            "word": "体育",
            "count": 1,
            # 与上面同一条报道,跨关键词组也应去掉
            "titles": [_item("郑钦文首进中网决赛", source="微博")],
        },
    ]
    result = aggregate_stats(stats, now=NOW)

    assert result.total_titles == 4
    assert result.removed == 2
    assert result.merged_events >= 1
    assert [g["word"] for g in result.stats] == ["郑钦文"]
    titles = result.stats[0]["titles"]
    assert result.stats[0]["count"] == len(titles) == 2

    merged = titles[0]
    assert merged["title"].endswith("（2家媒体报道）")
    assert merged["event_source_count"] == 2
    assert merged["event_sources"] == ["微博", "百度"]
    assert merged["event_heat"] > 1
    assert len(merged["event_members"]) == 2
    # 入参不被修改
    assert stats[0]["titles"][0]["title"] == "郑钦文首进中网决赛"


def test_aggregate_stats_handles_empty_input():
    result = aggregate_stats([])
    assert result.stats == []
    assert result.events == []
    assert result.total_titles == 0
    assert aggregate_stats(None).stats == []


def test_representative_prefers_ranked_and_linked_item():
    stats = [
        {
            "word": "测试",
            "count": 2,
            "titles": [
                _item("郑钦文首进中网决赛", source="微博", rank=20),
                _item("郑钦文首次晋级中网女单决赛", source="百度", rank=2),
            ],
        }
    ]
    result = aggregate_stats(stats, now=NOW)
    assert len(result.events) == 1
    assert result.events[0].title == "郑钦文首次晋级中网女单决赛"
    # 写回 stats 的也应该是排名更好的代表条目
    assert result.stats[0]["titles"][0]["title"].startswith("郑钦文首次晋级中网女单决赛")


def test_event_times_recorded():
    items = [
        _item("郑钦文首进中网决赛", source="微博", first_time="09:00"),
        _item("郑钦文首次晋级中网女单决赛", source="百度", first_time="10:00"),
    ]
    event = cluster_items(items, now=NOW)[0]
    assert event.first_time == datetime(2026, 12, 12, 9, 0)
    assert event.last_time == datetime(2026, 12, 12, 10, 0)
    assert event.last_time - event.first_time == timedelta(hours=1)
