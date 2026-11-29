import io
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import requests
import streamlit as st
import plotly.graph_objects as go
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

st.set_page_config(page_title='U.S. Economic Dashboard', layout='wide')
SERIES = {'GDPC1':'Real GDP','UNRATE':'Unemployment','PCEPI':'PCE prices','M2SL':'M2','FEDFUNDS':'Fed funds','DGS10':'10-year Treasury','MTSO133FMS':'Federal outlays','GDP':'Nominal GDP','DTWEXBGS':'Broad dollar'}
SOURCES = {'GDPC1':'BEA','UNRATE':'BLS','PCEPI':'BEA','M2SL':'Federal Reserve','FEDFUNDS':'Federal Reserve','DGS10':'Federal Reserve / Treasury','MTSO133FMS':'U.S. Treasury','GDP':'BEA','DTWEXBGS':'Federal Reserve'}

def fetch_series(sid):
    session = requests.Session()
    retry = Retry(total=3, connect=3, read=3, backoff_factor=1.5, status_forcelist=[429,500,502,503,504])
    session.mount('https://', HTTPAdapter(max_retries=retry))
    response = session.get('https://fred.stlouisfed.org/graph/fredgraph.csv', params={'id':sid}, timeout=(10,45), headers={'User-Agent':'Mozilla/5.0'})
    response.raise_for_status()
    df = pd.read_csv(io.StringIO(response.text))
    if 'observation_date' in df.columns:
        df = df.rename(columns={'observation_date':'DATE'})
    if 'DATE' not in df.columns or sid not in df.columns:
        raise ValueError(f'Unexpected source format for {sid}: {list(df.columns)}')
    df['DATE'] = pd.to_datetime(df['DATE'])
    df[sid] = pd.to_numeric(df[sid], errors='coerce')
    s = df.set_index('DATE')[sid].dropna().sort_index()
    if s.empty:
        raise ValueError(f'No observations returned for {sid}')
    return sid, s

@st.cache_data(ttl=86400, show_spinner=False)
def fetch_all():
    result, errors = {}, {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {executor.submit(fetch_series, sid):sid for sid in SERIES}
        for future in as_completed(futures):
            sid = futures[future]
            try:
                key, series = future.result()
                result[key] = series
            except Exception as exc:
                errors[sid] = str(exc)
    if errors:
        raise RuntimeError(f'Could not retrieve: {", ".join(errors)}. Details: {errors}')
    return result, datetime.now(timezone.utc).isoformat(timespec='seconds')

def derive(raw):
    # Treasury monthly outlays: NSA, millions. GDP: quarterly SAAR, billions.
    outlays_monthly = raw['MTSO133FMS']
    quarterly_outlays = outlays_monthly.resample('QS').sum(min_count=3) / 1000.0
    quarter_counts = outlays_monthly.resample('QS').count()
    quarterly_outlays = quarterly_outlays.where(quarter_counts == 3)
    rolling_outlays = quarterly_outlays.rolling(4, min_periods=4).sum()
    gdp = raw['GDP'].copy()
    gdp.index = gdp.index.to_period('Q').to_timestamp(how='start')
    spending = (rolling_outlays / gdp * 100).dropna()
    return {
        'gdp':raw['GDPC1'].pct_change(4, fill_method=None).mul(100).dropna(),
        'unemployment':raw['UNRATE'],
        'pce':raw['PCEPI'].pct_change(12, fill_method=None).mul(100).dropna(),
        'm2':raw['M2SL'].pct_change(12, fill_method=None).mul(100).dropna(),
        'fed':raw['FEDFUNDS'],
        'ten':raw['DGS10'],
        'spending':spending,
        'dollar':raw['DTWEXBGS']
    }

DETAILS = {
 'gdp':('Real GDP growth','Year over year, %','Quarterly','GDPC1','BEA','Real GDP level: (quarter / same quarter previous year - 1) x 100'),
 'unemployment':('Unemployment rate','Percent','Monthly','UNRATE','BLS','Seasonally adjusted unemployment rate; no transformation'),
 'pce':('PCE inflation','Year over year, %','Monthly','PCEPI','BEA','PCE price index: (month / same month previous year - 1) x 100'),
 'm2':('M2 money supply growth','Year over year, %','Monthly','M2SL','Federal Reserve','Seasonally adjusted M2: (month / same month previous year - 1) x 100'),
 'fed':('Effective federal funds rate','Percent','Monthly','FEDFUNDS','Federal Reserve','Monthly average of daily effective rates; no transformation'),
 'ten':('10-year Treasury yield','Percent','Daily','DGS10','Federal Reserve / Treasury','Daily constant-maturity yield; no transformation'),
 'spending':('Total federal outlays / GDP','Percent of GDP','Quarterly, trailing 4 quarters','MTSO133FMS','U.S. Treasury / BEA','Trailing 12-month sum of monthly Treasury outlays (converted to billions) / quarterly nominal GDP (annualized, billions) x 100; numerator NSA, denominator SAAR'),
 'dollar':('Nominal broad U.S. dollar index','Jan 2006 = 100','Daily','DTWEXBGS','Federal Reserve','Trade-weighted nominal index; rising index means USD appreciation')
}

def chart(key, data, start):
    title, unit, freq, sid, source, method = DETAILS[key]
    s = data[key].loc[data[key].index >= pd.Timestamp(start)]
    if s.empty:
        st.warning(f'No {title} observations in selected range')
        return
    latest_date, latest_value = s.index[-1], s.iloc[-1]
    st.markdown(f'**{title}**')
    st.caption(f'{unit} | {freq}')
    fig = go.Figure(go.Scatter(x=s.index, y=s.values, mode='lines', line={'color':'#3676a6','width':2}, hovertemplate='%{x|%b %Y}: %{y:.2f}<extra></extra>'))
    fig.update_layout(height=195, margin=dict(l=5,r=5,t=8,b=0), showlegend=False, template='plotly_white', yaxis_title=None, xaxis_title=None)
    st.plotly_chart(fig, use_container_width=True, config={'displayModeBar':False})
    st.markdown(f'**{latest_value:,.2f}{"%" if key != "dollar" else ""}** | {latest_date:%d %b %Y}')
    st.caption(f'Source: {source} | [FRED {sid}](https://fred.stlouisfed.org/series/{sid})')
    with st.expander('Method and units'):
        st.write(method)
        if key == 'spending':
            st.write('GDP denominator: [BEA nominal GDP](https://fred.stlouisfed.org/series/GDP). This is a trailing-12-month cash outlays ratio, not an official seasonally adjusted NIPA expenditure share.')

st.title('United States | Economic Dashboard')
st.write('Economic growth, inflation, monetary and fiscal policy, and the U.S. dollar')
with st.sidebar:
    st.header('Controls')
    years = st.selectbox('Historical window', [5,10,20,'All available'], index=1)
    if st.button('Refresh data now'):
        fetch_all.clear()
        st.rerun()
    st.caption('Data retrieval cached for 24 hours. Scheduled GitHub Actions refresh requires separate configuration.')
try:
    with st.spinner('Retrieving economic data...'):
        raw, fetched_at = fetch_all()
    data = derive(raw)
    st.success(f'Last successful data retrieval: {fetched_at.replace("T"," ")} UTC')
    if isinstance(years, int):
        start = (pd.Timestamp.now(tz='UTC').tz_localize(None) - pd.DateOffset(years=years)).date()
    else:
        start = pd.Timestamp('1900-01-01').date()
    st.header('Growth, inflation & money')
    for row in [('gdp','unemployment'),('pce','m2')]:
        cols = st.columns(2)
        for c,k in zip(cols,row):
            with c: chart(k,data,start)
    st.header('Monetary policy, fiscal policy & exchange rates')
    for row in [('fed','ten'),('spending','dollar')]:
        cols = st.columns(2)
        for c,k in zip(cols,row):
            with c: chart(k,data,start)
    with st.expander('Data verification table (raw source observations)'):
        records = [{'FRED series':sid,'Primary source':SOURCES[sid], 'Latest raw observation':str(s.index[-1].date()), 'Raw value':float(s.iloc[-1]),'Verify at':f'https://fred.stlouisfed.org/series/{sid}'} for sid,s in raw.items()]
        st.dataframe(pd.DataFrame(records), hide_index=True, use_container_width=True)
        st.download_button('Download raw observation checks (CSV)',pd.DataFrame(records).to_csv(index=False),'observation_checks.csv','text/csv')
    st.caption('Data retrieved through FRED from the original agencies. Latest observation dates differ from the refresh timestamp. No values are extrapolated.')
except Exception as exc:
    st.error(f'Data refresh failed: {exc}')
    st.info('No success timestamp is shown unless all source series have been retrieved. Please retry later.')
