import rasterio
import matplotlib.pyplot as plt
import numpy as np
import math
import re
import csv

from pathlib import Path
from collections import defaultdict
from rasterio.warp import transform as warp_transform


# =====================================================
# CONFIGURACIÓN
# =====================================================
BASE_DIR = Path(__file__).resolve().parent
IMAGES_DIR = BASE_DIR / "imatges"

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
            "Selecciona el centro del calibration target"
        )

        selected = []
        valid_mask = src.read_masks(1)

        # Transformar Ground Truth al CRS de la imagen
        gt_x, gt_y = warp_transform(
            "EPSG:4326",
            src_crs,
            [TARGET_LON],
            [TARGET_LAT]
        )

        def onclick(event):

            if event.inaxes != ax:
                return

            if event.xdata is None or event.ydata is None:
                return

            x_pix = int(event.xdata + 0.5)  # imshow: el píxel j va de j-0.5 a j+0.5
            y_pix = int(event.ydata + 0.5)

            if not (0 <= x_pix < img.shape[1] and
                    0 <= y_pix < img.shape[0]):
                return

            if valid_mask[y_pix, x_pix] == 0:
                print("Píxel sin datos. Selecciona otro.")
                return

            # Centro del píxel en coordenadas proyectadas
            x_proj, y_proj = rasterio.transform.xy(
                transform, y_pix, x_pix
            )

            # Transformar a coordenadas geográficas
            lons, lats = warp_transform(
                src_crs,
                "EPSG:4326",
                [x_proj],
                [y_proj]
            )

            lon = lons[0]
            lat = lats[0]

            # Error geográfico en metros
            error = haversine_distance(
                lat, lon,
                TARGET_LAT, TARGET_LON
            )

            # Desplazamiento respecto al Ground Truth
            dx = x_proj - gt_x[0]
            dy = y_proj - gt_y[0]

            result = {
                "filename": tif_path.name,
                "pixel_x": x_pix,
                "pixel_y": y_pix,
                "latitude": lat,
                "longitude": lon,
                "x_projected": x_proj,
                "y_projected": y_proj,
                "dx": dx,
                "dy": dy,
                "error_m": error
            }

            selected.append(result)

            print("\n----------------------------------------")
            print(f"Archivo: {tif_path.name}")
            print(f"Pixel: ({x_pix}, {y_pix})")
            print(f"Latitud: {lat:.8f}")
            print(f"Longitud: {lon:.8f}")
            print(f"Desplazamiento X: {dx:.3f} m")
            print(f"Desplazamiento Y: {dy:.3f} m")
            print(f"Error geométrico: {error:.3f} m")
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
# RECALIBRACIÓN GEOMÉTRICA
# =====================================================

def apply_geometric_correction(tif_path, result):

    # Carpeta donde guardaremos las imágenes corregidas
    output_dir = BASE_DIR / "imatges_recalibrades"
    output_dir.mkdir(parents=True, exist_ok=True)

    # Nombre del archivo corregido
    output_path = output_dir / tif_path.name

    # Recuperamos los desplazamientos calculados
    dx = result["dx"]
    dy = result["dy"]

    with rasterio.open(tif_path) as src:

        # Copiamos los metadatos originales
        profile = src.profile.copy()

        # Leemos los datos originales
        data = src.read()

        # Corregimos la georreferenciación mediante
        # una traslación en sentido contrario al error
        corrected_transform = (
            rasterio.Affine.translation(-dx, -dy)
            * src.transform
        )

        # Actualizamos la transformación espacial
        profile.update(transform=corrected_transform)

        # Guardamos el GeoTIFF corregido
        with rasterio.open(output_path, "w", **profile) as dst:
            dst.write(data)

    print(f"Imagen recalibrada: {output_path.name}")
    print(f"Corrección X: {-dx:.3f} m")
    print(f"Corrección Y: {-dy:.3f} m")

    return output_path


def identify_date(filename):

    # Buscar fecha YYYYMMDD en el identificador Sentinel
    match = re.search(r"(20\d{6})", filename)

    if match:
        return match.group(1)

    return "unknown"


def save_results(results):

    output_file = IMAGES_DIR / "geometry_results.csv"

    if not results:
        print("No hay resultados para guardar.")
        return

    with open(output_file, "w", newline="", encoding="utf-8") as f:

        writer = csv.DictWriter(
            f,
            fieldnames=list(results[0].keys())
        )

        writer.writeheader()
        writer.writerows(results)

    print(f"\nResultados guardados en: {output_file}")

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

    # Almacenar todos los resultados
    results = []

    errors_band = defaultdict(list)
    errors_satellite = defaultdict(list)
    errors_date = defaultdict(list)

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
        print("Selecciona el centro del target.")
        print("=" * 55)


        result = calculate_error(tif)

        if result is None:
            print("No se ha seleccionado ningún punto.")
            continue

        # Aplicar recalibración geométrica
        corrected_path = apply_geometric_correction(tif, result)


        # Añadir metadatos
        result["band"] = band
        result["satellite"] = satellite
        result["date"] = identify_date(tif.name)

        results.append(result)

        error = result["error_m"]

        # Agrupar errores
        errors_band[band].append(error)
        errors_satellite[satellite].append(error)
        errors_date[result["date"]].append(error)
        errors_global.append(error)

    # Guardar los resultados completos
    save_results(results)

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