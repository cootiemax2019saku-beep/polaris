"""Polaris 毎日の更新：銘柄一覧 → 株価 → ふるい → 決算 → 点数 → アプリ用データを書き出す。

使い方:  python pipeline/run.py          （実データ）
         python pipeline/run.py --fake   （通信なしのサンプル）
"""
from __future__ import annotations
import datetime as dt, json, os, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import scoring as S
from sources import LiveSource, FakeSource, BENCH, FX

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("POLARIS_OUT") or ROOT / "docs" / "data")
CACHE = ROOT / "cache" / "fundamentals.json"
REG_CACHE = ROOT / "cache" / "regional.json"
US_CACHE = ROOT / "cache" / "us.json"
REG_MAX_AGE = 30   # 日。地方の取引所の探し直し間隔
FUND_LIMIT = int(os.environ.get("POLARIS_FUND_LIMIT", "250"))   # 1回の実行で決算を取りに行く上限
FUND_MAX_AGE = 100                                                # 日。これより古い決算は取り直す
JST = dt.timezone(dt.timedelta(hours=9))


def load(p, default):
    try: return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception: return default


def dump(p, obj):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main(fake=False):
    src = FakeSource() if fake else LiveSource()
    now = dt.datetime.now(JST); today = now.date().isoformat()
    print("1/5 銘柄一覧"); uni = src.universe()
    # 地方の取引所（名証・福証・札証）だけに上場している会社：月1回ほど探し直す
    reg = {} if fake else load(REG_CACHE, {})
    stale = (not reg.get("items")) or (now.date() - dt.date.fromisoformat(reg.get("checked", "2000-01-01"))).days > REG_MAX_AGE
    if fake or stale:
        try:
            found = src.regional_scan(src.jpx_codes)
            old = {it["code"]: it for it in reg.get("items", [])}
            new = [it for it in found if it["code"] not in old or not old[it["code"]].get("name")]
            named = {it["code"]: it for it in src.regional_names(new)}
            items = [named.get(it["code"]) or {**old[it["code"]], "yf": it["yf"], "market": it["market"]} for it in found]
            reg = {"checked": today, "items": items}
            if not fake: dump(REG_CACHE, reg)
        except Exception as e:
            print("    地方の取引所の探索に失敗（前回の一覧を使います）:", e)
    regional = [it for it in reg.get("items", []) if it["code"] not in src.jpx_codes]
    # 米国株（S&P500）
    try:
        us = src.us_list()
        if not fake: dump(US_CACHE, us)
    except Exception as e:
        print("    S&P500 の一覧を取れませんでした（前回の一覧を使います）:", e); us = load(US_CACHE, [])
    uni = uni + regional + us
    info = {u["code"]: u for u in uni}
    stocks = [u["code"] for u in uni if u["market"] != "ETF"]
    print(f"    東証 {len(stocks) - len(regional) - len(us)} 社 ・ 地方のみ {len(regional)} 社 ・ 米国 {len(us)} 社")

    print("2/5 株価")
    items = [info[c] for c in stocks] + ([info[BENCH]] if BENCH in info and BENCH not in stocks else []) \
        + [{"code": FX, "yf": "JPY=X", "cur": "JPY"}]
    px = src.prices(items)
    if len(px) < len(stocks) * 0.5:
        raise SystemExit(f"株価が半分も取れませんでした（{len(px)}/{len(stocks)}）。前回のデータを残して終了します。")
    prev = load(OUT / "meta.json", {})
    fx = px[FX][0][-1] if FX in px and px[FX][0] else (prev.get("fx") or 150.0)
    fxk = lambda c: fx if info.get(c, {}).get("cur") == "USD" else 1.0
    stats = {c: S.price_stats(*px[c]) for c in px if c != FX}   # (closes, volumes, 1株配当)
    stats = {c: s for c, s in stats.items() if s}

    print("3/5 ふるい（売買しやすさ）")
    liquid = [c for c in stocks if S.passes_market_filter(stats.get(c), fxk(c))]
    liquid.sort(key=lambda c: -stats[c]["turnover"] * fxk(c))
    print(f"    {len(liquid)} 社が通過")

    print("4/5 決算")
    cache = {} if fake else load(CACHE, {})
    def age(c):
        try: return (now.date() - dt.date.fromisoformat(cache[c]["fetched"])).days
        except Exception: return 10**6
    need = [c for c in liquid if c not in cache] + sorted(
        [c for c in liquid if c in cache and age(c) > FUND_MAX_AGE], key=lambda c: -age(c))
    limit = len(need) if fake else FUND_LIMIT
    fetched = fails = 0
    for c in need[:limit]:
        try:
            f = src.fundamentals(info[c]["yf"])
            cache[c] = {"fetched": today, "f": f}; fetched += 1; fails = 0
        except Exception as e:
            fails += 1; print(f"    {c} 決算の取得に失敗: {e}")
            if fails >= 15:
                print("    失敗が続くため、今回はここで決算の取得を中断します"); break
        if not fake: time.sleep(0.6)
    if not fake: dump(CACHE, cache)
    covered = sum(1 for c in liquid if c in cache)
    print(f"    今回 {fetched} 社を取得。決算チェック済み {covered}/{len(liquid)} 社")

    print("5/5 点数づけ")
    pool, reject, checks, values = [], {}, {}, []
    for c in stocks:
        why = S.market_reason(stats.get(c), fxk(c))
        if why and c in stats: checks[c] = {"st": "m", "why": why}
    for c in liquid:
        if c not in cache:
            checks[c] = {"st": "n"}; continue
        st, u = stats[c], info[c]
        x = S.fundamentals_facts(cache[c]["f"] or {}, st["price"], u["sector"])
        ok, why = S.passes_quality_filter(x)
        f = cache[c]["f"] or {}
        oku = lambda v: None if v is None else round(v / 1e8, 1)
        perf = {"rev": [oku(v) for v in (f.get("rev") or [])[:4]], "ni": [oku(v) for v in (f.get("ni") or [])[:4]]}
        vm = S.value_metrics(x, f, st)
        if vm and vm["tags"]:
            values.append({"code": c, "name": u["name"], "sector": u["sector"], "price": round(st["price"], 2),
                           "cur": u["cur"], "region": u["region"], "px": round(st["price"] * fxk(c), 1),
                           "dps": st["dps"], "dy": round(st["dy"] * 100, 2), **vm})
        if x is None:
            checks[c] = {"st": "r", "why": why, **perf}
        else:
            sc0 = S.sub_scores(x, st)
            r0, c0 = S.reasons_and_caution(x, st, sc0)
            if not ok:
                r0 = [t for t in r0 if not t.startswith("売上が年平均")] or r0
            checks[c] = {"st": "p" if ok else "r", "why": why, **sc0, "reasons": r0, "caution": c0, **perf,
                         "per": round(x["per"], 1) if x["per"] else None, "pbr": round(x["pbr"], 2) if x["pbr"] else None}
        if not ok:
            reject[why] = reject.get(why, 0) + 1; continue
        sc = S.sub_scores(x, st)
        reasons, caution = S.reasons_and_caution(x, st, sc)
        pool.append({"code": c, "name": u["name"], "sector": u["sector"], "market": u["market"],
                     "cur": u["cur"], "region": u["region"], "px": round(st["price"] * fxk(c), 1),
                     "price": round(st["price"], 2), "dps": st["dps"], "dy": round(st["dy"] * 100, 2), **sc, "reasons": reasons, "caution": caution,
                     "facts": {"cagr": round(x["cagr"], 3), "roe": round(x["roe"], 3) if x["roe"] else None,
                               "er": round(x["er"], 3) if x["er"] else None,
                               "per": round(x["per"], 1) if x["per"] else None,
                               "peg": round(x["peg"], 2) if x["peg"] else None}})
    pool.sort(key=lambda p: -S.total(p, "growth"))
    print(f"    候補 {len(pool)} 社。落ちた理由: {reject}")

    rows = []
    for c in stocks:
        st = stats.get(c)
        if not st: continue
        b, t, up = S.buy_timing(st); u = info[c]
        rows.append([c, u["name"], u["sector"], round(st["price"], 2 if u["cur"] == "USD" else 1), round(st["chg"] * 100, 2),
                     round(st["rsi"]) if st["rsi"] is not None else None,
                     round(st["d25"] * 100, 1) if st["d25"] is not None else None, up, b, t,
                     st["dps"], round(st["dy"] * 100, 2), u["cur"], u["market"]])
    dump(OUT / "quotes.json", {"cols": ["code", "name", "sector", "price", "chg", "rsi", "d25", "up", "buy", "why", "dps", "dy", "cur", "mk"], "rows": rows})
    dump(OUT / "picks.json", pool)
    for c, v in checks.items():
        v["mk"] = info[c]["market"]
    dump(OUT / "checks.json", checks)
    values.sort(key=lambda v: (-v["safe"], -v["vs"]))
    dump(OUT / "value.json", values)
    # 1年チャート（週1点・約52点）
    charts = {}
    for c in stocks:
        if c in px and len(px[c][0]) >= 20:
            cl = px[c][0]
            pts = cl[::-1][::5][::-1]
            charts[c] = [round(v, 2) if info[c]["cur"] == "USD" else (round(v) if v >= 100 else round(v, 1)) for v in pts]
    dump(OUT / "charts.json", charts)

    # 答え合わせ：毎月最初の更新で、その月の上位5社（成長重視）と株価を記録しておく
    hist = [] if fake else load(OUT / "history.json", [])
    month = today[:7]
    bench = stats.get(BENCH, {}).get("price")
    if pool and not any(h["month"] == month for h in hist):
        hist.append({"month": month, "date": today, "bench": bench,
                     "picks": [{"code": p["code"], "name": p["name"], "price": p["price"]}
                               for p in S.top_picks([p for p in pool if p["region"] == "JP"], "growth", 5)]})
    if not fake:
        dump(OUT / "history.json", hist[-36:])

    dump(OUT / "meta.json", {
        "updated": now.strftime("%Y-%m-%d %H:%M"), "sample": bool(fake), "source": src.name,
        "bench": {"code": BENCH, "price": bench}, "fx": round(fx, 2),
        "regions": {"regional": len(regional), "us": len(us)},
        "counts": {"universe": len(stocks), "priced": len(rows), "liquid": len(liquid),
                   "checked": covered, "pool": len(pool)},
        "rules": {"min_price": S.MIN_PRICE, "min_turnover": S.MIN_TURNOVER, "min_cagr": S.MIN_REV_CAGR}})
    print("完了:", OUT)


if __name__ == "__main__":
    main(fake="--fake" in sys.argv)
