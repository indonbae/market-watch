import datetime as dt

import altair as alt
import pandas as pd
import streamlit as st
import yfinance as yf

INDICES = {
    "Dow Jones": "^DJI",
    "NASDAQ Composite": "^IXIC",
    "S&P 500": "^GSPC",
    "S&P/TSX Composite": "^GSPTSE",
    "S&P/TSX Venture": "^SPCDNX",
    "Russell 2000": "^RUT",
    "VIX (Volatility)": "^VIX",
}
DEFAULT_SELECTION = ["Dow Jones", "NASDAQ Composite", "S&P 500", "S&P/TSX Composite"]
REFRESH_SECONDS = 60

PERIOD_MONTHS = {"1M": 1, "3M": 3, "6M": 6, "TTM (1Y)": 12, "3Y": 36, "5Y": 60}
PERIOD_OPTIONS = ["1M", "3M", "6M", "YTD", "TTM (1Y)", "3Y", "5Y", "Custom"]

st.set_page_config(page_title="Market Indices", page_icon="📈", layout="wide")


def line_zoom(df: pd.DataFrame, height: int):
    """Line chart whose y-axis fits the data instead of starting at zero."""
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
                legend=alt.Legend(orient="bottom") if multi else None,
            ),
            tooltip=["Date:T", "Series:N", alt.Tooltip("Value:Q", format=",.2f")],
        )
        .properties(height=height)
    )
    st.altair_chart(chart, use_container_width=True)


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
def fetch_history_full() -> pd.DataFrame:
    """Full daily close history for every index (sliced later by the UI)."""
    frames = {}
    for name, symbol in INDICES.items():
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


def history_section(selected: list, ma_windows: list):
    st.subheader("Historical performance")
    full = fetch_history_full()
    if full.empty:
        st.warning("Historical data is unavailable right now.")
        return

    last_date = full.index.max()
    label = st.radio(
        "Period", PERIOD_OPTIONS, horizontal=True, index=4, label_visibility="collapsed"
    )

    if label == "Custom":
        picked = st.date_input(
            "Date range",
            value=((last_date - pd.DateOffset(months=6)).date(), last_date.date()),
            min_value=full.index.min().date(),
            max_value=last_date.date(),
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


# ---------- Layout ----------
with st.sidebar:
    st.header("Settings")
    selected = st.multiselect(
        "Indices", list(INDICES), default=DEFAULT_SELECTION
    )
    ma_windows = st.multiselect(
        "Moving averages (days)", [20, 50, 100, 200], default=[50, 200]
    )

selected = [n for n in INDICES if n in selected]  # keep the fixed order above
st.title("📈 Major Market Indices")
if not selected:
    st.info("Select at least one index in the sidebar.")
    st.stop()

live_dashboard(tuple(selected))
st.divider()
history_section(selected, sorted(ma_windows))
