"""健康判定规则（纯函数，便于单测，不依赖 FastAPI / 全局状态）。

## 为什么单独一层

原来 `_health_status()` 只看 `connected` 布尔值。后果：
连接着但**十分钟没数据**的源也报 ok，问题只能靠人肉看日志发现。
这里把"该不该报警"的判断抽成纯函数，输入是快照字典，输出是问题文案。

## 两条克制原则

1. **不误报**：`stopped` 的备用源、未连接（已由 status 表达）、没有时间戳的源都不算问题。
2. **不疲劳**：只有超过阈值才报，且文案里带具体秒数，方便判断是抖动还是真停了。
"""

from __future__ import annotations

from typing import Iterable, Mapping, Sequence

#: 推送型行情源超过这个秒数没有消息，视为"连着但不新鲜"。
#: 币安 ticker 流正常是秒级；180 秒足够区分"安静"与"停了"。
DEFAULT_STALE_AFTER_S = 180.0

#: K 线补数最老的排队等待超过这个秒数，视为积压。
DEFAULT_MAX_REPAIR_WAIT_S = 600.0


def _fmt_age(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{seconds:.0f} 秒"
    if seconds < 3600:
        return f"{seconds / 60:.0f} 分钟"
    return f"{seconds / 3600:.1f} 小时"


def source_problems(
    sources: Iterable[Mapping[str, object]],
    *,
    now_ms: int,
    stale_after_s: float = DEFAULT_STALE_AFTER_S,
) -> list[str]:
    """找出"连接着但没有新数据"的源。

    - `detail == "stopped"`：备用源正常待命，跳过
    - `connected` 为假：`_health_status()` 已经表达为 degraded，这里不重复报
    - 没有 `last_msg_ts`：无从判断新鲜度，不猜
    """
    problems: list[str] = []
    for src in sources:
        if str(src.get("detail") or "") == "stopped":
            continue
        if not src.get("connected"):
            continue
        last = src.get("last_msg_ts")
        if not last:
            continue
        age_s = (now_ms - int(last)) / 1000.0
        if age_s > stale_after_s:
            problems.append(
                f"{src.get('name') or '未知源'} 已 {_fmt_age(age_s)} 无数据"
                f"（阈值 {stale_after_s:.0f}s，仍显示已连接）"
            )
    return problems


def repair_problems(
    repair_health: Mapping[str, object] | None,
    *,
    max_wait_s: float = DEFAULT_MAX_REPAIR_WAIT_S,
) -> list[str]:
    """补数队列积压。

    只报"有任务在排队且最老的那个等太久"，不报累计计数 ——
    `failed` 是进程内只增不减的计数器，拿它报警会永久假红。
    """
    if not repair_health:
        return []

    # 顺序很重要：**已放弃**的任务不在 pending 里，必须先判，
    # 否则 `pending<=0` 的提前返回会把它挡掉（实测踩过）。
    failed_recent = int(repair_health.get("failed_recent") or 0)
    if failed_recent > 0:
        detail = str(repair_health.get("failed_detail") or "").strip()
        suffix = f"：{detail}" if detail else ""
        return [f"K 线补数已放弃 {failed_recent} 个（近 24 小时）{suffix}"]

    pending = int(repair_health.get("pending") or 0)
    if pending <= 0:
        return []

    # 再看"是不是一直在失败"：attempts 高说明执行器有问题（例如上游取不到数据），
    # 这跟"排队久"是两回事。只看等待时长会把退避重试误判成积压。
    retrying = int(repair_health.get("retrying") or 0)
    max_attempts = int(repair_health.get("max_attempts") or 0)
    if retrying > 0 and max_attempts >= 3:
        last_error = str(repair_health.get("last_error") or "").strip()
        suffix = f"：{last_error}" if last_error else ""
        return [f"K 线补数反复失败：{retrying} 个任务已重试至 {max_attempts} 次{suffix}"]


    oldest = float(repair_health.get("oldest_pending_wait_s") or 0.0)
    if oldest <= max_wait_s:
        return []
    return [f"K 线补数积压：{pending} 个任务排队，最老已等 {_fmt_age(oldest)}"]
