"""K 线健康相关路由不能互相覆盖。

线上事故：新增的「单序列体检」用了 /api/kline-health 这个已被聚合版占用的路径，
FastAPI 先注册的胜出，前端健康徽标拿到单序列对象（没有 items），
每个图表在 render 里抛 `find of undefined`，整块 K 线白屏。
"""
from __future__ import annotations

from app.main import app


def _paths() -> set[str]:
    return {getattr(r, "path", "") for r in app.routes}


def test_health_paths_are_distinct():
    paths = _paths()
    assert "/api/kline-health" in paths
    assert "/api/kline-health/series" in paths
    assert "/api/kline-health/summary" in paths
    assert "/api/kline-repair" in paths


def test_no_duplicate_route_paths():
    seen: dict[tuple[str, str], int] = {}
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None) or set()
        for method in methods:
            key = (method, path)
            seen[key] = seen.get(key, 0) + 1
    dupes = [k for k, n in seen.items() if n > 1 and k[1].startswith("/api/")]
    assert not dupes, f"重复注册的路由：{dupes}"
