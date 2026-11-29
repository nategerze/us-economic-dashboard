# U.S. Economic Dashboard

Eight charts for a U.S. macroeconomic monitoring assignment. Built with Streamlit, FRED CSV downloads, and Plotly.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

## Deploy

Upload `app.py`, `requirements.txt`, and this README to a public GitHub repository, then create an app at https://share.streamlit.io pointing to `app.py`.

## Refresh behavior

The Streamlit app fetches source data on first load, caches results for 24 hours, and has a `Refresh data now` button to force a new fetch. The displayed UTC timestamp is the time of the last successful retrieval of all nine underlying FRED series, not the latest observation date. **This alone is not an unattended scheduled refresh**; add an external scheduler before submission. An example GitHub Actions scheduled verification workflow is included in `.github/workflows/refresh.yml` and stores an audit log as a workflow artifact. The Streamlit app itself will update its charts when next visited after cache expiry or when the manual button is pressed.

## Source data and methods

| Chart | Series | Original agency | Transformation |
|---|---|---|---|
| Real GDP YoY | GDPC1 | BEA | Quarterly 4-quarter percentage change |
| Unemployment | UNRATE | BLS | Monthly level (%) |
| PCE inflation YoY | PCEPI | BEA | Monthly 12-month percentage change |
| M2 growth YoY | M2SL | Federal Reserve | Monthly 12-month percentage change |
| Fed funds | FEDFUNDS | Federal Reserve | Monthly level (%) |
| 10-year yield | DGS10 | Federal Reserve / Treasury | Daily level (%) |
| Federal outlays / GDP | MTSO133FMS + GDP | Treasury + BEA | Sum trailing 12 months of unadjusted Treasury outlays / nominal quarterly GDP SAAR, both billions |
| Broad dollar | DTWEXBGS | Federal Reserve | Daily index, Jan 2006 = 100, increase = USD appreciation |

Federal outlays / GDP is a trailing-12-month ratio and differs from the fiscal-year outlays/GDP published by OMB. Source numerator is unadjusted, denominator seasonally adjusted annual rate. No annualization of a single month is used.

## Verification steps

1. Open each linked FRED series, compare the date and raw value with the dashboard's verification table. Record the results in `verification.md`.
2. Open GitHub Actions → Scheduled source verification → Run workflow. Wait for a green check and download `refresh-audit` artifact. Compare recorded values and timestamps with the primary FRED series pages.
3. Refresh the Streamlit app manually and capture the last successful retrieval timestamp. A new observation is not required for successful retrieval.

Do not claim source checks or unattended workflow runs have succeeded until personally verified.
