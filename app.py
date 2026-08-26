import streamlit as st
import gpxpy
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from datetime import timedelta
import folium
from streamlit_folium import st_folium
import io
import xml.etree.ElementTree as ET

st.set_page_config(page_title="Perfil GPX Pro", layout="wide")
st.title("Generador de Perfiles Profesional (GPX, KML)")

# Paleta de colores únicos para los puertos
DISTINCT_PORT_COLORS = [
    '#e41a1c', '#4daf4a', '#984ea3', '#ff7f00', '#a65628', 
    '#f781bf', '#1b9e77', '#d95f02', '#7570b3', '#e7298a', '#66a61e'
]

WAYPOINT_ICONS = {
    "Localidad": "🏙️",
    "Avituallamiento": "🍎",
    "Peligro": "⚠️",
    "Frontera": "🛃"
}

# ── 1. FUNCIONES DE CÁLCULO E IBP (Calibrado a escala real) ──
def calculate_segment_ibp(sub_df):
    score = 0
    for i in range(1, len(sub_df)):
        d_m = sub_df.iloc[i].get('dist_delta', 0)
        if d_m > 0:
            d_ele = sub_df.iloc[i]['ele_smooth'] - sub_df.iloc[i-1]['ele_smooth']
            if d_ele > 0:
                slope = (d_ele / d_m) * 100
                factor = 1.0 + (slope / 4.0) ** 1.5
                score += (d_m / 1000.0) * slope * factor
    # Factor calibrado para alinear con la escala estándar de puertos icónicos
    return round(score * 0.16, 1)

def parse_route_file(uploaded_file):
    filename = uploaded_file.name.lower()
    df = pd.DataFrame()
    route_name = uploaded_file.name.split('.')[0]
    
    if filename.endswith('.kml'):
        points = []
        try:
            tree = ET.parse(uploaded_file)
            for elem in tree.iter():
                if elem.tag.endswith('coordinates'):
                    text = elem.text
                    if text:
                        for line in text.strip().split():
                            parts = line.split(',')
                            if len(parts) >= 2:
                                lon, lat = float(parts[0]), float(parts[1])
                                ele = float(parts[2]) if len(parts) > 2 else 0.0
                                points.append({'time': None, 'lat': lat, 'lon': lon, 'ele': ele})
        except Exception:
            pass
        df = pd.DataFrame(points)
    else: # GPX por defecto
        gpx = gpxpy.parse(uploaded_file)
        route_name = gpx.name if gpx.name else "Ruta GPX"
        if not route_name and gpx.tracks and gpx.tracks[0].name:
            route_name = gpx.tracks[0].name

        points = [{'time': p.time, 'lat': p.latitude, 'lon': p.longitude, 'ele': p.elevation} 
                 for track in gpx.tracks for segment in track.segments for p in segment.points]
        df = pd.DataFrame(points)

    if df.empty or 'ele' not in df.columns:
        return None, 0, 0, 0, 0, route_name, 0, 0, 0, 0, 0

    df['dist_delta'] = 0.0
    for i in range(1, len(df)):
        pt1 = gpxpy.gpx.GPXTrackPoint(df.loc[i-1, 'lat'], df.loc[i-1, 'lon'])
        pt2 = gpxpy.gpx.GPXTrackPoint(df.loc[i, 'lat'], df.loc[i, 'lon'])
        df.loc[i, 'dist_delta'] = pt1.distance_2d(pt2) or 0.0

    df['dist_km'] = df['dist_delta'].cumsum() / 1000.0
    df['ele_smooth'] = df['ele'].rolling(window=15, min_periods=1, center=True).mean()

    ele_diff = df['ele_smooth'].diff()
    pos_gain = ele_diff[ele_diff > 0].sum()
    neg_gain = abs(ele_diff[ele_diff < 0].sum())

    ibp_index = calculate_segment_ibp(df)

    total_dist_km = df['dist_km'].iloc[-1]
    if 'time' in df.columns and df['time'].notnull().all():
        try:
            total_time_sec = (df['time'].iloc[-1] - df['time'].iloc[0]).total_seconds()
            time_deltas = df['time'].diff().dt.total_seconds().fillna(0)
            speeds = np.where(time_deltas > 0, (df['dist_delta'] / time_deltas) * 3.6, 0)
            moving_mask = speeds > 1.5
            moving_time_sec = time_deltas[moving_mask].sum()
            avg_speed = (total_dist_km / (moving_time_sec / 3600)) if moving_time_sec > 0 else 0
        except:
            total_time_sec = moving_time_sec = avg_speed = 0
    else:
        total_time_sec = moving_time_sec = avg_speed = 0

    return df, total_dist_km, total_time_sec, moving_time_sec, avg_speed, route_name, \
           df['ele_smooth'].min(), df['ele_smooth'].max(), pos_gain, neg_gain, ibp_index

def detect_climbs(df, min_dist_m=800, min_gain_m=40):
    climbs = []
    n = len(df)
    i = 0
    while i < n - 1:
        if df['ele_smooth'].iloc[i+1] > df['ele_smooth'].iloc[i]:
            start_idx = i
            j = i + 1
            max_ele = df['ele_smooth'].iloc[j]
            drop_tolerance = 30.0 
            while j < n - 1:
                next_ele = df['ele_smooth'].iloc[j+1]
                if next_ele >= max_ele:
                    max_ele = next_ele
                    j += 1
                else:
                    diff = max_ele - next_ele
                    if diff <= drop_tolerance:
                        j += 1
                    else:
                        break
            end_idx = j
            dist = (df['dist_km'].iloc[end_idx] - df['dist_km'].iloc[start_idx]) * 1000
            gain = df['ele_smooth'].iloc[end_idx] - df['ele_smooth'].iloc[start_idx]
            if dist >= min_dist_m and gain >= min_gain_m:
                climbs.append({
                    'start_idx': start_idx, 'end_idx': end_idx, 
                    'start_km': round(df['dist_km'].iloc[start_idx], 2),
                    'end_km': round(df['dist_km'].iloc[end_idx], 2)
                })
            i = max(end_idx, i + 1)
        else:
            i += 1
    return climbs

def get_subtramos(sub_df, s_idx, e_idx, df):
    total_dist = (df.loc[e_idx, 'dist_km'] - df.loc[s_idx, 'dist_km']) * 1000
    if total_dist >= 1500:
        mid_idx = s_idx + len(sub_df) // 2
        d1 = (df.loc[mid_idx, 'dist_km'] - df.loc[s_idx, 'dist_km']) * 1000
        g1 = df.loc[mid_idx, 'ele_smooth'] - df.loc[s_idx, 'ele_smooth']
        s1 = (g1 / d1 * 100) if d1 > 0 else 0

        d2 = (df.loc[e_idx, 'dist_km'] - df.loc[mid_idx, 'dist_km']) * 1000
        g2 = df.loc[e_idx, 'ele_smooth'] - df.loc[mid_idx, 'ele_smooth']
        s2 = (g2 / d2 * 100) if d2 > 0 else 0

        if abs(s1 - s2) >= 2.5 and d1 >= 400 and d2 >= 400:
            return f"Tramo 1: {s1:.1f}% ({int(d1)}m) | Tramo 2: {s2:.1f}% ({int(d2)}m)"
    return "Pendiente constante"

# ── 2. INTERFAZ PRINCIPAL ──
uploaded_files = st.file_uploader("Sube hasta dos archivos de ruta (GPX, KML)", type=["gpx", "kml"], accept_multiple_files=True)
if uploaded_files:
    uploaded_files = uploaded_files[:2]
    file_ids = tuple(f.name for f in uploaded_files)
    
    if 'last_files' not in st.session_state or st.session_state.last_files != file_ids:
        st.session_state.last_files = file_ids
        tracks = []
        all_editor_data = []
        
        for t_idx, uploaded_file in enumerate(uploaded_files):
            df_raw, total_dist, total_time, moving_time, avg_speed, default_name, min_e, max_e, pos_g, neg_g, ibp_index = parse_route_file(uploaded_file)
            if df_raw is not None and not df_raw.empty:
                raw_climbs = detect_climbs(df_raw)
                tracks.append({
                    'name': default_name,
                    'df': df_raw,
                    'total_dist': total_dist,
                    'total_time': total_time,
                    'moving_time': moving_time,
                    'avg_speed': avg_speed,
                    'min_e': min_e,
                    'max_e': max_e,
                    'pos_g': pos_g,
                    'neg_g': neg_g,
                    'ibp_index': ibp_index
                })
                for idx, c in enumerate(raw_climbs):
                    all_editor_data.append({
                        "Incluir": True, 
                        "Nombre": f"{default_name} - Puerto #{idx+1}" if len(uploaded_files) > 1 else f"Puerto #{idx+1}", 
                        "Inicio (km)": c['start_km'], 
                        "Fin (km)": c['end_km'],
                        "track_idx": t_idx
                    })
                    
        st.session_state.tracks = tracks
        st.session_state.ports_df = pd.DataFrame(all_editor_data)
        st.session_state.waypoints_df = pd.DataFrame(columns=["Incluir", "Nombre", "Km", "Tipo"])
        st.session_state.start_name = "SALIDA"
        st.session_state.end_name = "LLEGADA"

    if 'tracks' in st.session_state and st.session_state.tracks:
        tracks = st.session_state.tracks
        df_ref = tracks[0]['df']
        
        # Inputs personalizados para Nombres
        col_n1, col_n2 = st.columns(2)
        st.session_state.start_name = col_n1.text_input("Nombre Salida", value=st.session_state.start_name)
        st.session_state.end_name = col_n2.text_input("Nombre Llegada", value=st.session_state.end_name)
        
        # ── PANEL DE MÉTRICAS GENERALES ARRIBA ──
        custom_title = st.text_input("Nombre de la ruta:", value=tracks[0]['name'])
        
        if len(tracks) == 1:
            trk = tracks[0]
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Distancia", f"{trk['total_dist']:.2f} km")
            c2.metric("Velocidad Media", f"{trk['avg_speed']:.1f} km/h")
            c3.metric("Índice Dificultad (IBP)", f"{trk['ibp_index']}")
            c4.metric("Alt. Máxima", f"{trk['max_e']:.0f} m")
            
            c5, c6, c7, c8 = st.columns(4)
            c5.metric("Alt. Mínima", f"{trk['min_e']:.0f} m")
            c6.metric("D+ Acumulado", f"{trk['pos_g']:.0f} m")
            c7.metric("Tiempo Total", str(timedelta(seconds=int(trk['total_time']))))
            c8.metric("En Movimiento", str(timedelta(seconds=int(trk['moving_time']))))
        else:
            st.markdown("### 📊 Comparativa de Estadísticas (Track 1 vs Track 2)")
            col_t1, col_t2 = st.columns(2)
            
            for t_idx, (col_container, trk) in enumerate(zip([col_t1, col_t2], tracks)):
                with col_container:
                    st.markdown(f"**Track {t_idx+1}: {trk['name']}**")
                    cc1, cc2 = st.columns(2)
                    cc1.metric("Distancia", f"{trk['total_dist']:.2f} km")
                    cc2.metric("Velocidad Media", f"{trk['avg_speed']:.1f} km/h")
                    
                    cc3, cc4 = st.columns(2)
                    cc3.metric("IBP", f"{trk['ibp_index']}")
                    cc4.metric("Alt. Máxima", f"{trk['max_e']:.0f} m")
                    
                    cc5, cc6 = st.columns(2)
                    cc5.metric("Alt. Mínima", f"{trk['min_e']:.0f} m")
                    cc6.metric("D+ Acumulado", f"{trk['pos_g']:.0f} m")
                    
                    cc7, cc8 = st.columns(2)
                    cc7.metric("Tiempo Total", str(timedelta(seconds=int(trk['total_time']))))
                    cc8.metric("En Movimiento", str(timedelta(seconds=int(trk['moving_time']))))
                    st.divider()

        # Procesar puertos activos
        active_climbs = []
        table_display_rows = []
        csv_rows = []
        
        for index, row in st.session_state.ports_df.iterrows():
            incluir = row.get("Incluir", True)
            t_idx = int(row.get("track_idx", 0))
            if t_idx >= len(tracks):
                t_idx = 0
            df_t = tracks[t_idx]['df']
            
            raw_name = row.get("Nombre", f"Puerto #{index+1}")
            name = f"Puerto #{index+1}" if pd.isna(raw_name) or str(raw_name).strip() == "" else str(raw_name)
                
            try:
                s_km = float(row.get("Inicio (km)", 0))
                e_km = float(row.get("Fin (km)", 0))
            except:
                continue
            
            s_idx = (df_t['dist_km'] - s_km).abs().idxmin()
            e_idx = (df_t['dist_km'] - e_km).abs().idxmin()
            if s_idx >= e_idx: s_idx, e_idx = e_idx, s_idx
            
            sub_df = df_t.iloc[s_idx:e_idx+1]
            dist_m = (df_t.loc[e_idx, 'dist_km'] - df_t.loc[s_idx, 'dist_km']) * 1000
            gain_m = sub_df['ele_smooth'].diff().clip(lower=0).sum()
            avg_slope = (gain_m / dist_m * 100) if dist_m > 0 else 0
            max_alt = sub_df['ele_smooth'].max()
            port_ibp = calculate_segment_ibp(sub_df)
            subtramos_text = get_subtramos(sub_df, s_idx, e_idx, df_t)
            
            if incluir:
                active_climbs.append({
                    'name': name, 'track_idx': t_idx, 'start_idx': s_idx, 'end_idx': e_idx, 'start_km': s_km, 
                    'end_km': e_km, 'dist_km': dist_m/1000, 'gain_m': gain_m, 'avg_slope': avg_slope, 
                    'max_alt': max_alt, 'port_ibp': port_ibp
                })
                
            table_display_rows.append({
                "Incluir": incluir, "Nombre": name, "Inicio (km)": s_km, "Fin (km)": e_km,
                "Dist. (km)": round(dist_m / 1000.0, 2), "Desnivel (m)": round(gain_m, 0),
                "Pendiente (%)": round(avg_slope, 1), "Alt. Pico (m)": round(max_alt, 0),
                "IBP Puerto": port_ibp, "Detalle Subtramos": subtramos_text, "track_idx": t_idx
            })
            
            csv_rows.append({
                "Nombre": name, "Track": f"Track {t_idx+1}", "Inicio_km": s_km, "Fin_km": e_km, "Distancia_km": dist_m/1000, 
                "Desnivel_m": gain_m, "Pendiente_%": avg_slope, "Alt_Pico_m": max_alt, "IBP_Puerto": port_ibp, "Detalle": subtramos_text
            })

        active_climbs = sorted(active_climbs, key=lambda x: x['start_km'])

        # ── 3. MAPA Y PERFIL INTERACTIVO (PLOTLY) ──
        st.subheader("Ubicación y Perfil Altimétrico Interactivo")
        col_map, col_plot = st.columns(2)
        
        track_colors = ['#1f77b4', '#ff7f0e']
        
        with col_map:
            st.write("Mapa de la ruta (Puertos y puntos de interés)")
            m = folium.Map(location=[df_ref['lat'].mean(), df_ref['lon'].mean()], zoom_start=9)
            
            for t_idx, trk in enumerate(tracks):
                df_t = trk['df']
                t_color = track_colors[t_idx % len(track_colors)]
                folium.PolyLine(list(zip(df_t['lat'], df_t['lon'])), color=t_color, weight=4, opacity=0.6, tooltip=f"Track {t_idx+1}: {trk['name']}").add_to(m)
            
            for idx, c in enumerate(active_climbs):
                t_idx = c['track_idx']
                df_t = tracks[t_idx]['df']
                climb_df = df_t.iloc[c['start_idx']:c['end_idx']+1]
                p_color = DISTINCT_PORT_COLORS[idx % len(DISTINCT_PORT_COLORS)]
                folium.PolyLine(list(zip(climb_df['lat'], climb_df['lon'])), color=p_color, weight=6, 
                                tooltip=f"{c['name']} ({c['avg_slope']:.1f}% - IBP: {c['port_ibp']})").add_to(m)
                
            for _, wp in st.session_state.waypoints_df.iterrows():
                if wp.get("Incluir", True) and not pd.isna(wp.get("Km")):
                    try:
                        wp_km = float(wp["Km"])
                        wp_idx = (df_ref['dist_km'] - wp_km).abs().idxmin()
                        lat, lon = df_ref.loc[wp_idx, 'lat'], df_ref.loc[wp_idx, 'lon']
                        w_type = wp.get("Tipo", "Localidad")
                        icon_emoji = WAYPOINT_ICONS.get(w_type, "📍")
                        folium.Marker([lat, lon], popup=f"{icon_emoji} {wp['Nombre']} ({w_type})",
                                      icon=folium.DivIcon(html=f"<div style='font-size: 16px;'>{icon_emoji}</div>")).add_to(m)
                    except:
                        pass

            st_folium(m, width="100%", height=380)
                
        with col_plot:
            st.write("Perfil Altimétrico (Arrastra el ratón para seleccionar un tramo)")
            
            fig = go.Figure()
            for t_idx, trk in enumerate(tracks):
                df_t = trk['df']
                t_color = track_colors[t_idx % len(track_colors)]
                fig.add_trace(go.Scatter(
                    x=df_t['dist_km'], y=df_t['ele_smooth'], fill='tozeroy' if len(tracks) == 1 else None, 
                    name=f"Track {t_idx+1}: {trk['name']}" if len(tracks) > 1 else 'Altitud', 
                    line=dict(color=t_color, width=2.5 if len(tracks) > 1 else 1.5),
                    hovertemplate=f'<b>Track {t_idx+1}</b><br>Km: %{{x:.2f}} km<br>Altitud: %{{y:.0f}} m<extra></extra>'
                ))
            
            for idx, c in enumerate(active_climbs):
                t_idx = c['track_idx']
                df_t = tracks[t_idx]['df']
                sub = df_t.iloc[c['start_idx']:c['end_idx']+1]
                p_color = DISTINCT_PORT_COLORS[idx % len(DISTINCT_PORT_COLORS)]
                
                fig.add_trace(go.Scatter(
                    x=sub['dist_km'], y=sub['ele_smooth'], 
                    name=c['name'], line=dict(color=p_color, width=3.5),
                    showlegend=False,
                    hovertemplate=f'<b>{c["name"]}</b><br>Km: %{{x:.2f}}<br>Alt: %{{y:.0f}}m<br>Pendiente: {c["avg_slope"]:.1f}%<extra></extra>'
                ))
                
                mid_x = c['start_km'] + (c['end_km'] - c['start_km']) / 2
                max_y = sub['ele_smooth'].max()
                offset_y = 35 + (idx % 3) * 40
                
                fig.add_annotation(
                    x=mid_x, y=max_y,
                    text=f"<b>{c['name']}</b><br>({c['avg_slope']:.1f}%)",
                    showarrow=True, arrowhead=2, arrowsize=1, arrowwidth=1, arrowcolor=p_color,
                    ax=0, ay=-offset_y,
                    bgcolor="white", bordercolor=p_color, borderwidth=1, borderpad=4,
                    font=dict(size=8, color=p_color)
                )

            # Anotaciones verticales para Salida y Llegada
            fig.add_annotation(
                x=0, y=df_ref['ele_smooth'].iloc[0],
                text=f"<b>{st.session_state.start_name}</b><br>{df_ref['ele'].iloc[0]:.0f}m",
                textangle=-90, showarrow=True, ax=-20, ay=0,
                bgcolor="white", bordercolor="black", borderwidth=1.5,
                font=dict(size=12, color="black", weight="bold")
            )
            
            fig.add_annotation(
                x=df_ref['dist_km'].iloc[-1], y=df_ref['ele_smooth'].iloc[-1],
                text=f"<b>{st.session_state.end_name}</b><br>{df_ref['ele'].iloc[-1]:.0f}m",
                textangle=-90, showarrow=True, ax=20, ay=0,
                bgcolor="white", bordercolor="black", borderwidth=1.5,
                font=dict(size=12, color="black", weight="bold")
            )

            for _, wp in st.session_state.waypoints_df.iterrows():
                if wp.get("Incluir", True) and not pd.isna(wp.get("Km")):
                    try:
                        wp_km = float(wp["Km"])
                        wp_name = str(wp["Nombre"])
                        w_type = str(wp.get("Tipo", "Localidad"))
                        icon_emoji = WAYPOINT_ICONS.get(w_type, "📍")
                        
                        wp_idx = (df_ref['dist_km'] - wp_km).abs().idxmin()
                        wp_ele = df_ref.loc[wp_idx, 'ele_smooth']
                        
                        fig.add_annotation(
                            x=wp_km, y=wp_ele,
                            text=f"<b>{icon_emoji} {wp_name}</b>",
                            showarrow=True, arrowhead=2, arrowcolor="#333333",
                            ax=0, ay=-60,
                            bgcolor="#f9f9f9", bordercolor="#666666", borderwidth=1,
                            font=dict(size=9, color="#333333")
                        )
                    except:
                        pass
                
            fig.update_layout(
                xaxis_title="Distancia (km)", yaxis_title="Altitud (m)",
                hovermode="x unified", template="plotly_white", height=380,
                dragmode='select',
                margin=dict(l=20, r=20, t=20, b=20)
            )
            
            st.plotly_chart(fig, use_container_width=True)

        # ── 4. TABLAS EDITABLES Y EXPORTACIÓN ──
        st.subheader("Edición y Estadísticas de Puertos Detectados")
        st.session_state.ports_df = st.data_editor(pd.DataFrame(table_display_rows), num_rows="dynamic", use_container_width=True)
        
        # ── TABLA DE COMPARACIÓN IBP (Diseño limpio y compacto) ──
        st.subheader("Referencia IBP (Puertos Icónicos)")
        ibp_ref_data = pd.DataFrame({
            "Puerto": ["Angliru", "Izoard (Casse Deserte)", "Tourmalet (Luz St Sauveur)"],
            "IBP Puerto": [235, 165, 175]
        })
        st.dataframe(ibp_ref_data, hide_index=True, use_container_width=True)

        st.subheader("Gestión de Puntos de Interés / Waypoints")
        st.session_state.waypoints_df = st.data_editor(
            st.session_state.waypoints_df,
            num_rows="dynamic",
            column_config={
                "Incluir": st.column_config.CheckboxColumn("Incluir", default=True),
                "Tipo": st.column_config.SelectboxColumn("Tipo", options=list(WAYPOINT_ICONS.keys()), default="Localidad"),
                "Km": st.column_config.NumberColumn("Km", format="%.2f")
            },
            use_container_width=True
        )