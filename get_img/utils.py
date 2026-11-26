import rasterio
import matplotlib.pyplot as plt
import numpy as np
import math
import re

from pathlib import Path
from collections import defaultdict
from rasterio.warp import transform as warp_transform


# =====================================================
# CONFIGURACIÓN
# =====================================================

IMAGES_DIR = Path("/home/cbltic/CDIO-I/get_img/imatges")

# Ground Truth
TARGET_LAT = 17.034261
TARGET_LON = 78.183078

BANDS = ["red", "green", "blue", "nir"]

SATELLITES = ["A", "B", "C"]


# =====================================================
# DISTANCIA HAVERSINE
# =====================================================

def haversine_distance(lat1, lon1, lat2, lon2):

    R = 6371000.0

    lat1, lon1, lat2, lon2 = map(
        math.radians, [lat1, lon1, lat2, lon2]
    )

    dlat = lat2 - lat1
    dlon = lon2 - lon1

    a = (
        math.sin(dlat / 2)**2
        + math.cos(lat1) * math.cos(lat2)
        * math.sin(dlon / 2)**2
    )

    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

    return R * c


# =====================================================
# IDENTIFICAR BANDA
# =====================================================

def identify_band(filename):

    filename = filename.lower()

    for band in BANDS:
        if filename.endswith(f"_{band}.tif"):
            return band

    return None


# =====================================================
# IDENTIFICAR SATÉLITE
# =====================================================

def identify_satellite(filename):

    match = re.search(r"S2[A-C]", filename.upper())

    if match:
        return match.group(0)[-1]

    return None


# =====================================================
# SELECCIONAR PUNTO Y CALCULAR ERROR
# =====================================================

def calculate_error(tif_path):

    with rasterio.open(tif_path) as src:

        img = src.read(1)

        transform = src.transform
        src_crs = src.crs

        if src_crs is None:
            print("ERROR: La imagen no tiene CRS.")
            return None

        fig, ax = plt.subplots(figsize=(10, 8))

        im = ax.imshow(img, cmap="gray")
        plt.colorbar(im, ax=ax)

        ax.set_title(
            f"{tif_path.name}\n"
            "Selecciona el punto correspondiente al Ground Truth"
        )

        selected = []

        # Máscara de píxeles válidos
        valid_mask = src.read_masks(1)

        def onclick(event):

            if event.inaxes != ax:
                return

            if event.xdata is None or event.ydata is None:
                return

            x_pix = int(event.xdata)
            y_pix = int(event.ydata)

            if not (0 <= x_pix < img.shape[1] and
                    0 <= y_pix < img.shape[0]):
                return

            # Comprobar que el píxel contiene datos válidos
            if valid_mask[y_pix, x_pix] == 0:
                print("Píxel sin datos. Selecciona otro.")
                return

            # Coordenadas del centro del píxel
            x_proj, y_proj = rasterio.transform.xy(
                transform, y_pix, x_pix
            )

            # Transformar coordenadas a EPSG:4326
            lons, lats = warp_transform(
                src_crs,
                "EPSG:4326",
                [x_proj],
                [y_proj]
            )

            lon = lons[0]
            lat = lats[0]

            # Calcular distancia respecto al Ground Truth
            error = haversine_distance(
                lat,
                lon,
                TARGET_LAT,
                TARGET_LON
            )

            selected.append(error)

            print("\n----------------------------------------")
            print(f"Archivo: {tif_path.name}")
            print(f"Pixel: ({x_pix}, {y_pix})")
            print(f"Latitud: {lat:.8f}")
            print(f"Longitud: {lon:.8f}")
            print(f"Ground Truth: ({TARGET_LAT}, {TARGET_LON})")
            print(f"Error: {error:.3f} m")
            print("----------------------------------------")

            plt.close(fig)

        fig.canvas.mpl_connect(
            "button_press_event",
            onclick
        )

        plt.show()

        return selected[0] if selected else None


# =====================================================
# CALCULAR RMSE
# =====================================================

def calculate_rmse(errors):

    if len(errors) == 0:
        return None

    errors = np.array(errors)

    return np.sqrt(np.mean(errors ** 2))


# =====================================================
# PROGRAMA PRINCIPAL
# =====================================================

if __name__ == "__main__":

    print("\n==========================================")
    print("       RMSE SENTINEL-2 ANALYSIS")
    print("==========================================")

    # Comprobar carpeta
    if not IMAGES_DIR.exists():
        print(f"ERROR: No existe la carpeta: {IMAGES_DIR}")
        exit()

    # Buscar GeoTIFF
    print("\nBuscando imágenes GeoTIFF...")

    tif_files = sorted(IMAGES_DIR.glob("*.tif"))

    print(f"GeoTIFF encontrados: {len(tif_files)}")

    if not tif_files:
        print("No se han encontrado imágenes.")
        exit()

    # Diccionarios para almacenar errores
    errors_band = defaultdict(list)
    errors_satellite = defaultdict(list)

    errors_global = []

    # =================================================
    # IDENTIFICAR IMÁGENES
    # =================================================

    print("\nIdentificando bandas y satélites...\n")

    valid_files = []

    for tif in tif_files:

        band = identify_band(tif.name)
        satellite = identify_satellite(tif.name)

        if band is None or satellite is None:
            print(f"IGNORADO: {tif.name}")
            continue

        valid_files.append((tif, band, satellite))

        print(
            f"{tif.name} | "
            f"Banda: {band} | "
            f"Satélite: Sentinel-2{satellite}"
        )

    print(f"\nTotal de imágenes válidas: {len(valid_files)}")

    if not valid_files:
        print("No se han encontrado imágenes válidas.")
        exit()

    # =================================================
    # SELECCIÓN MANUAL DE PUNTOS
    # =================================================

    for i, (tif, band, satellite) in enumerate(valid_files, start=1):

        print("\n" + "=" * 55)
        print(f"IMAGEN {i}/{len(valid_files)}")
        print(f"Satélite: Sentinel-2{satellite}")
        print(f"Banda: {band}")
        print("Selecciona el punto Ground Truth en la ventana.")
        print("=" * 55)

        error = calculate_error(tif)

        if error is None:
            print("No se ha seleccionado ningún punto.")
            continue

        # Guardar error por banda
        errors_band[band].append(error)

        # Guardar error por satélite
        errors_satellite[satellite].append(error)

        # Guardar error global
        errors_global.append(error)

    # =================================================
    # RESULTADOS FINALES
    # =================================================

    print("\n")
    print("=" * 60)
    print("                 RESULTADOS RMSE")
    print("=" * 60)

    # RMSE por banda
    print("\n--- RMSE POR BANDA ---")

    for band in BANDS:

        rmse = calculate_rmse(errors_band[band])

        if rmse is not None:

            print(
                f"{band.upper():10s} | "
                f"RMSE: {rmse:.3f} m | "
                f"N = {len(errors_band[band])}"
            )

        else:
            print(f"{band.upper():10s} | Sin datos")

    # RMSE por satélite
    print("\n--- RMSE POR SATÉLITE ---")

    for satellite in SATELLITES:

        rmse = calculate_rmse(errors_satellite[satellite])

        if rmse is not None:

            print(
                f"Sentinel-2{satellite} | "
                f"RMSE: {rmse:.3f} m | "
                f"N = {len(errors_satellite[satellite])}"
            )

        else:
            print(f"Sentinel-2{satellite} | Sin datos")

    # RMSE global
    print("\n--- RMSE GLOBAL ---")

    rmse_global = calculate_rmse(errors_global)

    if rmse_global is not None:

        print(f"Total de puntos: {len(errors_global)}")
        print(f"RMSE GLOBAL: {rmse_global:.3f} m")

    else:
        print("No hay datos para calcular el RMSE.")

    print("\n" + "=" * 60)
    print("                 FIN DEL ANÁLISIS")
    print("=" * 60)
