"""波动锥 / 状态雷达的离线测试。

全部用合成序列，不依赖网络和数据库，因此结论可复现：
- 恒定涨幅 → 波动为 0，百分位应该最低
- 刻意构造的"先抖后静"→ 当前波动应落在低位
- 样本不足 → 必须返回空，不许拿半截窗口凑数
"""
from __future__ import annotations

import math

import pytest

from app.analysis.volatility import (
    bars_per_year,
    log_returns,
    percentile_rank,
    quantile,
    realized_vol,
    regime,
    vol_cone,
)
from app.indicators.types import Candle


def _series(closes: list[float], volumes: list[float] | None = None,
            highs: list[float] | None = None, lows: list[float] | None = None) -> list[Candle]:
    out = []
    for i, close in enumerate(closes):
        prev = closes[i - 1] if i else close
        high = highs[i] if highs else max(prev, close) * 1.001
        low = lows[i] if lows else min(prev, close) * 0.999
        vol = volumes[i] if volumes else 100.0
        out.append(Candle(ts=i * 900_000, open=prev, high=high, low=low,
                          close=close, volume=vol))
    return out


def test_log_returns_skips_non_positive():
    assert log_returns([100, 110, 121]) == pytest.approx([math.log(1.1)] * 2)
    # 中间是 0：相邻两段都含 0，两段都跳过
    assert log_returns([100, 0, 105]) == []
    # 只有跨过非正价的那一段被跳过，其余保留
    assert len(log_returns([100, -5, 200, 210])) == 1


def test_constant_growth_has_zero_vol():
    closes = [100 * (1.01 ** i) for i in range(200)]
    candles = _series(closes)
    bands = vol_cone(candles, interval="15m", horizons=(24,))
    assert bands, "样本足够应返回一条"
    assert bands[0].current == pytest.approx(0.0, abs=1e-9)


def test_percentile_rank_bounds():
    vals = [1, 2, 3, 4, 5]
    assert percentile_rank(vals, 0) == 0.0
    assert percentile_rank(vals, 10) == 100.0
    assert percentile_rank(vals, 3) == pytest.approx(50.0)


def test_quantile_interpolates():
    vals = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert quantile(vals, 0.0) == 1.0
    assert quantile(vals, 1.0) == 5.0
    assert quantile(vals, 0.5) == 3.0
    assert quantile(vals, 0.25) == pytest.approx(2.0)


def test_cone_skips_horizon_with_insufficient_samples():
    candles = _series([100 + (i % 3) for i in range(40)])
    assert vol_cone(candles, interval="15m", horizons=(96,), min_samples=60) == []


def test_cone_order_is_bands_high_to_low():
    """p10 ≤ p25 ≤ p50 ≤ p75 ≤ p90，任何情况下都不能乱序。"""
    closes = [100 + math.sin(i / 5) * 5 for i in range(600)]
    bands = vol_cone(_series(closes), interval="15m", horizons=(24,), min_samples=60)
    band = bands[0]
    assert band.p10 <= band.p25 <= band.p50 <= band.p75 <= band.p90


def test_quiet_market_lands_in_low_percentile():
    """先剧烈震荡、后极度收敛：当前波动应落在历史低位。"""
    noisy = [100 + math.sin(i) * 8 for i in range(400)]
    quiet = [noisy[-1] + 0.01 * i for i in range(1, 120)]
    bands = vol_cone(_series(noisy + quiet), interval="15m",
                     horizons=(24,), lookback=400, min_samples=60)
    assert bands[0].percentile < 20, f"收敛后百分位应很低，实际 {bands[0].percentile}"


def test_regime_squeeze_after_volatility_collapses():
    """先剧烈震荡、后完全收敛 —— 这才是"压缩"的定义。

    （一直都很窄的序列不算压缩：它相对自己从来就没变过，百分位会落在 50 附近。）
    """
    noisy = [100 + math.sin(i) * 8 for i in range(400)]
    quiet = [noisy[-1] + 0.01 * i for i in range(1, 120)]
    reg = regime(_series(noisy + quiet), lookback=400, min_samples=60)
    assert reg is not None
    assert reg.state == "SQUEEZE"
    assert reg.squeeze_bars > 50, "已连续压缩的根数应能反映出来"


def test_regime_expansion_on_widening_range():
    """后半段振幅突然放大：应判为扩张，而不是压缩。"""
    # 注意：**等幅**周期震荡的 20 根标准差是常数，那不叫扩张。
    # 真扩张要用振幅递增（这里从 0.2 长到 ~15）。
    calm = [100 + math.sin(i / 10) * 0.1 for i in range(60)]
    wild = [calm[-1] + math.sin(i / 3) * (0.2 + i * 0.1) for i in range(150)]
    vols = [100] * 60 + [400] * 150
    reg = regime(_series(calm + wild, vols), lookback=200, min_samples=60)
    assert reg is not None
    assert reg.state == "EXPANSION"
    # 成交量从 100 跳到 400 并**维持**：rvol 会回归 1.0、百分位落到中位。
    # 这正是"rvol 不参与状态判定"的原因，顺手把它锁成行为断言。
    assert reg.rvol == pytest.approx(1.0, abs=0.05)


def test_regime_returns_none_when_too_short():
    assert regime(_series([100, 101, 102]), min_samples=60) is None


def test_regime_atr_matches_snapshot_wilder():
    """雷达与快照必须同口径（都用 Wilder），否则接口自相矛盾。"""
    import random
    random.seed(7)
    closes = [100.0]
    for _ in range(400):
        closes.append(closes[-1] * (1 + random.uniform(-0.01, 0.01)))
    candles = _series(closes)
    reg = regime(candles)
    from app.indicators.engine import build_indicator
    engine_atr = build_indicator("atr_pct", {"period": 14}).warmup(candles)
    last = next(v for v in reversed(engine_atr) if v is not None)
    assert reg.atr_pct == pytest.approx(last, rel=1e-6, abs=1e-6)


def test_bars_per_year_known_intervals():
    assert bars_per_year("1h") == 8760
    assert bars_per_year("15m") == 35040
    assert bars_per_year("不存在的周期") == 35040   # 回退值，不能抛


def test_realized_vol_none_when_short():
    assert realized_vol(_series([100, 101]), interval="15m", window=10) is None
