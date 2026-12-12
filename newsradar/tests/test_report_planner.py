# coding=utf-8
"""报告编排测试:热度排序、单来源上限、分组总量上限"""

from app.services.report_planner import plan_stats


def _title(title, source="微博", heat=0.0, rank=10):
    return {
        "title": title,
        "source_name": source,
        "url": f"https://{source}.example/{title}",
        "ranks": [rank],
        "event_heat": heat,
    }


def _group(word, titles):
    return {"word": word, "count": len(titles), "titles": titles}


def test_sorts_by_heat_descending():
    stats = [
        _group(
            "热点",
            [
                _title("低热度", heat=0.5),
                _title("高热度", source="百度", heat=3.0),
                _title("中热度", source="头条", heat=1.2),
            ],
        )
    ]

    plan = plan_stats(stats, max_per_source=5, max_per_group=10)

    assert [t["title"] for t in plan.stats[0]["titles"]] == ["高热度", "中热度", "低热度"]
    assert plan.stats[0]["count"] == 3


def test_missing_heat_falls_back_to_rank():
    stats = [
        _group(
            "热点",
            [
                {"title": "无热度靠后", "source_name": "微博", "ranks": [9]},
                {"title": "无热度靠前", "source_name": "百度", "ranks": [1]},
                _title("有热度", source="头条", heat=0.2),
            ],
        )
    ]

    plan = plan_stats(stats, max_per_source=5, max_per_group=10)

    assert [t["title"] for t in plan.stats[0]["titles"]] == [
        "有热度",
        "无热度靠前",
        "无热度靠后",
    ]


def test_caps_items_per_source():
    stats = [
        _group(
            "热点",
            [
                _title("微博1", "微博", heat=3),
                _title("微博2", "微博", heat=2.5),
                _title("微博3", "微博", heat=2),
                _title("百度1", "百度", heat=1),
            ],
        )
    ]

    plan = plan_stats(stats, max_per_source=2, max_per_group=10)

    assert [t["title"] for t in plan.stats[0]["titles"]] == ["微博1", "微博2", "百度1"]
    assert plan.dropped_per_source == 1
    assert plan.dropped_per_group == 0
    assert plan.total_before == 4 and plan.total_after == 3


def test_caps_items_per_group():
    titles = [_title(f"条目{i}", source=f"来源{i}", heat=10 - i) for i in range(6)]

    plan = plan_stats([_group("热点", titles)], max_per_source=2, max_per_group=3)

    assert [t["title"] for t in plan.stats[0]["titles"]] == ["条目0", "条目1", "条目2"]
    assert plan.dropped_per_group == 3
    assert plan.dropped_per_source == 0


def test_empty_groups_dropped_and_input_not_mutated():
    stats = [_group("空组", []), _group("热点", [_title("A", heat=1)])]
    snapshot = [dict(g, titles=list(g["titles"])) for g in stats]

    plan = plan_stats(stats, max_per_source=2, max_per_group=15)

    assert [g["word"] for g in plan.stats] == ["热点"]
    assert stats == snapshot, "编排不能修改入参"
