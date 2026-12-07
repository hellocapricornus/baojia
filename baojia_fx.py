"""baojia 报价机器人 - 三家交易所 C2C/USDT 法币汇率查询

封装币安 (Binance)、欧易 (OKX)、Bybit 三家公开 P2P 接口，
按国家 -> 法币代码 查询 USDT 兑该国法币的最优买入/卖出广告价。

所有函数均为 async，使用 aiohttp 并发请求，单次超时 8 秒，
单家失败不影响其他家返回（以 "n/a" 占位）。

公开接口（实测无需鉴权）：
- Binance: POST https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search
- OKX    : GET  https://www.okx.com/v3/c2c/tradingOrders/getMarketplaceAdList
- Bybit  : GET  https://api2.bybit.com/new-p2p/v5/p2p/item/online
"""

import asyncio
import logging

import aiohttp

import baojia_config  # noqa: F401  (预留统一超时/开关)
import baojia_utils

BAOJIA_FX_TIMEOUT = aiohttp.ClientTimeout(total=8)
BAOJIA_FX_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

# 支持的国家 -> 法币 ISO 代码（P2P 接口使用）
# 常用代收代付国家先列进来，后续可按需扩展
BAOJIA_FX_COUNTRY_MAP = {
    "越南": "VND",
    "越南盾": "VND",
    "菲律宾": "PHP",
    "菲律宾比索": "PHP",
    "泰国": "THB",
    "泰铢": "THB",
    "印尼": "IDR",
    "印度尼西亚": "IDR",
    "印尼盾": "IDR",
    "马来西亚": "MYR",
    "马币": "MYR",
    "柬埔寨": "KHR",
    "印度": "INR",
    "印度卢比": "INR",
    "尼日利亚": "NGN",
    "奈拉": "NGN",
    "肯尼亚": "KES",
    "加纳": "GHS",
    "墨西哥": "MXN",
    "墨西哥比索": "MXN",
    "巴西": "BRL",
    "巴西雷亚尔": "BRL",
    "土耳其": "TRY",
    "土耳其里拉": "TRY",
    "俄罗斯": "RUB",
    "卢布": "RUB",
    "乌克兰": "UAH",
    "格里夫纳": "UAH",
    "巴基斯坦": "PKR",
    "孟加拉": "BDT",
    "香港": "HKD",
    "港币": "HKD",
    "中国大陆": "CNY",
    "人民币": "CNY",
    "美国": "USD",
    "美元": "USD",
    "日本": "JPY",
    "日元": "JPY",
    "韩国": "KRW",
    "韩元": "KRW",
    "欧盟": "EUR",
    "欧元": "EUR",
    "英国": "GBP",
    "英镑": "GBP",
}

BAOJIA_FX_LOGGER = logging.getLogger("baojia_fx")


def baojia_fx_resolve_country(baojia_text):
    """把用户输入的国家名归一为 (国家名, 法币代码)。

    支持：
    - 直接命中 BAOJIA_FX_COUNTRY_MAP 的键；
    - 在已有报价的国家表中查一次（复用 baojia_list_countries），
      若该国名在映射中存在则复用。

    返回 None 表示不支持该国家。
    """
    baojia_clean = str(baojia_text or "").strip()
    if not baojia_clean:
        return None
    if baojia_clean in BAOJIA_FX_COUNTRY_MAP:
        return baojia_clean, BAOJIA_FX_COUNTRY_MAP[baojia_clean]
    # 兼容用户直接输入法币代码（如 VND）
    baojia_upper = baojia_clean.upper()
    for baojia_cn, baojia_ccy in BAOJIA_FX_COUNTRY_MAP.items():
        if baojia_upper == baojia_ccy:
            return baojia_cn, baojia_ccy
    return None


# ==================== Binance ====================

async def baojia_fx_binance(baojia_fiat):
    """币安 C2C：取 USDT 兑 fiat 的最优买/卖广告价（单位：1 USDT = ? fiat）。

    side="BUY" 表示广告商买入 USDT（用户卖出 USDT 换法币）→ 返回用户卖出参考价
    side="SELL" 表示广告商卖出 USDT（用户买入 USDT 花法币）→ 返回用户买入参考价
    """
    baojia_url = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
    baojia_payload_tpl = {
        "asset": "USDT",
        "fiat": baojia_fiat,
        "merchantCheck": False,
        "page": 1,
        "rows": 5,
        "tradeType": "{trade}",
        "transAmount": None,
        "countries": [],
        "proMerchantAds": False,
        "publisherType": None,
        "payTypes": [],
        "shieldMerchantAds": False,
        "onlyShowVerified": False,
    }

    async def _one(baojia_trade):
        baojia_payload = dict(baojia_payload_tpl)
        baojia_payload["tradeType"] = baojia_trade
        try:
            async with aiohttp.ClientSession(timeout=BAOJIA_FX_TIMEOUT) as baojia_sess:
                async with baojia_sess.post(
                    baojia_url, json=baojia_payload, headers=BAOJIA_FX_HEADERS
                ) as baojia_resp:
                    baojia_data = await baojia_resp.json(content_type=None)
        except Exception as baojia_exc:
            BAOJIA_FX_LOGGER.warning("Binance C2C %s 失败: %s", baojia_trade, baojia_exc)
            return None
        baojia_advs = (baojia_data or {}).get("data") or []
        if not baojia_advs:
            return None
        # adv 列表按价格升序已排好（tradeType=BUY 第一档即最高收 USDT 价；SELL 第一档即最低卖 USDT 价）
        baojia_adv = baojia_advs[0].get("adv") or {}
        baojia_price = baojia_adv.get("price")
        try:
            return float(baojia_price)
        except (TypeError, ValueError):
            return None

    baojia_sell_to_user, baojia_buy_from_user = await asyncio.gather(
        _one("SELL"),  # 广告商卖出 USDT → 用户用 fiat 买 USDT 的价
        _one("BUY"),   # 广告商买入 USDT → 用户卖出 USDT 换 fiat 的价
    )
    return {
        "platform": "币安",
        "buy": baojia_buy_from_user,   # 用户卖出 USDT 得法币（代收参考：越高越好）
        "sell": baojia_sell_to_user,   # 用户买入 USDT 花法币（代付参考：越低越好）
    }


# ==================== OKX ====================

async def baojia_fx_okx(baojia_fiat):
    """欧易 C2C：取 USDT 兑 fiat 最优买/卖广告价。

    side=buy 表示广告商买入 USDT（用户卖出）；side=sell 表示广告商卖出 USDT（用户买入）。
    """
    baojia_url = "https://www.okx.com/v3/c2c/tradingOrders/getMarketplaceAdList"

    async def _one(baojia_side):
        baojia_params = {
            "tradeTokenId": "USDT",
            "legalTokenId": baojia_fiat,
            "side": baojia_side,
            "paymentMethod": "",
            "limit": 5,
            "page": 1,
            "sort": "price_asc",
        }
        try:
            async with aiohttp.ClientSession(timeout=BAOJIA_FX_TIMEOUT) as baojia_sess:
                async with baojia_sess.get(
                    baojia_url, params=baojia_params, headers=BAOJIA_FX_HEADERS
                ) as baojia_resp:
                    baojia_data = await baojia_resp.json(content_type=None)
        except Exception as baojia_exc:
            BAOJIA_FX_LOGGER.warning("OKX C2C %s 失败: %s", baojia_side, baojia_exc)
            return None
        baojia_rows = (baojia_data or {}).get("data") or (baojia_data or {}).get("data", {}).get("data")
        # 数据结构可能包一层：{"data": {"data": [...], "limit": ...}}
        if isinstance(baojia_rows, dict):
            baojia_rows = baojia_rows.get("data") or []
        if not baojia_rows:
            return None
        try:
            return float(baojia_rows[0].get("price"))
        except (TypeError, ValueError):
            return None

    baojia_sell_to_user, baojia_buy_from_user = await asyncio.gather(
        _one("sell"),  # 广告商卖出 → 用户买入 USDT 参考价
        _one("buy"),   # 广告商买入 → 用户卖出 USDT 参考价
    )
    return {
        "platform": "欧易",
        "buy": baojia_buy_from_user,
        "sell": baojia_sell_to_user,
    }


# ==================== Bybit ====================

async def baojia_fx_bybit(baojia_fiat):
    """Bybit P2P：取 USDT 兑 fiat 最优买/卖广告价。

    side=1 广告商买入 USDT（用户卖出）；side=2 广告商卖出 USDT（用户买入）。
    """
    baojia_url = "https://api2.bybit.com/new-p2p/v5/p2p/item/online"

    async def _one(baojia_side):
        baojia_params = {
            "tokenId": "USDT",
            "currencyId": baojia_fiat,
            "side": baojia_side,
            "count": 5,
            "page": 1,
        }
        try:
            async with aiohttp.ClientSession(timeout=BAOJIA_FX_TIMEOUT) as baojia_sess:
                async with baojia_sess.get(
                    baojia_url, params=baojia_params, headers=BAOJIA_FX_HEADERS
                ) as baojia_resp:
                    baojia_data = await baojia_resp.json(content_type=None)
        except Exception as baojia_exc:
            BAOJIA_FX_LOGGER.warning("Bybit P2P %s 失败: %s", baojia_side, baojia_exc)
            return None
        baojia_items = ((baojia_data or {}).get("result") or {}).get("items") or []
        if not baojia_items:
            return None
        try:
            return float(baojia_items[0].get("price"))
        except (TypeError, ValueError):
            return None

    baojia_sell_to_user, baojia_buy_from_user = await asyncio.gather(
        _one(2),
        _one(1),
    )
    return {
        "platform": "Bybit",
        "buy": baojia_buy_from_user,
        "sell": baojia_sell_to_user,
    }


# ==================== 汇总 ====================

async def baojia_fx_fetch_all(baojia_fiat):
    """并发调用三家，返回列表。单家失败不阻断其他。"""
    baojia_results = await asyncio.gather(
        baojia_fx_binance(baojia_fiat),
        baojia_fx_okx(baojia_fiat),
        baojia_fx_bybit(baojia_fiat),
        return_exceptions=True,
    )
    baojia_out = []
    for baojia_res in baojia_results:
        if isinstance(baojia_res, Exception) or not baojia_res:
            continue
        baojia_out.append(baojia_res)
    return baojia_out


def baojia_fx_format_price(baojia_price):
    """按数量级格式化价格：大数千分位、小数位按位数自适应。"""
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


def baojia_fx_render(baojia_country, baojia_fiat, baojia_rows):
    """渲染回复 HTML 文本。"""
    baojia_lines = [
        f"💱 <b>{baojia_country}（1 USDT ≈ ? {baojia_fiat}）</b>",
        "",
        "<b>平台</b>          <b>卖出USDT→得法币</b>   <b>买入USDT→付法币</b>",
    ]
    for baojia_row in baojia_rows:
        baojia_lines.append(
            f"{baojia_utils.baojia_esc(baojia_row['platform'])}"
            f"     {baojia_fx_format_price(baojia_row.get('buy'))}"
            f"          {baojia_fx_format_price(baojia_row.get('sell'))}"
        )
    if not baojia_rows:
        baojia_lines.append("（三家均暂未返回该货币的行情）")
    baojia_lines.append("")
    baojia_lines.append("<i>数据来源：三家公开 C2C/P2P 广告最优价，仅供参考。</i>")
    return "\n".join(baojia_lines)
