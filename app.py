import datetime as dt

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

st.set_page_config(page_title="Market Indices", page_icon="📈", layout="wide")


@st.cache_data(ttl=REFRESH_SECONDS)
def fetch_quotes():
    """Fetch latest price, previous close and an intraday series per index."""
    results = {}
    for name, symbol in INDICES.items():
        try:
            ticker = yf.Ticker(symbol)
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


st.title("📈 Major Market Indices")
dashboard()
