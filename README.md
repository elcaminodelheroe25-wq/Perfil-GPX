# Perfil GPX Pro

Generador de perfiles profesionales y comparador de rutas (**GPX, KML**) con análisis avanzado de puertos de montaña, cálculo de índice de dificultad IBP y gestión de puntos de interés (waypoints).

## Instalación (Windows)

```powershell
cd perfil_gpx
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt

```

## Uso

```powershell
streamlit run app.py

```

1. Se abrirá la interfaz en el navegador.
2. Sube **hasta dos archivos** de ruta (`.gpx` o `.kml`).
3. Analiza las métricas, el mapa interactivo y el perfil altimétrico.
4. Edita o ajusta los puertos detectados y añade tus propios waypoints.
5. Exporta los datos en CSV o descarga las rutas actualizadas en formato GPX/KML.

## Características Principales

* **Soporte Multitrack**: Sube y compara hasta 2 rutas de forma simultánea con paneles de métricas comparativos (distancia, velocidad media, desnivel acumulado, tiempos, etc.).
* **Compatibilidad de formatos**: Lectura y procesamiento de archivos `.gpx` y `.kml`.
* **Mapa interactivo**: Visualización de los trazados, puertos y puntos de interés mediante Folium.
* **Perfil altimétrico dinámico**: Gráficos interactivos generados con Plotly con anotaciones de puertos, salidas y llegadas.
* **Detección automática de puertos**: Identificación de subidas con cálculo de pendientes medias, desniveles, altitud máxima, subtramos y comparación con puertos icónicos mediante el **Índice IBP**.
* **Gestión de Waypoints**: Añade y clasifica puntos de interés personalizados (localidades, avituallamientos, peligros, fronteras).
* **Exportación avanzada**: Descarga tablas de puertos en CSV y archivos de ruta completos en GPX o KML con los waypoints perfectamente integrados.