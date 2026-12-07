"""新浪外盘股指期货（道指 / 纳指 / 标普500）行情源。

`hf_` 前缀是新浪外盘期货：逗号分隔字段里 [0] 最新价、[7] 昨结算价、
[12]+[6] 是北京时间的日期与时刻。涨跌幅按 `(最新价 / 昨结算价 - 1) * 100`
计算；[1] 涨跌额经常为空，不能作为口径来源。
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

log = logging.getLogger(__name__)

SINA_HF = "https://hq.sinajs.cn/list="
INDEX_FUTURES = (
    ("YM", "道指期货", "道琼斯指数期货"),
    ("NQ", "纳指期货", "纳斯达克指数期货"),
    ("ES", "标普500期货", "标普500指数期货"),
)
_TZ = ZoneInfo("Asia/Shanghai")
_LINE_RE = re.compile(r'var hq_str_hf_(\w+)="([^"]*)"')
_TTL = 5.0
_CACHE: tuple[float, dict[str, dict]] = (0.0, {})


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _ts_ms(date_text: str, time_text: str) -> int | None:
    """把新浪的北京时间日期 + 时刻合成毫秒时间戳；格式异常返回 None。"""
    try:
        stamp = datetime.strptime(f"{date_text} {time_text}", "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    return int(stamp.replace(tzinfo=_TZ).timestamp() * 1000)


def parse_index_futures(text: str) -> dict[str, dict]:
    wanted = {code: (label, name) for code, label, name in INDEX_FUTURES}
    out: dict[str, dict] = {}
    for match in _LINE_RE.finditer(text):
        code = match.group(1).upper()
        if code not in wanted:
            continue
        fields = match.group(2).split(",")
        if len(fields) < 14:
            continue
        price = _num(fields[0])
        prev_close = _num(fields[7])
        if price is None or prev_close is None or prev_close <= 0:
            continue
        ts = _ts_ms(fields[12], fields[6])
        if ts is None:
            continue
        label, name = wanted[code]
        out[code] = {
            "id": code,
            "label": label,
            "name": name,
            "price": price,
            "prev_close": prev_close,
            "change_pct": (price / prev_close - 1) * 100,
            "quote_date": fields[12],
            "quote_time": fields[6],
            "ts": ts,
        }
    return out


async def fetch_index_futures(client: httpx.AsyncClient) -> dict[str, dict]:
    """一次取三个期货代码；5 秒内重复调用走进程内缓存，异常返回空字典。"""
    global _CACHE
    now = time.time()
    cached_at, cached = _CACHE
    if cached_at and now - cached_at < _TTL:
        return cached
    url = SINA_HF + ",".join(f"hf_{code}" for code, _label, _name in INDEX_FUTURES)
    try:
        response = await client.get(
            url,
            headers={"Referer": "https://finance.sina.com.cn", "User-Agent": "Mozilla/5.0"},
            timeout=8,
        )
        response.raise_for_status()
        data = parse_index_futures(response.content.decode("gbk", errors="replace"))
        _CACHE = (now, data)
        return data
    except Exception as exc:  # noqa: BLE001 - 外部行情抖动不能拖垮接口
        log.warning("新浪外盘期货行情失败: %s", exc)
        return {}
