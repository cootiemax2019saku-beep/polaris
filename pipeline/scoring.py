"""Polaris の計算ロジック（通信なし・純粋な計算だけ）。

ここを変えれば銘柄の選び方が変わります。数字の根拠は README を参照。
"""
from __future__ import annotations
import math

FINANCIAL_SECTORS = {"銀行業", "証券、商品先物取引業", "保険業", "その他金融業", "金融"}

# ---- ふるいの基準 ----
MIN_PRICE = 100            # 1株100円未満は値動きが荒いので除外
MIN_TURNOVER = 1e8         # 1日の売買代金（20日平均）1億円以上
MIN_HISTORY_DAYS = 200     # 上場から日が浅い銘柄は除外
MIN_REV_CAGR = 0.10        # 売上の伸び 年10%以上
MIN_EQUITY_RATIO = 0.20    # 自己資本比率 20%以上（金融業は対象外）


def clamp(x, lo=0.0, hi=100.0):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return lo
    return max(lo, min(hi, x))


def lin(x, x0, x1):
    """x0 で 0点、x1 で 100点になる直線（範囲外は 0〜100 に丸める）。"""
    if x is None or x1 == x0:
        return 0.0
    return clamp((x - x0) / (x1 - x0) * 100)


# ---------- 株価から計算する指標 ----------
def rsi14(closes):
    if len(closes) < 15:
        return None
    gains = losses = 0.0
    for i in range(1, 15):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0); losses += max(-d, 0)
    ag, al = gains / 14, losses / 14
    for i in range(15, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * 13 + max(d, 0)) / 14
        al = (al * 13 + max(-d, 0)) / 14
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def price_stats(closes, volumes, dps=0.0):
    """closes/volumes: 古い順のリスト。dps: 直近1年の1株配当。足りなければ None。"""
    closes = [c for c in closes if c is not None and c == c]
    n = len(closes)
    if n < 30:
        return None
    volumes = list(volumes)[-n:]
    ma = lambda k: sum(closes[-k:]) / k if n >= k else None
    p = closes[-1]
    ma25, ma75, ma200 = ma(25), ma(75), ma(200)
    tv = [c * (v or 0) for c, v in zip(closes[-20:], volumes[-20:])]
    return {
        "price": p,
        "chg": (p / closes[-2] - 1) if closes[-2] else 0.0,
        "rsi": rsi14(closes[-120:]),
        "d25": (p / ma25 - 1) if ma25 else None,
        "ma75": ma75, "ma200": ma200,
        "r6": (p / closes[-126] - 1) if n >= 126 else None,
        "turnover": sum(tv) / len(tv) if tv else 0.0,
        "days": n,
        "dps": round(dps or 0.0, 2),
        "dy": (dps / p) if p and dps else 0.0,   # 配当利回り（直近1年の実績）
    }


def passes_market_filter(st, fx=1.0):
    """fx：円に直す倍率（ドルの株はドル円、円の株は1）。"""
    return (st is not None and st["price"] * fx >= MIN_PRICE
            and st["turnover"] * fx >= MIN_TURNOVER and st["days"] >= MIN_HISTORY_DAYS)


def market_reason(st, fx=1.0):
    """売買しやすさのふるいで落ちた理由（通過なら空文字）。"""
    if st is None: return "株価データがない"
    if st["price"] * fx < MIN_PRICE: return f"1株{MIN_PRICE}円未満で値動きが荒い"
    if st["turnover"] * fx < MIN_TURNOVER: return "毎日の売買が少なく、売りたい時に売りにくい"
    if st["days"] < MIN_HISTORY_DAYS: return "上場してからまだ日が浅い"
    return ""


def buy_timing(st):
    """買いどき点（0〜100）と理由コード。監視リスト・全銘柄共通。"""
    rsi = st["rsi"] if st["rsi"] is not None else 50.0
    d25 = st["d25"] if st["d25"] is not None else 0.0
    up = None if st["ma200"] is None else st["price"] >= st["ma200"]
    score = 50 + (50 - rsi) * 0.9 + max(-15, min(15, -d25 * 100)) * 1.2
    score += 0 if up is None else (10 if up else -10)
    if rsi <= 30: code = 1          # 下がりすぎ
    elif rsi >= 70: code = 2        # 上がりすぎ
    elif d25 <= -0.05: code = 3     # 平均より安い
    elif d25 >= 0.08: code = 4      # 平均より高い
    elif up is False: code = 5      # 長期で下向き
    else: code = 0
    return round(clamp(score)), code, (1 if up else 0 if up is False else -1)


# ---------- 決算から計算する指標 ----------
def fundamentals_facts(f, price, sector):
    """f: {rev:[新しい順], ni:[新しい順], equity, assets, debt, cash, ocf, shares}"""
    rev = [x for x in (f.get("rev") or []) if x]
    ni = [x for x in (f.get("ni") or []) if x is not None]
    if len(rev) < 3 or len(ni) < 2 or rev[-1] <= 0 or not f.get("equity") or not f.get("assets"):
        return None
    years = len(rev) - 1
    cagr = (rev[0] / rev[-1]) ** (1 / years) - 1
    streak = 0
    for a, b in zip(rev, rev[1:]):
        if a > b: streak += 1
        else: break
    ni_growth = (ni[0] / ni[1] - 1) if ni[1] and ni[1] > 0 else None
    equity, assets = f["equity"], f["assets"]
    debt, cash = f.get("debt") or 0.0, f.get("cash") or 0.0
    shares = f.get("shares")
    eps = ni[0] / shares if shares else None
    per = price / eps if eps and eps > 0 else None
    bps = equity / shares if shares and equity and equity > 0 else None
    return {
        "cagr": cagr, "streak": streak, "years": years, "ni": ni[0],
        "ni_growth": ni_growth, "ni_all_pos": all(x > 0 for x in ni),
        "roe": ni[0] / equity if equity > 0 else None,
        "er": equity / assets if assets > 0 else None,
        "netcash": cash - debt, "equity": equity, "ocf": f.get("ocf"),
        "per": per, "pbr": price / bps if bps else None, "peg": (per / (cagr * 100)) if per and cagr > 0 else None,
        "financial": sector in FINANCIAL_SECTORS,
    }


def passes_quality_filter(x):
    """①危ない会社を外す ＋ ④本物の成長。落ちた理由も返す。"""
    if x is None: return False, "決算データ不足"
    if x["ni"] <= 0: return False, "直近が赤字"
    if not x["financial"] and (x["er"] is None or x["er"] < MIN_EQUITY_RATIO): return False, "借金が多い"
    if x["ocf"] is not None and x["ocf"] <= 0: return False, "現金が入ってきていない"
    if x["cagr"] < MIN_REV_CAGR: return False, "売上の伸びが年10%未満"
    if x["streak"] < min(x["years"], 3): return False, "売上が続けて伸びていない"
    if x["ni_growth"] is not None and x["ni_growth"] <= 0: return False, "利益が減った"
    return True, ""


def sub_scores(x, st):
    """4つの観点（各0〜100）。"""
    growth = (0.5 * lin(x["cagr"], 0.0, 0.30)
              + 0.25 * (lin(x["ni_growth"], 0.0, 0.50) if x["ni_growth"] is not None else 50)
              + 0.25 * lin(x["roe"], 0.0, 0.20))
    er_s = 70.0 if x["financial"] else lin(x["er"], 0.0, 0.60)
    nc_s = 100.0 if x["netcash"] >= 0 else clamp(100 * (1 + x["netcash"] / x["equity"]))
    safety = 0.4 * er_s + 0.3 * nc_s + 0.3 * (100 if x["ni_all_pos"] else 50)
    peg_s = lin(x["peg"], 2.5, 0.5) if x["peg"] is not None else 50
    per_s = lin(x["per"], 40, 10) if x["per"] is not None else 50
    value = 0.7 * peg_s + 0.3 * per_s
    trend = 40 if (st["ma75"] and st["price"] >= st["ma75"]) else 0
    r6_s = lin(st["r6"], -0.20, 0.40) if st["r6"] is not None else 50
    calm = 30 if ((st["rsi"] or 50) <= 70 and (st["d25"] or 0) <= 0.15) else 0
    momentum = trend + 0.3 * r6_s + calm
    return {k: round(clamp(v)) for k, v in
            dict(g=growth, s=safety, v=value, m=momentum).items()}


def reasons_and_caution(x, st, sc):
    r = [f"売上が年平均{x['cagr']*100:.0f}%のペースで伸びている（{x['streak']}年連続で増加）"]
    cand = []
    if x["ni_growth"] is not None and x["ni_growth"] > 0:
        cand.append((sc["g"], f"利益も前の年より{min(x['ni_growth'],9.99)*100:.0f}%増えた"))
    if x["netcash"] >= 0:
        cand.append((sc["s"], "手元の現金が借金より多く、つぶれにくい"))
    elif x["er"] and x["er"] >= 0.5:
        cand.append((sc["s"], "借金が少なく、経営が安定している"))
    if x["peg"] is not None and x["peg"] <= 1.2:
        cand.append((sc["v"], "伸びるスピードの割に、株価はまだ割安"))
    if st["ma75"] and st["price"] >= st["ma75"]:
        cand.append((sc["m"], "株価が上向きの流れにある"))
    if x["roe"] and x["roe"] >= 0.15:
        cand.append((sc["g"] - 1, "少ない元手で効率よく稼げている"))
    cand.sort(key=lambda t: -t[0])
    r += [t for _, t in cand[:2]]
    weakest = min(sc, key=sc.get)
    if sc[weakest] >= 75:
        return r, "大きな弱点は見当たりません。ただし成長株は値動きが大きめです"
    caution = {
        "g": "成長のスピードは候補の中では控えめ",
        "s": "借金がやや多め。景気が悪いと苦しくなりやすい",
        "v": "人気があり、株価はやや高め",
        "m": "株価は今は勢いがない。買うなら少しずつ",
    }[weakest]
    return r, caution


TYPE_WEIGHTS = {"growth": (45, 20, 20, 15), "balance": (35, 30, 20, 15), "stable": (20, 45, 20, 15)}


def total(sc, kind="growth"):
    w = TYPE_WEIGHTS[kind]
    return round((sc["g"] * w[0] + sc["s"] * w[1] + sc["v"] * w[2] + sc["m"] * w[3]) / 100)


def top_picks(pool, kind="growth", n=5, max_price=None):
    """点数の高い順に、業種が重ならないよう n 社。"""
    out, seen = [], set()
    for p in sorted(pool, key=lambda p: -total(p, kind)):
        if max_price is not None and p["price"] > max_price: continue
        if p["sector"] in seen: continue
        seen.add(p["sector"]); out.append(p)
        if len(out) == n: break
    return out


# ---------- 割安株を探す（①〜④） ----------
def value_metrics(x, f, st):
    """x: fundamentals_facts / f: 生の決算 / st: price_stats。
    ①現金たっぷり ②PBR1倍割れ ③伸びているのに低PER と、④罠チェックを返す。"""
    if x is None:
        return None
    price, shares = st["price"], f.get("shares")
    mcap = price * shares if shares else None
    rev, ni = [v for v in (f.get("rev") or []) if v], [v for v in (f.get("ni") or []) if v is not None]
    ncr = (x["netcash"] / mcap) if (mcap and not x["financial"]) else None   # 現金−借金 ÷ 時価総額
    # 異常値は除外：一時的な特別利益でPERが極端に低い／預り金などで現金が膨らむ会社／株数データの誤り
    if ((x["per"] is not None and x["per"] < 2.5) or (ncr is not None and ncr > 3)
            or (x["pbr"] is not None and x["pbr"] < 0.15)):
        return None
    tags = []
    if ncr is not None and ncr >= 0.5: tags.append(1)
    if x["pbr"] is not None and 0 < x["pbr"] < 1: tags.append(2)
    if (x["peg"] is not None and x["peg"] <= 0.8 and x["per"] is not None and x["per"] <= 15
            and (x["ni_growth"] or 0) > 0 and x["cagr"] >= 0.05): tags.append(3)
    traps = {
        "red": not (ni and ni[0] > 0),                                         # 直近が赤字
        "shrink": len(rev) >= 3 and rev[0] < rev[1] < rev[2],                  # 売上が減り続けている
        "nocash": x["ocf"] is not None and x["ocf"] <= 0,                      # 現金が入ってきていない
    }
    parts = []
    if ncr is not None: parts.append(lin(ncr, 0.0, 1.2))
    if x["pbr"] is not None: parts.append(lin(x["pbr"], 1.5, 0.4))
    if x["per"] is not None: parts.append(lin(x["per"], 25, 6))
    if x["peg"] is not None: parts.append(lin(x["peg"], 2.0, 0.3))
    parts.append(lin(st.get("dy") or 0.0, 0.0, 0.05))
    return {
        "tags": tags, "traps": traps, "safe": not any(traps.values()),
        "vs": round(sum(parts) / len(parts)),
        "ncr": round(ncr, 2) if ncr is not None else None,
        "mcap": round(mcap / 1e8) if mcap else None, "netcash": round(x["netcash"] / 1e8),
        "pbr": round(x["pbr"], 2) if x["pbr"] else None, "per": round(x["per"], 1) if x["per"] else None,
        "peg": round(x["peg"], 2) if x["peg"] else None,
        "nig": round(x["ni_growth"], 3) if x["ni_growth"] is not None else None, "cagr": round(x["cagr"], 3),
    }
