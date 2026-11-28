"""Streamlit dashboard for the earthquake data pipeline.

Run from the project folder:
    streamlit run src/dashboard.py

Streamlit runs this whole script again every time a filter changes.
The data is read from the database once and kept in a cache; the filters
are applied in pandas, so moving a slider does not query the database.
"""

from pathlib import Path

import altair as alt
import pandas as pd
import pydeck as pdk
import streamlit as st

from db import get_connection

# Files made by src/model.py: the cluster map (images/) and the cluster
# table (results/). Both come from the same run, so their cluster ids match.
PROJECT_DIR = Path(__file__).resolve().parent.parent
CLUSTER_MAP = PROJECT_DIR / "images" / "clusters_map.png"
CLUSTER_TABLE = PROJECT_DIR / "results" / "clusters.csv"

# Default filters: the complete part of the catalog (query 1 in sql/analysis.sql).
DEFAULT_MIN_MAGNITUDE = 4.5
DEFAULT_START_YEAR = 1973
MAGNITUDE_RANGE = (2.5, 8.0)  # smallest and largest value the filter allows

# The database keeps times in UTC (as USGS sends them). The dashboard shows
# them in Turkish time. "Europe/Istanbul" also knows the old summer-time
# rules (UTC+2 in winter before 2016), so old earthquakes get the right hour.
DISPLAY_TIMEZONE = "Europe/Istanbul"

# Page of one event on the USGS website.
USGS_EVENT_URL = "https://earthquake.usgs.gov/earthquakes/eventpage/{}"

# Map view at start: centred on Turkey, zoomed out enough to show the whole box.
# min_zoom: how far out the map can be zoomed. At zoom z the whole world is
# 512 * 2**z pixels wide; when it is narrower than the map, the basemap repeats
# the world side by side (three copies of the continents, earthquakes only in
# one). At zoom 3 the world is 4096 px wide, wider than any screen.
MAP_CENTER = {"latitude": 39.0, "longitude": 34.75, "zoom": 4.6, "min_zoom": 3}

# Smallest radius, in screen pixels, of the area around each earthquake that
# reacts to the mouse (the drawn dot can be as small as 2 px).
HIT_RADIUS_PX = 7

# Width of each summary box at the top, in pixels: enough for a date like
# 2026-11-24 in the large metric font.
SUMMARY_WIDTH = 240

# How long the cached data is kept, in seconds. After that the next page
# load reads the database again, so the daily update shows up.
CACHE_SECONDS = 3600

SELECT_EVENTS = """
    SELECT earthquake_id, preferred_id, time, mag, mag_type, place, type,
           latitude, longitude, depth
    FROM earthquake_current
"""

# Columns shown in the tables, with readable names.
TABLE_COLUMNS = {
    "time": "Time (Turkey)",
    "mag": "Magnitude",
    "mag_type": "Scale",
    "place": "Place",
    "depth": "Depth (km)",
}

# How each table column is drawn: one decimal for numbers (7.0, not 7) and
# fixed widths (in pixels) just wide enough for the short columns. Place has
# no width, so it takes the space that is left.
TABLE_FORMAT = {
    "Time (Turkey)": st.column_config.TextColumn(width=120),
    "Magnitude": st.column_config.NumberColumn(format="%.1f", width=80),
    "Scale": st.column_config.TextColumn(width=55),
    "Depth (km)": st.column_config.NumberColumn(format="%.1f", width=85),
}

# How the cluster table is drawn: the same idea as TABLE_FORMAT. The last
# column (place of the strongest earthquake) takes the space that is left.
# Numbers are right-aligned by default; here they are left-aligned like the
# text columns (lat, lon and years are text, such as "35.0-38.2").
CLUSTER_FORMAT = {
    "cluster": st.column_config.NumberColumn(width=60, alignment="left"),
    "earthquakes": st.column_config.NumberColumn(width=90, alignment="left"),
    "lat (deg N)": st.column_config.TextColumn(width=90),
    "lon (deg E)": st.column_config.TextColumn(width=90),
    "years": st.column_config.TextColumn(width=90),
    "busiest year (%)": st.column_config.NumberColumn(width=115, alignment="left"),
    "max mag": st.column_config.NumberColumn(format="%.1f", width=75, alignment="left"),
}

# Text shown when the mouse is over a circle on the map: only the magnitude.
# The details come when the circle is clicked.
MAP_TOOLTIP = {"html": "<b>M{mag}</b>"}

# The numbers above the slider handles. When two of them would overlap,
# Streamlit pushes the second one far to the right, away from its handle.
# This script places them itself:
# - each number centred over its own handle;
# - if the two numbers would overlap, side by side around the middle of the
#   two handles (they cannot both be centred without covering each other);
# - kept inside the slider, so a number at the end does not stick out.
# The CSS undoes Streamlit's push (its "left" value); the script moves each
# number with the CSS "translate" property, which Streamlit does not touch.
# A MutationObserver runs the script again whenever the page changes, for
# example while a handle is dragged. data-testid is Streamlit's own name for
# an element; it may change in a new Streamlit version (streamlit is pinned).
SLIDER_LABELS = """
<style>
[data-testid="stSliderThumbValue"] { left: unset !important; }
</style>
<script>
if (!window.sliderLabelsInstalled) {
  window.sliderLabelsInstalled = true;
  const GAP = 4;   // px between two numbers that sit side by side
  const EDGE = 8;  // px a number may reach past the ends of the slider

  function placeSliderLabels() {
    for (const slider of document.querySelectorAll('[data-testid="stSlider"]')) {
      const labels = [...slider.querySelectorAll('[data-testid="stSliderThumbValue"]')];
      if (labels.length === 0) {
        continue;
      }
      const box = slider.getBoundingClientRect();
      const items = labels.map((label) => {
        const shift = parseFloat(label.dataset.shift || "0");
        const rect = label.getBoundingClientRect();
        const handle = label.parentElement.getBoundingClientRect();
        return {
          label,
          width: rect.width,
          natural: rect.left - shift,  // where it would be without our shift
          center: handle.left + handle.width / 2,
        };
      });
      for (const item of items) {
        item.left = item.center - item.width / 2;
      }
      if (items.length === 2) {
        const [a, b] = items;
        if (a.left + a.width + GAP > b.left) {
          const middle = (a.center + b.center) / 2;
          a.left = middle - GAP / 2 - a.width;
          b.left = middle + GAP / 2;
        }
      }
      const first = items[0];
      const last = items[items.length - 1];
      let move = 0;
      if (first.left < box.left - EDGE) {
        move = box.left - EDGE - first.left;
      } else if (last.left + last.width > box.right + EDGE) {
        move = box.right + EDGE - (last.left + last.width);
      }
      for (const item of items) {
        const shift = String(Math.round(item.left + move - item.natural));
        if (item.label.dataset.shift !== shift) {  // no change, no new mutation
          item.label.dataset.shift = shift;
          item.label.style.translate = shift + "px 0";
        }
      }
    }
  }

  // Many changes can arrive at once; run once after them, not once per change.
  let scheduled = false;
  function schedule() {
    if (!scheduled) {
      scheduled = true;
      setTimeout(() => {
        scheduled = false;
        placeSliderLabels();
      }, 0);
    }
  }
  new MutationObserver(schedule).observe(document.body, {
    subtree: true, childList: true, characterData: true,
    attributes: true, attributeFilter: ["style"],
  });
  window.addEventListener("resize", schedule);
  schedule();
}
</script>
"""

# Mouse wheel over the map or the chart: scroll the page, do not zoom.
# Touchpad pinch: zoom the map or the chart, not the whole page.
# The browser sends both as a "wheel" event; a pinch has ctrlKey = true.
# This listener runs first (capture phase, on window), before the map and
# the chart see the event:
# - plain wheel: stopPropagation, so the map and the chart never see it.
#   The page still scrolls, because scrolling is the browser's default
#   action, which stopPropagation does not cancel.
# - pinch: preventDefault cancels the browser's page zoom; the event goes
#   on to the map or the chart, which zooms. (passive: false is needed,
#   otherwise the browser ignores preventDefault on wheel events.)
WHEEL_GUARD = """
<script>
if (!window.wheelGuardInstalled) {
  window.wheelGuardInstalled = true;
  window.addEventListener("wheel", (event) => {
    const zoomable = event.target.closest(
      '[data-testid="stDeckGlJsonChart"], [data-testid="stVegaLiteChart"]');
    if (!zoomable) {
      return;
    }
    if (event.ctrlKey) {
      event.preventDefault();
    } else {
      event.stopPropagation();
    }
  }, {capture: true, passive: false});
}
</script>
"""


# The + and − buttons on the map belong to the basemap (MapLibre), not to
# deck.gl. They ignore min_zoom, and after a click they even reset deck.gl's
# min_zoom to 0, so the map could be zoomed out until the world repeats.
# This script catches the click before the button gets it and does the same
# thing a touchpad pinch does: one wheel event with ctrlKey at the middle of
# the map. deck.gl handles that itself, so min_zoom is respected.
# (deltaY 600 is about one zoom level, like one button click.)
MAP_ZOOM_BUTTONS = """
<script>
if (!window.mapZoomButtonsInstalled) {
  window.mapZoomButtonsInstalled = true;
  window.addEventListener("click", (event) => {
    const button = event.target.closest(
      '[data-testid="stDeckGlJsonChartZoomButton"] button[title="Zoom In"],' +
      '[data-testid="stDeckGlJsonChartZoomButton"] button[title="Zoom Out"]');
    if (!button) {
      return;
    }
    event.stopPropagation();  // the button never sees the click
    event.preventDefault();
    const map = button.closest('[data-testid="stDeckGlJsonChart"]');
    const box = map.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    document.elementFromPoint(x, y).dispatchEvent(new WheelEvent("wheel", {
      deltaY: button.title === "Zoom In" ? -600 : 600,
      ctrlKey: true, clientX: x, clientY: y, bubbles: true, cancelable: true,
    }));
  }, {capture: true});
}
</script>
"""


@st.cache_data(ttl=CACHE_SECONDS)
def load_events():
    """Every event, latest version of each, as a DataFrame (cached)."""
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute(SELECT_EVENTS)
        columns = [column.name for column in cur.description]
        rows = cur.fetchall()
    events = pd.DataFrame(rows, columns=columns)
    events["time"] = pd.to_datetime(events["time"], utc=True).dt.tz_convert(DISPLAY_TIMEZONE)
    events["year"] = events["time"].dt.year  # the year in Turkish time
    return events


def as_table(events):
    """The table columns only, with readable names and times as text."""
    table = events[list(TABLE_COLUMNS)].rename(columns=TABLE_COLUMNS)
    table["Time (Turkey)"] = events["time"].dt.strftime("%Y-%m-%d %H:%M")
    return table


# --- Filter state ----------------------------------------------------------
# Every filter widget has a key, so its value lives in st.session_state.
# Callbacks (on_change, on_click) run before the script reruns, so they can
# change those values: this is how the typed box and the slider stay equal,
# and how the reset button sets everything back.
#
# The sliders hold the real filter values; the typed boxes copy them.
# The boxes have no min_value/max_value: the range is checked here, in
# Python. (With min/max the browser refuses a wrong value, shows it in red
# and keeps showing it even after Python changes the box, so the slider and
# the reset button could not update the box.) A wrong value is not applied:
# it stays in the box, and an error message says what is allowed, until a
# valid value is typed, the slider moves or the filters are reset.

def default_filters(last_year):
    """The value of each filter widget at the start, by widget key."""
    return {
        "magnitude_slider": DEFAULT_MIN_MAGNITUDE,
        "magnitude_box": DEFAULT_MIN_MAGNITUDE,
        "year_slider": (DEFAULT_START_YEAR, last_year),
        "start_year_box": DEFAULT_START_YEAR,
        "end_year_box": last_year,
        "only_earthquakes": True,
        "magnitude_error": None,  # error message shown under a box, or None
        "year_error": None,
    }


def reset_filters(last_year):
    """Reset button: put every filter back to its default value."""
    st.session_state.update(default_filters(last_year))


def magnitude_slider_moved():
    st.session_state["magnitude_box"] = st.session_state["magnitude_slider"]
    st.session_state["magnitude_error"] = None


def magnitude_typed():
    low, high = MAGNITUDE_RANGE
    magnitude = round(st.session_state["magnitude_box"], 1)
    if low <= magnitude <= high:
        st.session_state["magnitude_box"] = magnitude  # 4.57 typed -> 4.6, like the slider
        st.session_state["magnitude_slider"] = magnitude
        st.session_state["magnitude_error"] = None
    else:  # not applied; the wrong value stays in the box
        st.session_state["magnitude_error"] = f"Magnitude must be between {low} and {high}."


def year_slider_moved():
    start, end = st.session_state["year_slider"]
    st.session_state["start_year_box"] = start
    st.session_state["end_year_box"] = end
    st.session_state["year_error"] = None


def year_typed(first_year, last_year):
    start = st.session_state["start_year_box"]
    end = st.session_state["end_year_box"]
    if not (first_year <= start <= last_year and first_year <= end <= last_year):
        st.session_state["year_error"] = f"Years must be between {first_year} and {last_year}."
        return  # not applied
    if start > end:  # typed the wrong way round: swap, so the range is not empty
        start, end = end, start
        st.session_state["start_year_box"] = start
        st.session_state["end_year_box"] = end
    st.session_state["year_slider"] = (start, end)
    st.session_state["year_error"] = None


def clicked_earthquake_id():
    """earthquake_id of the circle clicked on the map, or None.

    The map is created with key="map", so Streamlit keeps its selection in
    st.session_state["map"]: {"selection": {"objects": {layer id: [rows]}}}.
    It is there at the start of the run, before the map is drawn again.
    """
    state = st.session_state.get("map")
    if not state:
        return None
    clicked = state["selection"]["objects"].get("earthquakes", [])
    return clicked[0]["earthquake_id"] if clicked else None


def reset_chart_zoom():
    """Reset zoom button: the zoom lives in the browser, inside the chart,
    and Python cannot change it. A new version number changes the chart's
    spec, so the browser builds a new chart, which starts unzoomed."""
    st.session_state["chart_version"] += 1


st.set_page_config(page_title="Earthquakes in and around Turkey", layout="wide")
st.title("Earthquakes in and around Turkey")
st.caption("USGS Earthquake Catalog, latitude 35–43°N, longitude 24.5–45°E, "
           "latest version of each event. Times are in Turkish time.")

events = load_events()
first_year = int(events["year"].min())
last_year = int(events["year"].max())  # from the data, so a new year appears by itself

# --- Filters -------------------------------------------------------------
# First visit: fill session_state with the defaults. Later reruns keep what
# the user chose. The widgets get their value from session_state (by key),
# so they are created without value=.
for key, value in default_filters(last_year).items():
    st.session_state.setdefault(key, value)

with st.sidebar:
    st.header("Filters")
    st.slider("Minimum magnitude", *MAGNITUDE_RANGE, step=0.1,
              key="magnitude_slider", on_change=magnitude_slider_moved)
    st.number_input("Minimum magnitude, typed", step=0.1, format="%.1f",
                    key="magnitude_box", on_change=magnitude_typed,
                    label_visibility="collapsed")
    # st.empty() keeps a place for the error message even when there is none.
    # Streamlit tells elements apart by their position; if a message appeared
    # or disappeared here, every widget below would move one place, Streamlit
    # would treat them as new, and the old copies would flash for a moment.
    magnitude_message = st.empty()
    if st.session_state["magnitude_error"]:
        magnitude_message.error(st.session_state["magnitude_error"])

    st.slider("Years", first_year, last_year,
              key="year_slider", on_change=year_slider_moved)
    from_column, to_column = st.columns(2)
    from_column.number_input("From", step=1, key="start_year_box",
                             on_change=year_typed, args=(first_year, last_year))
    to_column.number_input("To", step=1, key="end_year_box",
                           on_change=year_typed, args=(first_year, last_year))
    year_message = st.empty()  # same reason as magnitude_message
    if st.session_state["year_error"]:
        year_message.error(st.session_state["year_error"])

    st.checkbox("Earthquakes only", key="only_earthquakes")
    st.button("Reset to defaults", on_click=reset_filters, args=(last_year,),
              width="stretch")
    st.caption("The catalog is complete only from about M4.5 and from 1973; "
               "below that, counts follow the station networks, not the earthquakes.")
    # Our own fixed scripts (not user input, so running them is safe). In the
    # sidebar, so they are drawn before any st.stop() further down.
    st.html(WHEEL_GUARD + SLIDER_LABELS + MAP_ZOOM_BUTTONS, unsafe_allow_javascript=True)

min_magnitude = st.session_state["magnitude_slider"]
years = st.session_state["year_slider"]
only_earthquakes = st.session_state["only_earthquakes"]

mask = (events["mag"] >= min_magnitude) & events["year"].between(years[0], years[1])
if only_earthquakes:
    mask &= events["type"] == "earthquake"
filtered = events[mask]

# --- Summary numbers -----------------------------------------------------
# Three fixed-width boxes in a horizontal container: side by side on a wide
# screen, moved to the next row on a narrow one (st.columns would squeeze
# them and cut the numbers with "...").
summary = st.container(horizontal=True, horizontal_alignment="distribute", gap="medium")
summary.container(width=SUMMARY_WIDTH).metric("Earthquakes", f"{len(filtered):,}")
if filtered.empty:
    st.warning("No earthquakes match these filters.")
    st.stop()  # nothing below can be drawn without data

strongest = filtered.loc[filtered["mag"].idxmax()]
latest = filtered.loc[filtered["time"].idxmax()]
with summary.container(width=SUMMARY_WIDTH):
    st.metric("Largest magnitude", f"M{strongest['mag']}")
    st.caption(f"{strongest['time']:%Y-%m-%d}, {strongest['place']}")
with summary.container(width=SUMMARY_WIDTH):
    st.metric("Latest earthquake", f"{latest['time']:%Y-%m-%d}")
    st.caption(f"M{latest['mag']}, {latest['place']}")

# --- Map -----------------------------------------------------------------
st.header("Map")
st.caption("One circle per earthquake; larger circles for larger magnitudes. "
           "Click a circle for details. Zoom with a touchpad pinch, Ctrl + mouse "
           "wheel, the + and − buttons or a double click; drag to move.")

# Only plain columns go to the map: deck.gl gets the data as JSON, and JSON
# has no datetime type.
map_data = filtered[["earthquake_id", "latitude", "longitude", "mag"]].copy()
map_data["radius"] = (map_data["mag"] - 2) * 3000  # circle radius in metres
map_data["half_radius"] = map_data["radius"] / 2   # for the ring layers below

# The earthquake clicked last time (None if none). Streamlit keeps the map's
# selection in session_state under the map's key, so it is known here,
# before the map is drawn, and the clicked circle can get its own layer.
clicked_id = clicked_earthquake_id()

# Three layers with the same circles, drawn in this order:
# - dot_layer: what you see. Small earthquakes are only 2 px when zoomed out.
# - selected_layer: only the clicked earthquake, solid red.
# - hit_layer: on top, invisible, at least HIT_RADIUS_PX large. The mouse
#   "hits" it, so a small circle can be hovered and clicked without landing
#   exactly on it. Under the mouse it lights up as a halo.
#
# Why rings (stroked=True, filled=False) for the last two: after a click,
# Streamlit recolours the fill of every layer (the clicked object opaque,
# all others faded). That fading is what makes the other dots paler, which
# we want. But it would also turn the invisible hit area of the clicked
# earthquake into a large opaque disc. Streamlit does not touch the ring
# (line) colour, so these two layers keep their own colours.
# A ring with radius R/2 and line width R covers the whole disc of radius R
# (deck.gl draws the line half outside and half inside the radius).
dot_layer = pdk.Layer(
    "ScatterplotLayer",
    id="earthquake_dots",
    data=map_data,
    get_position="[longitude, latitude]",
    get_radius="radius",
    radius_min_pixels=2,       # small earthquakes stay visible when zoomed out
    get_fill_color=[214, 72, 43, 136],
)
selected_layer = pdk.Layer(
    "ScatterplotLayer",
    id="selected_earthquake",
    data=map_data[map_data["earthquake_id"] == clicked_id],  # empty if none
    get_position="[longitude, latitude]",
    filled=False,
    stroked=True,
    get_radius="half_radius",
    radius_min_pixels=1,
    get_line_width="radius",
    line_width_min_pixels=2,   # 1 + 2/2 = 2 px, like the smallest dot
    get_line_color=[214, 72, 43, 255],
)
hit_layer = pdk.Layer(
    "ScatterplotLayer",
    id="earthquakes",          # selection needs a fixed layer id
    data=map_data,
    get_position="[longitude, latitude]",
    filled=False,
    stroked=True,
    get_radius="half_radius",
    radius_min_pixels=HIT_RADIUS_PX / 2,
    get_line_width="radius",
    line_width_min_pixels=HIT_RADIUS_PX,
    get_line_color=[214, 72, 43, 1],  # alpha 1 of 255: invisible, yet still hit
    pickable=True,             # needed for the tooltip and for clicking
    auto_highlight=True,       # the circle under the mouse is drawn as a halo
    highlight_color=[255, 255, 255, 70],
)
map_view = pdk.View("MapView", controller={"dragRotate": False})
deck = pdk.Deck(
    layers=[dot_layer, selected_layer, hit_layer],  # later layers on top
    views=[map_view],
    initial_view_state=pdk.ViewState(**MAP_CENTER),
    map_style=None,            # follow the Streamlit theme (light or dark)
    tooltip=MAP_TOOLTIP,
)
# on_select="rerun": a click reruns the script; the selection is then read
# from session_state["map"] by clicked_earthquake_id() above.
st.pydeck_chart(deck, on_select="rerun", selection_mode="single-object", key="map")

# Details of the clicked earthquake. It is looked up in `filtered`, so a
# click from before a filter change is ignored. st.empty() keeps the place
# fixed when there are no details (same reason as in the sidebar), so the
# chart and the tables below are not drawn again as new elements.
details = st.empty()
match = filtered[filtered["earthquake_id"] == clicked_id]  # empty if None
if not match.empty:
    quake = match.iloc[0]
    with details.container():
        st.subheader(f"M{quake['mag']} – {quake['place']}")
        # A horizontal container puts the numbers side by side and moves one
        # to the next row when the screen is too narrow, instead of cutting
        # it with "...". width="content": each is as wide as its own text.
        with st.container(horizontal=True, gap="large"):
            st.metric("Time (Turkey)", f"{quake['time']:%Y-%m-%d %H:%M}", width="content")
            st.metric("Depth", f"{quake['depth']:.1f} km", width="content")
            st.metric("Position", f"{quake['latitude']:.2f}°N, {quake['longitude']:.2f}°E",
                      width="content")
        utc_time = quake["time"].tz_convert("UTC")
        st.caption(f"UTC: {utc_time:%Y-%m-%d %H:%M} · magnitude scale: {quake['mag_type']} · "
                   f"type: {quake['type']} · USGS id: {quake['preferred_id']} · "
                   f"[Open on the USGS website]({USGS_EVENT_URL.format(quake['preferred_id'])})")

# --- Earthquakes per year ------------------------------------------------
st.header("Earthquakes per year")
st.session_state.setdefault("chart_version", 0)
with st.container(horizontal=True, vertical_alignment="center"):
    st.caption("Zoom into years with a touchpad pinch or Ctrl + mouse wheel, "
               "drag to move, double-click to zoom out again.")
    st.button("Reset zoom", icon=":material/zoom_out_map:", on_click=reset_chart_zoom)
per_year = (
    filtered.groupby("year").size()
    .reindex(range(years[0], years[1] + 1), fill_value=0)  # years with none show as 0
    .rename_axis("year")
    .reset_index(name="earthquakes")
)
# Each bar is drawn from year - 0.4 to year + 0.4 on a number axis. On a
# number axis the chart can zoom into a range of years; only the year axis
# zooms, so the count axis and its labels stay as they are.
per_year["bar_start"] = per_year["year"] - 0.4
per_year["bar_end"] = per_year["year"] + 0.4
# The version number in the name changes the chart's spec when "Reset zoom"
# is pressed; the browser then builds a new chart, which starts unzoomed.
year_zoom = alt.selection_interval(bind="scales", encodings=["x"],
                                   name=f"year_zoom_{st.session_state['chart_version']}")
year_chart = (
    alt.Chart(per_year)
    .mark_bar()
    .encode(
        x=alt.X("bar_start:Q", title="Year",
                # zero=False: a number axis starts at 0 by default (year 0!);
                # nice=False: do not round the ends out to 1960 or 2040.
                scale=alt.Scale(zero=False, nice=False),
                axis=alt.Axis(format="d", tickMinStep=1)),
        x2="bar_end:Q",
        y=alt.Y("earthquakes:Q", title="Earthquakes"),
        y2=alt.datum(0),  # each bar goes from 0 up to the count
        tooltip=[alt.Tooltip("year:Q", title="Year", format="d"),
                 alt.Tooltip("earthquakes:Q", title="Earthquakes")],
    )
    .add_params(year_zoom)
)
st.altair_chart(year_chart, width="stretch")

# --- Tables --------------------------------------------------------------
left, right = st.columns(2)
with left:
    st.header("Strongest 10")
    strongest_10 = filtered.sort_values(["mag", "time"], ascending=[False, True]).head(10)
    st.dataframe(as_table(strongest_10), hide_index=True, column_config=TABLE_FORMAT)
with right:
    # The explanation is in the header's help icon, not in a caption line:
    # an extra line here would push this table lower than the left one.
    st.header("Latest added",
              help="Highest earthquake_id first: the last ones loaded into the "
                   "database. An old earthquake that USGS added late also appears here.")
    latest_10 = filtered.sort_values("earthquake_id", ascending=False).head(10)
    st.dataframe(as_table(latest_10), hide_index=True, column_config=TABLE_FORMAT)

# --- DBSCAN clusters -----------------------------------------------------
st.header("Seismic zones (DBSCAN)")
st.caption("Made by src/model.py from M4.5+ earthquakes since 1973; the filters "
           "above do not change it. Run model.py again to redraw it with new data.")
# Shown only together: a map without its table (or the other way round)
# could come from different runs, with different cluster ids.
if CLUSTER_MAP.exists() and CLUSTER_TABLE.exists():
    st.image(str(CLUSTER_MAP))
    st.caption("One row per cluster, largest first; cluster = the number on the map. "
               "busiest year (%) = share of the cluster's earthquakes in its most active "
               "year (over 50%: mostly one aftershock sequence). strongest earthquake = "
               "year and USGS place of the largest one.")
    # Read on every rerun, not cached: the file is small, and a new
    # model.py run shows up at once. UTF-8, as model.py writes it.
    clusters = pd.read_csv(CLUSTER_TABLE, encoding="utf-8")
    st.dataframe(clusters, hide_index=True, column_config=CLUSTER_FORMAT, height="content")
else:
    st.info("Run python src/model.py to create the cluster map and table.")