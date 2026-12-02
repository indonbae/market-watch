import datetime as dt
import json
from pathlib import Path

import pandas as pd
import streamlit as st
import yfinance as yf

INDICES = {
    "S&P 500": "^GSPC",
    "Dow Jones": "^DJI",
    "NASDAQ Composite": "^IXIC",
    "S&P/TSX Composite": "^GSPTSE",
}
REFRESH_SECONDS = 60
WATCHLIST_FILE = Path(__file__).with_name("watchlist.json")
ASSET_TYPES = ["Stock", "Mutual fund"]

st.set_page_config(page_title="Market Indices", page_icon="📈", layout="wide")


# ---------------------------------------------------------------------------
# Data fetching
# ---------------------------------------------------------------------------
def _intraday_quote(symbol):
    """Live price vs. previous close, plus a 5-minute intraday series."""
    ticker = yf.Ticker(symbol)
    info = ticker.fast_info
    price = float(info["last_price"])
    prev = float(info["previous_close"])
    series = ticker.history(period="1d", interval="5m")["Close"]
    return {
        "price": price,
        "change": price - prev,
        "pct": (price - prev) / prev * 100,
        "series": series,
    }


def _daily_quote(symbol):
    """Latest NAV vs. prior NAV, plus a 1-month daily series.

    Mutual funds price once a day after the close and have no intraday
    data, so they are quoted from daily closes instead.
    """
    closes = yf.Ticker(symbol).history(period="1mo", interval="1d")["Close"].dropna()
    if len(closes) < 2:
        raise ValueError(f"Not enough price history for {symbol}")
    price, prev = float(closes.iloc[-1]), float(closes.iloc[-2])
    return {
        "price": price,
        "change": price - prev,
        "pct": (price - prev) / prev * 100,
        "series": closes,
    }


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_quotes():
    """Fetch latest price, previous close and an intraday series per index."""
    results = {}
    for name, symbol in INDICES.items():
        try:
            results[name] = _intraday_quote(symbol)
        except Exception:
            results[name] = None
    return results, dt.datetime.now()


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_holding(symbol, asset_type):
    """Quote one watchlist entry; returns None if the symbol can't be priced."""
    try:
        if asset_type == "Mutual fund":
            return _daily_quote(symbol)
        return _intraday_quote(symbol)
    except Exception:
        return None


@st.cache_data(ttl=24 * 60 * 60)
def fetch_name(symbol):
    """Look up a display name (slow call, so cached for a day)."""
    try:
        info = yf.Ticker(symbol).info
        return info.get("shortName") or info.get("longName") or symbol
    except Exception:
        return symbol


# ---------------------------------------------------------------------------
# Watchlist persistence
# ---------------------------------------------------------------------------
def load_watchlist():
    try:
        data = json.loads(WATCHLIST_FILE.read_text())
        return [
            {"symbol": str(d["symbol"]).upper(), "type": d.get("type", "Stock")}
            for d in data
            if d.get("symbol")
        ]
    except (FileNotFoundError, json.JSONDecodeError, TypeError, KeyError):
        return []


def save_watchlist(items):
    WATCHLIST_FILE.write_text(json.dumps(items, indent=2))


if "watchlist" not in st.session_state:
    st.session_state.watchlist = load_watchlist()


# ---------------------------------------------------------------------------
# Tab 1: market indices
# ---------------------------------------------------------------------------
@st.fragment(run_every=REFRESH_SECONDS)
def dashboard():
    quotes, fetched_at = fetch_quotes()
    cols = st.columns(len(INDICES))

    for col, (name, q) in zip(cols, quotes.items()):
        with col:
            if q is None:
                st.metric(name, "N/A")
                st.caption("Data unavailable")
                continue
            st.metric(
                name,
                f"{q['price']:,.2f}",
                f"{q['change']:+,.2f} ({q['pct']:+.2f}%)",
            )
            if isinstance(q["series"], pd.Series) and not q["series"].empty:
                st.line_chart(q["series"], height=100)

    st.caption(
        f"Last updated {fetched_at:%Y-%m-%d %H:%M:%S} · refreshes every "
        f"{REFRESH_SECONDS}s · data via Yahoo Finance, may be delayed ~15 min"
    )


# ---------------------------------------------------------------------------
# Tab 2: user watchlist
# ---------------------------------------------------------------------------
def add_to_watchlist(raw_symbol, asset_type):
    symbol = raw_symbol.strip().upper()
    if not symbol:
        st.warning("Enter a ticker symbol.")
        return
    if any(item["symbol"] == symbol for item in st.session_state.watchlist):
        st.info(f"{symbol} is already in your watchlist.")
        return
    if fetch_holding(symbol, asset_type) is None:
        st.error(
            f"Couldn't find price data for **{symbol}**. Check the symbol "
            "(e.g. use `.TO` for TSX listings like `SHOP.TO`) and the type."
        )
        return
    st.session_state.watchlist.append({"symbol": symbol, "type": asset_type})
    save_watchlist(st.session_state.watchlist)
    st.success(f"Added {symbol}.")


def watchlist_controls():
    with st.form("add_holding", clear_on_submit=True):
        c1, c2, c3 = st.columns([3, 2, 1], vertical_alignment="bottom")
        symbol = c1.text_input(
            "Ticker symbol", placeholder="e.g. AAPL, SHOP.TO, VFIAX"
        )
        asset_type = c2.selectbox("Type", ASSET_TYPES)
        submitted = c3.form_submit_button("Add", use_container_width=True)
    if submitted:
        add_to_watchlist(symbol, asset_type)

    symbols = [item["symbol"] for item in st.session_state.watchlist]
    if symbols:
        c1, c2 = st.columns([5, 1], vertical_alignment="bottom")
        to_remove = c1.multiselect("Remove from watchlist", options=symbols)
        if c2.button("Remove", disabled=not to_remove, use_container_width=True):
            st.session_state.watchlist = [
                item
                for item in st.session_state.watchlist
                if item["symbol"] not in to_remove
            ]
            save_watchlist(st.session_state.watchlist)
            st.rerun()


@st.fragment(run_every=REFRESH_SECONDS)
def watchlist_table():
    items = st.session_state.watchlist
    if not items:
        st.info("Your watchlist is empty. Add a stock or mutual fund above.")
        return

    rows = []
    for item in items:
        q = fetch_holding(item["symbol"], item["type"])
        rows.append(
            {
                "Symbol": item["symbol"],
                "Name": fetch_name(item["symbol"]),
                "Type": item["type"],
                "Price": q["price"] if q else None,
                "Change": q["change"] if q else None,
                "% Change": q["pct"] if q else None,
                "Trend": q["series"].tolist() if q else [],
            }
        )

    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        column_config={
            "Price": st.column_config.NumberColumn(format="%.2f"),
            "Change": st.column_config.NumberColumn(format="%+.2f"),
            "% Change": st.column_config.NumberColumn(format="%+.2f%%"),
            "Trend": st.column_config.LineChartColumn(
                "Trend", help="Stocks: today (5-min). Mutual funds: last month."
            ),
        },
    )
    st.caption(
        f"Last updated {dt.datetime.now():%Y-%m-%d %H:%M:%S} · refreshes every "
        f"{REFRESH_SECONDS}s · mutual fund NAVs update once a day after the close"
    )


def watchlist_page():
    watchlist_controls()
    watchlist_table()


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------
st.title("📈 Markets")
tab_indices, tab_watchlist = st.tabs(["Major Indices", "My Watchlist"])

with tab_indices:
    dashboard()

with tab_watchlist:
    watchlist_page()
