"""US economic dashboard: FRED API, monthly Treasury curve and bilateral real FX."""
import json
import io
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

st.set_page_config(page_title='U.S. Economic Dashboard', layout='wide')
API_URL = 'https://api.stlouisfed.org/fred/series/observations'
BASE = ['GDPC1', 'UNRATE', 'PCEPI', 'M2SL', 'FEDFUNDS', 'DGS10']
MATURITIES = [('1M','DGS1MO',1/12),('3M','DGS3MO',.25),('6M','DGS6MO',.5),('1Y','DGS1',1),('2Y','DGS2',2),('3Y','DGS3',3),('5Y','DGS5',5),('7Y','DGS7',7),('10Y','DGS10',10),('20Y','DGS20',20),('30Y','DGS30',30)]
# Exchange rates: the first two are USD per foreign unit; the others foreign units per USD.
COUNTRIES = {
    'Euro area (EUR)': {'fx':'DEXUSEU','cpi':['CP0000EZ19M086NEST','CPALTT01EZM661S'],'usd_per_foreign':True},
    'Japan (JPY)': {'fx':'DEXJPUS','cpi':['JPNCPIALLMINMEI','CPALTT01JPM661S'],'usd_per_foreign':False},
    'United Kingdom (GBP)': {'fx':'DEXUSUK','cpi':['GBRCPIALLMINMEI','CPALTT01GBM661S'],'usd_per_foreign':True},
    'China (CNY)': {'fx':'DEXCHUS','cpi':['CHNCPIALLMINMEI','CPALTT01CNM661S'],'usd_per_foreign':False},
    'Canada (CAD)': {'fx':'DEXCAUS','cpi':['CANCPIALLMINMEI','CPALTT01CAM661S'],'usd_per_foreign':False},
}
DETAILS = {
 'gdp':('Real GDP','Year over year, %','Quarterly','GDPC1','BEA','Quarterly real GDP level, change from same quarter one year earlier.'),
 'unemployment':('Unemployment rate','Percent','Monthly','UNRATE','BLS','Seasonally adjusted unemployment rate.'),
 'pce':('PCE inflation','Year over year, %','Monthly','PCEPI','BEA','PCE price index, change from same month one year earlier.'),
 'm2':('M2 Money Supply','Year over year, %','Monthly','M2SL','Federal Reserve','Seasonally adjusted M2, change from same month one year earlier.'),
 'fed':('Federal Funds Rate','Percent','Monthly','FEDFUNDS','Federal Reserve','Monthly average of effective federal funds rate.'),
 'ten':('10-year Treasury yield','Percent','Daily','DGS10','Federal Reserve / Treasury','Daily constant-maturity yield.'),
}

def request_series(sid, api_key, frequency=None):
    session = requests.Session()
    retry = Retry(total=2, backoff_factor=.6, status_forcelist=[429,500,502,503,504])
    session.mount('https://', HTTPAdapter(max_retries=retry))
    params = {'series_id':sid,'api_key':api_key,'file_type':'json','observation_start':'1998-01-01'}
    if frequency:
        params['frequency'] = frequency
        params['aggregation_method'] = 'avg'
    response = session.get(API_URL, params=params, timeout=(8,22))
    response.raise_for_status()
    payload = response.json()
    if 'observations' not in payload:
        raise ValueError(f'{sid}: {str(payload)[:120]}')
    df = pd.DataFrame(payload['observations'])
    if df.empty or not {'date','value'}.issubset(df.columns):
        raise ValueError(f'No observations returned for {sid}')
    s = pd.Series(pd.to_numeric(df['value'],errors='coerce').to_numpy(), index=pd.to_datetime(df['date']),name=sid).dropna().sort_index()
    if s.empty:
        raise ValueError(f'No numeric values for {sid}')
    return s

@st.cache_data(ttl=86400, show_spinner=False)
def fetch_base(api_key):
    result, errors = {}, {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {pool.submit(request_series,sid,api_key):sid for sid in BASE}
        for task in as_completed(tasks):
            sid=tasks[task]
            try: result[sid]=task.result()
            except Exception as exc: errors[sid]=str(exc)
    if errors: raise RuntimeError('FRED base-series retrieval failed: '+json.dumps(errors))
    return result, datetime.now(timezone.utc).isoformat(timespec='seconds')

@st.cache_data(ttl=86400, show_spinner=False)
def fetch_curve(api_key):
    result, errors={},{}
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks={pool.submit(request_series,sid,api_key,'m'):sid for _,sid,_ in MATURITIES}
        for task in as_completed(tasks):
            sid=tasks[task]
            try: result[sid]=task.result()
            except Exception as exc: errors[sid]=str(exc)
    if errors: raise RuntimeError('Yield-curve retrieval failed: '+json.dumps(errors))
    frame=pd.concat({sid:s for sid,s in result.items()},axis=1)
    frame.index=frame.index.to_period('M')
    frame=frame.groupby(level=0).last().sort_index()
    return frame, datetime.now(timezone.utc).isoformat(timespec='seconds')

@st.cache_data(ttl=86400, show_spinner=False)
def fetch_fx(api_key,country):
    config=COUNTRIES[country]
    fx=request_series(config['fx'],api_key,'m')
    us_cpi=request_series('CPIAUCSL',api_key)
    last_error=''
    foreign_cpi=None
    used=None
    for sid in config['cpi']:
        try:
            foreign_cpi=request_series(sid,api_key)
            used=sid
            break
        except Exception as exc: last_error=str(exc)
    if foreign_cpi is None:
        raise RuntimeError(f'No working foreign CPI series for {country}: {last_error}')
    def month_series(s):
        t=s.copy()
        t.index=t.index.to_period('M')
        return t.groupby(level=0).last()
    aligned=pd.concat({'fx':month_series(fx),'us':month_series(us_cpi),'foreign':month_series(foreign_cpi)},axis=1).dropna()
    aligned=aligned[(aligned>0).all(axis=1)]
    if aligned.empty: raise ValueError(f'No overlapping positive exchange-rate/CPI data for {country}')
    nominal=1/aligned['fx'] if config['usd_per_foreign'] else aligned['fx']
    # USD real appreciation convention: foreign currency per USD * US prices / foreign prices.
    real=nominal*aligned['us']/aligned['foreign']
    baseline=real.loc[(real.index>=pd.Period('2000-01','M')) & (real.index<=pd.Period('2019-12','M'))]
    if len(baseline)<100:
        raise ValueError(f'Insufficient data for fixed 2000-2019 historical mean ({len(baseline)} months)')
    index=(real/baseline.mean()*100)
    verification=aligned.copy()
    verification.columns=['Nominal FX (source quotation)','US CPI (CPIAUCSL)',f'Foreign CPI ({used})']
    verification['Foreign currency per USD']=nominal
    verification['Unrebased real USD rate']=real
    verification['2000-2019 real rate baseline mean']=float(baseline.mean())
    verification['Real USD index (baseline mean=100)']=index
    verification.index=verification.index.to_timestamp()
    verification.index.name='Observation month'
    index.index=index.index.to_timestamp()
    return index, used, datetime.now(timezone.utc).isoformat(timespec='seconds'), verification

def derive(raw):
    return {'gdp':raw['GDPC1'].pct_change(4,fill_method=None).mul(100).dropna(),
            'unemployment':raw['UNRATE'],
            'pce':raw['PCEPI'].pct_change(12,fill_method=None).mul(100).dropna(),
            'm2':raw['M2SL'].pct_change(12,fill_method=None).mul(100).dropna(),
            'fed':raw['FEDFUNDS'],'ten':raw['DGS10']}

def historical_chart(key,data,start):
    title,unit,frequency,sid,source,method=DETAILS[key]
    s=data[key]
    visible=s.loc[s.index>=pd.Timestamp(start)]
    st.markdown(f'**{title}**')
    st.caption(f'{unit} · {frequency}')
    if visible.empty:
        st.warning('No observations in selected window')
        return
    hover_labels = ([f'Q{date.quarter} {date.year}' for date in visible.index]
                    if key == 'gdp' else
                    [date.strftime('%b %Y') if frequency == 'Monthly' else date.strftime('%d %b %Y')
                     for date in visible.index])
    fig=go.Figure(go.Scatter(x=visible.index,y=visible.values,mode='lines',customdata=hover_labels,line={'color':'#3676a6','width':2},hovertemplate='%{customdata}: %{y:.2f}%<extra></extra>'))
    lower=min(0.0,float(visible.min()))
    upper=max(0.0,float(visible.max()))
    pad=max((upper-lower)*.08,.2)
    fig.update_yaxes(range=[lower-pad if lower<0 else 0,upper+pad],zeroline=True,zerolinecolor='#667085',zerolinewidth=1)
    fig.update_layout(height=210,margin=dict(l=8,r=8,t=8,b=0),showlegend=False,template='plotly_white',xaxis_title=None,yaxis_title=None)
    st.plotly_chart(fig,use_container_width=True,config={'displayModeBar':False})
    observation = (f'Q{s.index[-1].quarter} {s.index[-1].year}' if frequency == 'Quarterly' else s.index[-1].strftime('%b %Y') if frequency == 'Monthly' else s.index[-1].strftime('%d %b %Y'))
    st.markdown(f'**{s.iloc[-1]:,.2f}%** · Observation: {observation}')
    st.caption(f'Source: {source} · [FRED {sid}](https://fred.stlouisfed.org/series/{sid})')
    with st.expander('Method and units'): st.write(method)

def yield_curve_chart(frame):
    st.markdown('**U.S. Treasury yield curve**')
    st.caption('Monthly average constant-maturity yields · Percent')
    completed=pd.Period(pd.Timestamp.now().date(),freq='M')-1
    complete=frame.loc[frame.index<=completed]
    needed=[sid for _,sid,_ in MATURITIES]
    available=complete.dropna(subset=needed)
    if available.empty:
        st.warning('No month has all 11 maturities available.')
        return
    months=list(available.index)
    chosen=st.selectbox('Yield curve observation month',months[::-1],format_func=lambda p:p.strftime('%b %Y'),key='curve_month')
    st.session_state['verification_curve']=(frame,chosen)
    comparison_options=[None]+[p for p in months[::-1] if p != chosen]
    default_month=chosen-12
    default_index=comparison_options.index(default_month) if default_month in comparison_options else 0
    earlier=st.selectbox('Compare with',comparison_options,index=default_index,format_func=lambda p: 'No comparison' if p is None else p.strftime('%b %Y'),key='curve_compare')
    previous=available.loc[earlier] if earlier is not None else None
    xs=[x for _,_,x in MATURITIES]
    labels=[label for label,_,_ in MATURITIES]
    ys=[float(available.loc[chosen,sid]) for _,sid,_ in MATURITIES]
    fig=go.Figure()
    if previous is not None:
        fig.add_trace(go.Scatter(x=xs,y=[float(previous[sid]) for _,sid,_ in MATURITIES],mode='lines+markers',name=earlier.strftime('%b %Y'),line={'color':'#9aa5b1','dash':'dash'},text=labels,hovertemplate='%{text}: %{y:.2f}%<extra>%{fullData.name}</extra>'))
    fig.add_trace(go.Scatter(x=xs,y=ys,mode='lines+markers',name=chosen.strftime('%b %Y'),line={'color':'#3676a6','width':3},text=labels,hovertemplate='%{text}: %{y:.2f}%<extra>%{fullData.name}</extra>'))
    # Retain all eleven observations and hover labels; show only spaced-out tick labels.
    shown={'3M','2Y','5Y','10Y','20Y','30Y'}
    fig.update_xaxes(tickvals=[x for label,_,x in MATURITIES if label in shown],ticktext=[label for label,_,x in MATURITIES if label in shown],title='Maturity',tickangle=0)
    fig.update_yaxes(range=[min(0,min(ys),min(previous[needed]) if previous is not None else 0),max(ys+[float(previous[sid]) for sid in needed] if previous is not None else ys)*1.1],title='Yield (%)',zeroline=True)
    fig.update_layout(height=245,margin=dict(l=5,r=5,t=12,b=10),template='plotly_white',legend={'orientation':'h','y':1.2})
    st.plotly_chart(fig,use_container_width=True,config={'displayModeBar':False})
    st.caption('Source: Federal Reserve / U.S. Treasury · [FRED DGS10](https://fred.stlouisfed.org/series/DGS10) and other constant-maturity yields')
    with st.expander('Method and units'):
        st.write('Each point is the FRED monthly average of daily Treasury constant-maturity yields. Use the comparison dropdown to select any other month with complete maturity data, or no comparison. The most recent incomplete calendar month is excluded.')

def real_fx_chart(api_key,start):
    st.markdown('**Real Exchange Rate vs. Major Currencies**')
    st.caption('Index · Jan 2000–Dec 2019 average = 100 · Monthly')
    country=st.selectbox('Compare the U.S. dollar with',list(COUNTRIES),index=0,key='fx_country')
    try:
        with st.spinner(f'Retrieving {country} exchange-rate and CPI data...'):
            s,cpi_sid,fx_time,fx_inputs=fetch_fx(api_key,country)
        st.session_state["verification_fx"]=(country,cpi_sid,fx_time,fx_inputs)
        visible=s.loc[s.index>=pd.Timestamp(start)]
        if visible.empty:
            st.warning('No observations in selected window')
            return fx_time
        fig=go.Figure(go.Scatter(x=visible.index,y=visible.values,mode='lines',line={'color':'#3676a6','width':2},hovertemplate='%{x|%b %Y}: %{y:.2f}<extra></extra>'))
        fig.add_hline(y=100,line_dash='dash',line_color='#777',annotation_text='Historical mean = 100')
        deviation=max(abs(float(visible.min())-100),abs(float(visible.max())-100))
        half_range=max(deviation*1.12,2)
        fig.update_yaxes(range=[100-half_range,100+half_range],title=None)
        fig.update_layout(height=245,margin=dict(l=5,r=5,t=12,b=0),template='plotly_white',showlegend=False)
        st.plotly_chart(fig,use_container_width=True,config={'displayModeBar':False})
        st.markdown(f'**{s.iloc[-1]:.2f}** · Observation: {s.index[-1]:%b %Y}')
        cfg=COUNTRIES[country]
        st.caption(f'Nominal FX quotation used: {COUNTRIES[country]["fx"]} · ' + ('USD per unit of foreign currency (inverted for calculation)' if cfg['usd_per_foreign'] else 'foreign currency units per USD') + '. Calculation uses foreign currency units per USD.')
        st.caption(f'Source: Federal Reserve FX, U.S. BLS CPI, foreign CPI · [FX](https://fred.stlouisfed.org/series/{cfg["fx"]}) · [U.S. CPI](https://fred.stlouisfed.org/series/CPIAUCSL) · [Foreign CPI](https://fred.stlouisfed.org/series/{cpi_sid})')
        with st.expander('Method and interpretation'):
            st.write('The real exchange rate measures the value of the U.S. dollar relative to the selected currency, adjusted for differences in consumer prices between the two economies.')
            st.write('**Calculation:** We express the nominal exchange rate as units of the selected foreign currency per U.S. dollar and adjust it by the ratio of U.S. CPI to foreign CPI. If the original quote is USD per foreign currency, we invert it first.')
            st.write('**Normalization:** We rescale the resulting series so its average from January 2000 through December 2019 equals 100.')
            st.write('**Interpretation:** Above 100 means the dollar is stronger in real terms than its 2000–2019 average; below 100 means it is weaker. A rising index indicates real U.S. dollar appreciation.')
            st.caption('CPI series can differ in seasonal adjustment and methodology. The historical average is a comparison benchmark, not a fair-value estimate.')
        return fx_time
    except Exception as exc:
        st.warning(f'Real exchange-rate chart unavailable for {country}: {exc}')
        return None

st.title('United States | Economic Dashboard')
st.write('Economic growth, inflation, monetary policy, the Treasury yield curve, and bilateral real exchange rates')
# Default to ten years of history; users can choose a custom start date in the sidebar.
today = pd.Timestamp.now(tz='UTC').date()
default_start = (pd.Timestamp(today) - pd.DateOffset(years=10)).date()
with st.sidebar:
    st.header('Controls')
    start = st.date_input(
        'Chart start date',
        value=default_start,
        min_value=pd.Timestamp('1998-01-01').date(),
        max_value=today,
        help='Applies to historical charts. Treasury yield-curve comparison dates are selected separately.',
    )
    if st.button('Refresh data now'):
        fetch_base.clear();fetch_curve.clear();fetch_fx.clear();st.rerun()
    st.caption('FRED API data are cached for 24 hours while the app runs. Unattended scheduled refresh still needs to be configured and verified.')
api_key=st.secrets.get('FRED_API_KEY')
if not api_key:
    st.error('FRED_API_KEY missing. Add it to this app\'s Streamlit Cloud Secrets.')
    st.stop()
try:
    with st.spinner('Retrieving U.S. economic data...'):
        raw,base_time=fetch_base(api_key)
    data=derive(raw)
    st.success(f'Last successful core data retrieval: {base_time.replace("T"," ")} UTC')
    st.header('Growth & Inflation')
    for pair in [('gdp','unemployment'),('pce','m2')]:
        for col,key in zip(st.columns(2),pair):
            with col: historical_chart(key,data,start)
    st.header('Interest & Exchange Rates')
    for col,key in zip(st.columns(2),('fed','ten')):
        with col: historical_chart(key,data,start)
    left,right=st.columns(2)
    with left:
        try:
            with st.spinner('Retrieving monthly Treasury yield curve...'):
                curve,curve_time=fetch_curve(api_key)
            yield_curve_chart(curve)
            st.caption(f'Yield-curve data retrieved: {curve_time.replace("T"," ")} UTC')
        except Exception as exc: st.warning(f'Yield curve unavailable: {exc}')
    with right:
        fx_time=real_fx_chart(api_key,start)
        if fx_time: st.caption(f'Real FX data retrieved: {fx_time.replace("T"," ")} UTC')
    with st.expander('Raw source verification: core indicators'):
        table=pd.DataFrame([{'FRED series':sid,'Latest observation':str(s.index[-1].date()),'Value':float(s.iloc[-1]),'Verify':f'https://fred.stlouisfed.org/series/{sid}'} for sid,s in raw.items()])
        st.dataframe(table,hide_index=True,use_container_width=True)
        st.download_button('Download observation checks',table.to_csv(index=False),'observation_checks.csv','text/csv')
    st.subheader('Download verification data')
    st.caption('One ZIP includes the original FRED observations, calculated indicators, all 11 monthly Treasury maturities for the selected curve month, and the CPI/FX inputs used for the selected currency. Choose your curve month and currency above before downloading.')
    try:
        def csv_bytes(df):
            return df.to_csv(index=True).encode('utf-8-sig')
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as z:
            core=pd.concat({sid:series for sid,series in sorted(raw.items())},axis=1)
            core.index.name='Observation date'
            z.writestr('01_core_raw_FRED_series.csv',csv_bytes(core))
            calculated=pd.concat({key:series for key,series in data.items()},axis=1)
            calculated.index.name='Observation date'
            z.writestr('02_calculated_dashboard_indicators.csv',csv_bytes(calculated))
            if 'verification_curve' in st.session_state:
                frame,chosen=st.session_state['verification_curve']
                rows=[]
                for label,sid,years in MATURITIES:
                    rows.append({'Observation month':str(chosen),'Maturity':label,'FRED series':sid,
                                 'Monthly average yield (%)':frame.loc[chosen,sid],
                                 'Source URL':f'https://fred.stlouisfed.org/series/{sid}'})
                z.writestr('03_selected_Treasury_yield_curve.csv',pd.DataFrame(rows).to_csv(index=False).encode('utf-8-sig'))
                monthly=frame.copy()
                monthly.index=monthly.index.astype(str)
                monthly.index.name='Observation month'
                z.writestr('04_all_monthly_Treasury_yields.csv',csv_bytes(monthly))
            if 'verification_fx' in st.session_state:
                country,cpi_sid,fx_time,fx_inputs=st.session_state['verification_fx']
                z.writestr('05_selected_real_exchange_rate_inputs_and_calculation.csv',csv_bytes(fx_inputs))
                cfg=COUNTRIES[country]
                note=(f'Selected country: {country}\nNominal FX series: {cfg["fx"]}\n'
                      f'Foreign CPI series: {cpi_sid}\nUS CPI series: CPIAUCSL\n'
                      f'Source FX quotation: {"USD per foreign unit" if cfg["usd_per_foreign"] else "foreign units per USD"}\n'
                      'Calculation: foreign units per USD * US CPI / foreign CPI.\n'
                      'Index = 100 * unrebased real USD rate / arithmetic mean of Jan 2000-Dec 2019 real rates.\n'
                      'Higher index = real USD appreciation.\n'
                      f'FX data retrieval UTC: {fx_time}\n')
                z.writestr('06_exchange_rate_method.txt',note)
            z.writestr('README_verification.txt',
                'Files contain observations used by this running dashboard, not independent source confirmation.\n'
                'Compare one row per underlying FRED series against its original source.\n'
                'Treasury curve monthly values are FRED averages of daily constant-maturity yields.\n'
                'The selected FX file contains all monthly inputs and calculations for the country shown above.\n'
                'The November 2026 Treasury curve becomes selectable only once November is a completed calendar month and data exist.\n'
                f'Core retrieval UTC: {base_time}\n')
        st.download_button('Download complete verification data (ZIP)',archive.getvalue(),
                           file_name='us_economic_dashboard_verification.zip',mime='application/zip')
    except Exception as exc:
        st.warning(f'Could not assemble verification download: {exc}')
    st.caption('Observation dates and successful retrieval timestamps are distinct. No values are extrapolated.')
except Exception as exc:
    st.error(f'Core data retrieval failed: {exc}')
