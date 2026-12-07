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

# 支持的国家 -> 法币 ISO 代码（覆盖全球主要国家/地区，含常见别名）
BAOJIA_FX_COUNTRY_MAP = {
    # ---------- 东亚 & 东南亚 ----------
    "中国大陆": "CNY", "中国": "CNY", "人民币": "CNY", "人民币元": "CNY",
    "香港": "HKD", "港币": "HKD", "港元": "HKD", "港币汇率": "HKD",
    "澳门": "MOP", "澳门元": "MOP", "葡币": "MOP",
    "台湾": "TWD", "台币": "TWD", "新台币": "TWD",
    "日本": "JPY", "日元": "JPY",
    "韩国": "KRW", "韩元": "KRW", "南韩": "KRW", "南北朝鲜": "KRW",
    "朝鲜": "KPW", "朝鲜元": "KPW",
    "蒙古": "MNT", "蒙古图格里克": "MNT", "外蒙古": "MNT",
    "越南": "VND", "越南盾": "VND",
    "菲律宾": "PHP", "菲律宾比索": "PHP", "菲币": "PHP",
    "泰国": "THB", "泰铢": "THB",
    "印尼": "IDR", "印度尼西亚": "IDR", "印尼盾": "IDR", "印尼卢比": "IDR",
    "马来西亚": "MYR", "马币": "MYR", "林吉特": "MYR",
    "新加坡": "SGD", "新元": "SGD", "新加坡元": "SGD",
    "柬埔寨": "KHR", "柬埔寨瑞尔": "KHR", "瑞尔": "KHR",
    "老挝": "LAK", "老挝基普": "LAK", "基普": "LAK",
    "缅甸": "MMK", "缅币": "MMK", "缅元": "MMK",

    # ---------- 南亚 ----------
    "印度": "INR", "印度卢比": "INR", "卢比": "INR",
    "巴基斯坦": "PKR", "巴基斯坦卢比": "PKR",
    "孟加拉": "BDT", "孟加拉国": "BDT", "塔卡": "BDT", "孟加拉塔卡": "BDT",
    "尼泊尔": "NPR", "尼泊尔卢比": "NPR",
    "斯里兰卡": "LKR", "斯里兰卡卢比": "LKR",
    "不丹": "BTN", "不丹努尔特鲁姆": "BTN",
    "马尔代夫": "MVR", "马尔代夫拉菲亚": "MVR",
    "阿富汗": "AFN", "阿富汗尼": "AFN", "阿富汗卢比": "AFN",
    "东帝汶": "USD", "帝汶": "USD",

    # ---------- 中亚 ----------
    "哈萨克斯坦": "KZT", "坚戈": "KZT",
    "乌兹别克斯坦": "UZS", "乌兹别克苏姆": "UZS",
    "吉尔吉斯斯坦": "KGS", "索姆": "KGS",
    "塔吉克斯坦": "TJS", "塔吉克索莫尼": "TJS",
    "土库曼斯坦": "TMT", "土库曼马纳特": "TMT",

    # ---------- 中东 ----------
    "土耳其": "TRY", "土耳其里拉": "TRY", "土币": "TRY",
    "伊朗": "IRR", "伊朗里亚尔": "IRR",
    "伊拉克": "IQD", "伊拉克第纳尔": "IQD",
    "以色列": "ILS", "以色列谢克尔": "ILS", "谢克尔": "ILS",
    "沙特": "SAR", "沙特阿拉伯": "SAR", "沙特里亚尔": "SAR",
    "阿联酋": "AED", "阿联酋迪拉姆": "AED", "迪拉姆": "AED",
    "卡塔尔": "QAR", "卡塔尔里亚尔": "QAR",
    "科威特": "KWD", "科威特第纳尔": "KWD",
    "巴林": "BHD", "巴林第纳尔": "BHD",
    "阿曼": "OMR", "阿曼里亚尔": "OMR",
    "约旦": "JOD", "约旦第纳尔": "JOD",
    "黎巴嫩": "LBP", "黎巴嫩镑": "LBP",
    "叙利亚": "SYP", "叙利亚镑": "SYP",
    "也门": "YER", "也门里亚尔": "YER",
    "巴勒斯坦": "ILS",

    # ---------- 欧洲 ----------
    "欧盟": "EUR", "欧元": "EUR", "欧元区": "EUR",
    "德国": "EUR", "法国": "EUR", "意大利": "EUR", "西班牙": "EUR",
    "荷兰": "EUR", "比利时": "EUR", "卢森堡": "EUR", "爱尔兰": "EUR",
    "葡萄牙": "EUR", "奥地利": "EUR", "芬兰": "EUR", "希腊": "EUR",
    "斯洛伐克": "EUR", "斯洛文尼亚": "EUR", "爱沙尼亚": "EUR",
    "拉脱维亚": "EUR", "立陶宛": "EUR", "塞浦路斯": "EUR",
    "马耳他": "EUR", "克罗地亚": "EUR",
    "英国": "GBP", "英镑": "GBP",
    "瑞士": "CHF", "瑞士法郎": "CHF",
    "列支敦士登": "CHF",
    "摩纳哥": "EUR", "圣马力诺": "EUR", "梵蒂冈": "EUR", "安道尔": "EUR",
    "瑞典": "SEK", "瑞典克朗": "SEK",
    "挪威": "NOK", "挪威克朗": "NOK",
    "丹麦": "DKK", "丹麦克朗": "DKK",
    "冰岛": "ISK", "冰岛克朗": "ISK",
    "波兰": "PLN", "兹罗提": "PLN",
    "捷克": "CZK", "捷克克朗": "CZK",
    "匈牙利": "HUF", "匈牙利福林": "HUF",
    "罗马尼亚": "RON", "罗马尼亚列伊": "RON",
    "保加利亚": "BGN", "保加利亚列弗": "BGN",
    "塞尔维亚": "RSD", "塞尔维亚第纳尔": "RSD",
    "波黑": "BAM", "波黑可兑换马克": "BAM",
    "阿尔巴尼亚": "ALL", "阿尔巴尼亚列克": "ALL",
    "北马其顿": "MKD", "北马其顿代纳尔": "MKD",
    "黑山": "EUR", "科索沃": "EUR",
    "乌克兰": "UAH", "格里夫纳": "UAH",
    "白俄罗斯": "BYN", "白俄罗斯卢布": "BYN",
    "俄罗斯": "RUB", "卢布": "RUB", "俄币": "RUB",
    "摩尔多瓦": "MDL", "摩尔多瓦列伊": "MDL",
    "英国": "GBP",

    # ---------- 非洲 ----------
    "埃及": "EGP", "埃及镑": "EGP",
    "尼日利亚": "NGN", "奈拉": "NGN",
    "肯尼亚": "KES", "肯尼亚先令": "KES",
    "加纳": "GHS", "加纳塞地": "GHS", "塞地": "GHS",
    "乌干达": "UGX", "乌干达先令": "UGX",
    "坦桑尼亚": "TZS", "坦桑尼亚先令": "TZS",
    "赞比亚": "ZMW", "赞比亚克瓦查": "ZMW",
    "卢旺达": "RWF", "卢旺达法郎": "RWF",
    "塞内加尔": "XOF", "科特迪瓦": "XOF", "西非法郎": "XOF",
    "喀麦隆": "XAF", "中非法郎": "XAF",
    "摩洛哥": "MAD", "摩洛哥迪拉姆": "MAD",
    "突尼斯": "TND", "突尼斯第纳尔": "TND",
    "阿尔及利亚": "DZD", "阿尔及利亚第纳尔": "DZD",
    "利比亚": "LYD", "利比亚第纳尔": "LYD",
    "苏丹": "SDG", "苏丹镑": "SDG",
    "南苏丹": "SSP", "南苏丹镑": "SSP",
    "埃塞俄比亚": "ETB", "埃塞俄比亚比尔": "ETB",
    "厄立特里亚": "ERN",
    "吉布提": "DJF", "吉布提法郎": "DJF",
    "索马里": "SOS", "索马里先令": "SOS",
    "塞拉利昂": "SLL", "利昂": "SLL",
    "利比里亚": "LRD", "利比里亚元": "LRD",
    "冈比亚": "GMD", "冈比亚达拉西": "GMD",
    "几内亚": "GNF", "几内亚法郎": "GNF",
    "几内亚比绍": "XOF",
    "布基纳法索": "XOF", "马里": "XOF", "尼日尔": "XOF",
    "贝宁": "XOF", "多哥": "XOF",
    "乍得": "XAF", "加蓬": "XAF", "刚果布": "XAF", "刚果共和国": "XAF",
    "中非": "XAF", "中非共和国": "XAF",
    "刚果金": "CDF", "刚果民主共和国": "CDF", "刚果法郎": "CDF",
    "赤道几内亚": "XAF", "圣多美": "STN",
    "安哥拉": "AOA", "安哥拉宽扎": "AOA", "宽扎": "AOA",
    "纳米比亚": "NAD", "纳米比亚元": "NAD",
    "博茨瓦纳": "BWP", "博茨瓦纳普拉": "BWP", "普拉": "BWP",
    "津巴布韦": "ZWL", "津巴布韦元": "ZWL",
    "赞比亚": "ZMW", "马拉维": "MWK", "马拉维克瓦查": "MWK",
    "莫桑比克": "MZN", "莫桑比克美提卡": "MZN", "美提卡": "MZN",
    "马达加斯加": "MGA", "马达加斯加阿里亚里": "MGA",
    "毛里求斯": "MUR", "毛里求斯卢比": "MUR",
    "塞舌尔": "SCR", "塞舌尔卢比": "SCR",
    "科摩罗": "KMF", "科摩罗法郎": "KMF",
    "佛得角": "CVE", "佛得角埃斯库多": "CVE",
    "南非": "ZAR", "南非兰特": "ZAR", "兰特": "ZAR",
    "莱索托": "LSL", "斯威士兰": "SZL", "斯威士兰里兰吉尼": "SZL",

    # ---------- 北美 & 中美 ----------
    "美国": "USD", "美元": "USD", "美金": "USD",
    "加拿大": "CAD", "加元": "CAD", "加拿大元": "CAD",
    "墨西哥": "MXN", "墨西哥比索": "MXN",
    "危地马拉": "GTQ", "危地马拉格查尔": "GTQ",
    "洪都拉斯": "HNL", "洪都拉斯伦皮拉": "HNL",
    "萨尔瓦多": "USD", "尼加拉瓜": "NIO", "尼加拉瓜科多巴": "NIO",
    "哥斯达黎加": "CRC", "哥斯达黎加科朗": "CRC",
    "巴拿马": "PAB", "巴拿马巴波亚": "PAB",
    "伯利兹": "BZD", "伯利兹元": "BZD",

    # ---------- 加勒比 ----------
    "古巴": "CUP", "古巴比索": "CUP", "可兑换比索": "CUC",
    "牙买加": "JMD", "牙买加元": "JMD",
    "海地": "HTG", "海地古德": "HTG",
    "多米尼加": "DOP", "多米尼加比索": "DOP",
    "巴哈马": "BSD", "巴巴多斯": "BBD", "特立尼达": "TTD",
    "巴哈马元": "BSD", "巴巴多斯元": "BBD", "特立尼达多巴哥元": "TTD",
    "东加勒比": "XCD", "东加勒比元": "XCD",
    "安提瓜": "XCD", "安提瓜巴布达": "XCD", "圣基茨": "XCD",
    "圣基茨和尼维斯": "XCD", "圣卢西亚": "XCD", "圣文森特": "XCD",
    "圣文森特和格林纳丁斯": "XCD", "格林纳达": "XCD", "多米尼克": "XCD",
    "蒙特塞拉特": "XCD", "安圭拉": "XCD",
    "阿鲁巴": "AWG", "阿鲁巴弗罗林": "AWG",
    "库拉索": "ANG", "荷属圣马丁": "ANG", "安的列斯盾": "ANG",
    "百慕大": "BMD", "百慕大元": "BMD",
    "开曼群岛": "KYD", "开曼元": "KYD", "开曼": "KYD",
    "英属维尔京": "USD", "美属维尔京": "USD", "波多黎各": "USD", "关岛": "USD",

    # ---------- 南美 ----------
    "巴西": "BRL", "巴西雷亚尔": "BRL", "雷亚尔": "BRL",
    "阿根廷": "ARS", "阿根廷比索": "ARS",
    "智利": "CLP", "智利比索": "CLP",
    "哥伦比亚": "COP", "哥伦比亚比索": "COP",
    "秘鲁": "PEN", "秘鲁索尔": "PEN",
    "委内瑞拉": "VES", "委内瑞拉玻利瓦尔": "VES",
    "乌拉圭": "UYU", "乌拉圭比索": "UYU",
    "巴拉圭": "PYG", "巴拉圭瓜拉尼": "PYG",
    "玻利维亚": "BOB", "玻利维亚诺": "BOB",
    "厄瓜多尔": "USD", "圭亚那": "GYD", "苏里南": "SRD",
    "圭亚那元": "GYD", "苏里南元": "SRD",

    # ---------- 大洋洲 ----------
    "澳大利亚": "AUD", "澳元": "AUD", "澳洲": "AUD", "澳币": "AUD",
    "新西兰": "NZD", "纽元": "NZD", "新西兰元": "NZD",
    "斐济": "FJD", "斐济元": "FJD",
    "巴布亚新几内亚": "PGK", "基那": "PGK",
    "所罗门群岛": "SBD", "瓦努阿图": "VUV",
    "萨摩亚": "WST", "汤加": "TOP", "塔希提": "XPF",
    "新喀里多尼亚": "XPF", "法属波利尼西亚": "XPF",
}

BAOJIA_FX_LOGGER = logging.getLogger("baojia_fx")


def baojia_fx_resolve_country(baojia_text):
    """用户输入 -> (国家名, 法币代码)。

    顺序：
    1. 命中硬编码映射表
    2. 直接是 3 位法币代码（如 UGX / TZS）
    3. 兜底：从 baojia_quotes 表的已有国家里找匹配，没匹配返回 None
    """
    baojia_clean = str(baojia_text or "").strip()
    if not baojia_clean:
        return None
    if baojia_clean in BAOJIA_FX_COUNTRY_MAP:
        return baojia_clean, BAOJIA_FX_COUNTRY_MAP[baojia_clean]
    baojia_upper = baojia_clean.upper()
    for baojia_cn, baojia_ccy in BAOJIA_FX_COUNTRY_MAP.items():
        if baojia_upper == baojia_ccy:
            return baojia_cn, baojia_ccy
        if baojia_upper == baojia_cn.upper():
            return baojia_cn, baojia_ccy
    # 直接当 3 位法币代码
    if len(baojia_upper) == 3 and baojia_upper.isalpha():
        return baojia_upper, baojia_upper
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
    ]
    if not baojia_usd_fiat:
        baojia_lines.append(
            f"⚠️ 公开汇率库暂未提供 {baojia_fiat} 的中间价，无法换算。\n"
            f"可直接输入法币代码再试，或稍后再查。"
        )
        return "\n".join(baojia_lines)

    baojia_lines.append("<b>平台</b>          <b>USDT→法币参考价</b>   <b>现货锚(USDC/USDT)</b>")
    for baojia_row in baojia_rows:
        baojia_lines.append(
            f"{baojia_utils.baojia_esc(baojia_row['platform'])}"
            f"          {baojia_fx_format_price(baojia_row.get('price'))}"
            f"               {baojia_fx_format_price(baojia_row.get('anchor'))}"
        )
    if not any(baojia_row.get("price") for baojia_row in baojia_rows):
        baojia_lines.append("（现货锚点暂未取到，请稍后重试）")
    baojia_lines.append("")
    baojia_lines.append(f"<i>USD/{baojia_fiat} 中间价：{baojia_fx_format_price(baojia_usd_fiat)}</i>")
    baojia_lines.append("<i>数据源：er-api（每日中间价）× 三家现货 USDC/USDT 实时锚，仅供参考。</i>")
    return "\n".join(baojia_lines)
