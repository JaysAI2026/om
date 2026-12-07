# -*- coding: utf-8 -*-
"""批量抓取全部期权品种：AKShare 行情/K线 + OpenVlab IV/IV Rank + 期权T型表。

用法：
    python akshare_batch.py                 # 全品种
    python akshare_batch.py --limit 5       # 只跑前5个（调试）
    python akshare_batch.py --no-chain      # 不抓期权T型表
    python akshare_batch.py --refresh-names # 重新探测新浪期权品种名

输出：ak_all_data.json
Key ：openvlab.key（或环境变量 OPENVLAB_KEY）
"""
import argparse
import json
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import akshare as ak
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
KEY_FILE = os.path.join(BASE, "openvlab.key")
NAME_CACHE = os.path.join(BASE, "option_names.json")
OUT = os.environ.get("AK_ALL_OUT") or os.path.join(BASE, "ak_all_data.json")
OV_BASE = "https://api.openvlab.cn/public-api/v1"

# 新浪商品期权名称（已实测可用）
COMMODITY_NAMES = {
    "CF": "棉花期权", "MA": "甲醇期权", "OI": "菜籽油期权", "PK": "花生期权",
    "RM": "菜籽粕期权", "SH": "烧碱期权", "SR": "白糖期权", "TA": "PTA期权",
    "C": "玉米期权", "EB": "苯乙烯期权", "EG": "乙二醇期权", "I": "铁矿石期权",
    "M": "豆粕期权", "PG": "液化石油气期权", "Y": "豆油期权", "LC": "碳酸锂期权",
    "SI": "工业硅期权", "AG": "白银期权", "AL": "沪铝期权", "AU": "黄金期权",
    "BR": "丁二烯橡胶期权", "CU": "沪铜期权", "RB": "螺纹钢期权", "RU": "橡胶期权",
}
# 待验证候选（脚本会实测，成功后写入 option_names.json）
COMMODITY_CANDIDATES = {
    "ZN": ["沪锌期权"], "PB": ["沪铅期权"], "NI": ["沪镍期权"], "SN": ["沪锡期权"],
    "HC": ["热卷期权", "热轧卷板期权"], "SS": ["不锈钢期权"], "AO": ["氧化铝期权"],
    "AD": ["铸造铝合金期权", "铝合金期权"], "BU": ["石油沥青期权", "沥青期权"],
    "FU": ["燃料油期权"], "SP": ["纸浆期权"], "AP": ["苹果期权"], "CJ": ["红枣期权"],
    "FG": ["玻璃期权"], "PF": ["短纤期权"], "PR": ["瓶片期权"],
    "PX": ["对二甲苯期权", "PX期权"], "SA": ["纯碱期权"], "SF": ["硅铁期权"],
    "SM": ["锰硅期权"], "UR": ["尿素期权"], "PL": ["丙烯期权"], "A": ["豆一期权"],
    "B": ["豆二期权"], "CS": ["玉米淀粉期权"], "JD": ["鸡蛋期权"], "LH": ["生猪期权"],
    "L": ["塑料期权", "聚乙烯期权"], "V": ["PVC期权", "聚氯乙烯期权"],
    "PP": ["聚丙烯期权"], "P": ["棕榈油期权"], "J": ["焦炭期权"], "JM": ["焦煤期权"],
    "LG": ["原木期权"], "BZ": ["纯苯期权"], "PS": ["多晶硅期权"], "SC": ["原油期权"],
    "BC": ["国际铜期权"], "LU": ["低硫燃料油期权"], "NR": ["20号胶期权"],
}

# CFFEX 股指期权：productUnd -> (列表接口, realtime接口)
CFFEX = {
    "IF": ("option_cffex_hs300_list_sina", "option_cffex_hs300_realtime_sina"),
    "IH": ("option_cffex_sz50_list_sina", "option_cffex_sz50_realtime_sina"),
    "IM": ("option_cffex_zz1000_list_sina", "option_cffex_zz1000_realtime_sina"),
}

# 上交所 ETF 期权
SSE_ETF = {
    "510050": "华夏上证50ETF期权",
    "510300": "华泰柏瑞沪深300ETF期权",
    "510500": "南方中证500ETF期权",
    "588000": "华夏科创50ETF期权",
    "588080": "易方达科创50ETF期权",
}

# 交易所日频期权链（新浪 T 型表没有的品种走这里；DCE 被反爬拦截）
EXCHANGE_NAMES = {
    "AP": ["苹果期权"], "CJ": ["红枣期权"], "FG": ["玻璃期权"], "PF": ["短纤期权"],
    "PL": ["丙烯期权"], "PR": ["瓶片期权"], "PX": ["对二甲苯期权", "PX期权"],
    "SA": ["纯碱期权"], "SF": ["硅铁期权"], "SM": ["锰硅期权"],
    "UR": ["尿素期权"], "AD": ["铸造铝合金期权"], "AO": ["氧化铝期权"],
    "BU": ["石油沥青期权"], "FU": ["燃料油期权"], "HC": ["热轧卷板期权", "热卷期权"],
    "NI": ["镍期权"], "PB": ["铅期权"], "SN": ["锡期权"],
    "SP": ["纸浆期权"], "SS": ["不锈钢期权"], "ZN": ["锌期权"],
    "PS": ["多晶硅"], "PD": ["钯"], "PT": ["铂"],
}


# ---------------------------------------------------------------- OpenVlab
class OpenVlab:
    def __init__(self):
        key = os.environ.get("OPENVLAB_KEY", "").strip()
        if not key and os.path.exists(KEY_FILE):
            with open(KEY_FILE, encoding="utf-8") as fh:
                key = fh.read().strip()
        self.key = key
        self.session = requests.Session()

    @property
    def enabled(self):
        return bool(self.key)

    def get(self, path, **params):
        r = self.session.get(
            OV_BASE + path,
            params={k: v for k, v in params.items() if v is not None},
            headers={"Authorization": "Bearer " + self.key,
                     "User-Agent": "akshare-batch/1.0"},
            timeout=25,
        )
        if r.status_code in (401, 403):
            raise PermissionError("OpenVlab 鉴权失败: " + r.text[:120])
        if r.status_code == 429:
            raise RuntimeError("OpenVlab 限流 429")
        r.raise_for_status()
        body = r.json()
        if body.get("error"):
            raise RuntimeError("OpenVlab 错误: " + str(body["error"]))
        return body.get("data")

    def catalog(self):
        for attempt in range(5):
            try:
                return self.get("/market/catalog/products") or {}
            except RuntimeError as exc:
                if "429" not in str(exc) or attempt == 4:
                    raise
                time.sleep(6 * (attempt + 1))
        return {}

    def surface(self):
        return self.get("/volatility/surface-map") or {}

    def summary(self, prod, exp):
        for attempt in range(5):
            try:
                return self.get(f"/volatility/summary/{prod}/{exp}") or {}
            except RuntimeError as exc:
                if "429" not in str(exc) or attempt == 4:
                    raise
                time.sleep(5 * (attempt + 1))
        return {}


# ---------------------------------------------------------------- 指标计算
def retry(fn, tries=3, delay=1.0):
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as exc:
            last = exc
            time.sleep(delay * (i + 1))
    raise last


def bollinger(closes, window=20, ndev=2, ddof=1):
    seg = closes[-window:]
    if len(seg) < window:
        return None
    mid = sum(seg) / window
    var = sum((x - mid) ** 2 for x in seg) / (window - ddof)
    sd = math.sqrt(var)
    return {"mid": round(mid, 2),
            "upper": round(mid + ndev * sd, 2),
            "lower": round(mid - ndev * sd, 2)}


def metrics_from_df(dates, closes, highs, lows):
    if len(closes) < 2:
        return None
    from datetime import date as _date

    price = closes[-1]
    prev = closes[-2]
    daily_amps = [(highs[i] - lows[i]) / closes[i - 1] * 100
                  for i in range(1, len(closes)) if closes[i - 1]]

    weeks = []
    for i, d in enumerate(dates):
        try:
            y, w, _ = _date.fromisoformat(str(d)[:10]).isocalendar()
        except ValueError:
            continue
        if weeks and weeks[-1][0] == (y, w):
            weeks[-1][1].append(i)
        else:
            weeks.append(((y, w), [i]))
    week_amps, week_chgs = [], []
    for j in range(max(1, len(weeks) - 5), len(weeks)):
        idx = weeks[j][1]
        base = closes[weeks[j - 1][1][-1]] if j > 0 else None
        if base:
            week_amps.append((max(highs[i] for i in idx) - min(lows[i] for i in idx)) / base * 100)
        if j > 0:
            week_chgs.append((closes[idx[-1]] / base - 1) * 100)

    def avg(vals):
        return round(sum(vals) / len(vals), 2) if vals else None

    flat_days = 0
    for c in reversed(closes):
        if abs(c - price) / price < 0.01:
            flat_days += 1
        else:
            break

    return {
        "date": str(dates[-1]),
        "price": round(price, 4),
        "day_high": round(highs[-1], 4),
        "day_low": round(lows[-1], 4),
        "change_1d_pct": round((price / prev - 1) * 100, 2) if prev else None,
        "day_amplitude_pct": round((highs[-1] - lows[-1]) / prev * 100, 2) if prev else None,
        "change_5d_pct": round((closes[-1] / closes[-6] - 1) * 100, 2) if len(closes) >= 6 else None,
        "amp5": avg(daily_amps[-5:]),
        "amp5min": round(min(daily_amps[-10:]), 2) if daily_amps else None,
        "ampw5": avg(week_amps[-5:]),
        "ampw5min": round(min(week_amps[-10:]), 2) if week_amps else None,
        "chgw5": avg(week_chgs[-5:]),
        "flat_days": flat_days,
        "boll20_2": bollinger(closes),
        "bars": len(closes),
    }


def futures_daily(symbol):
    df = retry(lambda: ak.futures_zh_daily_sina(symbol=symbol))
    return metrics_from_df(df["date"].astype(str).tolist(),
                           [float(x) for x in df["close"]],
                           [float(x) for x in df["high"]],
                           [float(x) for x in df["low"]])


def etf_daily(code):
    prefix = "sh" if code.startswith(("5", "6")) else "sz"
    df = retry(lambda: ak.fund_etf_hist_sina(symbol=prefix + code))
    df = df.dropna(subset=["close"])
    return metrics_from_df(df["date"].astype(str).tolist(),
                           [float(x) for x in df["close"]],
                           [float(x) for x in df["high"]],
                           [float(x) for x in df["low"]])


# ---------------------------------------------------------------- 期权链
def _num(value):
    try:
        v = float(value)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def pick_strikes(pairs, price, side):
    """按看涨/看跌方向取 实一档(ITM)/平值/虚一档(OTM) 三档。"""
    rows = {}
    for strike, premium, code in pairs:
        if strike and premium is not None:
            rows[strike] = (premium, code)
    if not rows:
        return None
    strikes = sorted(rows)

    def pack(s):
        return {"strike": s, "premium": rows[s][0], "code": rows[s][1]}

    near = min(strikes, key=lambda s: abs(s - price))
    out = {"nearest": pack(near)}
    if side == "call":
        itm = [s for s in strikes if s < price]
        otm = [s for s in strikes if s > price]
        if itm:
            out["itm"] = pack(max(itm))
        if otm:
            out["otm"] = pack(min(otm))
    else:
        itm = [s for s in strikes if s > price]
        otm = [s for s in strikes if s < price]
        if itm:
            out["itm"] = pack(min(itm))
        if otm:
            out["otm"] = pack(max(otm))
    return out


def chain_from_columns(df, price, call_col, put_col, strike_col, price_suffix,
                       call_id, put_id):
    """新浪 T 型表：看涨/看跌同在一行"""
    calls, puts = [], []
    for _, row in df.iterrows():
        strike = _num(row.get(strike_col))
        if not strike:
            continue
        calls.append((strike, _num(row.get(call_col + price_suffix)), row.get(call_id)))
        puts.append((strike, _num(row.get(put_col + price_suffix)), row.get(put_id)))
    return {"rows": len(df),
            "call": pick_strikes(calls, price, "call"),
            "put": pick_strikes(puts, price, "put")}


def chain_cffex(prod, price):
    lister, realtime = CFFEX[prod]
    lst = retry(lambda: getattr(ak, lister)())
    contract = str(lst.iloc[0]["合约"])
    df = retry(lambda: getattr(ak, realtime)(symbol=contract))
    out = chain_from_columns(df, price, "看涨合约", "看跌合约", "行权价", "-最新价",
                             "看涨合约-标识", "看跌合约-标识")
    out.update({"contract": contract, "source": "sina-cffex"})
    return out


def chain_sse_etf(code, end_month, price):
    df = retry(lambda: ak.option_finance_board(symbol=SSE_ETF[code], end_month=end_month))
    if "合约交易代码" not in df.columns:
        return None
    calls, puts = [], []
    for _, row in df.iterrows():
        contract = str(row["合约交易代码"])
        m = re.match(r"^(\d+)([CP])", contract)
        strike = _num(row.get("行权价"))
        premium = _num(row.get("当前价")) or _num(row.get("前结价"))
        if not m or not strike:
            continue
        (calls if m.group(2) == "C" else puts).append((strike, premium, contract))
    return {"rows": len(df), "contract": None, "source": "sina-sse-etf",
            "call": pick_strikes(calls, price, "call"),
            "put": pick_strikes(puts, price, "put")}


def chain_szse_etf(code, szse_df, price):
    if szse_df is None or szse_df.empty:
        return None
    sub = szse_df[szse_df["合约代码"].astype(str).str.startswith(code)]
    if sub.empty:
        return None
    days = sub["合约到期剩余自然天数"].astype(float)
    sub = sub[sub["合约到期剩余自然天数"] == days.min()]
    calls, puts = [], []
    for _, row in sub.iterrows():
        strike = _num(row.get("行权价"))
        premium = _num(row.get("前结算价")) or _num(row.get("跌停价格"))
        if not strike:
            continue
        (calls if str(row.get("合约类型")) == "认购" else puts).append((strike, premium, str(row.get("合约代码"))))
    return {"rows": len(sub), "contract": None, "source": "szse-prev-settle",
            "call": pick_strikes(calls, price, "call"),
            "put": pick_strikes(puts, price, "put")}


def chain_commodity(cn_name, price):
    df = retry(lambda: ak.option_commodity_contract_sina(symbol=cn_name))
    contract = str(df.iloc[0]["合约"])
    table = retry(lambda: ak.option_commodity_contract_table_sina(symbol=cn_name, contract=contract))
    out = chain_from_columns(table, price, "看涨合约", "看跌合约", "行权价", "-最新价",
                             "看涨合约-看涨期权合约", "看跌合约-看跌期权合约")
    out.update({"contract": contract, "source": "sina-commodity"})
    return out


def chain_exchange(prod, exchange, exp, trade_date, price):
    """交易所日频期权链兜底：CZCE / SHFE / GFEX"""
    if exchange not in ("CZCE", "SHFE", "GFEX") or prod not in EXCHANGE_NAMES:
        return None
    if exchange == "CZCE":
        fn, pattern = ak.option_hist_czce, r"^([A-Z]+)(\d{3})([CP])(\d+(?:\.\d+)?)$"
        month = (exp[3] + exp[4:]) if exp else None
    elif exchange == "SHFE":
        fn, pattern = ak.option_hist_shfe, r"^([A-Za-z]+)(\d{4})([CP])(\d+(?:\.\d+)?)$"
        month = exp[2:] if exp else None
    else:
        fn, pattern = ak.option_hist_gfex, r"^([A-Za-z]+)(\d{4})-([CP])-(\d+(?:\.\d+)?)$"
        month = exp[2:] if exp else None

    df = None
    used = None
    for nm in EXCHANGE_NAMES[prod]:
        try:
            got = retry(lambda nm=nm: fn(symbol=nm, date=trade_date), tries=2)
            if got is not None and len(got):
                df, used = got, nm
                break
        except Exception:
            continue
    if df is None:
        return None

    code_col = "合约代码" if "合约代码" in df.columns else "合约名称"
    premium_col = next((c for c in ("今收盘", "收盘价", "今结算", "结算价")
                        if c in df.columns), None)
    calls, puts, months = [], [], set()
    for _, row in df.iterrows():
        m = re.match(pattern, str(row.get(code_col, "")).strip())
        if not m:
            continue
        code, mm, side, strike = m.group(0), m.group(2), m.group(3), _num(m.group(4))
        if not strike:
            continue
        months.add(mm)
        premium = _num(row.get(premium_col)) if premium_col else None
        (calls if side == "C" else puts).append((strike, premium, code))
    if not months:
        return None
    keep = month if month and month in months else min(months)
    calls = [x for x in calls if re.match(pattern, str(x[2])).group(2) == keep]
    puts = [x for x in puts if re.match(pattern, str(x[2])).group(2) == keep]
    return {"rows": len(calls) + len(puts), "contract": None,
            "source": f"{exchange.lower()}-exchange:{used}",
            "call": pick_strikes(calls, price, "call"),
            "put": pick_strikes(puts, price, "put")}


# ---------------------------------------------------------------- 名称探测
def resolve_names(codes, refresh=False):
    cache = {}
    if os.path.exists(NAME_CACHE) and not refresh:
        try:
            with open(NAME_CACHE, encoding="utf-8") as fh:
                cache = json.load(fh)
        except Exception:
            cache = {}
    cache.update(COMMODITY_NAMES)
    todo = [c for c in codes if c not in cache]

    def probe(code):
        for nm in COMMODITY_CANDIDATES.get(code, []):
            try:
                df = ak.option_commodity_contract_sina(symbol=nm)
                if len(df):
                    return code, nm
            except Exception:
                continue
        return code, None

    if todo:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for code, nm in ex.map(probe, todo):
                if nm:
                    cache[code] = nm
    with open(NAME_CACHE, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=0)
    return cache


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=int(os.environ.get("AK_WORKERS", "3")))
    ap.add_argument("--no-chain", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--refresh-names", action="store_true")
    args = ap.parse_args()

    if os.environ.get("REQUIRE_TRADING_DAY") == "1":
        try:
            cal = ak.tool_trade_date_hist_sina()
            today = datetime.now().strftime("%Y-%m-%d")
            if today not in set(cal["trade_date"].astype(str)):
                print("非交易日，跳过本次抓取")
                return
        except Exception as exc:
            print("交易日检查失败，按交易日继续:", str(exc)[:120])

    print("开始抓取", flush=True)
    ov = OpenVlab()
    out = {"generated_at": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"),
           "openvlab_enabled": ov.enabled, "products": []}

    mains = ak.futures_display_main_sina()
    sina_symbols = set(mains["symbol"].astype(str))
    sina_names = dict(zip(mains["symbol"].astype(str), mains["name"].astype(str)))

    catalog = []
    if ov.enabled:
        try:
            catalog = (ov.catalog() or {}).get("products") or []
        except Exception as exc:
            out["catalog_error"] = str(exc)[:200]
    else:
        print("警告：未找到 OpenVlab Key，IV/IV Rank 将为空")
    print("catalog", len(catalog), flush=True)

    # 没有 catalog 时退化为新浪主力合约清单
    targets = []
    for p in catalog:
        targets.append({
            "product": str(p.get("productUnd") or "").upper(),
            "name": p.get("name"),
            "exchange": p.get("exchange"),
            "sector": p.get("sector_alias"),
            "exp": str(p.get("front_exp") or ""),
        })
    if not targets:
        if ov.enabled:
            print("OpenVlab 目录为空，放弃本次更新以避免写出无效快照")
            return
        targets = [{"product": s[:-1], "name": sina_names.get(s, "").replace("连续", ""),
                    "exchange": "", "sector": "", "exp": ""}
                   for s in sorted(sina_symbols) if s.endswith("0")]
    if args.limit:
        targets = targets[:args.limit]

    comm_codes = [t["product"] for t in targets
                  if t["product"] not in CFFEX and not t["product"].isdigit()]
    names = resolve_names(comm_codes, args.refresh_names)
    print("names", len(names), flush=True)

    szse_df = None
    if not args.no_chain and any(t["product"].startswith(("159", "15")) for t in targets):
        try:
            szse_df = ak.option_current_day_szse()
        except Exception as exc:
            out["szse_error"] = str(exc)[:200]

    def work(t):
        prod = t["product"]
        row = {"product": prod, "name": t["name"], "exchange": t["exchange"],
               "sector": t["sector"], "exp": t["exp"]}

        # --- 标的日线 ---
        sym = prod + "0"
        try:
            if sym in sina_symbols:
                row["sina_symbol"] = sym
                row["daily"] = futures_daily(sym)
                row["cn_name"] = sina_names.get(sym, "").replace("连续", "")
            elif prod.isdigit() and len(prod) == 6:
                row["daily"] = etf_daily(prod)
                row["cn_name"] = t["name"]
            else:
                row["daily_error"] = "无对应行情源"
        except Exception as exc:
            row["daily_error"] = str(exc)[:150]

        # --- 期权 T 型表 ---
        price = (row.get("daily") or {}).get("price")
        if not args.no_chain and price:
            try:
                if prod in CFFEX:
                    row["chain"] = chain_cffex(prod, price)
                elif prod in SSE_ETF and t["exp"]:
                    row["chain"] = chain_sse_etf(prod, t["exp"][2:], price)
                elif prod.startswith(("159", "15")):
                    row["chain"] = chain_szse_etf(prod, szse_df, price)
                elif prod in names:
                    row["chain"] = chain_commodity(names[prod], price)
                else:
                    trade_date = str(row.get("daily", {}).get("date", "")).replace("-", "")
                    row["chain"] = chain_exchange(prod, t["exchange"], t["exp"],
                                                  trade_date, price)
            except Exception as exc:
                row["chain_error"] = str(exc)[:150]

        return row

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = [ex.submit(work, t) for t in targets]
        for fut in as_completed(futures):
            out["products"].append(fut.result())

    print("行情与期权链完成", flush=True)
    # --- OpenVlab IV / IV Rank（串行+限速，避免 429）---
    if ov.enabled:
        by_code = {p["product"]: p for p in out["products"]}
        exp_by_code = {t["product"]: t["exp"] for t in targets}
        for prod, row in by_code.items():
            exp = exp_by_code.get(prod)
            if not exp:
                continue
            try:
                s = ov.summary(prod, exp)
                row.update({
                    "iv": s.get("atm_iv"), "iv_yday": s.get("atm_iv_yday"),
                    "iv_rank": s.get("iv_rank"), "iv_rank_window": s.get("iv_rank_window"),
                    "skew": s.get("skew"), "skew_pct": s.get("skew_percentile"),
                    "rv11": s.get("rv11"), "rv22": s.get("rv22"), "rv44": s.get("rv44"),
                    "rr25": s.get("risk_reversal"), "iv_as_of": s.get("as_of"),
                    "forward": s.get("forward"),
                    "call_iv": s.get("call_iv"), "put_iv": s.get("put_iv"),
                })
            except Exception as exc:
                row["iv_error"] = str(exc)[:150]
            time.sleep(0.35)

    print("IV 完成", flush=True)
    out["products"].sort(key=lambda x: x["product"])
    out["count"] = len(out["products"])
    out["coverage"] = {
        "daily": sum(1 for p in out["products"] if p.get("daily")),
        "iv": sum(1 for p in out["products"] if p.get("iv") is not None),
        "iv_rank": sum(1 for p in out["products"] if p.get("iv_rank") is not None),
        "chain": sum(1 for p in out["products"] if p.get("chain")),
    }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2, default=str)

    c = out["coverage"]
    print(f"已生成 {OUT}: 品种 {out['count']} | 日线 {c['daily']} | IV {c['iv']} "
          f"| IV Rank {c['iv_rank']} | T型表 {c['chain']}")


if __name__ == "__main__":
    main()
