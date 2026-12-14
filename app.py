import contextlib
import io
import json
import os
import traceback

os.environ["USE_FOLIUM"] = "1"

import ee
from geemap_compat import geemap
from google.oauth2 import service_account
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


def _initialize_ee_with_service_account(key_data: str | dict, project_id: str | None = None) -> tuple[bool, str]:
    """Initialize Earth Engine using a service account JSON string or dict."""
    info = json.loads(key_data) if isinstance(key_data, str) else dict(key_data)
    resolved_project = (project_id or info.get("project_id") or "").strip() or None
    creds = service_account.Credentials.from_service_account_info(
        info,
        scopes=["https://www.googleapis.com/auth/earthengine"],
    )
    ee.Initialize(credentials=creds, project=resolved_project)
    return True, f"Service account ({info.get('client_email', 'unknown')}) | project: {resolved_project or 'default'}"


def _try_auto_init_ee() -> tuple[bool, str]:
    """Attempt automatic Earth Engine initialization from secrets, env vars, or local auth."""
    if st.session_state.get("ee_disconnected"):
        return False, "Disconnected by user."

    try:
        gee_secrets = st.secrets.get("gee") if hasattr(st, "secrets") else None
    except Exception:
        gee_secrets = None

    try:
        if gee_secrets and gee_secrets.get("private_key_json"):
            key_data = gee_secrets["private_key_json"]
            if isinstance(key_data, dict):
                key_data = json.dumps(key_data)
            project_id = gee_secrets.get("project_id") or json.loads(key_data).get("project_id")
            return _initialize_ee_with_service_account(key_data, project_id=project_id)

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


def render_login_page(last_error: str = "") -> bool:
    """Render a login/connect screen so users can enter credentials directly in the app."""
    st.subheader("Connect to Google Earth Engine")
    st.write(
        "Enter your **Google Cloud Project ID** and paste a **Service Account JSON key** to connect. "
        "If running locally with prior CLI auth (`earthengine authenticate`), you can also connect using local credentials."
    )

    if last_error and not last_error.startswith("Disconnected"):
        with st.expander("Last auto-connect / connection details", expanded=False):
            st.code(last_error, language="text")

    auth_mode = st.radio(
        "Authentication method",
        options=["Service Account JSON", "Local / Default Credentials"],
        horizontal=True,
        key="ee_auth_mode",
    )

    project_id = st.text_input(
        "Google Cloud Project ID",
        value=st.session_state.get("ee_project_input_val", ""),
        placeholder="e.g. my-gee-project",
        key="ee_project_input",
    )

    sa_json_text = ""
    if auth_mode == "Service Account JSON":
        sa_json_text = st.text_area(
            "Service Account JSON Key",
            height=200,
            placeholder='{"type": "service_account", "project_id": "...", "private_key": "...", "client_email": "..."}',
            key="ee_sa_json_input",
        )

    if st.button("Connect & Open IDE", type="primary"):
        clean_project = project_id.strip() or None
        try:
            if auth_mode == "Service Account JSON":
                if not sa_json_text.strip():
                    st.error("Please paste your Service Account JSON key.")
                    return False
                ok, status_msg = _initialize_ee_with_service_account(sa_json_text, project_id=clean_project)
            else:
                if clean_project:
                    ee.Initialize(project=clean_project)
                    ok, status_msg = True, f"Initialized with local credentials (project: {clean_project})"
                else:
                    ee.Initialize()
                    ok, status_msg = True, "Initialized with default local Earth Engine credentials"

            if ok:
                st.session_state["ee_ready"] = True
                st.session_state["ee_status"] = status_msg
                st.session_state["ee_disconnected"] = False
                st.session_state["ee_project_input_val"] = clean_project or ""
                st.rerun()
        except Exception as exc:
            st.error(f"Connection failed: {exc}")
            return False

    return False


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

if not st.session_state.get("ee_ready"):
    auto_ok, auto_msg = _try_auto_init_ee()
    if auto_ok:
        st.session_state["ee_ready"] = True
        st.session_state["ee_status"] = auto_msg
    else:
        if not render_login_page(auto_msg):
            st.stop()

status_col, action_col = st.columns([5, 1])
with status_col:
    st.caption(f"GEE Status: {st.session_state.get('ee_status', 'Connected')}")
with action_col:
    if st.button("Switch / Disconnect", use_container_width=True):
        st.session_state["ee_ready"] = False
        st.session_state["ee_disconnected"] = True
        st.rerun()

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
