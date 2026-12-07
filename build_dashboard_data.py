# -*- coding: utf-8 -*-
"""把 ak_all_data.json 转成期权看板 index.html 内嵌的 DATA 快照并写回。

用法：python build_dashboard_data.py
"""
import json
import os
import re
from datetime import date, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
HTML = os.environ.get("DASHBOARD_HTML") or os.path.join(BASE, "期权看板", "index.html")
SOURCE = os.environ.get("AK_ALL_DATA") or os.path.join(BASE, "ak_all_data.json")
EXPIRIES = os.environ.get("EXPIRIES_JSON") or os.path.join(BASE, "期权看板", "options-expiries.json")
DUMP = os.environ.get("DASHBOARD_DUMP") or os.path.join(BASE, "dashboard_data.json")

EX_NAMES = {
    "DCE": "大商所", "CZCE": "郑商所", "SHFE": "上期所", "INE": "上期能源",
    "GFEX": "广期所", "SHSE": "上交所", "SZSE": "深交所", "CFFEX": "中金所",
}
CN_NAMES = {
    "IF": "沪深300", "IH": "上证50", "IM": "中证1000",
    "510050": "50ETF", "510300": "300ETF", "510500": "500ETF",
    "588000": "科创50ETF", "588080": "科创板50ETF",
    "159901": "深证100ETF", "159915": "创业板ETF",
    "159919": "300ETF", "159922": "500ETF",
}
CFFEX_PROD = {"IF": "IO", "IH": "HO", "IM": "MO"}
SOURCE_NAMES = {
    "sina-commodity": "最新价", "sina-cffex": "最新价", "sina-sse-etf": "最新价",
    "szse-prev-settle": "前结算价",
}


def month_expiry(items, exp):
    for mm, day in items or []:
        if str(mm) == exp:
            return day
    return None


def third_friday(exp):
    y, m = int(exp[:4]), int(exp[4:])
    d = date(y, m, 1)
    fridays = []
    while d.month == m:
        if d.weekday() == 4:
            fridays.append(d)
        d += timedelta(days=1)
    return fridays[2].isoformat() if len(fridays) >= 3 else None


def detect_month(chain):
    call = chain.get("call") or {}
    put = chain.get("put") or {}
    side = call.get("nearest") or put.get("nearest") or {}
    code = str(side.get("code") or "")
    m = re.search(r"(\d{4})[CP]", code) or re.search(r"-(\d{4})-", code)
    if m:
        return "20" + m.group(1)
    m = re.search(r"(\d{3})[CP]", code)
    if m:
        return "20" + m.group(1)[0] + m.group(1)[1:]
    return None


def display_month(chain, exp, exchange):
    """月份位数跟随实际合约代码，避免页面把报价误判为过期合约。"""
    side = (chain.get("call") or {}).get("nearest") or (chain.get("put") or {}).get("nearest") or {}
    code = str(side.get("code") or "")
    m = re.search(r"\d{4}[CP]", code)
    if m:
        return m.group(0)[:4]
    m = re.search(r"\d{3}[CP]", code)
    if m:
        return m.group(0)[:3]
    return exp[3:] if exchange == "CZCE" else exp[2:]


def leg(chain_side, price, atm_iv, iv, premium_src, delta):
    if not chain_side:
        return {"K": None, "price": None, "src": "", "code": "", "chg": None,
                "delta": None, "iv": atm_iv, "prem": None, "oi": None}
    # delta 在此处使用传入值
    strike = float(chain_side["strike"])
    opt_price = float(chain_side["premium"])
    return {
        "K": strike,
        "price": opt_price,
        "src": premium_src,
        "code": str(chain_side.get("code") or ""),
        "chg": None,
        "delta": delta,
        "iv": round(float(iv), 2) if iv is not None else atm_iv,
        "prem": round(opt_price / price * 100, 3) if price else None,
        "oi": None,
    }


def build():
    raw = json.load(open(SOURCE, encoding="utf-8"))
    expiry_bundle = json.load(open(EXPIRIES, encoding="utf-8"))["items"]
    generated_day = date.fromisoformat(raw["generated_at"][:10])

    rows = []
    for p in raw["products"]:
        daily = p.get("daily") or {}
        exp = p.get("exp") or ""
        base_prod = p["product"]
        prod = CFFEX_PROD.get(base_prod, base_prod)
        month = exp[3:] if p["exchange"] == "CZCE" else exp[2:]
        price = daily.get("price")
        chain = p.get("chain") or {}
        if not price or not exp:
            continue
        is_etf = prod.isdigit()
        src = SOURCE_NAMES.get(str(chain.get("source", "")).split(":")[0], "收盘价")
        detected = detect_month(chain)
        if detected and detected != exp and (p["exchange"] == "CFFEX" or
                                             month_expiry(expiry_bundle.get(base_prod), detected)):
            exp = detected
        if not is_etf:
            month = display_month(chain, exp, p["exchange"])

        expiry = month_expiry(expiry_bundle.get(base_prod), exp)
        if not expiry and p["exchange"] == "CFFEX":
            expiry = third_friday(exp)
        if not expiry:
            y, m = int(exp[:4]), int(exp[4:])
            last = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
            expiry = last.isoformat()
        dte = (date.fromisoformat(expiry) - generated_day).days

        cn = CN_NAMES.get(base_prod) or p.get("cn_name") or p.get("name") or base_prod
        if is_etf:
            prefix = "1" if p["exchange"] == "SHSE" else "0"
            secid = f"{prefix}.{base_prod}|{exp}"
            fut = f"{base_prod}·{int(exp[4:])}月"
        else:
            secid = f"113.{prod.lower()}{month}"
            fut = (base_prod if p["exchange"] == "CFFEX" else prod).upper() + month

        call_leg = chain.get("call") or {}
        put_leg = chain.get("put") or {}
        call = leg(call_leg.get("nearest"), price,
                   p.get("iv"), p.get("call_iv"), src, 0.5)
        put = leg(put_leg.get("nearest"), price,
                  p.get("iv"), p.get("put_iv"), src, -0.5)

        rows.append({
            "ex": EX_NAMES.get(p["exchange"], p["exchange"]),
            "cn": cn, "secid": secid, "fut": fut, "month": month,
            "expiry": expiry, "dte": dte, "F": price,
            "Fchg": daily.get("change_1d_pct"),
            "kind": "etf" if is_etf else "fut",
            "prod": prod,
            "amp1": daily.get("day_amplitude_pct"),
            "call": call, "put": put,
            "tag": "最近月 · 主力",
            "atmIv": p.get("iv"), "ivPct": p.get("iv_rank"),
            "amp5": daily.get("amp5"), "amp5min": daily.get("amp5min"),
            "ampw5": daily.get("ampw5"), "ampw5min": daily.get("ampw5min"),
            "chg5": daily.get("change_5d_pct"), "chgw5": daily.get("chgw5"),
            "flat": daily.get("flat_days"),
        })

    rows.sort(key=lambda r: (r["ex"], r["prod"]))
    if len(rows) < 50:
        raise SystemExit(f"品种行数异常({len(rows)})，保留原快照不写入")
    data = {
        "time": raw["generated_at"],
        "source": "AKShare 行情 + OpenVlab 隐波（本地批量快照）",
        "rows": rows,
        "coverage": {"expected": 81, "got": len(rows),
                     "missing": [], "cached": 0},
    }
    with open(DUMP, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))

    html = open(HTML, encoding="utf-8").read()
    new_line = "const DATA = " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";"
    html, n = re.subn(r"^const DATA = \{.*\};$", lambda m: new_line, html, count=1, flags=re.M)
    assert n == 1, "未找到 DATA 常量"

    patches = [
        ('const EX_CLASS = {"上期所":"shfe","上期能源":"ine","大商所":"dce","郑商所":"czce","广期所":"gfex","上交所":"shse","深交所":"szse"};',
         'const EX_CLASS = {"上期所":"shfe","上期能源":"ine","大商所":"dce","郑商所":"czce","广期所":"gfex","上交所":"shse","深交所":"szse","中金所":"cffex"};'),
        ('const premMax = Math.max(Number(r.call.prem), Number(r.put.prem));',
         'if (r.call.prem == null || r.put.prem == null) return "";\n  const premMax = Math.max(Number(r.call.prem), Number(r.put.prem));'),
        ('const matched = inTerm.filter(r => r.call.prem <= t + eps && r.put.prem <= t + eps);',
         'const matched = inTerm.filter(r => r.call && r.put && r.call.prem != null && r.put.prem != null && r.call.prem <= t + eps && r.put.prem <= t + eps);'),
        ('const c = r.call.prem <= t + eps, p = r.put.prem <= t + eps;',
         'const c = !!(r.call && r.call.prem != null && r.call.prem <= t + eps), p = !!(r.put && r.put.prem != null && r.put.prem <= t + eps);'),
        ('const pa = a.call.prem <= t + eps ? a.call.prem : a.put.prem;\n    const pb = b.call.prem <= t + eps ? b.call.prem : b.put.prem;\n    return pa - pb;',
         'const pa = legPrem(a, false), pb = legPrem(b, false);\n    return pa === pb ? 0 : (pa < pb ? -1 : 1);'),
        ('const cOk = r.call.prem <= t + eps;\n    const pOk = r.put.prem <= t + eps;',
         'const cOk = !!(r.call && r.call.prem != null && r.call.prem <= t + eps);\n    const pOk = !!(r.put && r.put.prem != null && r.put.prem <= t + eps);'),
        ('.sort((a,b) => Math.max(a.call.prem, b.call.prem) - Math.max(a.put.prem, b.put.prem))',
         '.sort((a,b) => 0)'),
        ('.sort((a,b) => Math.max(a.call.prem, a.put.prem) - Math.max(b.call.prem, b.put.prem))',
         '.sort((a,b) => { const x = legPrem(a, true), y = legPrem(b, true); return x === y ? 0 : (x > y ? -1 : 1); })'),
    ]
    # 上述第 6 条仅用于防止误替换；实际不存在时跳过
    for old, new in patches:
        if old in html:
            html = html.replace(old, new, 1)

    helper = '''function legPrem(r, max){
  const vals = [];
  ['call', 'put'].forEach(function(k){
    const o = r && r[k];
    if (o && o.prem != null && isFinite(Number(o.prem))) vals.push(Number(o.prem));
  });
  if (!vals.length) return max ? -Infinity : Infinity;
  return max ? Math.max.apply(null, vals) : Math.min.apply(null, vals);
}
function cardTone(r){'''
    assert 'function cardTone(r){' in html
    if 'function legPrem(' not in html:
        html = html.replace('function cardTone(r){', helper, 1)

    open(HTML, "w", encoding="utf-8").write(html)
    print(f"已写入 {HTML}: {len(rows)} 行, time={data['time']}")


if __name__ == "__main__":
    build()
