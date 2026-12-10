"""跨交易所永续合约映射表（Binance USDⓈ-M / OKX SWAP / Hyperliquid perp）。

## 为什么必须有这一层

`BTCUSDT`（Binance）和 `BTC-USDT-SWAP`（OKX）看着都叫"BTC 永续"，但：

| | Binance BTCUSDT | OKX BTC-USDT-SWAP | Hyperliquid BTC |
|---|---|---|---|
| 1 张/1 单位 = | 1 BTC | **0.01 BTC** | 1 BTC |
| 计价 | USDT | USDT | USD |
| 结算 | USDT | USDT | **USDC** |
| tick | 0.10 | 0.1 | 由 szDecimals 决定 |

直接把"张数"或"OI"跨所相加/对比，会差 100 倍。所以：

- **价格**：三者都是"每个 base 的价格"，可直接比较（注意 USDT/USD/USDC 有 ~0.01% 汇差）
- **数量**：必须 `contracts × contract_size` 换成 base 数量后再比
- **身份**：base 相同不等于同一合约，`equivalent()` 只声明"经济标的可关联"，
  并显式返回差异项（结算资产/计价资产/面值）

数据来自三家公共接口，快照见 `data/instruments_snapshot.json`，
可用 `scripts/fetch_instruments_snapshot.py` 重新生成。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

SNAPSHOT_PATH = Path(__file__).with_name("data") / "instruments_snapshot.json"

#: 计价资产归类：USD 系（USDT/USDC/USD）之间只有极小汇差，可比较但必须标注。
USD_PEGGED = {"USDT", "USDC", "USD", "BUSD"}

#: Hyperliquid 的价格类型互不等价，禁止混用。
HYPERLIQUID_PRICE_TYPES = ("trade", "mark", "oracle")


@dataclass(frozen=True)
class PerpRef:
    """一个交易所上的永续合约引用。"""

    venue: str                 # binance_usdm / okx_swap / hyperliquid
    native_symbol: str         # BTCUSDT / BTC-USDT-SWAP / BTC
    base: str
    quote: str
    settle: str
    contract_size: float       # 1 张（1 单位）等于多少个 base
    tick_size: Optional[str] = None
    lot_size: Optional[str] = None
    status: str = "trading"
    extra: dict = field(default_factory=dict)

    @property
    def tradable(self) -> bool:
        return str(self.status).lower() in ("trading", "live", "online")

    def to_base_qty(self, contracts: float) -> float:
        """张数 → base 数量（跨所比较的唯一正确口径）。"""
        return float(contracts) * float(self.contract_size)

    def to_contracts(self, base_qty: float) -> float:
        if not self.contract_size:
            raise ValueError(f"{self.venue}:{self.native_symbol} 缺少 contract_size")
        return float(base_qty) / float(self.contract_size)

    def notional(self, contracts: float, price: float) -> float:
        """名义价值（按 base 数量 × 价格），单位是计价资产。"""
        return self.to_base_qty(contracts) * float(price)


def _ref_from_row(venue: str, symbol: str, row: dict) -> PerpRef:
    return PerpRef(
        venue=venue,
        native_symbol=symbol,
        base=str(row["base"]).upper(),
        quote=str(row["quote"]).upper(),
        settle=str(row.get("settle") or row["quote"]).upper(),
        contract_size=float(row.get("contract_size") or 1.0),
        tick_size=row.get("tick"),
        lot_size=row.get("lot"),
        status=str(row.get("status") or "trading"),
        extra={k: v for k, v in row.items()
               if k not in ("base", "quote", "settle", "contract_size",
                            "tick", "lot", "status")},
    )


class InstrumentMap:
    """按 base 资产分组的映射表；不做名称模糊匹配。"""

    def __init__(self, refs: Iterable[PerpRef]):
        self._by_base: dict[str, dict[str, PerpRef]] = {}
        for ref in refs:
            self._by_base.setdefault(ref.base, {})[ref.venue] = ref

    # ---------------- 构造 ----------------

    @classmethod
    def from_snapshot(cls, path: Path | str | None = None) -> "InstrumentMap":
        payload = json.loads(Path(path or SNAPSHOT_PATH).read_text(encoding="utf-8"))
        refs = []
        for venue, rows in (payload.get("venues") or {}).items():
            if not isinstance(rows, dict):
                continue
            for symbol, row in rows.items():
                refs.append(_ref_from_row(venue, symbol, row))
        return cls(refs)

    # ---------------- 查询 ----------------

    def bases(self) -> list[str]:
        return sorted(self._by_base)

    def get(self, base: str, venue: str) -> Optional[PerpRef]:
        return self._by_base.get(base.upper(), {}).get(venue)

    def refs(self, base: str) -> dict[str, PerpRef]:
        return dict(self._by_base.get(base.upper(), {}))

    def coverage(self, bases: Optional[Iterable[str]] = None) -> list[dict]:
        """覆盖率报告：每个 base 在哪些交易所有可交易合约。"""
        targets = [b.upper() for b in (bases or self.bases())]
        report = []
        for base in targets:
            venues = self._by_base.get(base, {})
            tradable = {v: r for v, r in venues.items() if r.tradable}
            report.append({
                "base": base,
                "venues": sorted(tradable),
                "missing": sorted({"binance_usdm", "okx_swap", "hyperliquid"} - set(tradable)),
                "complete": len(tradable) == 3,
                "contract_sizes": {v: r.contract_size for v, r in tradable.items()},
            })
        return report


@dataclass(frozen=True)
class Equivalence:
    """两个合约能否作为"同一经济标的"互相参考。"""

    same_base: bool
    same_quote_family: bool
    same_settle: bool
    contract_size_ratio: Optional[float]
    reasons: tuple[str, ...]

    @property
    def comparable(self) -> bool:
        """可用于价格比较（同 base、同 USD 计价族）。"""
        return self.same_base and self.same_quote_family

    @property
    def identical(self) -> bool:
        """同一合约（面值、结算都一致）—— 实际上跨所几乎不可能成立。"""
        return (self.same_base and self.same_quote_family and self.same_settle
                and (self.contract_size_ratio in (1.0, None)))


def compare(a: PerpRef, b: PerpRef) -> Equivalence:
    """比较两个合约，**不做**自动等价认定，只列出事实差异。"""
    reasons: list[str] = []
    same_base = a.base == b.base
    if not same_base:
        reasons.append(f"base 不同：{a.base} vs {b.base}")
    same_quote = a.quote in USD_PEGGED and b.quote in USD_PEGGED
    if not same_quote:
        reasons.append(f"计价资产不在同一族：{a.quote} vs {b.quote}")
    elif a.quote != b.quote:
        reasons.append(f"计价资产不同：{a.quote} vs {b.quote}（有汇差）")
    same_settle = a.settle == b.settle
    if not same_settle:
        reasons.append(f"结算资产不同：{a.settle} vs {b.settle}")
    ratio = None
    if a.contract_size and b.contract_size:
        ratio = a.contract_size / b.contract_size
        if abs(ratio - 1.0) > 1e-9:
            reasons.append(
                f"面值不同：1 张 {a.venue}={a.contract_size} {a.base}，"
                f"1 张 {b.venue}={b.contract_size} {b.base}（{ratio:.4g}×）")
    return Equivalence(same_base=same_base, same_quote_family=same_quote,
                       same_settle=same_settle, contract_size_ratio=ratio,
                       reasons=tuple(reasons))


def comparable_price(a: PerpRef, b: PerpRef, price_a: float, price_b: float) -> Optional[float]:
    """两个合约的价格差（bps）。价格都是"每个 base"，可直接比。

    不同计价资产（USDT vs USDC）会带来 ~0.01% 的常数偏差，属于正常基差，
    调用方应结合 `compare().reasons` 判断是否要归因。
    """
    if not compare(a, b).comparable:
        return None
    if not price_a or not price_b:
        return None
    return (float(price_b) - float(price_a)) / float(price_a) * 10_000.0
