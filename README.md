# Python Earth Engine Web IDE

A browser-based Google Earth Engine (GEE) Python IDE built with **Streamlit**, **geemap**, and **streamlit-ace**, ready for local use or deployment on **Streamlit Community Cloud**.

## Features
- **Split-screen Python editor** (`streamlit-ace`) with starter templates
- **Interactive GEE map** (`geemap.foliumap` + `streamlit-folium`)
- **Console tab** capturing `print()` output and errors
- **Inspector tab** to click any point on the map and sample pixel values across all added `ee.Image` / `ee.ImageCollection` layers

## Local Setup

```bash
pip install -r requirements.txt
earthengine authenticate
streamlit run app.py
```

If your Earth Engine account requires a Google Cloud Project ID, set `EE_PROJECT_ID`:

```bash
# PowerShell
$env:EE_PROJECT_ID="your-gcp-project-id"
streamlit run app.py
```

## Deploy to Streamlit Community Cloud

1. Push this directory to a GitHub repository.
2. Create a new app on [share.streamlit.io](https://share.streamlit.io/) pointing to `app.py`.
3. In **App Settings → Secrets**, add your GEE service account credentials following `.streamlit/secrets.toml.example`.
