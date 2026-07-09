"""
Build a national admin3 (woreda) humanitarian access choropleth for Ethiopia.
Source data : eth_national-access-map-data_-april-2026.xlsx (OCHA/ETC access status per woreda)
Boundaries  : OCHA COD-AB Ethiopia admin3 (HDX, v04, valid 2025-01-01)
Output      : ethiopia_access_map.html  (interactive, Dec 2025 / Feb 2026 / Apr 2026 toggle)
"""
import pandas as pd
import geopandas as gpd
import shapely
import folium
from folium.plugins import Fullscreen, MarkerCluster

XLSX = "eth_national-access-map-data_-april-2026.xlsx"
SHP = "cod_boundaries/eth_admin3.shp"
HEALTH = "health_facilities/health_facilities.geojson"
OUT = "ethiopia_access_map.html"

# Health facility classes (from OSM 'amenity') + marker colors
FAC_COLORS = {
    "Hospital": "#08519c",
    "Clinic": "#3182bd",
    "Pharmacy": "#756bb1",
    "Other": "#969696",
}

def fac_class(amenity):
    a = str(amenity).lower()
    if "hospital" in a:
        return "Hospital"
    if "clinic" in a:
        return "Clinic"
    if "pharmacy" in a:
        return "Pharmacy"
    return "Other"

# Facility status-change classes (Dec 2025 -> Apr 2026) + marker colors
CHANGE_COLORS = {
    "Deteriorated": "#d7191c",   # net worse Dec->Apr
    "Improved": "#1a9641",       # net better Dec->Apr
    "Transient": "#fdae61",      # changed mid-period but ended where it started
}

PERIODS = {
    "Accessibility - December 2025": "Dec 2025",
    "Accessibility - February 2026": "Feb 2026",
    "Accessibility - April  2026": "Apr 2026",
}

# Ordered access categories + humanitarian green->red ramp
CATS = ["Accessible", "Partially accessible", "Some restrictions of movement", "Hard to reach"]
COLORS = {
    "Accessible": "#1a9641",
    "Partially accessible": "#a6d96a",
    "Some restrictions of movement": "#fdae61",
    "Hard to reach": "#d7191c",
    "No data": "#cccccc",
}
SEV = {c: i for i, c in enumerate(CATS)}

def normalize(v):
    s = str(v).strip().lower()
    m = {
        "accessible": "Accessible",
        "partially accessible": "Partially accessible",
        "some restrictions of movement": "Some restrictions of movement",
        "hard to reach": "Hard to reach",
    }
    return m.get(s, "No data")

# --- Load & clean access data ---
df = pd.read_excel(XLSX, sheet_name="Accessibility per-Woreda 2026", header=0)
df["pcode"] = df["Admin3PCode"].astype(str).str.strip()
for raw, short in PERIODS.items():
    df[short] = df[raw].map(normalize)

# Drop the 4 non-joining rows (duplicate names / placeholder pcodes not in COD v04)
# Keep first per pcode in case of any residual dup
access = df[["pcode", "Admin3Name"] + list(PERIODS.values())].drop_duplicates("pcode", keep="first")

# --- Load boundaries & simplify for web performance ---
g = gpd.read_file(SHP)[["adm3_pcode", "adm3_name", "adm2_name", "adm1_name", "geometry"]]
g["geometry"] = g["geometry"].simplify(0.004, preserve_topology=True)   # ~400 m
g["geometry"] = shapely.set_precision(g["geometry"].values, 0.001)      # snap to ~110 m grid, shortens coords

# --- Join ---
gj = g.merge(access, left_on="adm3_pcode", right_on="pcode", how="left")
for short in PERIODS.values():
    gj[short] = gj[short].fillna("No data")

print("Boundaries:", len(g), "| joined with data:", gj["pcode"].notna().sum())

# --- Build map ---
m = folium.Map(location=[9.0, 39.5], zoom_start=6, tiles="cartodbpositron",
               control_scale=True)
Fullscreen().add_to(m)

fields = ["adm1_name", "adm2_name", "adm3_name"] + list(PERIODS.values())
aliases = ["Region:", "Zone:", "Woreda:"] + [f"{p}:" for p in PERIODS.values()]

periods = list(PERIODS.values())
for i, short in enumerate(periods):
    fg = folium.FeatureGroup(name=f"Access status — {short}", show=(short == "Apr 2026"))

    def style_fn(feat, col=short):
        return {"fillColor": COLORS.get(feat["properties"][col], "#cccccc"),
                "color": "#555555", "weight": 0.3, "fillOpacity": 0.8}

    folium.GeoJson(
        gj, style_function=style_fn,
        highlight_function=lambda f: {"weight": 1.5, "color": "#000000", "fillOpacity": 0.95},
        tooltip=folium.GeoJsonTooltip(fields=fields, aliases=aliases, sticky=True,
                                      style="font-size:12px;"),
    ).add_to(fg)
    fg.add_to(m)

# --- Health facilities layer (OSM / HOTOSM) ---
hf = gpd.read_file(HEALTH).to_crs(4326)
# collapse polygons to representative points so all facilities render as markers
pts = hf.geometry.representative_point()
hf["lat"] = pts.y
hf["lon"] = pts.x
hf["fac_class"] = hf["amenity"].map(fac_class)

fac_fg = folium.FeatureGroup(name="Health facilities (OSM)", show=False)
cluster = MarkerCluster(disableClusteringAtZoom=9).add_to(fac_fg)
for _, r in hf.iterrows():
    cls = r["fac_class"]
    nm = r["name_en"] or r["name"] or r["name_latin"] or "Unnamed facility"
    popup = folium.Popup(
        f"<b>{nm}</b><br>Type: {cls} ({r['amenity']})<br>"
        f"Region: {r['adm1_name']}<br>Zone: {r['adm2_name']}<br>Woreda: {r['adm3_name']}",
        max_width=260)
    folium.CircleMarker(
        location=[r["lat"], r["lon"]], radius=4,
        color="#ffffff", weight=0.6,
        fill=True, fill_color=FAC_COLORS[cls], fill_opacity=0.9,
        popup=popup, tooltip=f"{nm} ({cls})",
    ).add_to(cluster)
fac_fg.add_to(m)
print("Health facilities:", len(hf), "|", hf["fac_class"].value_counts().to_dict())

# --- Facility status-change layer (Dec 2025 -> Feb 2026 -> Apr 2026) ---
# Assign each facility its woreda's access status per month via spatial join.
# NB: join against FULL-RESOLUTION boundaries (not the simplified display geometry)
# so border facilities land in the correct woreda.
wor_full = gpd.read_file(SHP)[["adm3_pcode", "geometry"]].merge(
    access, left_on="adm3_pcode", right_on="pcode", how="left")
for p in PERIODS.values():
    wor_full[p] = wor_full[p].fillna("No data")
wor = wor_full[["Dec 2025", "Feb 2026", "Apr 2026", "geometry"]].rename(
    columns={p: f"w_{p}" for p in PERIODS.values()})
hf_pts = gpd.GeoDataFrame(hf.copy(), geometry=gpd.points_from_xy(hf["lon"], hf["lat"]), crs=4326)
fj = gpd.sjoin(hf_pts, wor, how="left", predicate="within")
fj = fj[~fj.index.duplicated(keep="first")]  # guard against boundary-overlap dups

def change_class(r):
    d, f, a = r["w_Dec 2025"], r["w_Feb 2026"], r["w_Apr 2026"]
    if d == f == a:
        return None
    net = SEV.get(a, -1) - SEV.get(d, -1)
    if net > 0:
        return "Deteriorated"
    if net < 0:
        return "Improved"
    return "Transient"

fj["change"] = fj.apply(change_class, axis=1)
chg = fj[fj["change"].notna()]

chg_fg = folium.FeatureGroup(name="Facility status changes (Dec–Apr)", show=False)
for _, r in chg.iterrows():
    nm = r["name_en"] or r["name"] or r["name_latin"] or "Unnamed facility"
    cc = r["change"]
    popup = folium.Popup(
        f"<b>{nm}</b><br>Type: {r['fac_class']}<br>Woreda: {r['adm3_name']} ({r['adm1_name']})<br>"
        f"<b>{cc}</b>: {r['w_Dec 2025']} &rarr; {r['w_Feb 2026']} &rarr; {r['w_Apr 2026']}",
        max_width=280)
    folium.CircleMarker(
        location=[r["lat"], r["lon"]], radius=6,
        color="#222222", weight=1.2,
        fill=True, fill_color=CHANGE_COLORS[cc], fill_opacity=0.95,
        popup=popup, tooltip=f"{nm} — {cc}",
    ).add_to(chg_fg)
chg_fg.add_to(m)
print("Changed facilities:", len(chg), "|", chg["change"].value_counts().to_dict())

folium.LayerControl(collapsed=False).add_to(m)

# --- Legend ---
counts = gj["Apr 2026"].value_counts()
rows = ""
for c in CATS + (["No data"] if (gj["Apr 2026"] == "No data").any() else []):
    n = int(counts.get(c, 0))
    rows += (f'<div style="margin:2px 0;"><span style="display:inline-block;width:14px;height:14px;'
             f'background:{COLORS[c]};border:1px solid #888;margin-right:6px;"></span>'
             f'{c} <b>({n})</b></div>')

fac_counts = hf["fac_class"].value_counts()
fac_rows = ""
for c in ["Hospital", "Clinic", "Pharmacy", "Other"]:
    n = int(fac_counts.get(c, 0))
    fac_rows += (f'<div style="margin:2px 0;"><span style="display:inline-block;width:12px;height:12px;'
                 f'border-radius:50%;background:{FAC_COLORS[c]};border:1px solid #fff;'
                 f'box-shadow:0 0 0 1px #888;margin-right:6px;"></span>{c} <b>({n})</b></div>')

chg_counts = chg["change"].value_counts()
chg_labels = {"Deteriorated": "Deteriorated (net worse)",
              "Improved": "Improved (net better)",
              "Transient": "Transient (dipped, recovered)"}
chg_rows = ""
for c in ["Deteriorated", "Improved", "Transient"]:
    n = int(chg_counts.get(c, 0))
    chg_rows += (f'<div style="margin:2px 0;"><span style="display:inline-block;width:12px;height:12px;'
                 f'border-radius:50%;background:{CHANGE_COLORS[c]};border:1px solid #222;'
                 f'margin-right:6px;"></span>{chg_labels[c]} <b>({n})</b></div>')

legend = f'''
<div style="position:fixed;bottom:24px;left:24px;z-index:9999;background:white;
padding:12px 14px;border:1px solid #999;border-radius:6px;font-family:Arial;font-size:12px;
box-shadow:0 1px 4px rgba(0,0,0,.3);">
<div style="font-weight:bold;margin-bottom:6px;">Humanitarian Access — Ethiopia (Woreda / Admin3)</div>
{rows}
<div style="font-weight:bold;margin:8px 0 4px;">Health facilities (OSM)</div>
{fac_rows}
<div style="font-weight:bold;margin:8px 0 4px;">Facility status changes (Dec&ndash;Apr)</div>
{chg_rows}
<div style="margin-top:8px;color:#666;font-size:10px;">Showing April 2026 counts. Use layer control (top-right) to switch month or toggle facilities.<br>
Boundaries: OCHA COD-AB v04. Access: ETC national access map, Apr 2026. Facilities: HOTOSM/OpenStreetMap.</div>
</div>'''
m.get_root().html.add_child(folium.Element(legend))

m.save(OUT)
print("Saved", OUT)
