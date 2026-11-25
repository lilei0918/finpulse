"""代理品种数据源（阶段4）。

目前使用 Binance 24 小时 TradFi 永续作为宏观代理：
  SPYUSDT→标普500, QQQUSDT→纳指, SMHUSDT→半导体, GDXUSDT→黄金矿业,
  TMFUSDT→美债3x, IBITUSDT→BTC ETF ...
代理价一律标记 quality=proxy，界面须注明"代理品种"，不得伪装成真实指数价。
见 config/sources.yaml 的 proxy_of 字段与 docs/FINDINGS.md §1.3。
"""
from __future__ import annotations

from .binance_futures import BinanceFapiSource


class ProxySource(BinanceFapiSource):
    name = "proxy"

    def __init__(self, items, status_cb):
        super().__init__(
            items, status_cb,
            name="proxy",
            source_kinds=("binance_tradifi",),
            perp_symbols=set(),
        )
