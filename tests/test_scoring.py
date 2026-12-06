import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pipeline"))
import scoring as S

def st(**k):
    base = dict(price=1000, chg=0, rsi=50, d25=0.0, ma75=950, ma200=900, r6=0.1, turnover=5e8, days=245)
    base.update(k); return base

def fund(**k):
    base = dict(rev=[200, 170, 140, 110], ni=[20, 15, 11, 8], equity=100, assets=180, debt=10, cash=40, ocf=22, shares=1.0)
    base.update(k); return base

def test_rsi_extremes():
    assert S.rsi14(list(range(1, 40))) == 100.0
    assert S.rsi14(list(range(40, 1, -1))) < 1
    assert S.rsi14([1, 2, 3]) is None

def test_market_filter():
    assert S.passes_market_filter(st())
    assert not S.passes_market_filter(st(price=80))          # 安すぎる株
    assert not S.passes_market_filter(st(turnover=5e7))      # 売買が少ない
    assert not S.passes_market_filter(st(days=100))          # 上場したばかり
    assert not S.passes_market_filter(None)

def test_quality_filter():
    ok = lambda **k: S.passes_quality_filter(S.fundamentals_facts(fund(**k), 1000, "サービス業"))
    assert ok()[0]
    assert ok(ni=[-1, 15, 11, 8])[1] == "直近が赤字"
    assert ok(equity=20, assets=180)[1] == "借金が多い"
    assert ok(ocf=-5)[1] == "現金が入ってきていない"
    assert ok(rev=[200, 195, 190, 185])[1] == "売上の伸びが年10%未満"
    assert ok(rev=[200, 120, 140, 110])[1] == "売上が続けて伸びていない"
    assert ok(ni=[14, 15, 11, 8])[1] == "利益が減った"
    assert S.passes_quality_filter(S.fundamentals_facts(fund(rev=[1, 2]), 1000, "x"))[1] == "決算データ不足"
    # 銀行は自己資本比率のチェックを免除
    assert S.passes_quality_filter(S.fundamentals_facts(fund(equity=20, assets=400), 1000, "銀行業"))[0]

def test_scores_in_range_and_ordering():
    x = S.fundamentals_facts(fund(), 1000, "サービス業")
    a = S.sub_scores(x, st())
    assert all(0 <= v <= 100 for v in a.values())
    b = S.sub_scores(x, st(price=800, ma75=950, r6=-0.2))    # 下向きなら勢いが下がる
    assert b["m"] < a["m"]
    weak = S.fundamentals_facts(fund(debt=120, cash=5, equity=40), 1000, "サービス業")
    assert S.sub_scores(weak, st())["s"] < a["s"]             # 借金が多いと安全性が下がる
    pricey = S.fundamentals_facts(fund(), 20000, "サービス業")
    assert S.sub_scores(pricey, st(price=20000, ma75=19000, ma200=18000))["v"] < a["v"]

def test_buy_timing():
    assert S.buy_timing(st(rsi=25, d25=-0.09))[:2] == (90, 1) or S.buy_timing(st(rsi=25, d25=-0.09))[0] >= 70
    assert S.buy_timing(st(rsi=78, d25=0.12))[0] < 50
    assert S.buy_timing(st(rsi=78, d25=0.12))[1] == 2
    assert S.buy_timing(st(price=800, ma200=900))[2] == 0

def test_top_picks_distinct_sectors_and_budget():
    pool = [dict(code=str(i), sector="A" if i < 3 else f"S{i}", price=100 * (i + 1), g=90 - i, s=70, v=70, m=70) for i in range(8)]
    top = S.top_picks(pool, "growth", 5)
    assert len(top) == 5 and len({p["sector"] for p in top}) == 5
    assert all(p["price"] <= 300 for p in S.top_picks(pool, "growth", 5, max_price=300))
    assert S.total(dict(g=100, s=0, v=0, m=0), "growth") == 45 and S.total(dict(g=100, s=0, v=0, m=0), "stable") == 20

def test_market_reason():
    assert S.market_reason(st()) == ""
    assert "100円" in S.market_reason(st(price=80))
    assert "売買が少な" in S.market_reason(st(turnover=1e6))
    assert "日が浅い" in S.market_reason(st(days=50))
    assert S.market_reason(None) == "株価データがない"

def test_dividend_yield():
    closes = [1000.0] * 60
    x = S.price_stats(closes, [1e6] * 60, 30.0)
    assert x["dps"] == 30.0 and abs(x["dy"] - 0.03) < 1e-9
    assert S.price_stats(closes, [1e6] * 60)["dy"] == 0.0

def test_pbr():
    x = S.fundamentals_facts(fund(), 1000, "サービス業")   # equity 100 / shares 1 → BPS 100
    assert abs(x["pbr"] - 10.0) < 1e-9

def test_value_metrics():
    f = fund(cash=300, debt=0, shares=1.0)          # 現金300 / 時価総額 = 100円×1 = 100
    x = S.fundamentals_facts(f, 100, "サービス業")
    v = S.value_metrics(x, f, st(price=100, dy=0.03))
    assert 1 in v["tags"] and v["ncr"] == 3.0 and v["safe"]
    # PBR1倍割れ：純資産100 ÷ 1株 = 100、株価50 → 0.5倍
    x2 = S.fundamentals_facts(fund(cash=0, debt=50), 50, "サービス業")
    assert 2 in S.value_metrics(x2, fund(cash=0, debt=50), st(price=50))["tags"]
    # 罠：売上が減り続けている・現金が入ってこない
    f3 = fund(rev=[100, 120, 140, 160], ocf=-1)
    x3 = S.fundamentals_facts(f3, 100, "サービス業")
    v3 = S.value_metrics(x3, f3, st(price=100))
    assert v3["traps"]["shrink"] and v3["traps"]["nocash"] and not v3["safe"]
    # 銀行は①（現金）の対象外
    xb = S.fundamentals_facts(fund(cash=900), 100, "銀行業")
    assert S.value_metrics(xb, fund(cash=900), st(price=100))["ncr"] is None

def test_value_metrics_rejects_outliers():
    f = fund(cash=900, debt=0, shares=1.0)          # 現金比率 9倍 → 預り金などの可能性で除外
    assert S.value_metrics(S.fundamentals_facts(f, 100, "サービス業"), f, st(price=100)) is None
