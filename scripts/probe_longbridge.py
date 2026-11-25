#!/usr/bin/env python3
"""
阶段 0：Longbridge 数据可得性探测（只读）

对目标品种逐个实测：
  1. 能否取到实时报价（价格 / 昨收 / 涨跌幅 / 交易状态）
  2. 行情时间戳与本机时间延迟
  3. 盘前 / 盘后 / 夜盘字段是否有数据
  4. A 股 / 指数符号格式（尝试多种写法）

本脚本绝不发送任何订单、撤单、划转请求。
"""
import os
import sys
import time
from datetime import datetime


def load_dotenv(path=".env"):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_dotenv()

US_STOCKS = ["NVDA.US", "AAPL.US", "MSFT.US", "GOOGL.US", "AMZN.US", "META.US",
             "TSLA.US", "AVGO.US", "TSM.US", "AMD.US", "MU.US", "SMCI.US"]
US_INDEX_CANDIDATES = [".IXIC.US", ".DJI.US", ".SPX.US", ".VIX.US", ".IXIC",
                       ".NDX.US", ".COMP.US", ".DJI", ".SPX", ".VIX",
                       "IXIC.US", "NDX.US", "SPX.US"]
US_ETFS = ["UUP.US", "SPY.US", "QQQ.US", "VIXY.US", ".DXY.US", "DX-Y.NYB"]
CN_STOCKS = ["600519.SH", "000001.SZ", "300750.SZ"]
CN_INDEX_CANDIDATES = ["000001.SH", "399001.SZ", "399106.SZ", "000300.SH",
                       "000688.SH", "000001.HK", "HSI.HK", "HSCEI.HK"]
HK = ["700.HK", "9888.HK", "0005.HK"]


def fmt_timestamp(dt):
    if dt is None:
        return "None"
    if isinstance(dt, datetime):
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return str(dt)


def report_section(name, results):
    print(f"\n{'=' * 60}")
    print(f"### {name}")
    print(f"{'=' * 60}")
    for row in results:
        sym = row.get("symbol", "")
        ok = row.get("ok", False)
        if not ok:
            print(f"  {sym:<12} ✗ {row.get('error', 'no data')}")
            continue
        print(f"  {sym:<12} ✓ last={row.get('last')}  chg={row.get('chg_pct')}%"
              f"  status={row.get('trade_status')}")
        print(f"    ts_exchange={row.get('ts_exchange')}  delay={row.get('delay_ms')}ms")
        pre = row.get("pre_market")
        post = row.get("post_market")
        ov = row.get("overnight")
        if pre:
            print(f"    pre_market={pre}")
        if post:
            print(f"    post_market={post}")
        if ov:
            print(f"    overnight={ov}")


def _detect_oauth_client_id() -> str:
    """从 ~/.longbridge/openapi/tokens/<client_id> 自动识别 OAuth client_id。"""
    env = os.environ.get("LONGBRIDGE_CLIENT_ID", "")
    if env:
        return env
    import glob

    files = glob.glob(os.path.expanduser("~/.longbridge/openapi/tokens/*"))
    if files:
        return os.path.basename(files[0])
    return ""


def _build_quote_context():
    """依次尝试 OAuth（CLI 登录）与 API Key（控制台 token），返回第一个可用的 ctx。"""
    from longbridge.openapi import Config, Language, QuoteContext

    app_key = os.environ.get("LONGBRIDGE_APP_KEY", "")
    app_secret = os.environ.get("LONGBRIDGE_APP_SECRET", "")
    access_token = os.environ.get("LONGBRIDGE_ACCESS_TOKEN", "")

    attempts = []
    client_id = _detect_oauth_client_id()
    if client_id:
        def _oauth():
            from longbridge.openapi import OAuthBuilder

            oauth = OAuthBuilder(client_id).build(lambda url: print("OAuth 授权 URL:", url))
            return Config.from_oauth(oauth)

        attempts.append(("OAuth", _oauth))
    if app_key and app_secret and access_token:
        attempts.append((
            "API Key",
            lambda: Config.from_apikey(
                app_key=app_key, app_secret=app_secret, access_token=access_token,
                language=Language.ZH_CN, enable_overnight=True,
                enable_print_quote_packages=False,
            ),
        ))

    if not attempts:
        print("✗ 未配置 Longbridge 凭证（.env 的 LONGBRIDGE_* 或 CLI OAuth）", file=sys.stderr)
        return None, None

    for label, make in attempts:
        try:
            cfg = make()
            ctx = QuoteContext(cfg)
            # 用一次廉价查询确认凭证可用
            ctx.quote(["AAPL.US"])
            print(f"✓ 使用 {label} 认证成功 (SDK longbridge 5.x)")
            return ctx, label
        except Exception as e:  # noqa: BLE001
            print(f"✗ {label} 认证失败: {str(e)[:160]}")
    return None, None


def main():
    try:
        import longbridge  # noqa: F401
    except ImportError as e:
        print(f"✗ longbridge SDK 未安装: {e}（uv sync 后重试）", file=sys.stderr)
        sys.exit(1)

    ctx, label = _build_quote_context()
    if ctx is None:
        print("\n提示：凭证已过期或未配置。请：", file=sys.stderr)
        print("  1) 到 open.longbridge.com → 密钥管理 重新生成 Access Token 填入 .env；或", file=sys.stderr)
        print("  2) 运行 `longbridge auth login` 走 OAuth 授权。", file=sys.stderr)
        sys.exit(2)
    print(f"  当前时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S %Z')}")

    def probe(symbols):
        """批量查询一组符号，返回结果行列表。"""
        if not symbols:
            return []
        t0 = time.time()
        try:
            resp = ctx.quote(symbols)
        except Exception as e:
            return [{"symbol": s, "ok": False, "error": f"quote() failed: {e}"}
                    for s in symbols]
        rows = []
        for q in resp:
            try:
                last = getattr(q, "last_done", None)
                prev = getattr(q, "prev_close", None)
                chg = getattr(q, "change_rate", None)
                if chg is None and prev and last:
                    try:
                        chg = round((float(last) / float(prev) - 1) * 100, 3)
                    except (TypeError, ValueError, ZeroDivisionError):
                        chg = None
                ts = getattr(q, "timestamp", None)
                status = getattr(q, "trade_status", None)
                if hasattr(status, "name"):
                    status = status.name
                delay = None
                if ts is not None:
                    ts_ms = int(ts.timestamp() * 1000) if isinstance(ts, datetime) else int(ts)
                    delay = int((time.time() * 1000) - ts_ms)
                def ext(qq, name):
                    obj = getattr(qq, name, None)
                    if obj is None:
                        return None
                    vals = []
                    for a in ("last_done", "open", "high", "low", "volume", "timestamp"):
                        v = getattr(obj, a, None)
                        if v is not None:
                            vals.append(f"{a}={v}")
                    return ", ".join(vals) if vals else "present"
                rows.append({
                    "symbol": str(getattr(q, "symbol", "?")),
                    "ok": True,
                    "last": last,
                    "chg_pct": chg,
                    "trade_status": status,
                    "ts_exchange": fmt_timestamp(ts),
                    "delay_ms": delay,
                    "pre_market": ext(q, "pre_market_quote"),
                    "post_market": ext(q, "post_market_quote"),
                    "overnight": ext(q, "overnight_quote"),
                })
            except Exception as e:
                rows.append({"symbol": "?", "ok": False, "error": f"parse: {e}"})
        t1 = time.time()
        print(f"    (batch {symbols[0]}.. 耗时 {(t1-t0)*1000:.0f}ms)")
        return rows

    report_section("美股 (US)", probe(US_STOCKS))
    report_section("美股指数候选 (尝试多写法)", probe(US_INDEX_CANDIDATES))
    report_section("ETF (含 DXY 代理候选)", probe(US_ETFS))
    report_section("A股", probe(CN_STOCKS))
    report_section("A股/香港指数候选", probe(CN_INDEX_CANDIDATES))
    report_section("港股", probe(HK))

    # 盘前/盘后/夜盘：再单独探测一次美股，输出扩展行情详情
    print("\n--- 美股扩展行情详情 (pre/post/overnight) ---")
    try:
        resp = ctx.quote(US_STOCKS)
        for q in resp:
            sym = str(getattr(q, "symbol", "?"))
            print(f"\n{sym}: last={getattr(q, 'last_done', None)} "
                  f"status={getattr(q, 'trade_status', None)}")
            for attr in ("pre_market_quote", "post_market_quote", "overnight_quote"):
                obj = getattr(q, attr, None)
                if obj is None:
                    print(f"  {attr}: 无")
                    continue
                d = {}
                for a in ("last_done", "open", "high", "low", "volume", "timestamp",
                          "prev_close"):
                    v = getattr(obj, a, None)
                    d[a] = v
                print(f"  {attr}: {d}")
    except Exception as e:
        print(f"✗ 扩展行情查询失败: {e}")

    print("\n✓ 探测完成。结果写入 docs/FINDINGS.md 以人工整理。")


if __name__ == "__main__":
    main()
