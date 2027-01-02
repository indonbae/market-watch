import datetime as dt
import html
import json
import re
import threading
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote_plus, urlparse

import altair as alt
import pandas as pd
import requests
import streamlit as st
import yfinance as yf
from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx

INDICES = {
    "S&P 500": "^GSPC",
    "Dow Jones": "^DJI",
    "NASDAQ Composite": "^IXIC",
    "Russell 2000": "^RUT",
    "NASDAQ 100": "^NDX",
    "S&P/TSX Composite": "^GSPTSE",
    "S&P/TSX Venture": "^SPCDNX",
    "S&P/TSX SmallCap": "^SPTSES",
    "VIX (Volatility)": "^VIX",
    "KOSPI": "^KS11",
    "KOSPI Large Cap": "KOSPI-2.KS",   # Yahoo: "KOSPI LargeSize Index"
    "KOSPI Mid Cap": "KOSPI-3.KS",     # Yahoo: "KOSPI MediumSize Index"
    "KOSPI Small Cap": "KOSPI-4.KS",   # Yahoo: "KOSPI SmallSize Index"
    "KOSDAQ": "^KQ11",
}
DEFAULT_SELECTION = [
    "S&P 500", "Dow Jones", "NASDAQ Composite", "Russell 2000"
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

# ---------- South Korean indices: their own colour scheme ----------
# Line/accent colours: magenta for KOSPI (kept clear of S&P/TSX Composite's red)
# and indigo for KOSDAQ, both outside the palette used for every other index.
KOREAN_COLORS = {
    "KOSPI": "#e040fb", "KOSDAQ": "#6b74e0",
    "KOSPI Large Cap": "#ff6ec7", "KOSPI Mid Cap": "#00b8d4", "KOSPI Small Cap": "#9ccc65",
}
KOREAN_INDICES = set(KOREAN_COLORS)
# Korean markets show gains in red and losses in blue (the reverse of North America).
# Set KOREAN_UP_IS_RED = False to use green/red like the other cards.
KOREAN_UP_IS_RED = True
KOREAN_UP, KOREAN_DOWN = ("#e0313f", "#2f6fdb") if KOREAN_UP_IS_RED else ("#16a34a", "#e5484d")
# Moving-average lines (drawn dashed so they never pass for a price line)
KOREAN_MA_COLORS = ["#f2c94c", "#9aa5b1", "#7fd1b9", "#c9a7f0"]
# A fixed colour for each of the other indices. S&P/TSX Composite gets Canadian red
# so it can't be mistaken for NASDAQ 100's green.
OTHER_INDEX_COLORS = {
    "Dow Jones": "#4c9be8",          # blue
    "NASDAQ Composite": "#f5a623",   # orange
    "NASDAQ 100": "#50c878",         # green
    "S&P 500": "#9b59b6",            # purple
    "S&P/TSX Composite": "#ff3b30",  # Canadian red
    "S&P/TSX Venture": "#a1887f",    # brown
    "S&P/TSX SmallCap": "#b71c1c",   # dark red, next to the Composite's Canadian red
    "Russell 2000": "#f1c40f",       # yellow
    "VIX (Volatility)": "#95a5a6",   # grey
}


def is_korean(name: str) -> bool:
    return name in KOREAN_INDICES


def index_color(name: str) -> str:
    """A fixed colour per index, so each one looks the same in every chart."""
    if is_korean(name):
        return KOREAN_COLORS[name]
    return OTHER_INDEX_COLORS.get(name, SERIES_COLORS[0])

PERIOD_MONTHS = {"1M": 1, "3M": 3, "6M": 6, "TTM (1Y)": 12, "3Y": 36, "5Y": 60}
PERIOD_OPTIONS = ["1M", "3M", "6M", "YTD", "TTM (1Y)", "3Y", "5Y", "Custom"]

WATCHLIST_FILE = Path(__file__).with_name("watchlist.json")
ASSET_TYPES = ["Stock", "ETF", "Mutual fund"]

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


def line_zoom(df: pd.DataFrame, height: int, color_map: dict = None, prev_close: float = None):
    """Line chart whose y-axis fits the data instead of starting at zero.

    `color_map` (series name -> colour) pins colours; otherwise SERIES_COLORS is used.
    `prev_close`, if given, adds a dashed line at the previous close. The y-axis always
    includes it, so the chart agrees with the daily change shown on the card.
    """
    p = current_palette()
    data = df.copy()
    data.index.name = "Date"
    data = (
        data.reset_index()
        .melt("Date", var_name="Series", value_name="Value")
        .dropna()
    )
    multi = data["Series"].nunique() > 1
    if color_map:
        names = [c for c in df.columns if c in color_map]
        color_scale = alt.Scale(domain=names, range=[color_map[c] for c in names])
    else:
        color_scale = alt.Scale(range=SERIES_COLORS)
    chart = (
        alt.Chart(data)
        .mark_line()
        .encode(
            x=alt.X("Date:T", title=None),
            y=alt.Y("Value:Q", title=None, scale=alt.Scale(zero=False)),
            color=alt.Color(
                "Series:N",
                title=None,
                scale=color_scale,
                legend=alt.Legend(orient="bottom") if multi else None,
            ),
            # Moving averages are dashed so they never look like a price line
            strokeDash=alt.condition(
                "indexof(datum.Series, 'MA') >= 0", alt.value([5, 3]), alt.value([1, 0])
            ),
            tooltip=["Date:T", "Series:N", alt.Tooltip("Value:Q", format=",.2f")],
        )
    )
    if prev_close is not None and pd.notna(prev_close):
        rule = (
            alt.Chart(pd.DataFrame({"Value": [float(prev_close)]}))
            .mark_rule(color=p["muted"], strokeDash=[4, 4], strokeWidth=1.5)
            .encode(
                y=alt.Y("Value:Q", title=None, scale=alt.Scale(zero=False)),
                tooltip=[alt.Tooltip("Value:Q", title="Previous close", format=",.4~f")],
            )
        )
        chart = rule + chart
    chart = (
        chart.properties(height=height)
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
def yahoo_quote(symbol: str) -> dict:
    """Price and daily change the way Yahoo Finance's own pages show them.

    yfinance's fast_info["previous_close"] is NOT the official close: it is the last
    1-hour bar of the previous day, pre/post-market included, so the change could be
    off by tens of points (e.g. Dow -1.04 here vs. -62.79 on Yahoo). Its last_price
    comes from the daily bar, which can lag an index's final close. Yahoo's pages use
    the regular-market price and the official previous close, which the 1-day chart's
    metadata carries, so read them from there.
    """
    ticker = yf.Ticker(symbol)
    intraday = ticker.history(period="1d", interval="5m")["Close"]

    # 1st choice: Yahoo's quote service, the source of the price, change and % on
    # Yahoo's own pages. The chart data can lag; for the Dow it kept a price from
    # before the close (50,735.17 vs. the real 50,676.01).
    try:
        info = ticker.info or {}
    except Exception:
        info = {}
    q_price = info.get("regularMarketPrice")
    q_prev = info.get("regularMarketPreviousClose") or info.get("previousClose")
    if q_price is not None and q_prev:
        q_price, q_prev = float(q_price), float(q_prev)
        change = info.get("regularMarketChange")
        pct = info.get("regularMarketChangePercent")
        return {
            "price": q_price,
            "change": float(change) if change is not None else q_price - q_prev,
            "pct": float(pct) if pct is not None else (q_price - q_prev) / q_prev * 100,
            "series": intraday,
        }

    # 2nd choice: the 1-day chart's metadata
    try:
        meta = ticker.history_metadata or {}
    except Exception:
        meta = {}
    price = meta.get("regularMarketPrice")
    prev = meta.get("previousClose") or meta.get("chartPreviousClose")
    if price is None or prev is None:
        # Fallback: the official close from daily bars, never the hourly previous_close
        info = ticker.fast_info
        if price is None:
            price = info["last_price"]
        if prev is None:
            prev = info["regular_market_previous_close"]
    price, prev = float(price), float(prev)
    return {
        "price": price,
        "change": price - prev,
        "pct": (price - prev) / prev * 100,
        "series": intraday,
    }


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_quotes(names: tuple):
    results = {}
    for name in names:
        try:
            results[name] = yahoo_quote(INDICES[name])
        except Exception:
            results[name] = None
    return results, dt.datetime.now()


def _session_date(q):
    """Trading date of a quote's intraday series (in the exchange's own time zone)."""
    if q is not None and isinstance(q["series"], pd.Series) and not q["series"].empty:
        return q["series"].index.max().date()
    return None


UP_COLOR, DOWN_COLOR = "#16a34a", "#e5484d"  # green / red, as in the movers tables


def change_html(change: float, pct: float, decimals: int = 2, inverse: bool = False,
                up: str = UP_COLOR, down: str = DOWN_COLOR) -> str:
    """Change vs. the previous day, e.g. '▼ -39.86 (-0.75%)', coloured.

    The arrow always follows the number; `inverse` swaps the colours for cases where
    a rise is bad news (VIX) or a rise means the Canadian dollar weakened.
    """
    if change > 0:
        arrow, colour = "▲", (down if inverse else up)
    elif change < 0:
        arrow, colour = "▼", (up if inverse else down)
    else:
        arrow, colour = "", current_palette()["muted"]
    return (
        f"<div style='font-size:0.9rem;color:{colour}'>{arrow} "
        f"{change:+,.{decimals}f} ({pct:+.2f}%)</div>"
    )


def quote_card(label: str, price: float, change: float, pct: float, decimals: int = 2,
               inverse: bool = False, tip: str = ""):
    """Name, price and the change line, laid out like the KOSPI card (without its tint)."""
    p = current_palette()
    title = f" title='{html.escape(tip, quote=True)}'" if tip else ""
    st.markdown(
        f"<div style='padding:6px 0;margin-bottom:4px'>"
        f"<div style='font-size:0.875rem;color:{p['text']};white-space:nowrap;overflow:hidden;"
        f"text-overflow:ellipsis'{title}>{html.escape(label)}</div>"
        f"<div style='font-size:2.1rem;line-height:1.25;color:{p['text']}'>"
        f"{price:,.{decimals}f}</div>"
        f"{change_html(change, pct, decimals, inverse)}</div>",
        unsafe_allow_html=True,
    )


def accent_card(name: str, q: dict, accent: str, badge: str, currency: str, place: str,
                up: str = UP_COLOR, down: str = DOWN_COLOR):
    """Index card with a tinted panel, accent bar, exchange badge and session line."""
    p = current_palette()
    session = _session_date(q)
    session_txt = f" · {place} session {session:%a %b} {session.day}" if session else ""
    st.markdown(
        f"<div style='border-left:4px solid {accent};background:{accent}1f;"
        f"border-radius:6px;padding:6px 12px;margin-bottom:4px'>"
        f"<div style='font-size:0.875rem;color:{p['text']};white-space:nowrap;overflow:hidden;"
        f"text-overflow:ellipsis'>{html.escape(name)} "
        f"<span style='background:{accent};color:#fff;font-size:0.65rem;font-weight:600;"
        f"padding:1px 6px;border-radius:8px;vertical-align:middle'>{html.escape(badge)}</span></div>"
        f"<div style='font-size:2.1rem;line-height:1.25;color:{p['text']}'>{q['price']:,.2f}</div>"
        + change_html(q["change"], q["pct"], up=up, down=down)
        + f"<div style='font-size:0.75rem;color:{p['muted']};white-space:nowrap'>"
        f"{currency}{session_txt}</div></div>",
        unsafe_allow_html=True,
    )


def korean_card(name: str, q: dict):
    """Index card in the Korean colour scheme: tinted panel, accent bar, red-up / blue-down."""
    accent_card(name, q, KOREAN_COLORS[name], "KRX", "KRW", "Seoul",
                up=KOREAN_UP, down=KOREAN_DOWN)


@st.fragment(run_every=REFRESH_SECONDS)
def live_dashboard(names: tuple):
    quotes, fetched_at = fetch_quotes(names)

    # Show the trading day the quotes belong to (the last session if the market is closed).
    # Seoul is a day ahead of North America, so Korean sessions don't set the heading
    # unless they're the only indices picked; their cards show their own date.
    dates = [d for n, q in quotes.items() if not is_korean(n) and (d := _session_date(q))]
    if not dates:
        dates = [d for q in quotes.values() if (d := _session_date(q))]
    trade_date = max(dates) if dates else dt.date.today()
    st.subheader(f"{trade_date:%A}, {trade_date:%B} {trade_date.day}, {trade_date.year}")
    note = "Daily change is measured against the previous close (dashed line)."
    if any(is_korean(n) for n in names):
        note += (
            " Korean indices (KOSPI, KOSDAQ) use the Korean colour scheme"
            + (": red = up, blue = down." if KOREAN_UP_IS_RED else ".")
            + " They trade 9:00–15:30 Seoul time."
        )
    st.caption(note)

    items = list(quotes.items())
    for start in range(0, len(items), 4):
        cols = st.columns(4)
        for col, (name, q) in zip(cols, items[start:start + 4]):
            with col:
                if q is None:
                    st.metric(name, "N/A")
                    st.caption("Data unavailable")
                    continue
                if is_korean(name):
                    korean_card(name, q)
                    if isinstance(q["series"], pd.Series) and not q["series"].empty:
                        line_zoom(q["series"].to_frame("Price"), 100,
                                  color_map={"Price": KOREAN_COLORS[name]},
                                  prev_close=q["price"] - q["change"])
                    continue
                # A rising VIX means rising fear, so flip the colours
                quote_card(name, q["price"], q["change"], q["pct"], inverse="VIX" in name)
                if isinstance(q["series"], pd.Series) and not q["series"].empty:
                    # Same colour as this index in the Historical Performance charts
                    line_zoom(q["series"].to_frame("Price"), 100,
                              color_map={"Price": index_color(name)},
                              prev_close=q["price"] - q["change"])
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
    selected: list, ma_windows: list, symbols: dict = None, key: str = "idx", chooser=None,
    transform=None, levels_title: str = "Index levels", colors: dict = None,
):
    """Historical performance for `selected` names.

    `symbols` maps display name -> Yahoo symbol (defaults to INDICES); `key`
    keeps the widgets separate when the section appears on more than one page.
    `chooser`, if given, draws a picker under the heading and returns the names to show.
    `transform`, if given, reshapes the fetched history (e.g. flips exchange rates).
    `colors`, if given, pins a colour to each name (used on the currency page).
    """
    is_index_page = symbols is None
    symbols = symbols if symbols is not None else INDICES
    if is_index_page and colors is None:
        # Each index keeps its fixed colour in every chart, matching its live card
        colors = {n: index_color(n) for n in INDICES}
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
    if transform is not None:
        full = transform(full)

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
        st.warning("No data for this selection in this date range.")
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
    # On the indices page each index keeps a fixed colour; Korean ones use their own scheme
    line_zoom(
        rebased, 350,
        color_map=(
            {n: index_color(n) for n in rebased.columns} if is_index_page
            else {n: colors[n] for n in rebased.columns if n in colors} if colors
            else None
        ),
    )

    # Individual charts with optional moving averages
    st.markdown(f"**{levels_title}**" + (" with moving averages" if ma_windows else ""))
    left, right = st.columns(2)
    for i, name in enumerate(view.columns):
        full_series = full[name].dropna()
        chart = pd.DataFrame({"Price": full_series})
        for w in ma_windows:
            # Computed on the full history so the line is valid from day one
            chart[f"{w}-day MA"] = full_series.rolling(w).mean()
        chart = chart.loc[start:end]
        with (left if i % 2 == 0 else right):
            if is_index_page and is_korean(name):
                accent = KOREAN_COLORS[name]
                st.markdown(
                    f"<span style='font-size:0.875rem;color:{accent};font-weight:600'>"
                    f"{html.escape(name)}</span> "
                    f"<span style='background:{accent};color:#fff;font-size:0.65rem;"
                    f"padding:1px 6px;border-radius:8px'>KRX</span>",
                    unsafe_allow_html=True,
                )
                ma_cols = [c for c in chart.columns if c != "Price"]
                # A name of its own, so the `colors` argument isn't overwritten for later charts
                korean_colors = {"Price": accent}
                korean_colors.update({c: KOREAN_MA_COLORS[j % len(KOREAN_MA_COLORS)]
                                      for j, c in enumerate(ma_cols)})
                line_zoom(chart, 240, color_map=korean_colors)
            elif colors and name in colors:
                # Price line in the series' own colour, moving averages in neutral tones
                st.caption(name)
                line_colors = {"Price": colors[name]}
                line_colors.update({c: KOREAN_MA_COLORS[j % len(KOREAN_MA_COLORS)]
                                    for j, c in enumerate(c for c in chart.columns if c != "Price")})
                line_zoom(chart, 240, color_map=line_colors)
            else:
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


def _daily_change_rows(universe: dict):
    """Price, change vs. the previous close and volume per symbol (from daily bars).

    `universe` maps symbol -> display name. Returns None on failure.
    """
    try:
        data = yf.download(
            list(universe), period="5d", interval="1d",
            auto_adjust=False, progress=False, threads=True,
        )
        close, volume = data["Close"], data["Volume"]
    except Exception as e:
        print(f"Daily prices for {list(universe)[:3]}... failed: {e!r}")
        return None
    rows = []
    for sym, name in universe.items():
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
    return rows or None


@st.cache_data(ttl=REFRESH_SECONDS)
def _etf_universe_movers(view: str):
    """Rank ETF_UNIVERSE by today's volume or % change; None on failure."""
    rows = _daily_change_rows(ETF_UNIVERSE)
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


def movers_table(title: str, rows, up: str = UP_COLOR, down: str = DOWN_COLOR,
                 decimals: int = 2):
    """Small HTML table so it follows the Light/Dark palette.

    `up`/`down` set the gain/loss colours (Korean stocks use red-up / blue-down);
    `decimals` sets the price precision (won prices need none).
    """
    p = current_palette()
    st.markdown(f"**{title}**")
    if rows is None:
        st.caption("Data unavailable right now.")
        return
    if not rows:
        st.caption("Nothing matches this screen yet today.")
        return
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
            f"<td style='{cell}'>{r['price']:,.{decimals}f}</td>"
            f"<td style='{cell}color:{colour}'>{r['change']:+,.{decimals}f}</td>"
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


# ---------- Watchlist (user-added stocks, ETFs and mutual funds) ----------
def _stock_quote(symbol: str) -> dict:
    """Live price vs. the official previous close, plus today's 5-minute series."""
    return yahoo_quote(symbol)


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
    """Quote one watchlist entry; None if the symbol can't be priced.

    ETFs trade all day like stocks, so they get the same live quote and intraday chart.
    """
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


SEARCH_TYPES = {"Mutual fund": {"MUTUALFUND"}, "Stock": {"EQUITY"}, "ETF": {"ETF"}}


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
            "(use `.TO` for TSX listings, e.g. `SHOP.TO` or the ETF `XIU.TO`). For a Canadian mutual "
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
            "Ticker symbol or fund code", placeholder="e.g. AAPL, SPY, XIU.TO, TDB902, 0P000071W8.TO"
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


def holding_name(symbol: str) -> str:
    """Yahoo's name for a symbol, or the symbol itself if it has none."""
    name = fetch_name(symbol)
    # Yahoo sometimes "names" Canadian funds as "(0P000071W8.TO)"; treat that as no name
    return symbol if name.strip("()[] ").upper() == symbol.upper() else name


def holding_label(item: dict) -> tuple:
    """(card title, hover text) for a watchlist entry."""
    symbol = item["symbol"]
    name = holding_name(symbol)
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
    return label, tip


@st.fragment(run_every=REFRESH_SECONDS)
def watchlist_cards():
    if not st.session_state.watchlist:
        st.info("Your watchlist is empty. Add a stock, ETF or mutual fund above.")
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
                label, tip = holding_label(item)
                if q is None:
                    st.metric(label, "N/A", help=tip)
                    st.caption(f"{kind} · data unavailable")
                    continue
                quote_card(label, q["price"], q["change"], q["pct"], tip=tip)
                st.caption(kind + (" · last month" if kind == "Mutual fund" else " · today"))
                if isinstance(q["series"], pd.Series) and not q["series"].empty:
                    # Fund charts cover a month, so yesterday's NAV isn't a useful reference there
                    line_zoom(
                        q["series"].to_frame("Price"), 100,
                        prev_close=None if kind == "Mutual fund" else q["price"] - q["change"],
                    )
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
        "Stocks and ETFs are compared with the previous close (dashed line); mutual funds with the "
        "previous day's NAV."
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


# ---------- Market news ----------
NEWS_REFRESH_SECONDS = 300
NEWS_MAX_AGE_DAYS = 7
NEWS_SHOW = 40
BREAKING_MINUTES = 60  # headlines newer than this get a "NEW" tag
# Where each topic's headlines come from: Yahoo news for these symbols, plus Yahoo news search.
NEWS_TOPICS = {
    "US": {"tickers": ["^GSPC", "^DJI", "^IXIC", "SPY"], "queries": ["US stock market"]},
    "Canada": {"tickers": ["^GSPTSE", "XIU.TO"], "queries": ["TSX stocks", "Canadian stocks"]},
    "Korea": {"tickers": ["^KS11", "^KQ11", "EWY"], "queries": ["KOSPI", "KOSDAQ"]},
    "AT&T": {"tickers": ["T"], "queries": ["AT&T stock"]},
    "Cboe": {"tickers": ["CBOE"], "queries": ["Cboe Global Markets"]},
}
NEWS_TOPIC_COLORS = {
    "US": "#4c9be8", "Canada": "#e67e22", "Korea": KOREAN_COLORS["KOSPI"],
    "AT&T": "#1abc9c", "Cboe": "#9b59b6",
}
NEWS_STOCKS = {"AT&T": "T", "Cboe": "CBOE"}  # topics that are also a stock with a price
NEWS_HOLDING_COLOR = "#64748b"  # tag colour for watchlist holdings
# Single holdings, funds above all, make the news less often than whole markets
NEWS_HOLDING_MAX_AGE_DAYS = 30
NEWS_ALL = "All"
# Exact phrases each fixed topic is searched for on Google News, and the country edition
NEWS_GOOGLE = {
    "US": (["Wall Street", "U.S. stocks", "S&P 500"], "US"),
    "Canada": (["TSX", "Canadian stocks"], "CA"),
    "Korea": (["KOSPI", "KOSDAQ"], "US"),
    "AT&T": (["AT&T"], "US"),
    "Cboe": (["Cboe"], "US"),
}
GOOGLE_MAX_STORIES = 20  # per search, most relevant first


def _news_time(value):
    """Publish time as a UTC Timestamp from Yahoo's ISO string or epoch seconds."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):
            return pd.Timestamp(value, unit="s", tz="UTC")
        ts = pd.Timestamp(value)
        return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    except (ValueError, TypeError):
        return None


def _parse_news(raw: dict):
    """One headline from either of Yahoo's news formats; None if it's unusable."""
    if not isinstance(raw, dict):
        return None
    c = raw.get("content") if isinstance(raw.get("content"), dict) else raw
    title = (c.get("title") or "").strip()
    link = (
        (c.get("canonicalUrl") or {}).get("url")
        or (c.get("clickThroughUrl") or {}).get("url")
        or c.get("link") or raw.get("link") or ""
    )
    if not title or not link.startswith(("http://", "https://")):
        return None
    summary = re.sub(r"<[^>]+>", " ", c.get("summary") or c.get("description") or "")
    summary = " ".join(summary.split())
    return {
        "title": title,
        "link": link,
        "publisher": (c.get("provider") or {}).get("displayName") or c.get("publisher") or "",
        "summary": summary,
        "time": _news_time(c.get("pubDate") or c.get("displayTime") or c.get("providerPublishTime")),
    }


@st.cache_data(ttl=NEWS_REFRESH_SECONDS, show_spinner=False)
def fetch_news(tickers: tuple, queries: tuple, max_age_days: int) -> list:
    """Recent headlines for some symbols and searches, newest first (empty if none)."""
    raw = []
    for symbol in tickers:
        try:
            raw += yf.Ticker(symbol).get_news(count=20) or []
        except Exception as e:
            print(f"News for {symbol} failed: {e!r}")
    for query in queries:
        try:
            raw += yf.Search(query, max_results=0, news_count=15).news or []
        except Exception as e:
            print(f"News search '{query}' failed: {e!r}")

    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=max_age_days)
    items, seen = [], set()
    for r in raw:
        item = _parse_news(r)
        if item is None:
            continue
        key = item["title"].lower()
        if key in seen or item["link"] in seen:
            continue
        if item["time"] is not None and item["time"] < cutoff:
            continue
        seen.update({key, item["link"]})
        items.append(item)
    items.sort(key=lambda i: i["time"] or pd.Timestamp(0, tz="UTC"), reverse=True)
    return items


# ---------- Mutual fund news from fund company and investing sites ----------
# Yahoo has little on Canadian funds, so their news also comes from these sites, through
# Google News' RSS feed: the sites have no fund feeds and tend to block scripts.
# SEDAR+ holds filings rather than news and can't be searched this way, so it gets a link.
FUND_NEWS_SITES = ["td.com", "morningstar.ca", "global.morningstar.com", "theglobeandmail.com"]
FUND_NEWS_MAX_AGE_DAYS = 90
# (start of the fund's name, start of its fund code, what to search for). Stories naming a
# single fund are rare, so news about the company that runs it is included too.
FUND_COMPANIES = [
    ("TD", "TDB", ["TD Asset Management", "TD Mutual Funds"]),
    ("RBC", "RBF", ["RBC Global Asset Management"]),
    ("PH&N", "PHN", ["RBC Global Asset Management"]),
    ("BMO", "BMO", ["BMO Global Asset Management", "BMO Mutual Funds"]),
    ("CIBC", "CIB", ["CIBC Asset Management"]),
    ("Scotia", "BNS", ["Scotia Global Asset Management", "ScotiaFunds"]),
    ("Dynamic", "DYN", ["Dynamic Funds"]),
    ("Fidelity", "FID", ["Fidelity Investments Canada", "Fidelity Canada"]),
    ("Mackenzie", "MFC", ["Mackenzie Investments"]),
    ("CI", "CIG", ["CI Global Asset Management"]),
    ("AGF", "AGF", ["AGF Investments"]),
    ("Mawer", "MAW", ["Mawer Investment Management"]),
]
# US funds use their own company's website. To add a company: start of the fund's name,
# tickers to match if Yahoo has no name, website, phrase for the company's general news.
US_FUND_COMPANIES = [
    ("Fidelity", ["FBALX"], "fidelity.com", "Fidelity"),
    ("Janus", ["JANBX"], "janushenderson.com", "Janus Henderson"),
]


def us_fund_company(item: dict):
    """The US_FUND_COMPANIES entry for a US fund, or None."""
    if item["symbol"].endswith(".TO"):
        return None
    name = holding_name(item["symbol"])
    for entry in US_FUND_COMPANIES:
        if item["symbol"] in entry[1] or re.match(rf"{entry[0]}\b", name, re.I):
            return entry
    return None


def has_fund_sites(item) -> bool:
    """Whether a pick is a mutual fund whose news also comes from fund sites."""
    return bool(item) and item["type"] == "Mutual fund" and (
        item["symbol"].endswith(".TO") or us_fund_company(item) is not None
    )


def fund_search_terms(item: dict) -> tuple:
    """(phrases naming the fund itself, phrases naming the company that runs it)."""
    name, code = holding_name(item["symbol"]), label_of(item)
    terms = []
    if name != item["symbol"]:
        # "TD Balanced Growth Fund - I" -> "TD Balanced Growth Fund": stories skip the series
        terms.append(re.split(r"\s+[-–]\s+|\s+(?:Series|Ser|Class)\b|\s*\(", name)[0].strip())
        # US names end in a share class: "Janus Henderson Balanced T"
        terms[0] = re.sub(r"\s+[A-Z]\d?$", "", terms[0])
    if not code.startswith("0P") and code not in terms:
        terms.append(code)
    us = us_fund_company(item)
    if us:
        if item["symbol"] not in terms:
            terms.append(item["symbol"])
        return terms, [us[3]]
    for start, prefix, phrases in FUND_COMPANIES:
        if re.match(rf"{re.escape(start)}\b", name, re.I) or re.match(rf"{prefix}\d", code):
            return terms, phrases
    return terms, []


@st.cache_data(ttl=15 * 60, show_spinner=False)
def fetch_google_news(phrases: tuple, sites: tuple = (), country: str = "US",
                      days: int = FUND_NEWS_MAX_AGE_DAYS, extra: str = "") -> list:
    """Google News headlines containing any of the exact phrases (empty if none).

    `sites` limits the search to those websites; `extra` adds words to narrow it.
    """
    query = (
        "(" + " OR ".join(f'"{p}"' for p in phrases) + ")"
        + (f" {extra}" if extra else "")
        + (" (" + " OR ".join(f"site:{site}" for site in sites) + ")" if sites else "")
        + f" when:{days}d"
    )
    try:
        resp = requests.get(
            "https://news.google.com/rss/search",
            params={"q": query, "hl": f"en-{country}", "gl": country, "ceid": f"{country}:en"},
            headers={"User-Agent": "Mozilla/5.0"}, timeout=10,
        )
        resp.raise_for_status()
        entries = ET.fromstring(resp.content).findall(".//item")
    except (requests.RequestException, ET.ParseError) as e:
        print(f"Google News for {phrases} failed: {e!r}")
        return []
    cutoff = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=days)
    domains = {".".join(site.split(".")[-2:]) for site in sites}
    items = []
    for entry in entries:
        source = entry.find("source")
        publisher = (source.text or "").strip() if source is not None else ""
        host = urlparse(source.get("url") or "").hostname if source is not None else None
        if domains and host and not any(host == d or host.endswith("." + d) for d in domains):
            continue
        title = (entry.findtext("title") or "").strip()
        if publisher:
            title = title.removesuffix(f" - {publisher}")  # Google adds the site to the title
        item = _parse_news({
            "title": title, "link": (entry.findtext("link") or "").strip(),
            "publisher": publisher, "pubDate": entry.findtext("pubDate"),
        })
        if item and (item["time"] is None or item["time"] >= cutoff):
            items.append(item)
        if len(items) >= GOOGLE_MAX_STORIES:
            break
    return items


def fetch_topic_news(topic: str) -> list:
    """Recent headlines for one of NEWS_TOPICS, from Yahoo Finance and Google News."""
    src = NEWS_TOPICS[topic]
    phrases, country = NEWS_GOOGLE[topic]
    # Company names alone bring up product news, so ask for share-price stories
    extra = "(stock OR shares)" if topic in NEWS_STOCKS else ""
    stories = fetch_news(tuple(src["tickers"]), tuple(src["queries"]), NEWS_MAX_AGE_DAYS)
    stories = stories + fetch_google_news(
        tuple(phrases), country=country, days=NEWS_MAX_AGE_DAYS, extra=extra
    )
    return merge_stories(stories)


def merge_stories(stories: list) -> list:
    """Newest first, without repeated headlines."""
    unique = {}
    for it in stories:
        unique.setdefault(it["title"].lower(), it)
    return sorted(
        unique.values(), key=lambda i: i["time"] or pd.Timestamp(0, tz="UTC"), reverse=True
    )


def google_terms(item: dict) -> tuple:
    """(exact phrases, narrowing words) for a Google search about a watchlist holding."""
    symbol, kind = item["symbol"], item["type"]
    if kind == "Mutual fund":
        return fund_search_terms(item)[0], ""
    name, ticker = holding_name(symbol), symbol.split(".")[0]
    # "Apple Inc." -> "Apple": headlines rarely use the legal name
    short = re.sub(
        r",?\s+(?:Inc|Incorporated|Corp|Corporation|Company|Co|Ltd|Limited|plc)\.?$", "",
        name, flags=re.I,
    )
    terms = [short] if name != symbol else []
    # Tickers as short as "T" match anything, so they're only used when there's no name
    if kind == "ETF" and len(ticker) >= 3 or not terms:
        terms.append(ticker)
    return terms, "ETF" if kind == "ETF" else "(stock OR shares)"


def lookup_links(items: list):
    """Links that look each holding up on Google and, for funds, on the fund sites."""
    p = current_palette()
    rows = ""
    for item in items:
        terms, extra = google_terms(item)
        if not terms:
            continue
        search = " OR ".join(f'"{t}"' for t in terms)
        sites = []
        if has_fund_sites(item):
            company, us = fund_search_terms(item)[1], us_fund_company(item)
            if us:
                sites = [(us[3], us[2])]
            else:
                sites = [("Morningstar", "morningstar.ca"),
                         ("Globe and Mail", "theglobeandmail.com/investing")]
                if not company or company[0].startswith("TD "):
                    sites.insert(0, ("TD", "td.com"))
        google = "https://www.google.com/search?q="
        links = [("Google", google + quote_plus(f"({search}) {extra}".strip()))]
        links += [(n, google + quote_plus(f"({search}) site:{d}")) for n, d in sites]
        if sites and item["symbol"].endswith(".TO"):
            links.append(("SEDAR+ filings", "https://www.sedarplus.ca/"))
        rows += (
            f"<div style='font-size:0.85rem;color:{p['muted']};padding:2px 0'>"
            f"<b>{html.escape(label_of(item))}</b> · look up on "
            + " · ".join(
                f"<a href='{html.escape(u, quote=True)}' target='_blank' rel='noopener'>{n}</a>"
                for n, u in links
            )
            + "</div>"
        )
    if rows:
        st.markdown(rows, unsafe_allow_html=True)


def _ago(ts) -> str:
    if ts is None:
        return ""
    mins = int((pd.Timestamp.now(tz="UTC") - ts).total_seconds() // 60)
    if mins < 1:
        return "just now"
    if mins < 60:
        return f"{mins} min ago"
    if mins < 24 * 60:
        return f"{mins // 60} h ago"
    return f"{mins // (24 * 60)} d ago"


def news_list(items: list):
    p = current_palette()
    now = pd.Timestamp.now(tz="UTC")
    rows = ""
    for it in items:
        chips = "".join(
            f"<span style='background:{NEWS_TOPIC_COLORS.get(t, NEWS_HOLDING_COLOR)};color:#fff;font-size:0.65rem;"
            f"font-weight:600;padding:1px 7px;border-radius:8px;margin-right:4px'>"
            f"{html.escape(t)}</span>"
            for t in it["topics"]
        )
        is_new = it["time"] is not None and now - it["time"] <= pd.Timedelta(minutes=BREAKING_MINUTES)
        new = (
            "<span style='background:#e0313f;color:#fff;font-size:0.65rem;font-weight:700;"
            "padding:1px 6px;border-radius:4px;margin-left:6px;vertical-align:middle'>NEW</span>"
            if is_new else ""
        )
        when = _ago(it["time"])
        stamp = f"{it['time']:%Y-%m-%d %H:%M} UTC" if it["time"] is not None else ""
        meta = " · ".join(x for x in (html.escape(it["publisher"]), when) if x)
        summary = it["summary"]
        if len(summary) > 240:
            summary = summary[:240].rsplit(" ", 1)[0] + "…"
        rows += (
            f"<div style='padding:10px 0;border-bottom:1px solid {p['grid']}'>"
            f"<a href='{html.escape(it['link'], quote=True)}' target='_blank' rel='noopener' "
            f"style='color:{p['text']};font-weight:600;font-size:1rem;text-decoration:none'>"
            f"{html.escape(it['title'])}</a>{new}"
            f"<div style='font-size:0.78rem;color:{p['muted']};margin-top:3px' title='{stamp}'>"
            f"{chips}{meta}</div>"
            + (f"<div style='font-size:0.85rem;color:{p['muted']};margin-top:3px'>"
               f"{html.escape(summary)}</div>" if summary else "")
            + "</div>"
        )
    st.markdown(rows, unsafe_allow_html=True)


def news_choices() -> dict:
    """What the news can be filtered by: the fixed topics, then every watchlist holding.

    Maps an id (topic name or Yahoo symbol) to {"name", "item"}; `item` is the holding to
    price, or None for a whole market.
    """
    choices = {}
    for topic in NEWS_TOPICS:
        symbol = NEWS_STOCKS.get(topic)
        choices[topic] = {
            "name": topic, "item": {"symbol": symbol, "type": "Stock"} if symbol else None,
        }
    for item in st.session_state.watchlist:
        symbol = item["symbol"]
        if symbol in NEWS_STOCKS.values():
            continue  # already offered as AT&T or Cboe
        name = label_of(item)
        if name == symbol and symbol.startswith("0P"):
            name = holding_name(symbol)  # a fund's name says more than Yahoo's 0P... ID
        choices[symbol] = {"name": name, "item": item}
    return choices


def _remember_news_picks():
    """Keep "All" and single picks from being on together; nothing picked means All."""
    before = st.session_state.get("_news_keep", [NEWS_ALL])
    now = list(st.session_state.get("news_sel") or [])
    if not now or (NEWS_ALL in now and NEWS_ALL not in before):
        now = [NEWS_ALL]
    elif len(now) > 1:
        now = [c for c in now if c != NEWS_ALL]
    st.session_state["_news_keep"] = now


def news_picker(choices: dict) -> list:
    """Buttons for All, the markets and every watchlist holding; returns the ids picked."""
    ids = [NEWS_ALL] + list(choices)
    kept = st.session_state.get("_news_keep", [NEWS_ALL])
    wanted = [c for c in ids if c in kept] or [NEWS_ALL]  # drops holdings since removed
    st.session_state["_news_keep"] = wanted
    if st.session_state.get("news_sel") != wanted:
        st.session_state["news_sel"] = wanted
    options = dict(
        options=ids, key="news_sel", on_change=_remember_news_picks,
        format_func=lambda c: choices[c]["name"] if c in choices else c,
        label_visibility="collapsed",
    )
    if hasattr(st, "pills"):  # Streamlit 1.40+
        st.pills("News about", selection_mode="multi", **options)
    else:
        st.multiselect("News about", **options)
    return wanted


def _choice_news(choice: str, item) -> list:
    """Headlines for one pick: a fixed topic or a watchlist holding."""
    if choice in NEWS_TOPICS:
        return fetch_topic_news(choice)
    # Search by name too: Yahoo ties few stories to fund symbols
    symbol = item["symbol"]
    name = holding_name(symbol)
    query = name if name != symbol else label_of(item)
    queries = () if query.startswith("0P") else (query,)
    stories = fetch_news((symbol,), queries, NEWS_HOLDING_MAX_AGE_DAYS)
    if has_fund_sites(item):
        us = us_fund_company(item)
        sites, country = ((us[2],), "US") if us else (tuple(FUND_NEWS_SITES), "CA")
        # Separate searches, so company news (shared by its funds) is only fetched once
        for phrases in fund_search_terms(item):
            if phrases:
                stories = stories + fetch_google_news(tuple(phrases), sites, country)
    # And all of Google News; funds make headlines less often, so look back further
    terms, extra = google_terms(item)
    if terms:
        stories = stories + fetch_google_news(
            tuple(terms), country="CA" if symbol.endswith(".TO") else "US", extra=extra,
            days=FUND_NEWS_MAX_AGE_DAYS if item["type"] == "Mutual fund" else NEWS_HOLDING_MAX_AGE_DAYS,
        )
    return merge_stories(stories)


@st.fragment(run_every=NEWS_REFRESH_SECONDS)
def news_feed(choices: dict, picked: list):
    wanted = list(choices) if NEWS_ALL in picked else picked

    # Fetch several picks at once, since "All" covers the whole watchlist
    ctx = get_script_run_ctx()
    with st.spinner("Getting headlines…"), ThreadPoolExecutor(
        max_workers=6, initializer=lambda: add_script_run_ctx(threading.current_thread(), ctx)
    ) as pool:
        found = list(pool.map(lambda c: _choice_news(c, choices[c]["item"]), wanted))

    # Merge picks; a story that shows up under several of them gets all their tags
    merged = {}
    for choice, stories in zip(wanted, found):
        name = choices[choice]["name"]
        for it in stories:
            key = it["title"].lower()
            if key not in merged:
                merged[key] = {**it, "topics": [name]}
            elif name not in merged[key]["topics"]:
                merged[key]["topics"].append(name)
    # Newest stories win, but every pick keeps a few places: otherwise the constant market
    # and AT&T news would push out a fund whose latest story is a few weeks old
    share = max(1, NEWS_SHOW // (2 * len(wanted)))
    kept = {it["title"].lower() for stories in found for it in stories[:share]}
    newest = merge_stories(list(merged.values()))
    for it in newest:
        if len(kept) >= NEWS_SHOW:
            break
        kept.add(it["title"].lower())
    items = [it for it in newest if it["title"].lower() in kept]

    empty = [choices[c]["name"] for c, stories in zip(wanted, found) if not stories]
    if NEWS_ALL not in picked and empty:
        st.info("No recent headlines found for " + ", ".join(empty) + ".")
    elif not items:
        st.info("No headlines available right now. The news services may be busy; this retries automatically.")
    if items:
        news_list(items)
    st.caption(
        f"Last updated {dt.datetime.now():%Y-%m-%d %H:%M:%S} · refreshes every "
        f"{NEWS_REFRESH_SECONDS // 60} min · headlines via Yahoo Finance and Google News from the "
        f"past {NEWS_MAX_AGE_DAYS} days ({NEWS_HOLDING_MAX_AGE_DAYS} for watchlist holdings, up to "
        f"{FUND_NEWS_MAX_AGE_DAYS} for mutual funds) · "
        f"“NEW” = published in the last {BREAKING_MINUTES} min"
    )


@st.fragment(run_every=REFRESH_SECONDS)
def news_quotes(items: list):
    """Latest prices of the stocks, ETFs and funds picked for the news."""
    for start in range(0, len(items), 4):
        cols = st.columns(4)
        for col, item in zip(cols, items[start:start + 4]):
            kind = item["type"]
            q = fetch_holding(item["symbol"], kind)
            label, tip = holding_label(item)
            with col:
                if q is None:
                    st.metric(label, "N/A", help=tip)
                    st.caption(f"{kind} · data unavailable")
                    continue
                quote_card(label, q["price"], q["change"], q["pct"], tip=tip)
                # The day the price belongs to; fund NAVs are often a day or more old
                day = _session_date(q)
                st.caption(
                    kind + (" · NAV" if kind == "Mutual fund" else "")
                    + (f" · {day:%a %b} {day.day}" if day else "")
                )


def news_page():
    st.subheader("Latest Market News")
    st.caption(
        "Choose one or more: whole markets, or any holding in My Watchlist. "
        "Holdings you choose also show their latest price."
    )
    choices = news_choices()
    picked = news_picker(choices)
    to_price = [choices[c]["item"] for c in picked if c in choices and choices[c]["item"]]
    if to_price:
        news_quotes(to_price)
        lookup_links(to_price)
        st.divider()
    news_feed(choices, picked)


# ---------- Currency exchange (rates against the Canadian dollar) ----------
CURRENCIES = {
    "USD": "US dollar", "EUR": "Euro", "GBP": "British pound", "JPY": "Japanese yen",
    "KRW": "South Korean won", "MXN": "Mexican peso", "CNY": "Chinese yuan",
    "HKD": "Hong Kong dollar", "AUD": "Australian dollar", "NZD": "New Zealand dollar",
    "CHF": "Swiss franc", "INR": "Indian rupee", "SGD": "Singapore dollar",
    "SEK": "Swedish krona", "NOK": "Norwegian krone",
}
DEFAULT_FX = ["USD", "MXN", "EUR", "KRW"]  # others (e.g. CNY, JPY) are optional picks
FX_DIRECTIONS = ["1 CAD = ? foreign", "Foreign = ? CAD"]
# Small-value currencies are quoted per 100 or 1,000 units when shown in CAD
FX_UNITS = {"JPY": 100, "KRW": 1000, "INR": 100}
# One fixed colour per currency, used by the live cards and every history chart,
# so a currency keeps its colour whichever others are picked
FX_COLORS = {
    "USD": "#e74c3c", "EUR": "#4c9be8", "MXN": "#50c878", "KRW": "#f5a623",
    "JPY": "#9b59b6", "GBP": "#1abc9c", "CNY": "#f06292", "HKD": "#ff7043",
    "AUD": "#f1c40f", "NZD": "#26a69a", "CHF": "#95a5a6", "INR": "#a1887f",
    "SGD": "#5c6bc0", "SEK": "#00bcd4", "NOK": "#cddc39",
}


def fx_symbol(code: str) -> str:
    """Yahoo symbol for 1 CAD in `code`, e.g. CADUSD=X."""
    return f"CAD{code}=X"


def fx_pair(code: str, cad_based: bool) -> str:
    return f"CAD/{code}" if cad_based else f"{code}/CAD"


def fx_unit_text(code: str, cad_based: bool) -> str:
    if cad_based:
        return f"{code} per 1 CAD"
    return f"CAD per {FX_UNITS.get(code, 1):,} {code}"


def fx_convert(values, code: str, cad_based: bool):
    """Yahoo's rate (1 CAD = x foreign) turned the way the page shows it."""
    return values if cad_based else FX_UNITS.get(code, 1) / values


def fx_decimals(value: float) -> int:
    return 4 if abs(value) < 10 else 2


FX_LOCAL_TZ = "America/Vancouver"


def fx_today(series: pd.Series) -> pd.Series:
    """Today's rates from midnight Vancouver time.

    Yahoo starts a currency "day" at midnight UK time (the previous afternoon in
    Vancouver), so its 1-day chart began around 4-5 PM. Shortly after midnight and on
    weekends (when currency markets are closed) there's little or nothing since
    midnight, so show the last 24 hours of trading instead.
    """
    if series.empty:
        return series
    local = series.tz_convert(FX_LOCAL_TZ) if series.index.tz else series
    midnight = pd.Timestamp.now(tz=FX_LOCAL_TZ).normalize()
    today = local[local.index >= midnight]
    if len(today) >= 12:  # at least an hour of 5-minute prices
        return today
    return local[local.index > local.index.max() - pd.Timedelta(hours=24)]


def fx_price_and_prev(ticker) -> tuple:
    """Rate and official previous close, as Yahoo's own currency pages show them.

    fast_info["previous_close"] is the last 1-hour bar of the previous day, not the
    official close (see yahoo_quote), so it isn't used. Yahoo's quote service comes
    first; the official close from daily bars is the fallback.
    """
    try:
        info = ticker.info or {}
    except Exception:
        info = {}
    price = info.get("regularMarketPrice")
    prev = info.get("regularMarketPreviousClose") or info.get("previousClose")
    if price is None or not prev:
        fast = ticker.fast_info
        if price is None:
            price = fast["last_price"]
        if not prev:
            prev = fast["regular_market_previous_close"]
    return float(price), float(prev)


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_fx_quotes(codes: tuple):
    """Latest CAD rate, previous close and today's 5-minute series per currency."""
    results = {}
    for code in codes:
        try:
            ticker = yf.Ticker(fx_symbol(code))
            intraday = fx_today(ticker.history(period="5d", interval="5m")["Close"].dropna())
            price, prev = fx_price_and_prev(ticker)
            results[code] = {"price": price, "prev": prev, "series": intraday}
        except Exception:
            results[code] = None
    return results, dt.datetime.now()


@st.fragment(run_every=REFRESH_SECONDS)
def fx_dashboard(codes: tuple, cad_based: bool):
    quotes, fetched_at = fetch_fx_quotes(codes)
    st.subheader("Live Rates")
    note = (
        "Daily change is against the previous close (dashed line). Green = Canadian dollar stronger, "
        "red = weaker. Currencies trade around the clock on weekdays."
    )
    if not cad_based and any(c in FX_UNITS for c in codes):
        note += " " + ", ".join(
            f"{c} per {FX_UNITS[c]:,}" for c in codes if c in FX_UNITS
        ) + " units."
    st.caption(note)

    items = list(quotes.items())
    for start in range(0, len(items), 4):
        cols = st.columns(4)
        for col, (code, q) in zip(cols, items[start:start + 4]):
            with col:
                label = f"{fx_pair(code, cad_based)} · {CURRENCIES[code]}"
                if q is None:
                    st.metric(label, "N/A")
                    st.caption("Data unavailable")
                    continue
                price = fx_convert(q["price"], code, cad_based)
                prev = fx_convert(q["prev"], code, cad_based)
                change, pct = price - prev, (price - prev) / prev * 100
                d = fx_decimals(price)
                # Shown in CAD, a rise means the CAD weakened, so flip the colours
                quote_card(label, price, change, pct, decimals=d, inverse=not cad_based)
                has_series = isinstance(q["series"], pd.Series) and not q["series"].empty
                since_midnight = has_series and q["series"].index.min() >= (
                    pd.Timestamp.now(tz=FX_LOCAL_TZ).normalize()
                )
                st.caption(
                    fx_unit_text(code, cad_based)
                    + (" · since midnight (Vancouver)" if since_midnight else " · last 24 h of trading")
                )
                if has_series:
                    series = fx_convert(q["series"], code, cad_based)
                    line_zoom(
                        series.to_frame("Rate"), 100,
                        color_map={"Rate": FX_COLORS[code]},
                        prev_close=prev,
                    )
    st.caption(
        f"Last updated {fetched_at:%Y-%m-%d %H:%M:%S} · refreshes every "
        f"{REFRESH_SECONDS}s · data via Yahoo Finance, may be delayed"
    )


def fx_page(codes: list, cad_based: bool, ma_windows: list):
    if not codes:
        st.info("Pick at least one currency in the sidebar.")
        return
    fx_dashboard(tuple(codes), cad_based)
    st.divider()

    def to_display(df: pd.DataFrame) -> pd.DataFrame:
        # History is fetched per currency code; flip it if needed and name it by pair
        out = pd.DataFrame(index=df.index)
        for code in df.columns:
            out[fx_pair(code, cad_based)] = fx_convert(df[code], code, cad_based)
        return out

    history_section(
        [fx_pair(c, cad_based) for c in codes], ma_windows,
        symbols={c: fx_symbol(c) for c in codes}, key="fx",
        transform=to_display, levels_title="Exchange rates",
        colors={fx_pair(c, cad_based): FX_COLORS[c] for c in codes},
    )


def _remember_fx():
    st.session_state["_fx_keep"] = st.session_state["fx_sel"]


def _remember_fx_dir():
    st.session_state["_fx_dir_keep"] = st.session_state["fx_dir"]


def fx_picker():
    """Sidebar currency pick list and rate direction; returns (codes, cad_based)."""
    # Streamlit forgets a widget's value while its page is hidden, so restore it
    if "fx_sel" not in st.session_state:
        st.session_state["fx_sel"] = st.session_state.get("_fx_keep", DEFAULT_FX)
    if "fx_dir" not in st.session_state:
        st.session_state["fx_dir"] = st.session_state.get("_fx_dir_keep", FX_DIRECTIONS[0])
    codes = st.multiselect(
        "Currencies (vs. Canadian dollar)", list(CURRENCIES), key="fx_sel",
        format_func=lambda c: f"{c} – {CURRENCIES[c]}", on_change=_remember_fx,
    )
    direction = st.radio(
        "Show rates as", FX_DIRECTIONS, key="fx_dir", on_change=_remember_fx_dir
    )
    return codes, direction == FX_DIRECTIONS[0]


# ---------- Market overview (US, Canada and Korea at a glance) ----------
# Each region's indices (the first is the headline index), its exchange hours in
# local time and its currency. Index names must match INDICES.
REGIONS = {
    "US": {
        "title": "United States", "exchange": "NYSE · Nasdaq",
        "badge": "NYSE", "place": "New York",
        "indices": ["S&P 500", "Dow Jones", "NASDAQ Composite", "Russell 2000"],
        "tz": "America/New_York", "open": (9, 30), "close": (16, 0), "currency": "USD",
    },
    "Canada": {
        "title": "Canada", "exchange": "TSX · TSXV",
        "badge": "TSX", "place": "Toronto",
        "indices": ["S&P/TSX Composite", "S&P/TSX SmallCap", "S&P/TSX Venture"],
        "tz": "America/Toronto", "open": (9, 30), "close": (16, 0), "currency": "CAD",
    },
    "Korea": {
        "title": "South Korea", "exchange": "KRX",
        "badge": "KRX", "place": "Seoul",
        "indices": ["KOSPI", "KOSPI Large Cap", "KOSPI Mid Cap", "KOSPI Small Cap", "KOSDAQ"],
        "tz": "Asia/Seoul", "open": (9, 0), "close": (15, 30), "currency": "KRW",
    },
}
# Large, widely followed companies in each market (symbol -> name)
BELLWETHERS = {
    "US": {
        "AAPL": "Apple", "MSFT": "Microsoft", "NVDA": "NVIDIA", "AMZN": "Amazon",
        "GOOGL": "Alphabet", "META": "Meta Platforms", "AVGO": "Broadcom",
        "TSLA": "Tesla", "BRK-B": "Berkshire Hathaway", "JPM": "JPMorgan Chase",
    },
    "Canada": {
        "RY.TO": "Royal Bank of Canada", "TD.TO": "Toronto-Dominion Bank",
        "SHOP.TO": "Shopify", "ENB.TO": "Enbridge", "BN.TO": "Brookfield Corp.",
        "CNQ.TO": "Canadian Natural Resources", "CP.TO": "CPKC",
        "CNR.TO": "CN Rail", "BMO.TO": "Bank of Montreal", "TRI.TO": "Thomson Reuters",
    },
    "Korea": {
        "005930.KS": "Samsung Electronics", "000660.KS": "SK hynix",
        "373220.KS": "LG Energy Solution", "207940.KS": "Samsung Biologics",
        "005380.KS": "Hyundai Motor", "000270.KS": "Kia", "068270.KS": "Celltrion",
        "035420.KS": "NAVER", "105560.KS": "KB Financial", "005490.KS": "POSCO Holdings",
    },
}
OVERVIEW_PERIODS = ["1W", "1M", "3M", "YTD", "1Y", "3Y", "5Y"]
OVERVIEW_CURRENCIES = ["Local currency", "Canadian dollars"]


_FLAG_SVGS = {
    # Simple drawn flags: Windows shows flag emoji as letters ("US", "CA", "KR")
    "US": (
        "<rect width='20' height='14' fill='#fff'/>"
        + "".join(f"<rect y='{y}' width='20' height='1.08' fill='#b22234'/>"
                  for y in (0, 2.15, 4.3, 6.46, 8.62, 10.77, 12.92))
        + "<rect width='9' height='7.54' fill='#3c3b6e'/>"
    ),
    "Canada": (
        "<rect width='20' height='14' fill='#fff'/>"
        "<rect width='5' height='14' fill='#d52b1e'/><rect x='15' width='5' height='14' fill='#d52b1e'/>"
        "<path d='M10 2.5l1 2 1.5-.6-.5 2.8 1.6-.7-.4 1.7-2.2 1.1.4 2.2h-.8l-.3 1.9h-.6l-.3-1.9h-.8l.4-2.2"
        "-2.2-1.1-.4-1.7 1.6.7-.5-2.8 1.5.6z' fill='#d52b1e'/>"
    ),
    "Korea": (
        "<rect width='20' height='14' fill='#fff'/>"
        "<path d='M6.5 7a3.5 3.5 0 0 1 7 0z' fill='#cd2e3a'/>"
        "<path d='M6.5 7a3.5 3.5 0 0 0 7 0z' fill='#0047a0'/>"
        "<g stroke='#000' stroke-width='0.7'>"
        "<path d='M2 2.5l2 -1.3M2.4 3.3l2 -1.3M2.8 4.1l2 -1.3'/>"
        "<path d='M15.2 1.2l2 1.3M15.6 2l2 1.3M16 2.8l2 1.3'/>"
        "<path d='M2 11.5l2 1.3M2.4 10.7l2 1.3M2.8 9.9l2 1.3'/>"
        "<path d='M15.2 12.8l2 -1.3M15.6 12l2 -1.3M16 11.2l2 -1.3'/></g>"
    ),
}


def flag_html(region: str, height: int = 14) -> str:
    """A small inline flag for HTML snippets."""
    width = round(height * 20 / 14)
    return (
        f"<svg width='{width}' height='{height}' viewBox='0 0 20 14' "
        f"style='vertical-align:-2px;border-radius:2px;box-shadow:0 0 0 1px rgba(128,128,128,.4)'>"
        f"{_FLAG_SVGS[region]}</svg>"
    )


def region_colors(region: str) -> tuple:
    """(up, down) colours: red-up / blue-down for Korea, green / red elsewhere."""
    return (KOREAN_UP, KOREAN_DOWN) if region == "Korea" else (UP_COLOR, DOWN_COLOR)


def _clock(ts: pd.Timestamp) -> str:
    """'9:30 AM EST' (portable: no %-I, which Windows lacks)."""
    return f"{ts.hour % 12 or 12}:{ts:%M %p %Z}"


def market_status(region: str) -> tuple:
    """(is_open, text) from regular trading hours. Holidays aren't accounted for."""
    r = REGIONS[region]
    now = pd.Timestamp.now(tz=r["tz"])

    def at(day, hm):
        return pd.Timestamp(dt.datetime.combine(day, dt.time(*hm))).tz_localize(r["tz"])

    opens, closes = at(now.date(), r["open"]), at(now.date(), r["close"])
    if now.weekday() < 5 and opens <= now < closes:
        return True, f"Open · closes {_clock(closes)}"
    day = now.date()
    if now.weekday() >= 5 or now >= opens:
        day += dt.timedelta(days=1)
    while day.weekday() >= 5:
        day += dt.timedelta(days=1)
    nxt = at(day, r["open"])
    when = _clock(nxt) if day == now.date() else f"{nxt:%a} {_clock(nxt)}"
    return False, f"Closed · opens {when}"


def period_return(s: pd.Series, label: str):
    """% change over `label`, measured from the last close before the period began."""
    s = s.dropna()
    if len(s) < 2:
        return None
    end = s.index[-1]
    if label == "YTD":
        base_date = pd.Timestamp(end.year, 1, 1) - pd.Timedelta(days=1)
    elif label == "1W":
        base_date = end - pd.Timedelta(days=7)
    else:
        months = {"1M": 1, "3M": 3, "1Y": 12, "3Y": 36, "5Y": 60}[label]
        base_date = end - pd.DateOffset(months=months)
    base = s.loc[:base_date]
    if base.empty:
        return None
    return (s.iloc[-1] / base.iloc[-1] - 1) * 100


def overview_levels(in_cad: bool):
    """Daily closes of every region's indices, optionally converted to CAD.

    Returns None if the history (or the exchange rates needed for CAD) is unavailable.
    """
    full = fetch_history_full(tuple(INDICES.items()))  # same cache as the indices page
    if full.empty:
        return None
    names = [n for r in REGIONS.values() for n in r["indices"] if n in full.columns]
    levels = full[names]
    if not in_cad:
        return levels
    fx = fetch_history_full((("USD", fx_symbol("USD")), ("KRW", fx_symbol("KRW"))))
    out = levels.copy()
    for r in REGIONS.values():
        ccy = r["currency"]
        if ccy == "CAD":
            continue
        if fx.empty or ccy not in fx.columns:
            return None
        # Yahoo's rate is foreign units per 1 CAD; carry it over days FX didn't trade
        rate = fx[ccy].reindex(fx.index.union(out.index)).ffill().reindex(out.index)
        for n in r["indices"]:
            if n in out.columns:
                out[n] = out[n] / rate
    return out


def _rgba(hex_colour: str, alpha: float) -> str:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha:.2f})"


def returns_heatmap(levels: pd.DataFrame):
    """Every index × period, each cell tinted by the size of the move."""
    p = current_palette()
    rows = [(region, n) for region, r in REGIONS.items() for n in r["indices"]
            if n in levels.columns]
    table = {n: {lab: period_return(levels[n], lab) for lab in OVERVIEW_PERIODS}
             for _, n in rows}
    # Shade relative to the biggest move in each column
    scale = {}
    for lab in OVERVIEW_PERIODS:
        vals = [abs(table[n][lab]) for _, n in rows if table[n][lab] is not None]
        scale[lab] = max(vals) if vals and max(vals) > 0 else 1

    cell = f"padding:6px 10px;border-bottom:1px solid {p['grid']};text-align:right;"
    head = (
        f"<tr style='color:{p['muted']};font-size:0.8rem'>"
        f"<th style='{cell}text-align:left'>Index</th>"
        + "".join(f"<th style='{cell}'>{lab}</th>" for lab in OVERVIEW_PERIODS)
        + "</tr>"
    )
    body, last_region = "", None
    for region, n in rows:
        up, down = region_colors(region)
        top = f"border-top:2px solid {p['border']};" if last_region not in (None, region) else ""
        last_region = region
        body += (
            f"<tr><td style='{cell}{top}text-align:left;white-space:nowrap'>"
            f"{flag_html(region)}&nbsp; {html.escape(n)}</td>"
        )
        for lab in OVERVIEW_PERIODS:
            v = table[n][lab]
            if v is None:
                body += f"<td style='{cell}{top}color:{p['muted']}'>–</td>"
                continue
            colour = up if v > 0 else down if v < 0 else p["muted"]
            alpha = 0.10 + 0.45 * min(abs(v) / scale[lab], 1)
            body += (
                f"<td style='{cell}{top}background:{_rgba(colour, alpha)};"
                f"font-variant-numeric:tabular-nums'>{v:+.2f}%</td>"
            )
        body += "</tr>"
    st.markdown(
        f"<div style='overflow-x:auto'><table style='width:100%;border-collapse:collapse;"
        f"color:{p['text']};font-size:0.9rem;border:none'>{head}{body}</table></div>",
        unsafe_allow_html=True,
    )


def _compact_quote_row(name: str, q, up: str, down: str, inverse: bool = False) -> str:
    """One line of a region card: name, level and day change."""
    p = current_palette()
    cell = "padding:3px 0;white-space:nowrap;border:none;background:transparent;"
    if q is None:
        return (f"<tr><td style='{cell}'>{html.escape(name)}</td>"
                f"<td colspan=2 style='{cell}text-align:right;color:{p['muted']}'>N/A</td></tr>")
    ch = q["change"]
    if ch > 0:
        arrow, colour = "▲", (down if inverse else up)
    elif ch < 0:
        arrow, colour = "▼", (up if inverse else down)
    else:
        arrow, colour = "", p["muted"]
    return (
        f"<tr><td style='{cell}color:{p['muted']}'>{html.escape(name)}</td>"
        f"<td style='{cell}text-align:right;font-variant-numeric:tabular-nums'>{q['price']:,.2f}</td>"
        f"<td style='{cell}text-align:right;color:{colour};white-space:nowrap;padding-left:10px'>"
        f"{arrow} {q['pct']:+.2f}%</td></tr>"
    )


@st.fragment(run_every=REFRESH_SECONDS)
def overview_scorecards():
    """One card per market: status, headline index with today's chart, other indices."""
    names = tuple(n for r in REGIONS.values() for n in r["indices"]) + ("VIX (Volatility)",)
    quotes, fetched_at = fetch_quotes(names)
    p = current_palette()

    def extra_rows(region):
        """The region's other indices (plus the VIX for the US) listed under the chart."""
        rows = [(n, quotes.get(n), False) for n in REGIONS[region]["indices"][1:]]
        if region == "US":
            # A rising VIX means rising fear, so its colours are flipped
            rows.append(("VIX", quotes.get("VIX (Volatility)"), True))
        return rows

    # Every box gets the same number of rows so the three boxes are the same height
    n_rows = max(len(extra_rows(region)) for region in REGIONS)
    blank = "<tr><td style='padding:3px 0;border:none' colspan=3>&nbsp;</td></tr>"

    cols = st.columns(len(REGIONS))
    for col, (region, r) in zip(cols, REGIONS.items()):
        up, down = region_colors(region)
        is_open, status = market_status(region)
        dot = UP_COLOR if is_open else p["muted"]
        with col, st.container(border=True):
            st.markdown(
                f"<div style='font-size:1.25rem;font-weight:600;color:{p['text']};"
                f"white-space:nowrap'>{flag_html(region, 18)}&nbsp; {r['title']}</div>"
                f"<div style='font-size:0.78rem;color:{p['muted']};margin-bottom:6px;"
                f"white-space:nowrap;overflow:hidden;text-overflow:ellipsis' "
                f"title='{html.escape(status)} · {html.escape(r['exchange'])}'>"
                f"<span style='color:{dot}'>●</span> {status} · {r['exchange']}</div>",
                unsafe_allow_html=True,
            )
            lead = r["indices"][0]
            q = quotes.get(lead)
            if q is None:
                st.metric(lead, "N/A")
            else:
                accent_card(lead, q, index_color(lead), r["badge"], r["currency"], r["place"],
                            up=up, down=down)
            if q is not None and isinstance(q["series"], pd.Series) and not q["series"].empty:
                line_zoom(q["series"].to_frame("Price"), 110, color_map={"Price": index_color(lead)},
                          prev_close=q["price"] - q["change"])
            else:
                st.markdown("<div style='height:110px'></div>", unsafe_allow_html=True)

            rows = extra_rows(region)
            st.markdown(
                f"<table style='width:100%;border-collapse:collapse;border:none;"
                f"font-size:0.85rem;color:{p['text']}'>"
                + "".join(_compact_quote_row(n, eq, up, down, inv) for n, eq, inv in rows)
                + blank * (n_rows - len(rows))
                + "</table>",
                unsafe_allow_html=True,
            )
    st.caption(
        f"Last updated {fetched_at:%Y-%m-%d %H:%M:%S} · refreshes every {REFRESH_SECONDS}s · "
        "dashed line = previous close · open/closed uses regular hours and doesn't know about holidays · "
        "data via Yahoo Finance, may be delayed ~15 min"
    )


def _remember_overview_chart():
    st.session_state["_ov_chart_keep"] = st.session_state["ov_chart"]


def overview_performance():
    st.subheader("Performance")
    c1, c2 = st.columns([3, 2])
    with c1:
        period = st.radio(
            "Chart period", [o for o in PERIOD_OPTIONS if o != "Custom"], index=3,
            horizontal=True, key="ov_period", label_visibility="collapsed",
        )
    with c2:
        ccy = st.radio(
            "Currency", OVERVIEW_CURRENCIES, horizontal=True, key="ov_ccy",
            label_visibility="collapsed",
        )
    in_cad = ccy == OVERVIEW_CURRENCIES[1]
    levels = overview_levels(in_cad)
    if levels is None:
        st.warning(
            "Exchange-rate history is unavailable, so returns can't be shown in CAD right now."
            if in_cad else "Historical data is unavailable right now."
        )
        return

    # Comparison chart: headline indices by default
    all_names = list(levels.columns)
    if "ov_chart" not in st.session_state:
        st.session_state["ov_chart"] = st.session_state.get(
            "_ov_chart_keep", [r["indices"][0] for r in REGIONS.values()]
        )
    picks = st.multiselect(
        "Indices in the chart", all_names, key="ov_chart",
        on_change=_remember_overview_chart,
    )
    picks = [n for n in all_names if n in picks]
    if picks:
        end = levels.index.max()
        start = period_start(period, end)
        view = levels.loc[start:end, picks].dropna(axis=1, how="all").ffill()
        if not view.empty:
            rebased = (view / view.bfill().iloc[0] - 1) * 100
            st.markdown(
                f"**% change since start of period**"
                + (" · in Canadian dollars" if in_cad else " · in local currency")
            )
            line_zoom(rebased, 360, color_map={n: index_color(n) for n in rebased.columns})
    else:
        st.info("Pick at least one index to chart.")

    st.markdown("**Returns by period**" + (" · in Canadian dollars" if in_cad else ""))
    returns_heatmap(levels)
    st.caption(
        "Returns are price-only (no dividends) and measured from the last close before "
        "each period began. YTD starts from the previous year's final close."
        + (" CAD figures convert US and Korean index levels at each day's exchange rate, "
           "so they include currency moves." if in_cad else "")
    )


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_bellwethers(region: str):
    rows = _daily_change_rows(BELLWETHERS[region])
    if rows:
        rows.sort(key=lambda r: r["pct"], reverse=True)
    return rows


@st.fragment(run_every=REFRESH_SECONDS)
def overview_bellwethers():
    st.subheader("Bellwether Stocks")
    cols = st.columns(len(REGIONS))
    for col, (region, r) in zip(cols, REGIONS.items()):
        up, down = region_colors(region)
        with col:
            movers_table(
                f"{r['title']} · {r['currency']}", fetch_bellwethers(region),
                up=up, down=down, decimals=0 if r["currency"] == "KRW" else 2,
            )
    st.caption(
        "Ten large, widely followed companies in each market, sorted by today's % change "
        f"vs. the previous close · refreshes every {REFRESH_SECONDS}s · data via Yahoo Finance"
    )


def overview_news():
    st.subheader("Headlines")
    cols = st.columns(len(REGIONS))
    for col, (region, r) in zip(cols, REGIONS.items()):
        with col:
            st.markdown(f"**{r['title']}**")
            items = [{**it, "topics": [region]} for it in fetch_topic_news(region)[:4]]
            if items:
                news_list(items)
            else:
                st.caption("No headlines right now.")
    st.caption("More on the Market News page.")


def overview_page():
    now = pd.Timestamp.now(tz=FX_LOCAL_TZ)
    st.subheader(f"{now:%A}, {now:%B} {now.day}, {now.year}")
    st.caption(
        "US, Canadian and South Korean equity markets at a glance. Korean figures use "
        "the Korean colour scheme" + (": red = up, blue = down." if KOREAN_UP_IS_RED else ".")
    )
    overview_scorecards()
    st.divider()
    overview_performance()
    st.divider()
    overview_bellwethers()
    st.divider()
    overview_news()


# ---------- Layout ----------
PAGES = ["Market Overview", "Market Indices", "Currency Exchange", "My Watchlist", "Market News"]
PAGE_SLUGS = {
    "Market Overview": "overview",
    "Market Indices": "indices", "Currency Exchange": "fx",
    "My Watchlist": "watchlist", "Market News": "news",
}
PAGE_TITLES = {
    "Market Overview": "🌎 Market Overview",
    "Market Indices": "📈 Major Market Indices",
    "Currency Exchange": "💱 Currency Exchange Rates",
    "My Watchlist": "📈 My Watchlist",
    "Market News": "📰 Market News",
}


def _remember_ma():
    st.session_state["_ma_keep"] = st.session_state["ma_sel"]

# Theme and page are remembered in the page URL (?theme=dark&page=watchlist), so a refresh keeps them.
if "theme_mode" not in st.session_state:
    url_theme = str(st.query_params.get("theme", "dark")).lower()
    st.session_state["theme_mode"] = "Light" if url_theme == "light" else "Dark"
if "page" not in st.session_state:
    url_page = str(st.query_params.get("page", "")).lower()
    slug_to_page = {v: k for k, v in PAGE_SLUGS.items()}
    st.session_state["page"] = slug_to_page.get(url_page, "Market Overview")
if "watchlist" not in st.session_state:
    st.session_state.watchlist = load_watchlist()

# st.session_state["page"] already holds the page picked below, so the title can match it
st.title(PAGE_TITLES[st.session_state["page"]])
page = st.radio("Page", PAGES, horizontal=True, key="page", label_visibility="collapsed")
st.query_params["page"] = PAGE_SLUGS[page]

ma_windows = st.session_state.get("_ma_keep", [50, 200])
with st.sidebar:
    st.header("Settings")
    st.radio("Theme", ["Light", "Dark"], horizontal=True, key="theme_mode")
    st.query_params["theme"] = st.session_state["theme_mode"].lower()
    if page == "Market Indices":
        selected = indices_picker()
    elif page == "Currency Exchange":
        fx_codes, fx_cad_based = fx_picker()
    elif page == "My Watchlist":
        watchlist_picker()
    if page not in ("Market News", "Market Overview"):
        # Hidden on the news and overview pages, so restore the last choice when it comes back
        if "ma_sel" not in st.session_state:
            st.session_state["ma_sel"] = ma_windows
        ma_windows = st.multiselect(
            "Moving averages (days)", [20, 50, 100, 200], key="ma_sel", on_change=_remember_ma
        )

apply_theme()
st.divider()

if page == "Market Overview":
    overview_page()
elif page == "Market Indices":
    selected = [n for n in INDICES if n in selected]  # keep the fixed order above
    if not selected:
        st.info("Select at least one index in the sidebar.")
    else:
        live_dashboard(tuple(selected))
        st.divider()
        market_movers()
        st.divider()
        history_section(selected, sorted(ma_windows))
elif page == "Currency Exchange":
    fx_page(fx_codes, fx_cad_based, sorted(ma_windows))
elif page == "My Watchlist":
    watchlist_page(sorted(ma_windows))
else:
    news_page()
