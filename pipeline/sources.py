"""データの取得元。実データ（JPX公式の銘柄一覧＋Yahoo!ファイナンス）と、テスト用の作り物。"""
from __future__ import annotations
import io, math, random, re, time

JPX_LIST_PAGE = "https://www.jpx.co.jp/markets/statistics-equities/misc/01.html"
JPX_LIST_XLS = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xls"
UA = {"User-Agent": "Mozilla/5.0 (Polaris personal stock screener)"}
BENCH = "1306"  # TOPIX連動ETF（答え合わせの比較用）
FX = "_USDJPY"  # ドル円（株価と同じ仕組みで取る）
SP500_CSV = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
SSE_LIST = "https://www.sse.or.jp/listing/list"
REGIONAL = {".N": "名証", ".F": "福証", ".S": "札証"}
GICS_JA = {"Information Technology": "情報技術", "Health Care": "ヘルスケア", "Financials": "金融",
           "Consumer Discretionary": "一般消費財", "Communication Services": "通信サービス",
           "Industrials": "資本財", "Consumer Staples": "生活必需品", "Energy": "エネルギー",
           "Utilities": "公益", "Real Estate": "不動産", "Materials": "素材"}
YSECTOR_JA = {"Technology": "情報・通信業", "Healthcare": "医薬品", "Financial Services": "その他金融業",
              "Consumer Cyclical": "小売業", "Communication Services": "情報・通信業", "Industrials": "機械",
              "Consumer Defensive": "食料品", "Energy": "石油・石炭製品", "Utilities": "電気・ガス業",
              "Real Estate": "不動産業", "Basic Materials": "化学"}


class LiveSource:
    name = "JPX公式の上場銘柄一覧 ＋ Yahoo!ファイナンス（yfinance）"

    def universe(self):
        """[{code,name,market,sector}] 内国株式のみ。"""
        import pandas as pd, requests
        url = JPX_LIST_XLS
        r = requests.get(url, headers=UA, timeout=60)
        if r.status_code != 200 or len(r.content) < 10000:
            html = requests.get(JPX_LIST_PAGE, headers=UA, timeout=60).text
            m = re.search(r'href="([^"]+data_j\.xlsx?)"', html)
            if not m:
                raise RuntimeError("JPXの銘柄一覧が見つかりません")
            r = requests.get("https://www.jpx.co.jp" + m.group(1), headers=UA, timeout=60)
            r.raise_for_status()
        df = pd.read_excel(io.BytesIO(r.content), dtype=str)
        out = []
        for _, row in df.iterrows():
            market = str(row.get("市場・商品区分", ""))
            if "内国株式" not in market:
                continue
            code = str(row["コード"]).strip()
            out.append({"code": code, "name": str(row["銘柄名"]).strip(), "market": market.split("（")[0],
                        "sector": str(row.get("33業種区分", "-")).strip(), "yf": code + ".T", "cur": "JPY", "region": "JP"})
        if len(out) < 1000:
            raise RuntimeError(f"銘柄一覧が少なすぎます（{len(out)}件）")
        self.jpx_codes = {str(c).strip() for c in df["コード"]}
        return out

    def us_list(self):
        """S&P500 の構成銘柄。"""
        import csv, requests
        r = requests.get(SP500_CSV, headers=UA, timeout=60); r.raise_for_status()
        out = []
        for row in csv.DictReader(io.StringIO(r.text)):
            sym = row["Symbol"].strip()
            out.append({"code": sym, "name": row["Security"].strip(), "market": "S&P500",
                        "sector": GICS_JA.get(row["GICS Sector"].strip(), row["GICS Sector"].strip()),
                        "yf": sym.replace(".", "-"), "cur": "USD", "region": "US"})
        if len(out) < 400:
            raise RuntimeError(f"S&P500 の一覧が少なすぎます（{len(out)}件）")
        return out

    def regional_scan(self, jpx_codes):
        """東証にない番号を、名証・福証・札証の株価データで探す（月1回ほどで十分）。"""
        import yfinance as yf
        cands = [str(n) for n in range(1300, 10000) if str(n) not in jpx_codes]
        found = {}
        for suf, mk in REGIONAL.items():
            for i in range(0, len(cands), 200):
                chunk = [c for c in cands[i:i + 200] if c not in found]
                if not chunk: continue
                tick = [c + suf for c in chunk]
                try:
                    df = yf.download(tick, period="1mo", interval="1d", group_by="ticker",
                                     auto_adjust=True, threads=True, progress=False)
                except Exception as e:  # noqa
                    print(f"  探索エラー {suf} {i}: {e}"); time.sleep(10); continue
                for c, t in zip(chunk, tick):
                    try:
                        sub = (df[t] if len(tick) > 1 else df).dropna(subset=["Close"])
                        if len(sub) >= 5:
                            found[c] = {"code": c, "yf": t, "market": mk}
                    except Exception:
                        pass
                time.sleep(1)
            print(f"  {mk}：ここまでで {len(found)} 社")
        return list(found.values())

    def regional_names(self, items):
        """名前と業種。札証は公式一覧の日本語名、それ以外は Yahoo の情報。"""
        import requests, yfinance as yf
        ja = {}
        try:
            html = requests.get(SSE_LIST, headers=UA, timeout=60).text
            for code, name in re.findall(r"\b([0-9][0-9A-Z]{3})\b[^<]*?</[^>]+>\s*<[^>]*>\s*(?:<a[^>]*>)?\s*([^<]{2,40}?)\s*<", html):
                ja.setdefault(code, name.strip())
        except Exception as e:  # noqa
            print("  札証の一覧を読めませんでした:", e)
        for it in items:
            name, sector = ja.get(it["code"]), "-"
            try:
                inf = yf.Ticker(it["yf"]).info or {}
                name = name or inf.get("longName") or inf.get("shortName")
                sector = YSECTOR_JA.get(inf.get("sector") or "", "-")
            except Exception:
                pass
            it.update({"name": name or it["code"], "sector": sector, "cur": "JPY", "region": "JP"})
            time.sleep(0.4)
        return items

    def prices(self, items, batch=100):
        """items: [{code, yf}] → {code: (closes, volumes, 直近1年の1株配当)} 古い順・約1年分。"""
        import yfinance as yf
        out = {}
        for i in range(0, len(items), batch):
            chunk = [it["code"] for it in items[i:i + batch]]
            tickers = [it["yf"] for it in items[i:i + batch]]
            for attempt in range(3):
                try:
                    df = yf.download(tickers, period="1y", interval="1d", group_by="ticker",
                                     auto_adjust=True, actions=True, threads=True, progress=False)
                    break
                except Exception as e:  # noqa
                    print(f"  株価取得の再試行 {attempt+1}: {e}")
                    time.sleep(10 * (attempt + 1)); df = None
            if df is None or df.empty:
                continue
            for c, t in zip(chunk, tickers):
                try:
                    sub = df[t] if len(tickers) > 1 else df
                    sub = sub.dropna(subset=["Close"])
                    if len(sub):
                        div = float(sub["Dividends"].fillna(0).sum()) if "Dividends" in sub else 0.0
                        out[c] = ([float(x) for x in sub["Close"]], [float(x) for x in sub["Volume"].fillna(0)], div)
                except Exception:
                    pass
            print(f"  株価 {min(i+batch, len(items))}/{len(items)} 件（取得済み {len(out)}）")
            time.sleep(1.5)
        return out

    @staticmethod
    def _row(df, names):
        if df is None or getattr(df, "empty", True):
            return []
        for n in names:
            if n in df.index:
                vals = []
                for v in df.loc[n].tolist():
                    try:
                        v = float(v)
                        vals.append(None if math.isnan(v) else v)
                    except Exception:
                        vals.append(None)
                return vals
        return []

    def fundamentals(self, ysym):
        """年次の決算（新しい順）。ysym は Yahoo の記号（7203.T、AAPL など）。取れなければ None。"""
        import yfinance as yf
        t = yf.Ticker(ysym)
        inc, bal, cf = t.income_stmt, t.balance_sheet, t.cashflow
        first = lambda xs: next((x for x in xs if x is not None), None)
        rev = [x for x in self._row(inc, ["Total Revenue", "Operating Revenue"])]
        ni = self._row(inc, ["Net Income", "Net Income Common Stockholders"])
        n = min(len(rev), len(ni))
        pairs = [(r, i) for r, i in zip(rev[:n], ni[:n]) if r is not None and i is not None]
        if len(pairs) < 3:
            return None
        return {
            "rev": [p[0] for p in pairs], "ni": [p[1] for p in pairs],
            "equity": first(self._row(bal, ["Stockholders Equity", "Common Stock Equity"])),
            "assets": first(self._row(bal, ["Total Assets"])),
            "debt": first(self._row(bal, ["Total Debt"])) or 0.0,
            "cash": first(self._row(bal, ["Cash And Cash Equivalents",
                                           "Cash Cash Equivalents And Short Term Investments"])) or 0.0,
            "ocf": first(self._row(cf, ["Operating Cash Flow"])),
            "shares": first(self._row(bal, ["Ordinary Shares Number", "Share Issued"])),
        }


class FakeSource:
    """通信なしで動作確認するための作り物（銘柄名も数値も架空）。"""
    name = "サンプル（架空のデータ）"
    SECTORS = ["情報・通信業", "サービス業", "電気機器", "小売業", "医薬品", "機械", "化学",
               "食料品", "銀行業", "不動産業", "卸売業", "精密機器"]

    def __init__(self, n=160, seed=7):
        self.rng = random.Random(seed); self.n = n; self._f = {}

    def universe(self):
        out = [{"code": BENCH, "name": "サンプルTOPIX連動", "market": "ETF", "sector": "-", "yf": BENCH + ".T", "cur": "JPY", "region": "JP"}]
        for i in range(self.n):
            code = str(1301 + i * 7) if i % 9 else f"{130 + i}A"
            out.append({"code": code, "name": f"サンプル{i+1:03d}", "market": ["プライム", "スタンダード", "グロース"][i % 3],
                        "sector": self.SECTORS[i % len(self.SECTORS)], "yf": code + ".T", "cur": "JPY", "region": "JP"})
        self.jpx_codes = {u["code"] for u in out}
        return out

    def us_list(self):
        sec = list(GICS_JA.values())
        return [{"code": f"US{i:02d}", "name": f"Sample US {i:02d} Inc.", "market": "S&P500", "sector": sec[i % len(sec)],
                 "yf": f"US{i:02d}", "cur": "USD", "region": "US"} for i in range(40)]

    def regional_scan(self, jpx_codes):
        return [{"code": "6076", "yf": "6076.F", "market": "福証"}, {"code": "2218", "yf": "2218.S", "market": "札証"},
                {"code": "9999", "yf": "9999.N", "market": "名証"}]

    def regional_names(self, items):
        for it in items:
            it.update({"name": f"サンプル地方{it['code']}", "sector": "サービス業", "cur": "JPY", "region": "JP"})
        return items

    def prices(self, items, batch=100):
        out = {}
        for it in items:
            c = it["code"]
            if c == FX:
                out[c] = ([150.0 + i * 0.01 for i in range(245)], [0] * 245, 0.0); continue
            r = random.Random(sum(ord(ch) * (k + 1) for k, ch in enumerate(c)))
            usd = it.get("cur") == "USD"
            p = r.choice([25, 60, 140, 310, 520]) if usd else r.choice([60, 180, 320, 480, 760, 1250, 2400, 5200, 9800])
            drift, vol = r.uniform(-0.0012, 0.0022), r.uniform(0.008, 0.03)
            days = r.choice([120, 245, 245, 245])
            closes = []
            for _ in range(days):
                p *= 1 + r.gauss(drift, vol); closes.append(round(p, 2 if usd else 1))
            v = r.choice([2e3, 5e4, 3e5, 2e6]) * (5 if usd else 1)
            dy = r.choice([0, 0, 0.01, 0.02, 0.03, 0.045])
            out[c] = (closes, [v * r.uniform(0.5, 1.5) for _ in closes], round(closes[-1] * dy, 2))
        return out

    def fundamentals(self, ysym):
        r = random.Random(sum(ord(ch) * (k + 3) for k, ch in enumerate(ysym)) * 31 % 10**6)
        if r.random() < 0.08:
            return None
        g = r.uniform(-0.05, 0.35); rev0 = r.uniform(5e9, 3e11)
        rev = [rev0 / (1 + g + r.uniform(-0.04, 0.04)) ** k for k in range(4)]
        margin = r.uniform(-0.03, 0.15)
        ni = [rv * (margin - 0.012 * k + r.uniform(-0.01, 0.01)) for k, rv in enumerate(rev)]
        assets = rev0 * r.uniform(0.6, 1.6); equity = assets * r.uniform(0.1, 0.8)
        usd = not re.search(r"\.[TNFS]$", ysym)
        return {"rev": rev, "ni": ni, "equity": equity, "assets": assets,
                "debt": assets * r.uniform(0, 0.4), "cash": assets * r.uniform(0.02, 0.35),
                "ocf": ni[0] * r.uniform(-0.3, 1.6), "shares": rev0 / r.uniform(300, 4000) / (150 if usd else 1)}
