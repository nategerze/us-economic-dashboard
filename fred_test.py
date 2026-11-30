
import streamlit as st
import requests

st.title("FRED API Connection Test")

api_key = st.secrets.get("FRED_API_KEY")

if not api_key:
    st.error("FRED API key not found in Streamlit Secrets.")
    st.stop()

url = "https://api.stlouisfed.org/fred/series/observations"

try:
    with st.spinner("Testing FRED connection..."):
        response = requests.get(
            url,
            params={
                "series_id": "UNRATE",
                "api_key": api_key,
                "file_type": "json",
                "sort_order": "desc",
                "limit": 5,
            },
            timeout=15,
        )
        response.raise_for_status()
        observations = response.json()["observations"]

    st.success("FRED API connection successful!")
    st.write("Latest unemployment observations:")
    st.dataframe(observations)

except Exception as e:
    st.error(f"Connection failed: {e}")
