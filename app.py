import contextlib
import io
import json
import os
import traceback

os.environ["USE_FOLIUM"] = "1"

import ee
import geemap.foliumap as geemap
import streamlit as st
from streamlit_ace import st_ace
from streamlit_folium import st_folium

st.set_page_config(layout="wide", page_title="Python GEE Code Editor", page_icon="🌍")

SAMPLE_SCRIPTS = {
    "SRTM Elevation": """# Define a map object 'm' to render on the right
m = geemap.Map(center=[13.0, 75.5], zoom=8)

# Load SRTM Digital Elevation Model
dem = ee.Image("USGS/SRTMGL1_003")
vis_params = {
    "min": 0,
    "max": 2000,
    "palette": ["006633", "E5FFCC", "662A00", "D8D8D8", "F5F5F5"],
}
m.add_layer(dem, vis_params, "SRTM Elevation")

print("Loaded USGS/SRTMGL1_003")
print("Bands:", dem.bandNames().getInfo())
""",
    "Sentinel-2 NDVI": """# Compute median NDVI over a region using Sentinel-2 SR
point = ee.Geometry.Point([77.5946, 12.9716])
m = geemap.Map(center=[12.9716, 77.5946], zoom=11)

s2 = (
    ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
    .filterBounds(point)
    .filterDate("2024-01-01", "2024-04-01")
    .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 15))
    .median()
)

ndvi = s2.normalizedDifference(["B8", "B4"]).rename("NDVI")
m.add_layer(s2, {"bands": ["B4", "B3", "B2"], "min": 0, "max": 3000}, "Sentinel-2 RGB")
m.add_layer(
    ndvi,
    {"min": -0.2, "max": 0.8, "palette": ["brown", "yellow", "green"]},
    "NDVI",
)

print("Image count:", ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
      .filterBounds(point)
      .filterDate("2024-01-01", "2024-04-01")
      .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 15))
      .size()
      .getInfo())
""",
    "Blank": """m = geemap.Map(center=[20.0, 0.0], zoom=2)
print("Ready.")
""",
}


@st.cache_resource
def init_ee() -> tuple[bool, str]:
    """Initialize Google Earth Engine from Streamlit secrets or local credentials."""
    try:
        gee_secrets = st.secrets.get("gee") if hasattr(st, "secrets") else None
    except Exception:
        gee_secrets = None

    try:
        if gee_secrets and gee_secrets.get("private_key_json"):
            key_data = gee_secrets["private_key_json"]
            if isinstance(key_data, dict):
                key_data = json.dumps(key_data)
            service_account = gee_secrets.get("service_account") or json.loads(key_data).get("client_email")
            project_id = gee_secrets.get("project_id") or json.loads(key_data).get("project_id")
            credentials = ee.ServiceAccountCredentials(service_account, key_data=key_data)
            ee.Initialize(credentials=credentials, project=project_id)
            return True, f"Authenticated via service account (project: {project_id})"

        project_id = (
            (gee_secrets.get("project_id") if gee_secrets else None)
            or os.environ.get("EE_PROJECT_ID")
            or os.environ.get("GOOGLE_CLOUD_PROJECT")
        )
        if project_id:
            ee.Initialize(project=project_id)
            return True, f"Initialized with project: {project_id}"

        ee.Initialize()
        return True, "Initialized with default local Earth Engine credentials"
    except Exception as exc:
        return False, str(exc)


class TrackedMap(geemap.Map):
    """geemap.foliumap.Map subclass that records Earth Engine layers for pixel inspection."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.tracked_layers: dict[str, ee.Element] = {}

    def add_layer(self, ee_object, vis_params=None, name=None, shown=True, opacity=1.0):
        layer_name = name or f"Layer {len(self.tracked_layers) + 1}"
        if isinstance(ee_object, (ee.Image, ee.ImageCollection)):
            self.tracked_layers[layer_name] = ee_object
        return super().add_layer(ee_object, vis_params=vis_params, name=layer_name, shown=shown, opacity=opacity)

    addLayer = add_layer


class TrackedGeemapModule:
    """Proxy for geemap.foliumap that uses TrackedMap for geemap.Map."""

    def __init__(self):
        self._base = geemap

    def Map(self, *args, **kwargs):
        return TrackedMap(*args, **kwargs)

    def __getattr__(self, item):
        return getattr(self._base, item)


def execute_script(code: str) -> dict:
    """Execute user Python script and capture stdout/stderr, map, and tracked layers."""
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    local_vars = {"ee": ee, "geemap": TrackedGeemapModule()}

    try:
        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            exec(code, {}, local_vars)
        map_obj = local_vars.get("m")
        tracked = getattr(map_obj, "tracked_layers", {}) if map_obj is not None else {}
        return {
            "map": map_obj,
            "tracked_layers": tracked,
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "error": None,
        }
    except Exception:
        return {
            "map": None,
            "tracked_layers": {},
            "stdout": stdout_buf.getvalue(),
            "stderr": stderr_buf.getvalue(),
            "error": traceback.format_exc(),
        }


def inspect_point(tracked_layers: dict, lat: float, lng: float, scale: int = 30) -> dict[str, dict]:
    """Sample all tracked Earth Engine images at the given coordinates."""
    point = ee.Geometry.Point([lng, lat])
    results = {}
    for name, obj in tracked_layers.items():
        try:
            image = obj.mosaic() if isinstance(obj, ee.ImageCollection) else obj
            values = image.reduceRegion(
                reducer=ee.Reducer.first(),
                geometry=point,
                scale=scale,
                bestEffort=True,
            ).getInfo()
            results[name] = values or {"info": "No data at this location"}
        except Exception as exc:
            results[name] = {"error": str(exc)}
    return results


st.title("🌍 Python Earth Engine Web IDE")

ee_ok, ee_status = init_ee()
if ee_ok:
    st.caption(f"GEE Status: {ee_status}")
else:
    st.error(
        "Google Earth Engine is not initialized.\n\n"
        "- **Local:** Run `earthengine authenticate` in your terminal and set `EE_PROJECT_ID` if needed.\n"
        "- **Streamlit Cloud:** Add `[gee]` credentials in **App Settings → Secrets** (see `.streamlit/secrets.toml.example`).\n\n"
        f"Details: `{ee_status}`"
    )
    st.stop()

if "preset" not in st.session_state:
    st.session_state.preset = "SRTM Elevation"
if "editor_code" not in st.session_state:
    st.session_state.editor_code = SAMPLE_SCRIPTS[st.session_state.preset]
if "run_result" not in st.session_state:
    st.session_state.run_result = execute_script(st.session_state.editor_code)
if "last_clicked" not in st.session_state:
    st.session_state.last_clicked = None

col_editor, col_output = st.columns([1, 1.3], gap="medium")

with col_editor:
    st.subheader("Python Script")
    selected_preset = st.selectbox(
        "Starter Template",
        options=list(SAMPLE_SCRIPTS.keys()),
        index=list(SAMPLE_SCRIPTS.keys()).index(st.session_state.preset),
        label_visibility="collapsed",
    )
    if selected_preset != st.session_state.preset:
        st.session_state.preset = selected_preset
        st.session_state.editor_code = SAMPLE_SCRIPTS[selected_preset]
        st.rerun()

    code = st_ace(
        value=st.session_state.editor_code,
        language="python",
        theme="monokai",
        height=520,
        key=f"gee_editor_{st.session_state.preset}",
        auto_update=True,
    )
    st.session_state.editor_code = code

    if st.button("▶ Run Script", type="primary", use_container_width=True):
        st.session_state.run_result = execute_script(code)
        st.session_state.last_clicked = None

with col_output:
    result = st.session_state.run_result
    tab_map, tab_console, tab_inspector = st.tabs(["🗺️ Map", "🖥️ Console", "🔍 Inspector"])

    with tab_map:
        if result["error"]:
            st.error(f"Execution Error:\n```python\n{result['error']}\n```")
        elif result["map"] is not None:
            map_data = st_folium(
                result["map"],
                height=540,
                width=None,
                use_container_width=True,
                key="gee_map",
                returned_objects=["last_clicked"],
            )
            if map_data and map_data.get("last_clicked"):
                st.session_state.last_clicked = map_data["last_clicked"]
            if st.session_state.last_clicked:
                lat = st.session_state.last_clicked["lat"]
                lng = st.session_state.last_clicked["lng"]
                st.caption(f"Last clicked: `lat={lat:.5f}, lng={lng:.5f}` — open **Inspector** tab to sample layers.")
        else:
            st.warning("Create a `geemap.Map()` named `m` in your script to display it.")

    with tab_console:
        if result["stdout"]:
            st.code(result["stdout"], language="text")
        if result["stderr"]:
            st.warning(result["stderr"])
        if result["error"]:
            st.error(result["error"])
        if not result["stdout"] and not result["stderr"] and not result["error"]:
            st.info("No console output. Use `print(...)` in your script to log values here.")

    with tab_inspector:
        clicked = st.session_state.last_clicked
        tracked = result.get("tracked_layers", {})
        if not clicked:
            st.info("Click anywhere on the map in the **Map** tab to inspect pixel values.")
        elif not tracked:
            st.warning("No `ee.Image` or `ee.ImageCollection` layers were added to `m` via `m.add_layer(...)`.")
        else:
            lat, lng = clicked["lat"], clicked["lng"]
            st.markdown(f"**Point:** `lat={lat:.5f}, lng={lng:.5f}`")
            scale = st.number_input("Sampling scale (meters)", min_value=1, max_value=10000, value=30, step=10)
            with st.spinner("Sampling Earth Engine layers..."):
                sampled = inspect_point(tracked, lat, lng, scale=int(scale))
            for layer_name, vals in sampled.items():
                st.markdown(f"**{layer_name}**")
                st.json(vals)
