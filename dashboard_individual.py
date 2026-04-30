from __future__ import annotations

import copy
import json
import math
import unicodedata
from pathlib import Path

import folium
import pandas as pd
import streamlit as st
from folium.plugins import HeatMap, MarkerCluster
from streamlit_folium import st_folium


BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "dataset_tarea_ind.xlsx"
GEOJSON_FILE = BASE_DIR / "comunas_metropolitana-1.geojson"


st.set_page_config(
    page_title="Dashboard geoespacial de ventas",
    page_icon="",
    layout="wide",
)


def normalize_text(value: object) -> str:
    text = str(value).strip().lower()
    text = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def parse_decimal_series(series: pd.Series) -> pd.Series:
    def parse_one(value: object) -> float:
        if pd.isna(value):
            return math.nan
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip()
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
        return pd.to_numeric(text, errors="coerce")

    return series.map(parse_one)


def money(value: float) -> str:
    return f"${value:,.0f}".replace(",", ".")


def compact_money(value: float) -> str:
    if abs(value) >= 1_000_000_000:
        return f"${value / 1_000_000_000:.2f} mil MM".replace(".", ",")
    if abs(value) >= 1_000_000:
        return f"${value / 1_000_000:.1f} MM".replace(".", ",")
    return money(value)


@st.cache_data(show_spinner=False)
def load_data() -> pd.DataFrame:
    if not DATA_FILE.exists():
        raise FileNotFoundError(f"No se encontro {DATA_FILE.name}")

    df = pd.read_excel(DATA_FILE, engine="openpyxl")
    numeric_columns = ["venta_neta", "lat", "lng", "kms_dist", "lat_cd", "lng_cd"]
    for column in numeric_columns:
        df[column] = parse_decimal_series(df[column])

    for column in ["orden", "unidades", "productos"]:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df["fecha_compra"] = pd.to_datetime(
        df["fecha_compra"], format="%d-%m-%y", errors="coerce"
    )
    df["ordenes"] = 1
    df["mes"] = df["fecha_compra"].dt.to_period("M").astype(str)
    df["fecha_dia"] = df["fecha_compra"].dt.date

    for column in ["canal", "centro_dist", "comuna", "city", "state"]:
        df[column] = df[column].astype(str).str.strip()

    df["comuna_key"] = df["comuna"].map(normalize_text)
    df = df.dropna(subset=["fecha_compra", "lat", "lng", "lat_cd", "lng_cd"]).copy()
    return df


@st.cache_data(show_spinner=False)
def load_geojson() -> dict:
    if not GEOJSON_FILE.exists():
        raise FileNotFoundError(f"No se encontro {GEOJSON_FILE.name}")
    with open(GEOJSON_FILE, encoding="utf-8") as file:
        return json.load(file)


def commune_summary(df: pd.DataFrame) -> pd.DataFrame:
    return (
        df.groupby("comuna", as_index=False)
        .agg(
            ordenes=("ordenes", "sum"),
            venta_neta=("venta_neta", "sum"),
            unidades=("unidades", "sum"),
            productos=("productos", "sum"),
            ticket_promedio=("venta_neta", "mean"),
            kms_promedio=("kms_dist", "mean"),
            lat=("lat", "mean"),
            lng=("lng", "mean"),
        )
        .sort_values("venta_neta", ascending=False)
    )


def center_summary(df: pd.DataFrame) -> pd.DataFrame:
    return (
        df.groupby("centro_dist", as_index=False)
        .agg(
            ordenes=("ordenes", "sum"),
            venta_neta=("venta_neta", "sum"),
            unidades=("unidades", "sum"),
            comunas=("comuna", "nunique"),
            kms_promedio=("kms_dist", "mean"),
            lat_cd=("lat_cd", "first"),
            lng_cd=("lng_cd", "first"),
        )
        .sort_values("venta_neta", ascending=False)
    )


def apply_filters(df: pd.DataFrame) -> pd.DataFrame:
    st.sidebar.header("Filtros")

    date_min = df["fecha_compra"].min().date()
    date_max = df["fecha_compra"].max().date()
    selected_range = st.sidebar.date_input(
        "Rango de fechas",
        value=(date_min, date_max),
        min_value=date_min,
        max_value=date_max,
    )

    if isinstance(selected_range, tuple) and len(selected_range) == 2:
        start_date, end_date = selected_range
    else:
        start_date, end_date = date_min, date_max

    channels = sorted(df["canal"].dropna().unique())
    selected_channels = st.sidebar.multiselect("Canal", channels, default=channels)

    centers = sorted(df["centro_dist"].dropna().unique())
    selected_centers = st.sidebar.multiselect(
        "Centro de distribucion", centers, default=centers
    )

    communes = sorted(df["comuna"].dropna().unique())
    selected_communes = st.sidebar.multiselect("Comuna", communes, default=communes)

    min_distance = float(df["kms_dist"].min())
    max_distance = float(df["kms_dist"].max())
    distance_range = st.sidebar.slider(
        "Rango de distancia (km)",
        min_value=round(min_distance, 1),
        max_value=round(max_distance, 1),
        value=(round(min_distance, 1), round(max_distance, 1)),
        step=0.5,
    )

    return df[
        (df["fecha_compra"].dt.date >= start_date)
        & (df["fecha_compra"].dt.date <= end_date)
        & (df["canal"].isin(selected_channels))
        & (df["centro_dist"].isin(selected_centers))
        & (df["comuna"].isin(selected_communes))
        & (df["kms_dist"] >= distance_range[0])
        & (df["kms_dist"] <= distance_range[1])
    ].copy()


def show_kpis(df: pd.DataFrame) -> None:
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Venta neta", compact_money(df["venta_neta"].sum()))
    col2.metric("Ordenes", f"{int(df['ordenes'].sum()):,}".replace(",", "."))
    col3.metric("Unidades", f"{int(df['unidades'].sum()):,}".replace(",", "."))
    col4.metric("Ticket promedio", money(df["venta_neta"].mean()))
    col5.metric("Distancia promedio", f"{df['kms_dist'].mean():.1f} km")


def chart_channel_sales(df: pd.DataFrame) -> None:
    data = (
        df.groupby("canal", as_index=False)
        .agg(venta_neta=("venta_neta", "sum"), ordenes=("ordenes", "sum"))
        .sort_values("venta_neta", ascending=False)
    )
    st.bar_chart(data.set_index("canal")[["venta_neta"]], height=300)


def chart_monthly_sales(df: pd.DataFrame) -> None:
    data = (
        df.groupby("mes", as_index=False)
        .agg(venta_neta=("venta_neta", "sum"), ordenes=("ordenes", "sum"))
        .sort_values("mes")
    )
    st.line_chart(data.set_index("mes")[["venta_neta", "ordenes"]], height=300)


def chart_top_communes(df: pd.DataFrame) -> None:
    data = commune_summary(df).head(12)
    spec = {
        "mark": {"type": "bar", "cornerRadiusEnd": 5},
        "encoding": {
            "y": {
                "field": "comuna",
                "type": "nominal",
                "sort": "-x",
                "title": "Comuna",
            },
            "x": {
                "field": "venta_neta",
                "type": "quantitative",
                "title": "Venta neta",
            },
            "tooltip": [
                {"field": "comuna", "type": "nominal", "title": "Comuna"},
                {"field": "venta_neta", "type": "quantitative", "title": "Venta"},
                {"field": "ordenes", "type": "quantitative", "title": "Ordenes"},
                {
                    "field": "ticket_promedio",
                    "type": "quantitative",
                    "title": "Ticket promedio",
                },
            ],
            "color": {"value": "#e76f51"},
        },
        "height": 390,
    }
    st.vega_lite_chart(data, spec, use_container_width=True)


def chart_centers(df: pd.DataFrame) -> None:
    data = center_summary(df).head(10)
    spec = {
        "mark": {"type": "bar", "cornerRadiusEnd": 5},
        "encoding": {
            "y": {
                "field": "centro_dist",
                "type": "nominal",
                "sort": "-x",
                "title": "Centro de distribucion",
                "axis": {"labelLimit": 260},
            },
            "x": {
                "field": "venta_neta",
                "type": "quantitative",
                "title": "Venta neta",
            },
            "tooltip": [
                {"field": "centro_dist", "type": "nominal", "title": "Centro"},
                {"field": "venta_neta", "type": "quantitative", "title": "Venta"},
                {"field": "ordenes", "type": "quantitative", "title": "Ordenes"},
                {"field": "kms_promedio", "type": "quantitative", "title": "Km prom."},
            ],
            "color": {"value": "#3d5a80"},
        },
        "height": 390,
    }
    st.vega_lite_chart(data, spec, use_container_width=True)


def chart_synthesis(df: pd.DataFrame) -> None:
    data = commune_summary(df)
    spec = {
        "mark": {"type": "circle", "opacity": 0.72, "stroke": "white"},
        "encoding": {
            "x": {"field": "ordenes", "type": "quantitative", "title": "Ordenes"},
            "y": {
                "field": "ticket_promedio",
                "type": "quantitative",
                "title": "Ticket promedio",
            },
            "size": {
                "field": "venta_neta",
                "type": "quantitative",
                "title": "Venta neta",
            },
            "color": {
                "field": "kms_promedio",
                "type": "quantitative",
                "title": "Km promedio",
                "scale": {"scheme": "viridis"},
            },
            "tooltip": [
                {"field": "comuna", "type": "nominal", "title": "Comuna"},
                {"field": "venta_neta", "type": "quantitative", "title": "Venta"},
                {"field": "ordenes", "type": "quantitative", "title": "Ordenes"},
                {
                    "field": "ticket_promedio",
                    "type": "quantitative",
                    "title": "Ticket promedio",
                },
                {"field": "kms_promedio", "type": "quantitative", "title": "Km prom."},
            ],
        },
        "height": 430,
    }
    st.vega_lite_chart(data, spec, use_container_width=True)


def base_map(df: pd.DataFrame, tiles: str = "CartoDB positron") -> folium.Map:
    return folium.Map(
        location=[df["lat"].mean(), df["lng"].mean()],
        zoom_start=10,
        tiles=tiles,
        control_scale=True,
    )


def logistics_map(df: pd.DataFrame) -> folium.Map:
    mapa = base_map(df)
    centers = center_summary(df)
    communes = commune_summary(df)

    cluster = MarkerCluster(name="Centros de distribucion").add_to(mapa)
    for _, row in centers.iterrows():
        folium.Marker(
            [row["lat_cd"], row["lng_cd"]],
            tooltip=row["centro_dist"],
            popup=(
                f"<b>{row['centro_dist']}</b><br>"
                f"Venta: {money(row['venta_neta'])}<br>"
                f"Ordenes: {int(row['ordenes'])}<br>"
                f"Comunas atendidas: {int(row['comunas'])}"
            ),
            icon=folium.Icon(color="blue", icon="home"),
        ).add_to(cluster)

    max_sales = max(float(communes["venta_neta"].max()), 1.0)
    for _, row in communes.iterrows():
        radius = 5 + 18 * math.sqrt(float(row["venta_neta"]) / max_sales)
        folium.CircleMarker(
            [row["lat"], row["lng"]],
            radius=radius,
            color="#d1495b",
            fill=True,
            fill_color="#d1495b",
            fill_opacity=0.55,
            weight=1,
            tooltip=row["comuna"],
            popup=(
                f"<b>{row['comuna']}</b><br>"
                f"Venta: {money(row['venta_neta'])}<br>"
                f"Ordenes: {int(row['ordenes'])}<br>"
                f"Ticket: {money(row['ticket_promedio'])}<br>"
                f"Km prom.: {row['kms_promedio']:.1f}"
            ),
        ).add_to(mapa)

    folium.LayerControl(collapsed=False).add_to(mapa)
    return mapa


def heat_map(df: pd.DataFrame, metric: str) -> folium.Map:
    mapa = base_map(df, tiles="CartoDB dark_matter")
    data = df[["lat", "lng", metric]].dropna().copy()
    if data.empty:
        return mapa

    if metric == "ordenes":
        data["peso"] = 1
    else:
        upper = data[metric].quantile(0.95)
        data["peso"] = data[metric].clip(upper=upper)
        max_weight = max(float(data["peso"].max()), 1.0)
        data["peso"] = data["peso"] / max_weight

    HeatMap(
        data=data[["lat", "lng", "peso"]].values.tolist(),
        radius=18,
        blur=14,
        min_opacity=0.3,
    ).add_to(mapa)
    return mapa


def choropleth_map(df: pd.DataFrame, geojson: dict, metric: str) -> folium.Map:
    mapa = base_map(df)
    geo = copy.deepcopy(geojson)
    summary = commune_summary(df)
    summary_by_key = {normalize_text(row["comuna"]): row for _, row in summary.iterrows()}

    for feature in geo["features"]:
        name = feature["properties"]["name"]
        row = summary_by_key.get(normalize_text(name))
        if row is None:
            values = {
                "venta_neta": 0,
                "ordenes": 0,
                "unidades": 0,
                "productos": 0,
                "ticket_promedio": 0,
            }
        else:
            values = {
                "venta_neta": row["venta_neta"],
                "ordenes": row["ordenes"],
                "unidades": row["unidades"],
                "productos": row["productos"],
                "ticket_promedio": row["ticket_promedio"],
            }
        feature["properties"].update(
            {
                "venta_label": money(values["venta_neta"]),
                "ordenes_label": f"{values['ordenes']:,.0f}".replace(",", "."),
                "unidades_label": f"{values['unidades']:,.0f}".replace(",", "."),
                "productos_label": f"{values['productos']:,.0f}".replace(",", "."),
                "ticket_label": money(values["ticket_promedio"]),
            }
        )

    folium.Choropleth(
        geo_data=geo,
        data=summary[["comuna", metric]],
        columns=["comuna", metric],
        key_on="feature.properties.name",
        fill_color="YlOrRd",
        fill_opacity=0.78,
        line_opacity=0.35,
        nan_fill_color="#d9d9d9",
        legend_name=metric.replace("_", " ").title(),
        name=metric.replace("_", " ").title(),
    ).add_to(mapa)

    folium.GeoJson(
        geo,
        name="Detalle por comuna",
        style_function=lambda _: {"fillOpacity": 0, "color": "#495057", "weight": 0.8},
        tooltip=folium.GeoJsonTooltip(
            fields=[
                "name",
                "venta_label",
                "ordenes_label",
                "unidades_label",
                "productos_label",
                "ticket_label",
            ],
            aliases=[
                "Comuna:",
                "Venta:",
                "Ordenes:",
                "Unidades:",
                "Productos:",
                "Ticket:",
            ],
            localize=True,
        ),
    ).add_to(mapa)

    folium.LayerControl(collapsed=False).add_to(mapa)
    return mapa


def panorama_tab(df: pd.DataFrame) -> None:
    st.subheader("Panorama general del negocio")
    st.caption("Graficos estadisticos tradicionales como apoyo al analisis geoespacial.")
    show_kpis(df)

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("**Venta neta por canal**")
        chart_channel_sales(df)
    with col2:
        st.markdown("**Evolucion mensual de venta y ordenes**")
        chart_monthly_sales(df)

    col3, col4 = st.columns(2)
    with col3:
        st.markdown("**Top comunas por venta neta**")
        chart_top_communes(df)
    with col4:
        st.markdown("**Top centros por venta neta**")
        chart_centers(df)


def logistics_tab(df: pd.DataFrame) -> None:
    st.subheader("Mapa de la red logistica")
    st.caption("Centros de distribucion y comunas con circulos proporcionales a venta neta.")
    st_folium(logistics_map(df), height=610, use_container_width=True)


def heatmap_tab(df: pd.DataFrame) -> None:
    st.subheader("Mapa de calor")
    metric = st.radio(
        "Ponderar intensidad por",
        ["venta_neta", "ordenes", "unidades", "productos"],
        horizontal=True,
    )
    st_folium(heat_map(df, metric), height=610, use_container_width=True)


def choropleth_tab(df: pd.DataFrame, geojson: dict) -> None:
    st.subheader("Mapa de coropletas por comuna")
    metric = st.selectbox(
        "Metrica para colorear comunas",
        ["venta_neta", "ordenes", "unidades", "productos", "ticket_promedio"],
    )
    st_folium(choropleth_map(df, geojson, metric), height=610, use_container_width=True)

    st.markdown("**Ranking comunal segun la metrica seleccionada**")
    summary = commune_summary(df).sort_values(metric, ascending=False).head(12)
    st.dataframe(
        summary[["comuna", "venta_neta", "ordenes", "unidades", "productos", "ticket_promedio", "kms_promedio"]],
        use_container_width=True,
        hide_index=True,
    )


def synthesis_tab(df: pd.DataFrame) -> None:
    st.subheader("Visualizacion de sintesis")
    st.caption("Relacion entre volumen, ticket, venta y distancia promedio por comuna.")
    chart_synthesis(df)

    st.markdown("**Lectura ejecutiva**")
    communes = commune_summary(df)
    top = communes.iloc[0]
    st.write(
        f"La comuna con mayor venta filtrada es **{top['comuna']}** con "
        f"**{money(top['venta_neta'])}**. Las comunas con alto ticket y baja distancia "
        "son candidatas a estrategias de retencion; las comunas lejanas con baja venta "
        "requieren revisar cobertura, surtido y campanas territoriales."
    )


def main() -> None:
    st.title("Dashboard geoespacial de ventas y logistica")
    st.write("Aplicacion en Streamlit con graficos estadisticos y mapas Folium.")

    try:
        df = load_data()
        geojson = load_geojson()
    except Exception as exc:
        st.error("No fue posible cargar los archivos de datos requeridos.")
        st.exception(exc)
        return

    filtered = apply_filters(df)
    if filtered.empty:
        st.warning("No hay datos para los filtros seleccionados.")
        return

    tabs = st.tabs(
        [
            "1. Panorama general",
            "2. Red logistica",
            "3. Heatmap",
            "4. Coropleta",
            "5. Sintesis",
        ]
    )

    with tabs[0]:
        panorama_tab(filtered)
    with tabs[1]:
        logistics_tab(filtered)
    with tabs[2]:
        heatmap_tab(filtered)
    with tabs[3]:
        choropleth_tab(filtered, geojson)
    with tabs[4]:
        synthesis_tab(filtered)


if __name__ == "__main__":
    main()
