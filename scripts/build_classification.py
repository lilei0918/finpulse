"""生成前端分类元数据 web/src/classification.generated.json。

分类规则集中在这里维护；UI 只读取生成后的 JSON，不硬编码分类。
运行：
    .venv/bin/python -m scripts.build_classification
"""
from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "exports/finpulse-all-symbols.csv"
OUT = ROOT / "web/src/classification.generated.json"

GROUPS: dict[str, dict[str, list[str]]] = {
    "AI芯片与半导体": {
        "GPU、CPU、ASIC与芯片设计": "NVDA AMD AVGO MRVL ARM CBRS INTC QCOM TXN".split(),
        "存储芯片与HBM": "MU SKHYNIX SKHY SAMSUNG CXMT GIGADEV SNDK".split(),
        "数据存储与硬盘": "STXX WDC".split(),
        "晶圆制造与代工": "TSM".split(),
        "半导体设备与测试": "ASML AMAT LRCX KLAC TER HANMI".split(),
        "半导体材料与电子元件": "AXTI SAMSUNGEM".split(),
        "EDA与设计工具": "SNPS".split(),
    },
    "AI硬件与数据中心": {
        "光通信与CPO": "AAOI LITE COHR CIEN GLW ZHONGJI 300308".split(),
        "高速互连与网络设备": "ALAB CRDO ANET CSCO NOK".split(),
        "服务器与整机制造": "DELL SMCI HPE FLEX PENG HK0992".split(),
        "液冷与数据中心供电": "VRT".split(),
        "数据中心建设与托管": "APLD".split(),
    },
    "AI算力云、模型与软件": {
        "大型云计算与AI平台": "MSFT GOOGL AMZN ORCL META".split(),
        "独立GPU算力云（NeoCloud）": "CRWV NBIS IREN AGPU SHAZ".split(),
        "AI大模型": "OPENAI ANTHROPIC ANT MINIMAX ZHIPU MOONSHOT".split(),
        "AI应用与企业自动化": "PLTR PATH CRM NOW ADBE".split(),
        "数据库与数据平台": "MDB SNOW".split(),
        "企业软件与开发工具": "IBM ACN DDOG GTLB TEAM BSP ZM SHOP".split(),
        "网络安全与边缘计算": "CRWD PANW ZS NET AKAM BBX".split(),
    },
    "加密货币与Web3": {
        "核心加密资产": "BTC ETH".split(),
        "公链与区块链基础设施": "SOL BNB NEAR ICP LINK EIGEN".split(),
        "AI模型与推理": "TAO FET VVV 0G".split(),
        "AI算力与DePIN": "RENDER AKT ATH IO".split(),
        "AI智能体与Agent生态": "VIRTUAL AIXBT ACT GOAT ZEREBRO".split(),
        "AI数据与信息基础设施": "GRASS GRT VANA COOKIE KAITO".split(),
        "去中心化存储": "FIL AR".split(),
        "去中心化交易所": "HYPE".split(),
        "支付与数字身份": "XRP WLD".split(),
        "Meme币": "BRETT SPX 1000PEPE".split(),
    },
    "电力、能源与关键矿产": {
        "发电与电力设备": "GEV VST BE".split(),
        "核能与小型核反应堆": "OKLO".split(),
        "储能与电网": "FLNC".split(),
        "石油天然气企业": "XOM".split(),
        "稀土与关键矿产": "MP USAR CRML".split(),
        "工业制造与工程机械": "CAT".split(),
    },
    "互联网与消费": {
        "中国互联网与电商": "BABA PDD MEITUAN HK0700 TENCENT KUAISHOU 0700 9988".split(),
        "海外互联网与服务平台": "EBAY UBER NAVER HK0625".split(),
        "社交媒体与广告": "APP RDDT DJT RUM".split(),
        "游戏、传媒与娱乐": "SONY NFLX DIS TTWO AMC DKNG GME".split(),
        "消费电子": "AAPL HK1810 LGELECTRONICS GPRO".split(),
        "汽车与新能源汽车": "TSLA BYD RIVN HYUNDAI CVNA".split(),
        "零售与消费品牌": "WMT COST HD NKE POPMART".split(),
        "食品饮料与餐饮": "KO MCD WEN 600519".split(),
    },
    "金融与加密金融": {
        "银行、投行与资管": "JPM GS BX BRKB 000001".split(),
        "支付与金融科技": "V PYPL PAYP SOFI".split(),
        "加密交易所与券商": "COIN HOOD".split(),
        "稳定币与RWA": "CRCL SECZ USDEX".split(),
        "数字资产财库与相关证券": "MSTR STRC BMNR CYPH".split(),
        "比特币矿业与算力转型": "MARA HUT".split(),
        "待核实业务归属": "BNC FWDI".split(),
    },
    "航天、国防与前沿科技": {
        "商业航天与卫星通信": "SPCX SPCXUSD1 RKLB ASTS RDW".split(),
        "无人机与国防科技": "ONDS".split(),
        "人形机器人与具身智能": "UNITREE BOT".split(),
        "量子计算": "IONQ QNTX".split(),
    },
    "医疗健康": {
        "GLP-1与减重药": "LLY NVO VKTX".split(),
        "制药与生物科技": "MRK MRNA TWST".split(),
        "AI医疗与精准医疗": "TEM".split(),
        "数字医疗与健康设备": "HIMS OURA".split(),
        "医疗保险": "UNH".split(),
    },
    "指数、ETF与杠杆产品": {
        "美国宽基ETF": "SPY QQQ IWM".split(),
        "亚洲市场ETF": "EWJ EWT EWY KODEX200 KSTR 510300".split(),
        "其他区域ETF": "EWZ".split(),
        "半导体与AI行业ETF": "SMH DRAM LYTE".split(),
        "其他行业ETF": "XBI GDX URNM XLE BWET".split(),
        "加密货币ETF": "BITO ZCSH".split(),
        "纳指杠杆与反向ETF": "TQQQ SQQQ".split(),
        "半导体杠杆与反向ETF": "SOXL SOXS RAM".split(),
        "单股杠杆ETF": "NVDL MUU MVLL INTW SNXX MSTU TSLL".split(),
        "韩国单股杠杆ETF": "SKUU SKDD CSOPSAMSUNG2L CSOPSKHYNIX2L".split(),
        "区域与小盘杠杆ETF": "KORU TZA".split(),
        "国债杠杆ETF": "TMF TBT".split(),
        "波动率产品": "UVXY".split(),
    },
    "大宗商品与外汇": {
        "贵金属": "XAU XAG XPT XPD".split(),
        "工业金属": "COPPER".split(),
        "原油与天然气": "CL BZ NATGAS".split(),
        "外汇": "USDBRL".split(),
    },
}

CONCEPTS: dict[str, list[str]] = {
    "存储涨价与HBM": "MU SKHYNIX SKHY SAMSUNG CXMT SNDK HANMI DRAM MUU SKUU SKDD RAM".split(),
    "GPU租赁与算力价格": "NVDA AMD CRWV NBIS IREN AGPU SHAZ RENDER AKT ATH IO".split(),
    "CPO与光通信": "LITE AAOI COHR CIEN ZHONGJI GLW CRDO MRVL AVGO LYTE".split(),
    "AI电力瓶颈": "VRT GEV BE VST OKLO FLNC APLD NATGAS URNM".split(),
    "液冷与数据中心": "VRT APLD DELL SMCI".split(),
    "AI大模型竞争": "OPENAI ANTHROPIC ANT MINIMAX ZHIPU MOONSHOT GOOGL META MSFT BABA".split(),
    "特朗普与美国政策": "DJT BTC CRCL COIN MSTR MP USAR CRML".split(),
    "比特币生态联动": "BTC MSTR MSTU STRC MARA HUT IREN COIN BITO".split(),
    "韩国半导体联动": "SKHYNIX SKHY SAMSUNG HANMI SAMSUNGEM EWY KORU SKUU SKDD".split(),
    "机器人与具身智能": "TSLA UNITREE BOT NVDA TER ONDS".split(),
    "宏观风险偏好": "BTC ETH SOL QQQ SPY TQQQ SQQQ UVXY XAU TMF TBT".split(),
}
CONCEPT_ORDER = list(CONCEPTS)
# 二级赛道补充：按 symbol 精确补充，避免用 sub_category 批量映射误伤
# （例如 NVDA/AMD 已在别的概念里，不能整组塞进去）。
EXTRA_CONCEPTS: dict[str, list[str]] = {
    # 加密：公链/支付/Meme/杠杆产品 统一归入宏观风险偏好
    "XRP": ["宏观风险偏好"], "WLD": ["宏观风险偏好"],
    "NEAR": ["宏观风险偏好"], "LINK": ["宏观风险偏好"],
    "ICP": ["宏观风险偏好"], "EIGEN": ["宏观风险偏好"],
    "SPX": ["宏观风险偏好"], "BRETT": ["宏观风险偏好"],
    "SOXL": ["宏观风险偏好"], "SOXS": ["宏观风险偏好"],
    "XAG": ["宏观风险偏好"],
    # AI 模型 / 智能体 / 数据层
    "TAO": ["AI大模型竞争"], "FET": ["AI大模型竞争"],
    "VVV": ["AI大模型竞争"], "0G": ["AI大模型竞争"],
    "COOKIE": ["AI大模型竞争"], "GRASS": ["AI大模型竞争"],
    "KAITO": ["AI大模型竞争"], "GRT": ["AI大模型竞争"],
    "VANA": ["AI大模型竞争"], "VIRTUAL": ["AI大模型竞争"],
    "ACT": ["AI大模型竞争"], "ZEREBRO": ["AI大模型竞争"],
    "AIXBT": ["AI大模型竞争"], "GOAT": ["AI大模型竞争"],
    "AMZN": ["AI大模型竞争"], "ORCL": ["AI大模型竞争"],
    "TENCENT": ["AI大模型竞争"], "0700": ["AI大模型竞争"],
    # 去中心化存储 → 算力/DePIN
    "FIL": ["GPU租赁与算力价格"], "AR": ["GPU租赁与算力价格"],
    # 光通信 / 韩国 ETF
    "300308": ["CPO与光通信"], "KSTR": ["韩国半导体联动"],
}
EXTRA_LABELS = {
    "600519": "贵州茅台", "300308": "中际旭创", "000001": "平安银行",
    "510300": "沪深300ETF", "0700": "腾讯控股", "9988": "阿里巴巴",
}

KR = set("SKHYNIX SKHY SAMSUNG SAMSUNGEM HANMI EWY KODEX200 KORU SKUU SKDD "
         "CSOPSAMSUNG2L CSOPSKHYNIX2L NAVER HYUNDAI LGELECTRONICS".split())
HK = set("HK0700 HK1810 HK0625 HK0992 0700 9988".split())
CN = set("BABA PDD MEITUAN TENCENT KUAISHOU BYD 600519 300308 000001 510300".split())
TW = {"TSM"}
JP = set("EWJ SONY".split())
OTHER = set("ASML NOK EWZ USDBRL".split())
PRE_IPO = set("OPENAI MINIMAX MOONSHOT".split())
NEEDS_REVIEW = set("BNC FWDI HK0625 ANT ANTHROPIC HK0700 TENCENT SKHYNIX SKHY SPCX SPCXUSD1 "
                   "MSTR STRC BZ COPPER NATGAS USDBRL SAMSUNG HANMI OPENAI MOONSHOT".split())
RELATED = {
    "HK0700": ["TENCENT"], "TENCENT": ["HK0700"],
    "SKHYNIX": ["SKHY"], "SKHY": ["SKHYNIX"],
    "SPCX": ["SPCXUSD1"], "SPCXUSD1": ["SPCX"],
    "MSTR": ["STRC"], "STRC": ["MSTR"],
    "SAMSUNG": ["SAMSUNGEM"], "SAMSUNGEM": ["SAMSUNG"],
}
WORK_FACTOR = {
    "TQQQ": 3, "SQQQ": -3, "SOXL": 3, "SOXS": -3, "TZA": -3,
    "TMF": 3, "TBT": -3, "UVXY": 1.5, "NVDL": 2, "MUU": 2,
    "MSTU": 2, "TSLL": 2, "SKUU": 2, "SKDD": -2,
    "CSOPSAMSUNG2L": 2, "CSOPSKHYNIX2L": 2, "KORU": 3,
}


def load_catalog() -> dict[str, dict[str, str]]:
    source = (ROOT / "web/src/tradfi.ts").read_text(encoding="utf-8")
    out: dict[str, dict[str, str]] = {}
    item_re = re.compile(
        r'symbol:\s*"([^"]+)"\s*,\s*name:\s*"([^"]*)"(?:\s*,\s*brief:\s*"([^"]*)")?'
    )
    for line in source.splitlines():
        match = item_re.search(line)
        if match:
            symbol, name, brief = match.groups()
            out[symbol] = {"name": name, "brief": brief or ""}
    return out


def base_of(symbol: str) -> str:
    if symbol.endswith("USDT"):
        return symbol[:-4]
    # 港股腾讯/阿里现货在 API 中使用 00700/09988，分类表使用 0700/9988。
    if symbol.isdigit() and len(symbol) == 5:
        return symbol[1:]
    return symbol


def market_of(base: str, primary: str) -> str:
    if primary == "加密货币与Web3":
        return "CRYPTO"
    if primary == "大宗商品与外汇":
        return "OTHER"
    if base in KR:
        return "KR"
    if base in HK:
        return "HK"
    if base in CN:
        return "CN"
    if base in TW:
        return "TW"
    if base in JP:
        return "JP"
    if base in OTHER:
        return "OTHER"
    return "US"


def main() -> None:
    rows = list(csv.DictReader(EXPORT.open(encoding="utf-8-sig")))
    actual = {base_of(row["symbol"]) for row in rows}
    assigned: dict[str, tuple[str, str]] = {}
    for primary, subs in GROUPS.items():
        for sub, symbols in subs.items():
            for base in symbols:
                if base in assigned:
                    raise SystemExit(f"重复分类: {base} -> {assigned[base]} / {(primary, sub)}")
                assigned[base] = (primary, sub)
    missing = sorted(actual - set(assigned))
    if missing:
        raise SystemExit(f"分类不完整 missing={missing}")

    catalog = load_catalog()
    labels = {base_of(row["symbol"]): row["名称"] for row in rows}
    labels.update(EXTRA_LABELS)
    tags_by_base: dict[str, list[str]] = {base: [] for base in actual}
    for concept, symbols in CONCEPTS.items():
        for base in symbols:
            if base in tags_by_base and concept not in tags_by_base[base]:
                tags_by_base[base].append(concept)
    for base, concepts in EXTRA_CONCEPTS.items():
        if base not in tags_by_base:
            continue
        for concept in concepts:
            if concept not in tags_by_base[base]:
                tags_by_base[base].append(concept)

    symbols: dict[str, dict] = {}
    for base, (primary, sub) in assigned.items():
        if base not in actual and base not in EXTRA_LABELS:
            continue
        market = market_of(base, primary)
        info = catalog.get(base, {})
        asset_type = (
            "crypto" if primary == "加密货币与Web3"
            else "etf" if primary == "指数、ETF与杠杆产品"
            else "fx" if base == "USDBRL"
            else "commodity" if primary == "大宗商品与外汇"
            else "stock"
        )
        factor = WORK_FACTOR.get(base)
        symbols[base] = {
            "primary_category": primary,
            "sub_category": sub,
            "asset_type": asset_type,
            "instrument_type": "perp",
            "exchange": "BINANCE",
            "underlying_market": market,
            "underlying_id": base,
            "issuer_id": base,
            "settlement_currency": "USDT",
            "listing_status": "pre_ipo" if base in PRE_IPO else "listed",
            "theme_tags": tags_by_base.get(base, []),
            "leverage_factor": abs(factor) if factor else None,
            "is_inverse": bool(factor and factor < 0),
            "is_watchlist": None,  # 以运行期 /api/watchlist 为准，不在静态配置里固化
            "description": info.get("brief") or labels.get(base, ""),
            "related_symbols": RELATED.get(base, []),
            "metadata_status": "needs_review" if base in NEEDS_REVIEW else "classified",
        }

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "primary_order": [
            {"name": primary, "subs": list(subs)}
            for primary, subs in GROUPS.items()
        ],
        "concept_order": CONCEPT_ORDER,
        "market_order": ["CRYPTO", "US", "CN", "HK", "TW", "KR", "JP", "OTHER"],
        "market_labels": {
            "CRYPTO": "加密货币", "US": "美国市场", "CN": "中国内地",
            "HK": "中国香港", "TW": "中国台湾", "KR": "韩国市场",
            "JP": "日本市场", "OTHER": "欧洲及其他",
        },
        "symbols": symbols,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已生成 {OUT}：{len(symbols)} 个标的，{len(GROUPS)} 个一级分类，{len(CONCEPTS)} 个概念分组")


if __name__ == "__main__":
    main()
