import importlib
import importlib.util
import os
import sys
import types
import warnings

# Must be set before any geemap import so geemap loads the folium backend cleanly.
os.environ.setdefault("USE_FOLIUM", "1")

# Pre-load geemap.basemaps as a module so a Box attribute cannot shadow it.
try:
    _bm_spec = importlib.util.find_spec("geemap.basemaps")
    if _bm_spec is not None and "geemap.basemaps" not in sys.modules:
        _bm = importlib.util.module_from_spec(_bm_spec)
        sys.modules["geemap.basemaps"] = _bm
        _bm_spec.loader.exec_module(_bm)
except Exception:
    pass

try:
    import geemap.foliumap as geemap
except Exception as exc:
    try:
        import folium
        import streamlit.components.v1 as components

        geemap = types.ModuleType("geemap_fallback")

        class Map(folium.Map):
            """Fallback Folium map when geemap.foliumap fails to initialize."""

            def __init__(self, *args, **kwargs):
                kwargs.setdefault("location", [0, 0])
                kwargs.setdefault("zoom_start", 2)
                super().__init__(*args, **kwargs)

            def addLayer(self, ee_object, vis_params=None, name="Layer", shown=True, opacity=1.0):
                warnings.warn(
                    f"geemap.foliumap unavailable ({exc}); Earth Engine layers cannot render yet.",
                    RuntimeWarning,
                    stacklevel=2,
                )

            add_layer = addLayer

            def setCenter(self, lon, lat, zoom=None):
                self.location = [lat, lon]
                if zoom:
                    self.zoom_start = zoom

            def add_colorbar(self, *args, **kwargs):
                pass

            def add_layer_control(self):
                folium.LayerControl().add_to(self)

            def to_streamlit(self, width=None, height=600, **kwargs):
                self.add_layer_control()
                return components.html(self.get_root().render(), width=width, height=height)

        geemap.Map = Map
    except Exception as inner_exc:
        raise ImportError(f"Failed to import geemap.foliumap: {exc}") from inner_exc

__all__ = ["geemap"]
