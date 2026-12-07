"""baojia 报价机器人 - USDT 兑法币汇率查询

由于币安/欧易/Bybit 的 C2C/P2P 子域名（p2p.binance.com 等）
会对阿里云机房 IP 风控，永远无法返回数据。
改用以下两套**主站公开 API**（机房 IP 友好）组合计算：

1. er-api.com（免费无鉴权）：返回 USD 兑全球法币中间价
   GET https://open.er-api.com/v6/latest/USD
   -> {"rates": {"VND": 25400.0, "MYR": 4.65, ...}}

2. 三家现货 USDT/USD 锚点（实时，毫秒级）：
   - 币安：GET https://api.binance.com/api/v3/ticker/price?symbol=USDCUSDT
   - 欧易：GET https://www.okx.com/api/v5/market/ticker?instId=USDC-USDT
   - Bybit：GET https://api.bybit.com/v5/market/tickers?category=spot&symbol=USDCUSDT

计算公式：1 USDT ≈ (1 USDCUSDT) × (USD/fiat 中间价)
   - USDCUSDT ≈ 1.00038 表示 1 USDT ≈ 0.99962 USD
   - 乘上 USD/VND=25400 -> 1 USDT ≈ 25390 VND
"""

import asyncio
import logging

import aiohttp

import baojia_utils

BAOJIA_FX_TIMEOUT = aiohttp.ClientTimeout(total=8)
BAOJIA_FX_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

# 支持的国家 -> 法币 ISO 代码
BAOJIA_FX_COUNTRY_MAP = {
    "越南": "VND", "越南盾": "VND",
    "菲律宾": "PHP", "菲律宾比索": "PHP",
    "泰国": "THB", "泰铢": "THB",
    "印尼": "IDR", "印度尼西亚": "IDR", "印尼盾": "IDR",
    "马来西亚": "MYR", "马币": "MYR",
    "柬埔寨": "KHR",
    "印度": "INR", "印度卢比": "INR",
    "尼日利亚": "NGN", "奈拉": "NGN",
    "肯尼亚": "KES", "加纳": "GHS",
    "墨西哥": "MXN", "墨西哥比索": "MXN",
    "巴西": "BRL", "巴西雷亚尔": "BRL",
    "土耳其": "TRY", "土耳其里拉": "TRY",
    "俄罗斯": "RUB", "卢布": "RUB",
    "乌克兰": "UAH", "格里夫纳": "UAH",
    "巴基斯坦": "PKR", "孟加拉": "BDT",
    "香港": "HKD", "港币": "HKD",
    "中国大陆": "CNY", "人民币": "CNY",
    "美国": "USD", "美元": "USD",
    "日本": "JPY", "日元": "JPY",
    "韩国": "KRW", "韩元": "KRW",
    "欧盟": "EUR", "欧元": "EUR",
    "英国": "GBP", "英镑": "GBP",
}

BAOJIA_FX_LOGGER = logging.getLogger("baojia_fx")


def baojia_fx_resolve_country(baojia_text):
    """用户输入 -> (国家名, 法币代码)。"""
    baojia_clean = str(baojia_text or "").strip()
    if not baojia_clean:
        return None
    if baojia_clean in BAOJIA_FX_COUNTRY_MAP:
        return baojia_clean, BAOJIA_FX_COUNTRY_MAP[baojia_clean]
    baojia_upper = baojia_clean.upper()
    for baojia_cn, baojia_ccy in BAOJIA_FX_COUNTRY_MAP.items():
        if baojia_upper == baojia_ccy:
            return baojia_cn, baojia_ccy
    return None


# ==================== 1. USD/fiat 中间价（er-api） ====================

async def baojia_fx_usd_to_fiat(baojia_fiat):
    """返回 1 USD 兑 fiat 的中间价（float）。失败返回 None。"""
    baojia_url = "https://open.er-api.com/v6/latest/USD"
    try:
        async with aiohttp.ClientSession(timeout=BAOJIA_FX_TIMEOUT) as baojia_sess:
            async with baojia_sess.get(baojia_url, headers=BAOJIA_FX_HEADERS) as baojia_resp:
                baojia_status = baojia_resp.status
                baojia_data = await baojia_resp.json(content_type=None)
    except Exception as baojia_exc:
        BAOJIA_FX_LOGGER.warning("er-api USD->%s 网络失败: %r", baojia_fiat, baojia_exc)
        return None
    if baojia_status >= 400:
        BAOJIA_FX_LOGGER.warning("er-api HTTP %s", baojia_status)
        return None
    baojia_rate = (baojia_data or {}).get("rates", {}).get(baojia_fiat)
    try:
        baojia_value = float(baojia_rate)
        return baojia_value if baojia_value > 0 else None
    except (TypeError, ValueError):
        return None


# ==================== 2. 三家现货 USDCUSDT 实时锚 ====================

async def baojia_fx_binance_anchor():
    """币安 USDCUSDT 现货最新价：1 USDC = ? USDT。返回 float，失败 None。"""
    baojia_url = "https://api.binance.com/api/v3/ticker/price"
    try:
        async with aiohttp.ClientSession(timeout=BAOJIA_FX_TIMEOUT) as baojia_sess:
            async with baojia_sess.get(
                baojia_url, params={"symbol": "USDCUSDT"}, headers=BAOJIA_FX_HEADERS
            ) as baojia_resp:
                baojia_data = await baojia_resp.json(content_type=None)
    except Exception as baojia_exc:
        BAOJIA_FX_LOGGER.warning("Binance USDCUSDT 网络失败: %r", baojia_exc)
        return None
    try:
        return float(baojia_data.get("price"))
    except (TypeError, ValueError):
        return None


async def baojia_fx_okx_anchor():
    """欧易 USDC-USDT 现货最新价。"""
    baojia_url = "https://www.okx.com/api/v5/market/ticker"
    try:
        async with aiohttp.ClientSession(timeout=BAOJIA_FX_TIMEOUT) as baojia_sess:
            async with baojia_sess.get(
                baojia_url, params={"instId": "USDC-USDT"}, headers=BAOJIA_FX_HEADERS
            ) as baojia_resp:
                baojia_data = await baojia_resp.json(content_type=None)
    except Exception as baojia_exc:
        BAOJIA_FX_LOGGER.warning("OKX USDC-USDT 网络失败: %r", baojia_exc)
        return None
    try:
        baojia_list = (baojia_data or {}).get("data") or []
        return float(baojia_list[0].get("last")) if baojia_list else None
    except (TypeError, ValueError, IndexError):
        return None


async def baojia_fx_bybit_anchor():
    """Bybit USDCUSDT 现货最新价。"""
    baojia_url = "https://api.bybit.com/v5/market/tickers"
    try:
        async with aiohttp.ClientSession(timeout=BAOJIA_FX_TIMEOUT) as baojia_sess:
            async with baojia_sess.get(
                baojia_url,
                params={"category": "spot", "symbol": "USDCUSDT"},
                headers=BAOJIA_FX_HEADERS,
            ) as baojia_resp:
                baojia_data = await baojia_resp.json(content_type=None)
    except Exception as baojia_exc:
        BAOJIA_FX_LOGGER.warning("Bybit USDCUSDT 网络失败: %r", baojia_exc)
        return None
    try:
        baojia_list = ((baojia_data or {}).get("result") or {}).get("list") or []
        return float(baojia_list[0].get("lastPrice")) if baojia_list else None
    except (TypeError, ValueError, IndexError):
        return None


# ==================== 3. 汇总：每家给出 1 USDT ≈ ? fiat ====================

async def baojia_fx_fetch_all(baojia_fiat):
    """并发取 er-api 中间价 + 三家锚点，返回每平台一行。"""
    baojia_usd_fiat, baojia_bin_anchor, baojia_okx_anchor, baojia_byb_anchor = (
        await asyncio.gather(
            baojia_fx_usd_to_fiat(baojia_fiat),
            baojia_fx_binance_anchor(),
            baojia_fx_okx_anchor(),
            baojia_fx_bybit_anchor(),
        )
    )

    def baojia_calc(baojia_anchor):
        """1 USDT ≈ ? fiat。
        锚点 USDCUSDT=p 表示 1 USDC(≈1 USD) = p USDT，
        即 1 USDT = (1/p) USD × (USD/fiat 中间价)。"""
        if not baojia_anchor or not baojia_usd_fiat or baojia_anchor <= 0:
            return None
        return baojia_usd_fiat / baojia_anchor

    return {
        "usd_fiat": baojia_usd_fiat,
        "rows": [
            {"platform": "币安", "price": baojia_calc(baojia_bin_anchor), "anchor": baojia_bin_anchor},
            {"platform": "欧易", "price": baojia_calc(baojia_okx_anchor), "anchor": baojia_okx_anchor},
            {"platform": "Bybit", "price": baojia_calc(baojia_byb_anchor), "anchor": baojia_byb_anchor},
        ],
    }


# ==================== 4. 渲染 ====================

def baojia_fx_format_price(baojia_price):
    """按数量级格式化价格。"""
    if baojia_price is None:
        return "n/a"
    try:
        baojia_p = float(baojia_price)
    except (TypeError, ValueError):
        return "n/a"
    if baojia_p >= 1000:
        return f"{baojia_p:,.2f}"
    if baojia_p >= 10:
        return f"{baojia_p:,.4f}"
    return f"{baojia_p:.6f}"


def baojia_fx_render(baojia_country, baojia_fiat, baojia_payload):
    """渲染回复 HTML 文本。"""
    baojia_usd_fiat = baojia_payload.get("usd_fiat")
    baojia_rows = baojia_payload.get("rows") or []
    baojia_lines = [
        f"💱 <b>{baojia_country}（1 USDT ≈ ? {baojia_fiat}）</b>",
        "",
        "<b>平台</b>          <b>USDT→法币参考价</b>   <b>现货锚(USDC/USDT)</b>",
    ]
    for baojia_row in baojia_rows:
        baojia_lines.append(
            f"{baojia_utils.baojia_esc(baojia_row['platform'])}"
            f"          {baojia_fx_format_price(baojia_row.get('price'))}"
            f"               {baojia_fx_format_price(baojia_row.get('anchor'))}"
        )
    if not any(baojia_row.get("price") for baojia_row in baojia_rows):
        baojia_lines.append("（实时价暂未取到，请稍后重试）")
    baojia_lines.append("")
    if baojia_usd_fiat:
        baojia_lines.append(f"<i>USD/{baojia_fiat} 中间价：{baojia_fx_format_price(baojia_usd_fiat)}</i>")
    baojia_lines.append("<i>数据源：er-api（每日中间价）× 三家现货 USDC/USDT 实时锚，仅供参考。</i>")
    return "\n".join(baojia_lines)
