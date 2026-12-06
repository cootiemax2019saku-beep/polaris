"""データの取得元。実データ（JPX公式の銘柄一覧＋Yahoo!ファイナンス）と、テスト用の作り物。"""
from __future__ import annotations
import io, math, random, re, time

JPX_LIST_PAGE = "https://www.jpx.co.jp/markets/statistics-equities/misc/01.html"
JPX_LIST_XLS = "https://www.jpx.co.jp/markets/statistics-equities/misc/tvdivq0000001vg2-att/data_j.xls"
UA = {"User-Agent": "Mozilla/5.0 (Polaris personal stock screener)"}
BENCH = "1306"  # TOPIX連動ETF（答え合わせの比較用）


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
            out.append({"code": str(row["コード"]).strip(), "name": str(row["銘柄名"]).strip(),
                        "market": market.split("（")[0], "sector": str(row.get("33業種区分", "-")).strip()})
        if len(out) < 1000:
            raise RuntimeError(f"銘柄一覧が少なすぎます（{len(out)}件）")
        return out

    def prices(self, codes, batch=100):
        """{code: (closes, volumes, 直近1年の1株配当)} 古い順・約1年分。"""
        import yfinance as yf
        out = {}
        for i in range(0, len(codes), batch):
            chunk = codes[i:i + batch]
            tickers = [c + ".T" for c in chunk]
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
            print(f"  株価 {min(i+batch, len(codes))}/{len(codes)} 件（取得済み {len(out)}）")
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

    def fundamentals(self, code):
        """年次の決算（新しい順）。取れなければ None。"""
        import yfinance as yf
        t = yf.Ticker(code + ".T")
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
        out = [{"code": BENCH, "name": "サンプルTOPIX連動", "market": "ETF", "sector": "-"}]
        for i in range(self.n):
            code = str(1301 + i * 7) if i % 9 else f"{130 + i}A"
            out.append({"code": code, "name": f"サンプル{i+1:03d}", "market": ["プライム", "スタンダード", "グロース"][i % 3],
                        "sector": self.SECTORS[i % len(self.SECTORS)]})
        return out

    def prices(self, codes, batch=100):
        out = {}
        for c in codes:
            r = random.Random(hash(c) % 10**6 if not c.isdigit() else int(c))
            p = r.choice([60, 180, 320, 480, 760, 1250, 2400, 5200, 9800])
            drift, vol = r.uniform(-0.0012, 0.0022), r.uniform(0.008, 0.03)
            days = r.choice([120, 245, 245, 245])
            closes = []
            for _ in range(days):
                p *= 1 + r.gauss(drift, vol); closes.append(round(p, 1))
            v = r.choice([2e3, 5e4, 3e5, 2e6])
            dy = r.choice([0, 0, 0.01, 0.02, 0.03, 0.045])
            out[c] = (closes, [v * r.uniform(0.5, 1.5) for _ in closes], round(closes[-1] * dy, 1))
        return out

    def fundamentals(self, code):
        r = random.Random((int(re.sub(r"\D", "", code)) * 31) % 10**6)
        if r.random() < 0.08:
            return None
        g = r.uniform(-0.05, 0.35); rev0 = r.uniform(5e9, 3e11)
        rev = [rev0 / (1 + g + r.uniform(-0.04, 0.04)) ** k for k in range(4)]
        margin = r.uniform(-0.03, 0.15)
        ni = [rv * (margin - 0.012 * k + r.uniform(-0.01, 0.01)) for k, rv in enumerate(rev)]
        assets = rev0 * r.uniform(0.6, 1.6); equity = assets * r.uniform(0.1, 0.8)
        return {"rev": rev, "ni": ni, "equity": equity, "assets": assets,
                "debt": assets * r.uniform(0, 0.4), "cash": assets * r.uniform(0.02, 0.35),
                "ocf": ni[0] * r.uniform(-0.3, 1.6), "shares": rev0 / r.uniform(300, 4000)}
