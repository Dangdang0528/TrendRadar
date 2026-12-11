# coding=utf-8
"""调度计算:把用户的 cron 表达式换算成"下一次该在什么时候跑"

纯函数,不碰 DB / 网络 / Redis,因此 API(算 next_run_at)与 worker(判定到期)
可以共用同一套逻辑,单测也不需要起任何服务。
"""

from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from croniter import croniter

DEFAULT_TIMEZONE = "Asia/Shanghai"

# 只接受标准 5 段 cron(分 时 日 月 周)。croniter 还支持 6 段(带秒),
# 但产品上没必要,而且容易让用户写出"每分钟"的高频任务。
CRON_FIELDS = 5


def is_valid_cron(expr: str) -> bool:
    """是否为合法的 5 段 cron 表达式"""
    if not isinstance(expr, str):
        return False
    if len(expr.split()) != CRON_FIELDS:
        return False
    return bool(croniter.is_valid(expr))


def resolve_tz(name: str | None) -> ZoneInfo:
    """时区名 → ZoneInfo;为空或非法时退回默认时区

    时区来自用户数据,一条脏数据不应让整轮调度扫描崩掉。
    """
    if name:
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - 非法时区名统一降级为默认时区
            pass
    return ZoneInfo(DEFAULT_TIMEZONE)


def as_utc(dt: datetime | None) -> datetime | None:
    """把可能为 naive 的时间统一成 UTC aware

    SQLite 不保存时区信息,DateTime(timezone=True) 读回来是 naive;
    不归一就直接和 datetime.now(timezone.utc) 比较会抛 TypeError。
    """
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def next_fire_at(
    cron_expr: str, tz_name: str | None, *, after: datetime | None = None,
) -> datetime:
    """after(默认此刻)之后的下一次触发时间,返回 UTC aware

    cron 按用户本地时区理解:先换算到本地时区算,再转回 UTC 存储。
    """
    tz = resolve_tz(tz_name)
    base = as_utc(after) or datetime.now(timezone.utc)
    # croniter 的匹配是"下一次严格大于基准时间",正好符合"不要立刻重跑"的语义
    nxt = croniter(cron_expr, base.astimezone(tz)).get_next(datetime)
    if nxt.tzinfo is None:
        nxt = nxt.replace(tzinfo=tz)
    return nxt.astimezone(timezone.utc)


@dataclass(frozen=True)
class Plan:
    """一条调度在本轮扫描中的处置结果"""

    action: str  # arm=只计算下次时间 / idle=未到期 / run=执行 / skip=错过太久
    fire_at: datetime | None  # 本次触发时间(用于 job_id 去重),非 run 时为 None
    next_run_at: datetime | None  # 需要回写的下次时间,None 表示无需改动
    reason: str = ""

    @property
    def should_run(self) -> bool:
        return self.action == "run"


def plan_for(
    next_run_at: datetime | None,
    cron_expr: str,
    tz_name: str | None,
    *,
    now: datetime,
    catchup_seconds: int,
) -> Plan:
    """判定一条调度该不该跑、以及下次时间

    - next_run_at 为空:首次调度,只补算下次时间,不立即执行(避免刚上线就打扰用户)
    - 未到期:不动
    - 已到期且在补跑窗口内:执行,并把下次时间推到未来
    - 已到期但超出补跑窗口:放弃本次(例如 worker 停了一整天),只推下次时间
    """
    now = as_utc(now) or datetime.now(timezone.utc)
    due_at = as_utc(next_run_at)

    if due_at is None:
        return Plan("arm", None, next_fire_at(cron_expr, tz_name, after=now),
                    "首次调度,仅计算下次运行时间")
    if due_at > now:
        return Plan("idle", None, None)

    missed = int((now - due_at).total_seconds())
    rescheduled = next_fire_at(cron_expr, tz_name, after=now)
    if missed > catchup_seconds:
        return Plan(
            "skip", None, rescheduled,
            f"错过 {missed}s,超出补跑窗口 {catchup_seconds}s,跳过本次",
        )
    return Plan("run", due_at, rescheduled)
