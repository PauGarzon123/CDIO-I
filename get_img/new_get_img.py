from pystac_client import Client
from pystac_client.exceptions import APIError

import geopandas as gpd
import json
from tqdm import tqdm
import pprint
from collections import Counter
from pathlib import Path
import time
import rasterio
from rasterio.mask import mask
from rasterio.windows import from_bounds
import matplotlib.pyplot as plt

from concurrent.futures import ThreadPoolExecutor


# ============================================================
# CONFIGURACIÓ DE RUTES
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

POLYGON_FILE = BASE_DIR / "polygon.geojson"
CONFIG_FILE = BASE_DIR / "config.json"

# Carpetes GeoTIFF
OUTPUT_DIR_L1C = BASE_DIR / "imatges" / "L1C"
OUTPUT_DIR_L2A = BASE_DIR / "imatges" / "L2A"

# Carpetes RGB
RGB_DIR_L1C = BASE_DIR / "rgb" / "L1C"
RGB_DIR_L2A = BASE_DIR / "rgb" / "L2A"

# Impressió de diccionaris
pp = pprint.PrettyPrinter(indent=4)


# ============================================================
# 1. CERCA D'IMATGES AL CATÀLEG STAC
# ============================================================

def search_catalog(catalog, level, max_cloud=None):
    """
    Busca imatges Sentinel-2 L1C o L2A que intersecten el polígon
    dins del període definit al config.json.

    Incorpora reintents automàtics en cas d'error 429
    (Rate limit exceeded) del servidor Copernicus.
    """

    # Escollim la URL del catàleg
    if catalog == "element84":

        catalog_url = "https://earth-search.aws.element84.com/v1"

    elif catalog == "copernicus":

        catalog_url = "https://stac.dataspace.copernicus.eu/v1"

    else:

        raise ValueError(
            "Invalid catalog name. Choose 'copernicus' or 'element84'."
        )

    # Escollim la col·lecció segons el nivell
    if level == "L1C":

        collection = "sentinel-2-l1c"

    elif level == "L2A":

        collection = "sentinel-2-l2a"

    else:

        raise ValueError("El nivell ha de ser L1C o L2A.")

    # Llegim el polígon
    gdf = gpd.read_file(POLYGON_FILE)

    aoi = gdf.geometry[0].__geo_interface__

    # Llegim les dates del config
    with open(CONFIG_FILE) as f:

        config = json.load(f)

    # Filtre de núvols
    query = None

    if max_cloud is not None:

        query = {
            "eo:cloud_cover": {
                "lt": max_cloud
            }
        }

    # Connexió amb el catàleg
    print(f"\nConnectant amb el catàleg {catalog}...")

    client = Client.open(catalog_url)

    # Preparem la cerca
    search = client.search(

        collections=[collection],

        intersects=aoi,

        datetime=f"{config['START_DATE']}/{config['END_DATE']}",

        query=query,

        limit=100

    )

    # ========================================================
    # REINTENTS AUTOMÀTICS EN CAS D'ERROR 429
    # ========================================================

    max_retries = 5

    items = None

    for attempt in range(max_retries):

        try:

            print(
                f"\nCercant imatges {level} "
                f"(intent {attempt + 1}/{max_retries})..."
            )

            items = list(search.items())

            print("Cerca completada correctament.")

            break

        except APIError as e:

            error_text = str(e)

            if "429" in error_text or "Rate limit" in error_text:

                espera = 15 * (2 ** attempt)

                print(
                    "\nCopernicus ha limitat les peticions (429)."
                )

                print(
                    f"Esperant {espera} segons abans de tornar-ho a provar..."
                )

                time.sleep(espera)

            else:

                raise

    # Si han fallat tots els intents
    if items is None:

        raise RuntimeError(
            f"No s'han pogut recuperar les imatges {level} "
            f"després de {max_retries} intents."
        )

    # ========================================================
    # COMPTADOR D'IMATGES PER SATÈL·LIT
    # ========================================================

    platform_counter = Counter()

    for it in items:

        props = it.properties or {}

        platform = (

            props.get("platform")

            or props.get("satellite:id")

            or "unknown"

        ).lower()

        platform_counter[platform] += 1

    # Mostrem els resultats
    print(f"\nImatges {level} per plataforma:")

    if max_cloud is None:

        print("Sense filtre de núvols:")

    else:

        print(f"Núvols < {max_cloud} %:")

    pp.pprint(dict(platform_counter))

    print(f"Total d'imatges {level}: {len(items)}")

    # Pausa entre cerques
    time.sleep(5)

    return items, platform_counter


# ============================================================
# 2. DESCÀRREGA DE BANDES
# ============================================================

def download_band(item, band, out_dir):
    """
    Descarrega una banda de la imatge Sentinel-2
    i la retalla segons el polígon d'interès.

    Configura Rasterio per accedir a recursos públics S3
    sense necessitat de credencials AWS.
    """

    # Mapa de noms dels assets de Copernicus
    mapa_copernicus = {

        "red": "B04",

        "green": "B03",

        "blue": "B02",

        "nir": "B08"

    }

    # Busquem l'asset corresponent
    if band in item.assets:

        asset_key = band

    elif mapa_copernicus[band] in item.assets:

        asset_key = mapa_copernicus[band]

    else:

        raise KeyError(
            f"No s'ha trobat la banda {band} a la imatge {item.id}"
        )

    # URL de la banda
    href = item.assets[asset_key].href

    # Creem la carpeta
    out_dir.mkdir(parents=True, exist_ok=True)

    # Nom del fitxer
    out_path = out_dir / f"{item.id}_{band}.tif"

    # Si ja existeix, no la tornem a descarregar
    if out_path.exists():

        return out_path

    # Llegim el polígon
    gdf = gpd.read_file(POLYGON_FILE)

    # Permetem accedir a recursos públics AWS S3
    with rasterio.Env(AWS_NO_SIGN_REQUEST="YES"):

        # Obrim el COG
        with rasterio.open(href) as src:

            # Transformem el polígon al CRS de la imatge
            aoi = gdf.to_crs(src.crs).geometry

            # Retallem la imatge
            data, transform = mask(

                src,

                aoi,

                crop=True

            )

            # Metadades del GeoTIFF
            profile = {

                "driver": "GTiff",

                "dtype": data.dtype,

                "count": data.shape[0],

                "height": data.shape[1],

                "width": data.shape[2],

                "crs": src.crs,

                "transform": transform,

                "nodata": src.nodata,

            }

    # Guardem el GeoTIFF
    with rasterio.open(out_path, "w", **profile) as dst:

        dst.write(data)

    return out_path


# ============================================================
# 3. DESCÀRREGA DE TOTES LES BANDES
# ============================================================

def download_all(items, out_dir, n_fils=4):
    """
    Descarrega RED, GREEN, BLUE i NIR de totes les imatges
    utilitzant diversos fils.
    """

    # Una feina per cada imatge i banda
    feines = [

        (item, band)

        for item in items

        for band in ["red", "green", "blue", "nir"]

    ]

    # Funció que executa una feina
    def fes_feina(feina):

        item, band = feina

        return download_band(item, band, out_dir)

    # Executem les feines amb diversos fils
    with ThreadPoolExecutor(max_workers=n_fils) as executor:

        resultats = executor.map(fes_feina, feines)

        paths = list(

            tqdm(

                resultats,

                total=len(feines),

                desc=f"Descarregant ({n_fils} fils)"

            )

        )

    return paths


# ============================================================
# 4. GENERACIÓ D'IMATGES RGB
# ============================================================

def save_rgb(item, rgb_dir):
    """
    Desa la imatge RGB en format PNG a partir de l'asset visual.
    """

    # Creem la carpeta
    rgb_dir.mkdir(parents=True, exist_ok=True)

    out_path = rgb_dir / f"{item.id}_rgb.png"

    # Si ja existeix, no la tornem a generar
    if out_path.exists():

        return out_path

    # Llegim el polígon
    gdf = gpd.read_file(POLYGON_FILE)

    # Comprovem si existeix l'asset visual
    if "visual" not in item.assets:

        print(
            f"No existeix l'asset visual per a {item.id}"
        )

        return None

    # Permetem accedir a recursos públics AWS S3
    with rasterio.Env(AWS_NO_SIGN_REQUEST="YES"):

        # Obrim la imatge RGB
        with rasterio.open(item.assets["visual"].href) as src:

            # Transformem el polígon
            aoi = gdf.to_crs(src.crs)

            # Coordenades del polígon
            minx, miny, maxx, maxy = aoi.total_bounds

            # Afegim un marge de 2000 metres
            finestra = from_bounds(

                minx - 2000,

                miny - 2000,

                maxx + 2000,

                maxy + 2000,

                src.transform

            )

            # Llegim les dades RGB
            rgb = src.read(window=finestra)

            # Coordenades de la finestra
            left, bottom, right, top = src.window_bounds(finestra)

    # Generem la figura
    fig, ax = plt.subplots(figsize=(10, 6))

    # Mostrem la imatge
    ax.imshow(

        rgb.transpose(1, 2, 0),

        extent=(left, right, bottom, top)

    )

    # Dibuixem el contorn del polígon
    aoi.boundary.plot(

        ax=ax,

        color="red",

        linewidth=1

    )

    # Percentatge de núvols
    clouds = item.properties.get("eo:cloud_cover", 0)

    ax.set_title(

        f"{item.id} | Núvols: {clouds:.1f} %"

    )

    ax.set_xlabel("x (m, UTM)")

    ax.set_ylabel("y (m, UTM)")

    # Guardem la imatge
    fig.savefig(

        out_path,

        dpi=150,

        bbox_inches="tight"

    )

    plt.close(fig)

    return out_path


# ============================================================
# 5. PROCESSAMENT DE CADA NIVELL
# ============================================================

def process_level(items, level, output_dir, rgb_dir):
    """
    Processa totes les imatges d'un nivell Sentinel-2.

    Descarrega les bandes RED, GREEN, BLUE i NIR
    i genera les imatges RGB.
    """

    print("\n" + "=" * 60)

    print(f"PROCESSANT SENTINEL-2 {level}")

    print("=" * 60)

    if not items:

        print(f"No s'han trobat imatges {level}.")

        return

    # ========================================================
    # DESCÀRREGA DE BANDES
    # ========================================================

    print(f"\nDescarregant bandes {level}...")

    t_inici = time.perf_counter()

    paths = download_all(

        items,

        out_dir=output_dir,

        n_fils=4

    )

    t_descarrega = time.perf_counter() - t_inici

    print(f"\nS'han descarregat {len(paths)} fitxers.")

    print(f"Temps de descàrrega: {t_descarrega:.1f} segons")

    # ========================================================
    # GENERACIÓ RGB
    # ========================================================

    print(f"\nGenerant imatges RGB {level}...")

    for i, item in enumerate(items, start=1):

        rgb_path = save_rgb(item, rgb_dir)

        if rgb_path is not None:

            print(

                f"  {i}/{len(items)} | "

                f"{item.datetime.strftime('%Y-%m-%d')} | "

                f"Sentinel: {item.properties.get('platform', 'unknown')} | "

                f"Núvols: {item.properties.get('eo:cloud_cover', 0):.2f}% | "

                f"Desat: {rgb_path.name}"

            )

    print(f"\nImatges {level} desades a: {rgb_dir}")

    print(f"Bandes {level} desades a: {output_dir}")


# ============================================================
# 6. PROGRAMA PRINCIPAL
# ============================================================

if __name__ == "__main__":

    import argparse

    parser = argparse.ArgumentParser(

        description="Descàrrega Sentinel-2 L1C i L2A"

    )

    parser.add_argument(

        "--catalog",

        type=str,

        default="element84",

        choices=["copernicus", "element84"]

    )

    args = parser.parse_args()

    # Cronòmetre
    t_programa = time.perf_counter()

    # Llegim el config
    with open(CONFIG_FILE) as f:

        config = json.load(f)

    max_cloud = config["MAX_CLOUD_COVER_PERCENTAGE"]

    # ========================================================
    # 1. CERCA L1C SENSE FILTRE
    # ========================================================

    print("\n" + "=" * 60)

    print("CERCA D'IMATGES SENTINEL-2 L1C")

    print("=" * 60)

    items_l1c_tots, comptador_l1c_tots = search_catalog(

        args.catalog,

        "L1C"

    )

    # ========================================================
    # 2. CERCA L1C AMB FILTRE
    # ========================================================

    items_l1c, comptador_l1c = search_catalog(

        args.catalog,

        "L1C",

        max_cloud

    )

    # Validació L1C
    print("\nValidació del filtre L1C:")

    for plataforma in sorted(comptador_l1c_tots):

        abans = comptador_l1c_tots[plataforma]

        despres = comptador_l1c[plataforma]

        estat = "OK" if despres <= abans else "ERROR"

        print(

            f"  {plataforma}: "

            f"{abans} -> {despres} ({estat})"

        )

    # ========================================================
    # 3. CERCA L2A SENSE FILTRE
    # ========================================================

    print("\n" + "=" * 60)

    print("CERCA D'IMATGES SENTINEL-2 L2A")

    print("=" * 60)

    items_l2a_tots, comptador_l2a_tots = search_catalog(

        args.catalog,

        "L2A"

    )

    # ========================================================
    # 4. CERCA L2A AMB FILTRE
    # ========================================================

    items_l2a, comptador_l2a = search_catalog(

        args.catalog,

        "L2A",

        max_cloud

    )

    # Validació L2A
    print("\nValidació del filtre L2A:")

    for plataforma in sorted(comptador_l2a_tots):

        abans = comptador_l2a_tots[plataforma]

        despres = comptador_l2a[plataforma]

        estat = "OK" if despres <= abans else "ERROR"

        print(

            f"  {plataforma}: "

            f"{abans} -> {despres} ({estat})"

        )

    # ========================================================
    # 5. RESUM GENERAL
    # ========================================================

    print("\n" + "=" * 60)

    print("RESUM DE RESULTATS")

    print("=" * 60)

    print(f"Imatges L1C sense filtre: {len(items_l1c_tots)}")

    print(f"Imatges L1C amb filtre:   {len(items_l1c)}")

    print(f"Imatges L2A sense filtre: {len(items_l2a_tots)}")

    print(f"Imatges L2A amb filtre:   {len(items_l2a)}")

    # ========================================================
    # 6. PROCESSAMENT L1C
    # ========================================================

    process_level(

        items_l1c,

        "L1C",

        OUTPUT_DIR_L1C,

        RGB_DIR_L1C

    )

    # ========================================================
    # 7. PROCESSAMENT L2A
    # ========================================================

    process_level(

        items_l2a,

        "L2A",

        OUTPUT_DIR_L2A,

        RGB_DIR_L2A

    )

    # ========================================================
    # 8. FINALITZACIÓ
    # ========================================================

    print("\n" + "=" * 60)

    print("EXECUCIÓ FINALITZADA")

    print("=" * 60)

    print(f"Total imatges L1C: {len(items_l1c)}")

    print(f"Total imatges L2A: {len(items_l2a)}")

    print(

        f"Temps total del programa: "

        f"{time.perf_counter() - t_programa:.1f} segons"

    )

    print("\nCarpetes de sortida:")

    print(f"L1C GeoTIFF: {OUTPUT_DIR_L1C}")

    print(f"L2A GeoTIFF: {OUTPUT_DIR_L2A}")

    print(f"L1C RGB:     {RGB_DIR_L1C}")

    print(f"L2A RGB:     {RGB_DIR_L2A}")
