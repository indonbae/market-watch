import datetime as dt
import html
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import yfinance as yf

INDICES = {
    "Dow Jones": "^DJI",
    "NASDAQ Composite": "^IXIC",
    "NASDAQ 100": "^NDX",
    "S&P 500": "^GSPC",
    "S&P/TSX Composite": "^GSPTSE",
    "S&P/TSX Venture": "^SPCDNX",
    "Russell 2000": "^RUT",
    "VIX (Volatility)": "^VIX",
}
DEFAULT_SELECTION = [
    "Dow Jones", "NASDAQ Composite", "NASDAQ 100", "S&P 500", "S&P/TSX Composite"
]
REFRESH_SECONDS = 60

PALETTES = {
    "Light": {
        "bg": "#ffffff", "sidebar": "#f0f2f6", "text": "#262730", "muted": "#6b7280",
        "grid": "#e3e6ec", "border": "#cfd3db", "input": "#ffffff", "scheme": "light",
    },
    "Dark": {
        "bg": "#0e1117", "sidebar": "#1a1d26", "text": "#fafafa", "muted": "#a3a8b8",
        "grid": "#2c303c", "border": "#3a3f4e", "input": "#262a36", "scheme": "dark",
    },
}
SERIES_COLORS = ["#4c9be8", "#f5a623", "#50c878", "#e74c3c", "#9b59b6", "#1abc9c", "#e67e22", "#f06292"]

PERIOD_MONTHS = {"1M": 1, "3M": 3, "6M": 6, "TTM (1Y)": 12, "3Y": 36, "5Y": 60}
PERIOD_OPTIONS = ["1M", "3M", "6M", "YTD", "TTM (1Y)", "3Y", "5Y", "Custom"]

WATCHLIST_FILE = Path(__file__).with_name("watchlist.json")
ASSET_TYPES = ["Stock", "Mutual fund"]

st.set_page_config(page_title="Market Indices", page_icon="📈", layout="wide")


def current_palette() -> dict:
    return PALETTES[st.session_state.get("theme_mode", "Dark")]


def apply_theme():
    """Restyle the page for the chosen Light/Dark mode."""
    p = current_palette()
    st.markdown(
        f"""
<style>
:root, .stApp {{ color-scheme: {p['scheme']}; }}
.stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"] {{
    background-color: {p['bg']}; color: {p['text']};
}}
[data-testid="stSidebar"], [data-testid="stSidebar"] > div:first-child {{
    background-color: {p['sidebar']};
}}
.stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp label, .stApp li,
[data-testid="stMetricLabel"], [data-testid="stMetricValue"] {{
    color: {p['text']};
}}
.stApp [data-testid="stCaptionContainer"] p {{ color: {p['muted']}; }}
.stApp hr {{ border-color: {p['border']}; }}
div[data-baseweb="select"] > div, div[data-baseweb="input"] > div,
div[data-baseweb="base-input"] {{
    background-color: {p['input']}; border-color: {p['border']}; color: {p['text']};
}}
.stApp input {{ color: {p['text']} !important; -webkit-text-fill-color: {p['text']}; }}
div[data-baseweb="popover"] ul, div[data-baseweb="popover"] li,
div[data-baseweb="menu"], div[data-baseweb="calendar"] {{
    background-color: {p['input']}; color: {p['text']};
}}
div[data-baseweb="calendar"] * {{ color: {p['text']}; }}
</style>
""",
        unsafe_allow_html=True,
    )


def line_zoom(df: pd.DataFrame, height: int):
    """Line chart whose y-axis fits the data instead of starting at zero."""
    p = current_palette()
    data = df.copy()
    data.index.name = "Date"
    data = (
        data.reset_index()
        .melt("Date", var_name="Series", value_name="Value")
        .dropna()
    )
    multi = data["Series"].nunique() > 1
    chart = (
        alt.Chart(data)
        .mark_line()
        .encode(
            x=alt.X("Date:T", title=None),
            y=alt.Y("Value:Q", title=None, scale=alt.Scale(zero=False)),
            color=alt.Color(
                "Series:N",
                title=None,
                scale=alt.Scale(range=SERIES_COLORS),
                legend=alt.Legend(orient="bottom") if multi else None,
            ),
            tooltip=["Date:T", "Series:N", alt.Tooltip("Value:Q", format=",.2f")],
        )
        .properties(height=height)
        .configure(background=p["bg"])
        .configure_axis(
            labelColor=p["muted"], gridColor=p["grid"],
            domainColor=p["grid"], tickColor=p["grid"],
        )
        .configure_legend(labelColor=p["text"])
        .configure_view(strokeWidth=0)
    )
    st.altair_chart(chart, use_container_width=True, theme=None)


# ---------- Live quotes ----------
@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_quotes(names: tuple):
    results = {}
    for name in names:
        try:
            ticker = yf.Ticker(INDICES[name])
            info = ticker.fast_info
            price = float(info["last_price"])
            prev = float(info["previous_close"])
            intraday = ticker.history(period="1d", interval="5m")["Close"]
            results[name] = {
                "price": price,
                "change": price - prev,
                "pct": (price - prev) / prev * 100,
                "series": intraday,
            }
        except Exception:
            results[name] = None
    return results, dt.datetime.now()


@st.fragment(run_every=REFRESH_SECONDS)
def live_dashboard(names: tuple):
    quotes, fetched_at = fetch_quotes(names)

    # Show the trading day the quotes belong to (the last session if the market is closed)
    dates = [
        q["series"].index.max().date()
        for q in quotes.values()
        if q is not None and isinstance(q["series"], pd.Series) and not q["series"].empty
    ]
    trade_date = max(dates) if dates else dt.date.today()
    st.subheader(f"{trade_date:%A}, {trade_date:%B} {trade_date.day}, {trade_date.year}")
    st.caption("Daily change is measured against the previous close.")

    items = list(quotes.items())
    for start in range(0, len(items), 4):
        cols = st.columns(4)
        for col, (name, q) in zip(cols, items[start:start + 4]):
            with col:
                if q is None:
                    st.metric(name, "N/A")
                    st.caption("Data unavailable")
                    continue
                st.metric(
                    name,
                    f"{q['price']:,.2f}",
                    f"{q['change']:+,.2f} ({q['pct']:+.2f}%)",
                    # A rising VIX means rising fear, so flip the colours
                    delta_color="inverse" if "VIX" in name else "normal",
                )
                if isinstance(q["series"], pd.Series) and not q["series"].empty:
                    line_zoom(q["series"].to_frame("Price"), 100)
    st.caption(
        f"Last updated {fetched_at:%Y-%m-%d %H:%M:%S} · refreshes every "
        f"{REFRESH_SECONDS}s · data via Yahoo Finance, may be delayed ~15 min"
    )


# ---------- Historical data ----------
@st.cache_data(ttl=3600)
def fetch_history_full(indices: tuple) -> pd.DataFrame:
    """Full daily close history for every index (sliced later by the UI).

    The index list is passed in so the cache refreshes whenever INDICES changes.
    """
    frames = {}
    for name, symbol in indices:
        try:
            s = yf.Ticker(symbol).history(period="max", interval="1d")["Close"]
            s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
            frames[name] = s[~s.index.duplicated(keep="last")]
        except Exception:
            continue
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, axis=1).sort_index()


def period_start(label: str, end: pd.Timestamp) -> pd.Timestamp:
    if label == "YTD":
        return pd.Timestamp(end.year, 1, 1)
    return end - pd.DateOffset(months=PERIOD_MONTHS[label])


def history_section(
    selected: list, ma_windows: list, symbols: dict = None, key: str = "idx", chooser=None
):
    """Historical performance for `selected` names.

    `symbols` maps display name -> Yahoo symbol (defaults to INDICES); `key`
    keeps the widgets separate when the section appears on more than one page.
    `chooser`, if given, draws a picker under the heading and returns the names to show.
    """
    symbols = symbols if symbols is not None else INDICES
    st.subheader("Historical Performance")
    if chooser is not None:
        selected = chooser()
        if not selected:
            st.info("Select at least one holding above to see its history.")
            return
    full = fetch_history_full(tuple(symbols.items()))
    if full.empty:
        st.warning("Historical data is unavailable right now.")
        return

    last_date = full.index.max()
    label = st.radio(
        "Period", PERIOD_OPTIONS, horizontal=True, index=4,
        label_visibility="collapsed", key=f"{key}_period",
    )

    if label == "Custom":
        picked = st.date_input(
            "Date range",
            value=((last_date - pd.DateOffset(months=6)).date(), last_date.date()),
            min_value=full.index.min().date(),
            max_value=last_date.date(),
            key=f"{key}_range",
        )
        if not isinstance(picked, (list, tuple)) or len(picked) != 2:
            st.info("Pick both a start and an end date.")
            return
        start, end = pd.Timestamp(picked[0]), pd.Timestamp(picked[1])
    else:
        start, end = period_start(label, last_date), last_date

    cols_available = [n for n in selected if n in full.columns]
    view = full.loc[start:end, cols_available].dropna(axis=1, how="all")
    if view.empty:
        st.warning("No data for the selected indices in this date range.")
        return
    view = view.ffill()  # US and Canadian holidays differ; carry the last close

    # Period returns
    cols = st.columns(min(len(view.columns), 4))
    for i, name in enumerate(view.columns):
        s = view[name].dropna()
        ret = (s.iloc[-1] / s.iloc[0] - 1) * 100
        with cols[i % len(cols)]:
            st.metric(f"{name} · {label}", f"{ret:+.2f}%")

    # Comparison chart, rebased to 0% at the start
    st.markdown("**Comparison (% change since start of period)**")
    rebased = (view / view.bfill().iloc[0] - 1) * 100
    line_zoom(rebased, 350)

    # Individual charts with optional moving averages
    st.markdown("**Index levels**" + (" with moving averages" if ma_windows else ""))
    left, right = st.columns(2)
    for i, name in enumerate(view.columns):
        full_series = full[name].dropna()
        chart = pd.DataFrame({"Price": full_series})
        for w in ma_windows:
            # Computed on the full history so the line is valid from day one
            chart[f"{w}-day MA"] = full_series.rolling(w).mean()
        chart = chart.loc[start:end]
        with (left if i % 2 == 0 else right):
            st.caption(name)
            line_zoom(chart, 240)


# ---------- Market movers (most active, gainers, losers) ----------
MOVERS_COUNT = 5
MOVER_VIEWS = ["Most active", "Top gainers", "Top losers"]
# Yahoo predefined stock screens for each view
STOCK_SCREENS = {"Most active": "most_actives", "Top gainers": "day_gainers", "Top losers": "day_losers"}
# (sort field, ascending) for the ETF screen of each view
ETF_SORTS = {
    "Most active": ("dayvolume", False),
    "Top gainers": ("percentchange", False),
    "Top losers": ("percentchange", True),
}


def _mover_rows(quotes: list) -> list:
    rows = []
    for q in quotes[:MOVERS_COUNT]:
        if not q.get("symbol") or q.get("regularMarketPrice") is None:
            continue
        rows.append({
            "symbol": q["symbol"],
            "name": q.get("shortName") or q.get("longName") or q["symbol"],
            "price": float(q.get("regularMarketPrice") or 0),
            "change": float(q.get("regularMarketChange") or 0),
            "pct": float(q.get("regularMarketChangePercent") or 0),
            "volume": int(q.get("regularMarketVolume") or 0),
        })
    return rows


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_stock_movers(view: str):
    """Top US stocks for the view from Yahoo's predefined screens; None on failure."""
    try:
        return _mover_rows(yf.screen(STOCK_SCREENS[view], count=MOVERS_COUNT).get("quotes", []))
    except Exception:
        return None


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_etf_movers(view: str):
    """Top US ETFs for the view; None if no source works.

    Tries Yahoo's ETF screener first. If that fails or comes back empty, ranks a
    fixed list of popular, heavily traded ETFs from their daily prices instead.
    """
    rows = _screen_etf_movers(view)
    if rows:
        return rows
    fallback = _etf_universe_movers(view)
    if fallback:
        return fallback
    return rows if rows is not None else fallback


# Popular, heavily traded US ETFs used when the screener is unavailable
ETF_UNIVERSE = {
    "SPY": "SPDR S&P 500 ETF", "QQQ": "Invesco QQQ Trust", "IWM": "iShares Russell 2000 ETF",
    "DIA": "SPDR Dow Jones Industrial Avg ETF", "VOO": "Vanguard S&P 500 ETF",
    "IVV": "iShares Core S&P 500 ETF", "VTI": "Vanguard Total Stock Market ETF",
    "TQQQ": "ProShares UltraPro QQQ", "SQQQ": "ProShares UltraPro Short QQQ",
    "SOXL": "Direxion Daily Semiconductor Bull 3X", "SOXS": "Direxion Daily Semiconductor Bear 3X",
    "SPXL": "Direxion Daily S&P 500 Bull 3X", "SPXS": "Direxion Daily S&P 500 Bear 3X",
    "UVXY": "ProShares Ultra VIX Short-Term Futures", "SH": "ProShares Short S&P 500",
    "XLF": "Financial Select Sector SPDR", "XLE": "Energy Select Sector SPDR",
    "XLK": "Technology Select Sector SPDR", "XLV": "Health Care Select Sector SPDR",
    "XLI": "Industrial Select Sector SPDR", "XLU": "Utilities Select Sector SPDR",
    "XLP": "Consumer Staples Select Sector SPDR", "XLY": "Consumer Discret. Select Sector SPDR",
    "SMH": "VanEck Semiconductor ETF", "ARKK": "ARK Innovation ETF",
    "EEM": "iShares MSCI Emerging Markets ETF", "EFA": "iShares MSCI EAFE ETF",
    "FXI": "iShares China Large-Cap ETF", "EWZ": "iShares MSCI Brazil ETF",
    "TLT": "iShares 20+ Year Treasury Bond ETF", "HYG": "iShares iBoxx High Yield Corp Bond ETF",
    "LQD": "iShares iBoxx Inv. Grade Corp Bond ETF", "BND": "Vanguard Total Bond Market ETF",
    "GLD": "SPDR Gold Shares", "SLV": "iShares Silver Trust", "GDX": "VanEck Gold Miners ETF",
    "USO": "United States Oil Fund", "KRE": "SPDR S&P Regional Banking ETF",
    "IBIT": "iShares Bitcoin Trust", "TSLL": "Direxion Daily TSLA Bull 2X",
}


@st.cache_data(ttl=REFRESH_SECONDS)
def _etf_universe_movers(view: str):
    """Rank ETF_UNIVERSE by today's volume or % change; None on failure."""
    try:
        data = yf.download(
            list(ETF_UNIVERSE), period="5d", interval="1d",
            auto_adjust=False, progress=False, threads=True,
        )
        close, volume = data["Close"], data["Volume"]
    except Exception as e:
        print(f"ETF movers fallback failed: {e!r}")
        return None
    rows = []
    for sym, name in ETF_UNIVERSE.items():
        if sym not in close.columns:
            continue
        c, v = close[sym].dropna(), volume[sym].dropna()
        if len(c) < 2 or v.empty:
            continue
        price, prev = float(c.iloc[-1]), float(c.iloc[-2])
        rows.append({
            "symbol": sym, "name": name, "price": price,
            "change": price - prev, "pct": (price - prev) / prev * 100,
            "volume": int(v.iloc[-1]),
        })
    if not rows:
        return None
    if view == "Most active":
        rows.sort(key=lambda r: r["volume"], reverse=True)
    else:
        rows = [r for r in rows if r["volume"] >= 200_000]
        rows.sort(key=lambda r: r["pct"], reverse=(view == "Top gainers"))
        rows = [r for r in rows if (r["pct"] > 0 if view == "Top gainers" else r["pct"] < 0)]
    return rows[:MOVERS_COUNT]


def _screen_etf_movers(view: str):
    """Top US ETFs for the view from Yahoo's ETF screener; None on failure.

    A minimum volume and price keeps thinly traded ETFs out of the gainers and losers.
    Yahoo sometimes rejects or empties a sort on today's volume (often after hours),
    so "Most active" falls back to the last session's volume, then the 3-month average.
    """
    ETFQuery = getattr(yf, "ETFQuery", None)  # added in yfinance 0.2.55
    if ETFQuery is None:
        print("ETF movers: this yfinance version has no ETFQuery; upgrade yfinance.")
        return None
    min_volume = 1_000_000 if view == "Most active" else 200_000
    field, ascending = ETF_SORTS[view]
    # (field to filter and sort volume on, sort field) for each attempt
    attempts = [("dayvolume", field)]
    if view == "Most active":
        attempts += [("eodvolume", "eodvolume"), ("avgdailyvol3m", "avgdailyvol3m")]

    failed = False
    for volume_field, sort_field in attempts:
        query = ETFQuery("and", [
            ETFQuery("eq", ["region", "us"]),
            ETFQuery("gte", ["intradayprice", 5]),
            ETFQuery("gt", [volume_field, min_volume]),
        ])
        try:
            resp = yf.screen(query, size=MOVERS_COUNT, sortField=sort_field, sortAsc=ascending)
            rows = _mover_rows(resp.get("quotes", []))
        except Exception as e:
            print(f"ETF movers ({view}, sort={sort_field}) failed: {e!r}")
            failed = True
            continue
        if rows:
            return rows
    return None if failed else []


def _fmt_volume(v: int) -> str:
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= size:
            return f"{v / size:.1f}{suffix}"
    return f"{v:,}"


def movers_table(title: str, rows):
    """Small HTML table so it follows the Light/Dark palette."""
    p = current_palette()
    st.markdown(f"**{title}**")
    if rows is None:
        st.caption("Data unavailable right now.")
        return
    if not rows:
        st.caption("Nothing matches this screen yet today.")
        return
    up, down = "#16a34a", "#e5484d"
    cell = f"padding:6px 8px;border-bottom:1px solid {p['grid']};"
    head = (
        f"<tr style='color:{p['muted']};font-size:0.8rem;text-align:right'>"
        f"<th style='{cell}text-align:left'>Symbol</th><th style='{cell}'>Price</th>"
        f"<th style='{cell}'>Change</th><th style='{cell}'>% Chg</th>"
        f"<th style='{cell}'>Volume</th></tr>"
    )
    body = ""
    for r in rows:
        colour = up if r["change"] > 0 else down if r["change"] < 0 else p["muted"]
        name = html.escape(r["name"])
        body += (
            f"<tr style='text-align:right'>"
            f"<td style='{cell}text-align:left;max-width:200px'>"
            f"<b>{html.escape(r['symbol'])}</b><br>"
            f"<span title='{name}' style='color:{p['muted']};font-size:0.75rem;display:block;"
            f"overflow:hidden;text-overflow:ellipsis;white-space:nowrap'>{name}</span></td>"
            f"<td style='{cell}'>{r['price']:,.2f}</td>"
            f"<td style='{cell}color:{colour}'>{r['change']:+,.2f}</td>"
            f"<td style='{cell}color:{colour}'>{r['pct']:+.2f}%</td>"
            f"<td style='{cell}'>{_fmt_volume(r['volume'])}</td></tr>"
        )
    st.markdown(
        f"<table style='width:100%;border-collapse:collapse;color:{p['text']};"
        f"font-size:0.9rem;border:none'>{head}{body}</table>",
        unsafe_allow_html=True,
    )


@st.fragment(run_every=REFRESH_SECONDS)
def market_movers():
    st.subheader("Market Movers")
    view = st.radio(
        "Movers", MOVER_VIEWS, horizontal=True, key="movers_view", label_visibility="collapsed"
    )
    left, right = st.columns(2)
    with left:
        movers_table(f"Stocks · {view.lower()}", fetch_stock_movers(view))
    with right:
        movers_table(f"ETFs · {view.lower()}", fetch_etf_movers(view))
    st.caption(
        f"Top {MOVERS_COUNT} US-listed stocks (market cap $2B+) and ETFs by "
        + ("share volume" if view == "Most active" else "% change vs. the previous close")
        + f" · refreshes every {REFRESH_SECONDS}s · data via Yahoo Finance, may be delayed"
    )


# ---------- Watchlist (user-added stocks and mutual funds) ----------
def _stock_quote(symbol: str) -> dict:
    """Live price vs. previous close, plus today's 5-minute series."""
    ticker = yf.Ticker(symbol)
    info = ticker.fast_info
    price = float(info["last_price"])
    prev = float(info["previous_close"])
    series = ticker.history(period="1d", interval="5m")["Close"]
    return {
        "price": price, "change": price - prev,
        "pct": (price - prev) / prev * 100, "series": series,
    }


def _fund_quote(symbol: str) -> dict:
    """Latest NAV vs. prior NAV, plus a 1-month daily series.

    Mutual funds price once a day after the close and have no intraday data.
    """
    closes = yf.Ticker(symbol).history(period="1mo", interval="1d")["Close"].dropna()
    if len(closes) < 2:
        raise ValueError(f"Not enough price history for {symbol}")
    price, prev = float(closes.iloc[-1]), float(closes.iloc[-2])
    return {
        "price": price, "change": price - prev,
        "pct": (price - prev) / prev * 100, "series": closes,
    }


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_holding(symbol: str, asset_type: str):
    """Quote one watchlist entry; None if the symbol can't be priced."""
    try:
        return _fund_quote(symbol) if asset_type == "Mutual fund" else _stock_quote(symbol)
    except Exception:
        return None


@st.cache_data(ttl=24 * 60 * 60)
def fetch_name(symbol: str) -> str:
    """Display name for a symbol (slow lookup, cached for a day).

    Yahoo's quote info often has no name for Canadian mutual funds
    (0P....TO IDs), so fall back to its search results.
    """
    try:
        info = yf.Ticker(symbol).info or {}
        name = info.get("longName") or info.get("shortName")
        if name and name.upper() != symbol.upper():
            return name
    except Exception:
        pass
    try:
        for q in yf.Search(symbol, max_results=5).quotes:
            if str(q.get("symbol", "")).upper() == symbol.upper():
                name = q.get("longname") or q.get("shortname")
                if name:
                    return name
    except Exception:
        pass
    return symbol


SEARCH_TYPES = {"Mutual fund": {"MUTUALFUND"}, "Stock": {"EQUITY", "ETF"}}


@st.cache_data(ttl=24 * 60 * 60)
def search_symbols(query: str, asset_type: str) -> list:
    """Yahoo Finance search, used when a code isn't a Yahoo symbol itself.

    Canadian mutual funds are a common case: Yahoo lists them under its own
    IDs (e.g. 0P0000XXXX.TO) rather than FundSERV codes such as TDB902.
    """
    try:
        quotes = yf.Search(query, max_results=10).quotes
    except Exception:
        return []
    wanted = SEARCH_TYPES.get(asset_type, set())
    return [q["symbol"] for q in quotes if q.get("symbol") and q.get("quoteType") in wanted]


def flash(message: str):
    """Show a success message after a rerun (used when the watchlist changes)."""
    st.session_state["flash"] = message
    st.rerun()


def show_flash():
    message = st.session_state.pop("flash", None)
    if message:
        st.success(message)


def visible_holdings() -> list:
    """Watchlist entries ticked in the sidebar."""
    hidden = st.session_state.get("watch_hidden", set())
    return [i for i in st.session_state.watchlist if i["symbol"] not in hidden]


def label_of(item: dict) -> str:
    """What the user typed (e.g. TDB902); falls back to the Yahoo symbol."""
    return item.get("label") or item["symbol"]


def parse_watchlist(text: str) -> list:
    """Watchlist entries from watchlist.json text; raises ValueError if it isn't one."""
    try:
        data = json.loads(text)
        items = [
            {
                "symbol": str(d["symbol"]).upper(),
                "label": str(d.get("label") or d["symbol"]).upper(),
                "type": d.get("type") if d.get("type") in ASSET_TYPES else "Stock",
            }
            for d in data
            if d.get("symbol")
        ]
    except (json.JSONDecodeError, TypeError, KeyError, AttributeError) as e:
        raise ValueError("Not a watchlist backup file.") from e
    return items


def load_watchlist() -> list:
    # On Streamlit Community Cloud this file is wiped whenever the app redeploys
    # (a new app.py pushed to GitHub) or wakes from sleep, unless watchlist.json
    # is committed to the GitHub repo next to app.py. Commit a backup to keep it.
    try:
        return parse_watchlist(WATCHLIST_FILE.read_text())
    except (OSError, ValueError):
        return []


def save_watchlist(items: list):
    WATCHLIST_FILE.write_text(json.dumps(items, indent=2))


def add_to_watchlist(raw_symbol: str, asset_type: str, display: str = ""):
    code = raw_symbol.strip().upper()
    shown = display.strip().upper() or code
    if not code:
        st.warning("Enter a ticker symbol or fund code.")
        return

    # Already listed: a new "Show as" code just relabels it.
    for item in st.session_state.watchlist:
        if code in (item["symbol"], label_of(item)):
            if display.strip() and shown != label_of(item):
                old = label_of(item)
                item["label"] = shown
                save_watchlist(st.session_state.watchlist)
                flash(f"{old} is now shown as {shown}.")
            else:
                st.info(f"{code} is already in your watchlist.")
            return
    if any(shown == label_of(item) for item in st.session_state.watchlist):
        st.info(f"Something is already shown as {shown}. Pick another 'Show as' code.")
        return

    # Try the code as a Yahoo symbol first, then fall back to Yahoo's search.
    symbol = code if fetch_holding(code, asset_type) is not None else None
    if symbol is None:
        # A TSX listing typed without its suffix (e.g. SHOP -> SHOP.TO), then search results.
        candidates = [] if "." in code else [f"{code}.TO"]
        candidates += search_symbols(code, asset_type)[:5]
        for candidate in candidates:
            if fetch_holding(candidate, asset_type) is not None:
                symbol = candidate
                break
    if symbol is None:
        st.error(
            f"Couldn't find price data for **{code}**. Check the symbol and the type "
            "(use `.TO` for TSX listings, e.g. `SHOP.TO`). For a Canadian mutual "
            "fund, search the fund name on finance.yahoo.com and enter the symbol "
            "it shows (it looks like `0P0000XXXX.TO`)."
        )
        return
    if any(item["symbol"] == symbol for item in st.session_state.watchlist):
        st.info(f"{code} is already in your watchlist (as {symbol}).")
        return

    st.session_state.watchlist.append({"symbol": symbol, "label": shown, "type": asset_type})
    save_watchlist(st.session_state.watchlist)
    flash(f"Added {shown}." + (f" (Yahoo symbol: {symbol})" if symbol != shown else ""))


def watchlist_controls():
    with st.form("add_holding", clear_on_submit=True):
        c1, c2, c3, c4 = st.columns([3, 2, 2, 1], vertical_alignment="bottom")
        symbol = c1.text_input(
            "Ticker symbol or fund code", placeholder="e.g. AAPL, SHOP.TO, TDB902, 0P000071W8.TO"
        )
        display = c2.text_input(
            "Show as (optional)", placeholder="e.g. TDB902",
            help="The code shown on the card and charts. Defaults to what you typed.",
        )
        asset_type = c3.selectbox("Type", ASSET_TYPES)
        submitted = c4.form_submit_button("Add", use_container_width=True)
    if submitted:
        add_to_watchlist(symbol, asset_type, display)

    labels = [label_of(item) for item in st.session_state.watchlist]
    if labels:
        c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
        to_remove = c1.multiselect("Remove from watchlist", options=labels)
        if c2.button("Remove", disabled=not to_remove, use_container_width=True):
            st.session_state.watchlist = [
                item for item in st.session_state.watchlist
                if label_of(item) not in to_remove
            ]
            save_watchlist(st.session_state.watchlist)
            st.rerun()

        edit_display_names()

    backup_restore()


def backup_restore():
    """Download the watchlist as watchlist.json, or load one back in.

    The hosted app forgets the list on every redeploy, so keep a backup and
    commit it to the GitHub repo next to app.py to make it the starting list.
    """
    with st.expander("Back up or restore watchlist"):
        st.caption(
            "The online app loses its saved list whenever it is updated or restarted. "
            "Download a backup after changes, and upload **watchlist.json** to your "
            "GitHub repo next to app.py so every update starts with your list."
        )
        if st.session_state.watchlist:
            st.download_button(
                "Download watchlist.json",
                json.dumps(st.session_state.watchlist, indent=2),
                file_name="watchlist.json",
                mime="application/json",
            )
        uploaded = st.file_uploader("Restore from a backup", type="json", key="watch_restore")
        if uploaded is not None and st.button("Replace my watchlist with this backup"):
            try:
                items = parse_watchlist(uploaded.getvalue().decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError):
                st.error("That file isn't a watchlist backup.")
                return
            if not items:
                st.error("That backup has no holdings in it.")
                return
            st.session_state.watchlist = items
            st.session_state.pop("watch_hidden", None)
            st.session_state.pop("hist_hidden", None)
            save_watchlist(items)
            flash(f"Restored {len(items)} holdings from the backup.")


def edit_display_names():
    """Set the code shown on a card, e.g. TDB902 for 0P000071W8.TO."""
    items = st.session_state.watchlist
    with st.form("rename_holding", clear_on_submit=True):
        st.markdown("**Display name** · cards show as “Yahoo symbol · display name”")
        c1, c2, c3 = st.columns([3, 2, 1], vertical_alignment="bottom")
        symbol = c1.selectbox(
            "Holding (Yahoo symbol)",
            [i["symbol"] for i in items],
            index=None,  # no default, so a name can't land on the wrong holding
            placeholder="Choose a holding",
        )
        new_name = c2.text_input("Display name", placeholder="e.g. TDB902 (blank = reset)")
        saved = c3.form_submit_button("Save", use_container_width=True)

    # Current names, so it's easy to see where each code is
    named = [f"{i['symbol']} → **{label_of(i)}**" for i in items if label_of(i) != i["symbol"]]
    if named:
        st.caption("Current display names: " + " · ".join(named))

    if not saved:
        return
    if not symbol:
        st.error("Choose the holding to rename first.")
        return
    new_label = new_name.strip().upper() or symbol  # blank resets to the Yahoo symbol

    # If another holding already uses this name, move the name here and reset that one
    moved_from = None
    for item in items:
        if item["symbol"] != symbol and label_of(item) == new_label:
            item["label"] = item["symbol"]
            moved_from = item["symbol"]
    for item in items:
        if item["symbol"] == symbol:
            item["label"] = new_label
    save_watchlist(items)
    flash(
        f"{symbol} is now shown as {new_label}."
        + (f" (Moved from {moved_from}, which is back to its Yahoo symbol.)" if moved_from else "")
    )


@st.fragment(run_every=REFRESH_SECONDS)
def watchlist_cards():
    if not st.session_state.watchlist:
        st.info("Your watchlist is empty. Add a stock or mutual fund above.")
        return
    items = visible_holdings()
    if not items:
        st.info("Select at least one holding in the sidebar.")
        return

    for start in range(0, len(items), 4):
        cols = st.columns(4)
        for col, item in zip(cols, items[start:start + 4]):
            symbol, kind = item["symbol"], item["type"]
            q = fetch_holding(symbol, kind)
            with col:
                name = fetch_name(symbol)
                # Yahoo sometimes "names" Canadian funds as "(0P000071W8.TO)"; treat that as no name
                if name.strip("()[] ").upper() == symbol.upper():
                    name = symbol
                shown = label_of(item)
                # Yahoo symbol first, then the user's code (e.g. "0P000071W8.TO · TDB902").
                # With no separate code, show Yahoo's name instead, unless it just repeats the ID.
                if shown.upper() not in (symbol.upper(), symbol.upper().split(".")[0]):
                    label = f"{symbol} · {shown}"
                elif name.upper() != symbol.upper():
                    label = f"{symbol} · {name}"
                else:
                    label = symbol
                tip = f"{name} ({symbol})" if name.upper() != symbol.upper() else symbol
                if q is None:
                    st.metric(label, "N/A", help=tip)
                    st.caption(f"{kind} · data unavailable")
                    continue
                st.metric(
                    label,
                    f"{q['price']:,.2f}",
                    f"{q['change']:+,.2f} ({q['pct']:+.2f}%)",
                    help=tip,
                )
                st.caption(kind + (" · last month" if kind == "Mutual fund" else " · today"))
                if isinstance(q["series"], pd.Series) and not q["series"].empty:
                    line_zoom(q["series"].to_frame("Price"), 100)
    st.caption(
        f"Last updated {dt.datetime.now():%Y-%m-%d %H:%M:%S} · refreshes every "
        f"{REFRESH_SECONDS}s · mutual fund NAVs update once a day after the close"
    )


def watchlist_page(ma_windows: list):
    # Same date heading as the indices tab: the trading day the prices belong to
    # (today on a trading day, the last session when the market is closed).
    dates = []
    for item in st.session_state.watchlist:
        q = fetch_holding(item["symbol"], item["type"])
        if q is not None and isinstance(q["series"], pd.Series) and not q["series"].empty:
            dates.append(q["series"].index.max().date())
    trade_date = max(dates) if dates else dt.date.today()
    st.subheader(f"{trade_date:%A}, {trade_date:%B} {trade_date.day}, {trade_date.year}")
    st.caption(
        "Stocks are compared with the previous close; mutual funds with the previous day's NAV."
    )
    show_flash()
    watchlist_controls()
    watchlist_cards()

    holdings = {label_of(item): item["symbol"] for item in visible_holdings()}
    if holdings:
        st.divider()
        history_section(
            list(holdings), ma_windows, symbols=holdings, key="watch", chooser=history_chooser
        )


# ---------- Watchlist history picker ----------
def _remember_history_choice():
    chosen = set(st.session_state.get("hist_sel") or [])
    st.session_state["hist_hidden"] = {
        i["symbol"] for i in visible_holdings() if label_of(i) not in chosen
    }


def _history_show_all(show: bool):
    st.session_state["hist_hidden"] = (
        set() if show else {i["symbol"] for i in visible_holdings()}
    )


def history_chooser() -> list:
    """Click holdings on/off to compare just a few in the history charts."""
    items = visible_holdings()
    labels = [label_of(i) for i in items]
    hidden = st.session_state.get("hist_hidden", set())
    # New holdings start switched on; ones you switched off stay off
    wanted = [label_of(i) for i in items if i["symbol"] not in hidden]
    if st.session_state.get("hist_sel") != wanted:
        st.session_state["hist_sel"] = wanted

    c1, c2, c3 = st.columns([8, 1, 1], vertical_alignment="center")
    with c1:
        if hasattr(st, "pills"):  # Streamlit 1.40+
            st.pills(
                "Show in charts", labels, selection_mode="multi", key="hist_sel",
                on_change=_remember_history_choice, label_visibility="collapsed",
            )
        else:
            st.multiselect(
                "Show in charts", labels, key="hist_sel",
                on_change=_remember_history_choice, label_visibility="collapsed",
            )
    c2.button("All", on_click=_history_show_all, args=(True,), use_container_width=True)
    c3.button("None", on_click=_history_show_all, args=(False,), use_container_width=True)
    chosen = set(st.session_state.get("hist_sel") or [])
    return [label for label in labels if label in chosen]


# ---------- Sidebar pickers ----------
def _remember_indices():
    st.session_state["_indices_keep"] = st.session_state["indices_sel"]


def indices_picker() -> list:
    # Streamlit forgets a widget's value while its page is hidden, so restore it
    if "indices_sel" not in st.session_state:
        st.session_state["indices_sel"] = st.session_state.get("_indices_keep", DEFAULT_SELECTION)
    return st.multiselect(
        "Indices", list(INDICES), key="indices_sel", on_change=_remember_indices
    )


def _remember_watch_selection():
    chosen = set(st.session_state["watch_sel"])
    st.session_state["watch_hidden"] = {
        i["symbol"] for i in st.session_state.watchlist if label_of(i) not in chosen
    }


def watchlist_picker():
    items = st.session_state.watchlist
    if not items:
        st.caption("Your watchlist is empty. Add holdings on this page.")
        return
    labels = [label_of(i) for i in items]
    # Everything not deliberately unticked is shown, so new holdings appear ticked
    wanted = [label_of(i) for i in visible_holdings()]
    if st.session_state.get("watch_sel") != wanted:
        st.session_state["watch_sel"] = wanted
    st.multiselect(
        "My watchlist", labels, key="watch_sel", on_change=_remember_watch_selection
    )


# ---------- Layout ----------
PAGES = ["Market Indices", "My Watchlist"]

# Theme and page are remembered in the page URL (?theme=dark&page=watchlist), so a refresh keeps them.
if "theme_mode" not in st.session_state:
    url_theme = str(st.query_params.get("theme", "dark")).lower()
    st.session_state["theme_mode"] = "Light" if url_theme == "light" else "Dark"
if "page" not in st.session_state:
    url_page = str(st.query_params.get("page", "")).lower()
    st.session_state["page"] = "My Watchlist" if url_page == "watchlist" else "Market Indices"
if "watchlist" not in st.session_state:
    st.session_state.watchlist = load_watchlist()

# st.session_state["page"] already holds the page picked below, so the title can match it
st.title("📈 My Watchlist" if st.session_state["page"] == "My Watchlist" else "📈 Major Market Indices")
page = st.radio("Page", PAGES, horizontal=True, key="page", label_visibility="collapsed")
st.query_params["page"] = "watchlist" if page == "My Watchlist" else "indices"

with st.sidebar:
    st.header("Settings")
    st.radio("Theme", ["Light", "Dark"], horizontal=True, key="theme_mode")
    st.query_params["theme"] = st.session_state["theme_mode"].lower()
    if page == "Market Indices":
        selected = indices_picker()
    else:
        watchlist_picker()
    ma_windows = st.multiselect(
        "Moving averages (days)", [20, 50, 100, 200], default=[50, 200]
    )

apply_theme()
st.divider()

if page == "Market Indices":
    selected = [n for n in INDICES if n in selected]  # keep the fixed order above
    if not selected:
        st.info("Select at least one index in the sidebar.")
    else:
        live_dashboard(tuple(selected))
        st.divider()
        market_movers()
        st.divider()
        history_section(selected, sorted(ma_windows))
else:
    watchlist_page(sorted(ma_windows))
