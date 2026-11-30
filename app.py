import json
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

st.set_page_config(page_title="U.S. Economic Dashboard", layout="wide")
API_URL = "https://api.stlouisfed.org/fred/series/observations"
SERIES = {
    "GDPC1": "Real GDP", "UNRATE": "Unemployment", "PCEPI": "PCE prices",
    "M2SL": "M2", "FEDFUNDS": "Fed funds", "DGS10": "10-year Treasury",
    "MTSO133FMS": "Federal outlays", "GDP": "Nominal GDP", "DTWEXBGS": "Broad dollar",
}
SOURCES = {
    "GDPC1": "BEA", "UNRATE": "BLS", "PCEPI": "BEA", "M2SL": "Federal Reserve",
    "FEDFUNDS": "Federal Reserve", "DGS10": "Federal Reserve / Treasury",
    "MTSO133FMS": "U.S. Treasury", "GDP": "BEA", "DTWEXBGS": "Federal Reserve",
}
DETAILS = {
    "gdp": ("Real GDP growth", "Year over year, %", "Quarterly", "GDPC1", "BEA", "Real GDP level: (quarter / same quarter previous year - 1) x 100"),
    "unemployment": ("Unemployment rate", "Percent", "Monthly", "UNRATE", "BLS", "Seasonally adjusted unemployment rate; no transformation"),
    "pce": ("PCE inflation", "Year over year, %", "Monthly", "PCEPI", "BEA", "PCE price index: (month / same month previous year - 1) x 100"),
    "m2": ("M2 money supply growth", "Year over year, %", "Monthly", "M2SL", "Federal Reserve", "Seasonally adjusted M2: (month / same month previous year - 1) x 100"),
    "fed": ("Effective federal funds rate", "Percent", "Monthly", "FEDFUNDS", "Federal Reserve", "Monthly average of daily effective rates; no transformation"),
    "ten": ("10-year Treasury yield", "Percent", "Daily", "DGS10", "Federal Reserve / Treasury", "Daily constant-maturity yield; no transformation"),
    "spending": ("Total federal outlays / GDP", "Percent of GDP", "Quarterly, trailing 4 quarters", "MTSO133FMS", "U.S. Treasury / BEA", "Trailing 12-month sum of monthly Treasury outlays (millions converted to billions) / quarterly nominal GDP (annualized billions) x 100. Outlays are not seasonally adjusted; this is not an official NIPA spending share."),
    "dollar": ("Nominal broad U.S. dollar index", "Jan 2006 = 100", "Daily", "DTWEXBGS", "Federal Reserve", "Trade-weighted nominal index; rising index indicates dollar appreciation"),
}


def get_series(sid, api_key):
    session = requests.Session()
    retry = Retry(total=2, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retry))
    response = session.get(
        API_URL,
        params={"series_id": sid, "api_key": api_key, "file_type": "json", "observation_start": "1980-01-01"},
        timeout=(6, 20),
    )
    response.raise_for_status()
    payload = response.json()
    if "observations" not in payload:
        raise ValueError(f"Unexpected FRED API response for {sid}: {str(payload)[:160]}")
    observations = payload["observations"]
    frame = pd.DataFrame(observations)
    if frame.empty or not {"date", "value"}.issubset(frame.columns):
        raise ValueError(f"No usable observations for {sid}")
    dates = pd.to_datetime(frame["date"], errors="coerce")
    values = pd.to_numeric(frame["value"], errors="coerce")
    series = pd.Series(values.to_numpy(), index=dates, name=sid).dropna().sort_index()
    series = series.loc[~series.index.isna()]
    if series.empty:
        raise ValueError(f"No numeric observations for {sid}")
    return sid, series


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_all(api_key):
    result, errors = {}, {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(get_series, sid, api_key): sid for sid in SERIES}
        for future in as_completed(futures):
            sid = futures[future]
            try:
                key, values = future.result()
                result[key] = values
            except Exception as exc:
                errors[sid] = f"{type(exc).__name__}: {exc}"
    if errors:
        raise RuntimeError("FRED API retrieval failed for " + ", ".join(errors) + ". Details: " + json.dumps(errors))
    return result, datetime.now(timezone.utc).isoformat(timespec="seconds")


def derive(raw):
    monthly = raw["MTSO133FMS"]
    counts = monthly.resample("QS").count()
    quarterly = (monthly.resample("QS").sum() / 1000).where(counts == 3)
    rolling = quarterly.rolling(4, min_periods=4).sum()
    nominal = raw["GDP"].copy()
    nominal.index = nominal.index.to_period("Q").to_timestamp(how="start")
    spending = (rolling / nominal * 100).dropna()
    return {
        "gdp": raw["GDPC1"].pct_change(4, fill_method=None).mul(100).dropna(),
        "unemployment": raw["UNRATE"],
        "pce": raw["PCEPI"].pct_change(12, fill_method=None).mul(100).dropna(),
        "m2": raw["M2SL"].pct_change(12, fill_method=None).mul(100).dropna(),
        "fed": raw["FEDFUNDS"], "ten": raw["DGS10"],
        "spending": spending, "dollar": raw["DTWEXBGS"],
    }


def chart(key, data, start):
    title, unit, frequency, sid, source, method = DETAILS[key]
    series = data[key]
    visible = series.loc[series.index >= pd.Timestamp(start)]
    st.markdown(f"**{title}**")
    st.caption(f"{unit} · {frequency}")
    if visible.empty:
        st.warning("No observations in the selected range")
        return
    fig = go.Figure(go.Scatter(
        x=visible.index, y=visible.values, mode="lines",
        line={"color": "#3676a6", "width": 2},
        hovertemplate="%{x|%d %b %Y}: %{y:.2f}<extra></extra>",
    ))
    fig.update_layout(height=205, margin=dict(l=5, r=5, t=8, b=0), showlegend=False,
                      template="plotly_white", yaxis_title=None, xaxis_title=None)
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
    latest_date, latest_value = series.index[-1], series.iloc[-1]
    suffix = "" if key == "dollar" else "%"
    st.markdown(f"**{latest_value:,.2f}{suffix}** · Observation: {latest_date:%d %b %Y}")
    st.caption(f"Source: {source} · [FRED {sid}](https://fred.stlouisfed.org/series/{sid})")
    with st.expander("Method and units"):
        st.write(method)
        if key == "spending":
            st.write("Denominator: [BEA nominal GDP](https://fred.stlouisfed.org/series/GDP).")


st.title("United States | Economic Dashboard")
st.write("Economic growth, inflation, monetary and fiscal policy, and the U.S. dollar")
with st.sidebar:
    st.header("Controls")
    years = st.selectbox("Historical window", [5, 10, 20, "All available"], index=1)
    if st.button("Refresh data now"):
        fetch_all.clear()
        st.rerun()
    st.caption("FRED API results are cached for 24 hours. Automatic unattended scheduled refresh is not yet configured.")

api_key = st.secrets.get("FRED_API_KEY")
if not api_key:
    st.error("FRED_API_KEY is missing. Add it to this app's Streamlit Cloud Settings > Secrets.")
    st.stop()

try:
    with st.spinner("Retrieving economic data from the official FRED API..."):
        raw, fetched_at = fetch_all(api_key)
    data = derive(raw)
    st.success(f"Last successful data retrieval: {fetched_at.replace('T', ' ')} UTC")
    start = (pd.Timestamp.now(tz="UTC").tz_localize(None) - pd.DateOffset(years=years)).date() if isinstance(years, int) else pd.Timestamp("1900-01-01").date()
    st.header("Growth, inflation & money")
    for pair in [("gdp", "unemployment"), ("pce", "m2")]:
        for column, key in zip(st.columns(2), pair):
            with column:
                chart(key, data, start)
    st.header("Monetary policy, fiscal policy & exchange rates")
    for pair in [("fed", "ten"), ("spending", "dollar")]:
        for column, key in zip(st.columns(2), pair):
            with column:
                chart(key, data, start)
    with st.expander("Data verification table (raw source observations)"):
        records = [{"FRED series": sid, "Primary source": SOURCES[sid],
                    "Latest raw observation": str(s.index[-1].date()), "Raw value": float(s.iloc[-1]),
                    "Verify at": f"https://fred.stlouisfed.org/series/{sid}"}
                   for sid, s in raw.items()]
        table = pd.DataFrame(records).sort_values("FRED series")
        st.dataframe(table, hide_index=True, use_container_width=True)
        st.download_button("Download raw observation checks (CSV)", table.to_csv(index=False),
                           "observation_checks.csv", "text/csv")
    st.caption("Latest observation dates differ from retrieval time. No observations are extrapolated.")
except Exception as exc:
    st.error(f"Data refresh failed: {exc}")
    st.info("No successful retrieval timestamp is displayed unless all nine underlying series are retrieved.")
