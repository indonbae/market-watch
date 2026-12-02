import datetime as dt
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


def history_section(selected: list, ma_windows: list, symbols: dict = None, key: str = "idx"):
    """Historical performance for `selected` names.

    `symbols` maps display name -> Yahoo symbol (defaults to INDICES); `key`
    keeps the widgets separate when the section appears on more than one tab.
    """
    symbols = symbols if symbols is not None else INDICES
    st.subheader("Historical Performance")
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


def label_of(item: dict) -> str:
    """What the user typed (e.g. TDB902); falls back to the Yahoo symbol."""
    return item.get("label") or item["symbol"]


def load_watchlist() -> list:
    try:
        data = json.loads(WATCHLIST_FILE.read_text())
        return [
            {
                "symbol": str(d["symbol"]).upper(),
                "label": str(d.get("label") or d["symbol"]).upper(),
                "type": d.get("type", "Stock"),
            }
            for d in data
            if d.get("symbol")
        ]
    except (FileNotFoundError, json.JSONDecodeError, TypeError, KeyError, AttributeError):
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
                st.success(f"{old} is now shown as {shown}.")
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
    st.success(f"Added {shown}." + (f" (Yahoo symbol: {symbol})" if symbol != shown else ""))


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


def edit_display_names():
    """Table for setting the code shown on each card (e.g. TDB902 for 0P000071W8.TO)."""
    items = st.session_state.watchlist
    with st.expander("Edit display names"):
        st.caption(
            "Type the code you want on each card, e.g. TDB902. "
            "Cards show as “Yahoo symbol · display name”."
        )
        table = pd.DataFrame(
            [{"Yahoo symbol": i["symbol"], "Display name": label_of(i)} for i in items]
        )
        edited = st.data_editor(
            table,
            disabled=["Yahoo symbol"],
            hide_index=True,
            use_container_width=True,
            # New key whenever the list changes, so the editor never shows stale rows
            key="names_" + "|".join(i["symbol"] for i in items),
        )
        if st.button("Save names"):
            new_labels = [
                str(v).strip().upper() if pd.notna(v) and str(v).strip() else item["symbol"]
                for item, v in zip(items, edited["Display name"])
            ]
            if len(set(new_labels)) != len(new_labels):
                st.error("Two holdings have the same display name. Make each one different.")
                return
            for item, new in zip(items, new_labels):
                item["label"] = new
            save_watchlist(items)
            st.rerun()


@st.fragment(run_every=REFRESH_SECONDS)
def watchlist_cards():
    items = st.session_state.watchlist
    if not items:
        st.info("Your watchlist is empty. Add a stock or mutual fund above.")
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
                if shown.upper() != symbol.upper():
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
    watchlist_controls()
    watchlist_cards()

    holdings = {label_of(item): item["symbol"] for item in st.session_state.watchlist}
    if holdings:
        st.divider()
        history_section(list(holdings), ma_windows, symbols=holdings, key="watch")


# ---------- Layout ----------
# Theme is remembered in the page URL (?theme=dark / ?theme=light), so a refresh keeps it.
if "theme_mode" not in st.session_state:
    url_theme = str(st.query_params.get("theme", "dark")).lower()
    st.session_state["theme_mode"] = "Light" if url_theme == "light" else "Dark"

with st.sidebar:
    st.header("Settings")
    st.radio("Theme", ["Light", "Dark"], horizontal=True, key="theme_mode")
    st.query_params["theme"] = st.session_state["theme_mode"].lower()
    selected = st.multiselect(
        "Indices", list(INDICES), default=DEFAULT_SELECTION
    )
    ma_windows = st.multiselect(
        "Moving averages (days)", [20, 50, 100, 200], default=[50, 200]
    )

if "watchlist" not in st.session_state:
    st.session_state.watchlist = load_watchlist()

apply_theme()
selected = [n for n in INDICES if n in selected]  # keep the fixed order above
st.title("📈 Major Market Indices")
tab_indices, tab_watchlist = st.tabs(["Market Indices", "My Watchlist"])

with tab_indices:
    if not selected:
        st.info("Select at least one index in the sidebar.")
    else:
        live_dashboard(tuple(selected))
        st.divider()
        history_section(selected, sorted(ma_windows))

with tab_watchlist:
    watchlist_page(sorted(ma_windows))
