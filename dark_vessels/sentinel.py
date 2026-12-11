"""Cerca i lectura de les imatges Sentinel-2 L2A sobre el rectangle.

Les bandes del nostre filtre són B06 (R), B04 (G) i B11 (B), més la SCL per als núvols.
Totes es porten a una mateixa quadrícula UTM de 20 m (la resolució de B06 i B11), encara que
el rectangle toqui diversos tiles o zones UTM.
"""

from collections import defaultdict

import numpy as np
import rasterio
from pyproj import CRS, Transformer
from pystac_client import Client
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform_bounds
from rasterio.windows import from_bounds

# nom de l'asset a Element84 -> banda de Sentinel-2
BANDES = {"rededge2": "B06", "red": "B04", "swir16": "B11", "scl": "SCL"}


def cerca_imatges(config, bbox, data_inici, data_final):
    """Retorna {(data, satèl·lit): [ítems STAC]} amb les imatges que toquen el rectangle.
    Un mateix pas pot tenir diversos tiles: s'agrupen per fer-ne un mosaic."""
    client = Client.open(config["CATALOG_URL"])
    cerca = client.search(
        collections=["sentinel-2-l2a"],
        bbox=bbox,  # [lon_min, lat_min, lon_max, lat_max]
        datetime=f"{data_inici}/{data_final}",
        query={"eo:cloud_cover": {"lt": config["MAX_CLOUD_COVER_PERCENTAGE"]}},
    )
    passos = defaultdict(list)
    for item in cerca.items():
        passos[(item.datetime.date(), item.properties["platform"])].append(item)
    return dict(sorted(passos.items()))


def quadricula(bbox, resolucio):
    """Quadrícula UTM (zona del centre del rectangle) que cobreix el rectangle."""
    lon_c = (bbox[0] + bbox[2]) / 2
    lat_c = (bbox[1] + bbox[3]) / 2
    zona = int((lon_c + 180) // 6) + 1
    crs = CRS.from_epsg((32600 if lat_c >= 0 else 32700) + zona)
    xmin, ymin, xmax, ymax = transform_bounds("EPSG:4326", crs, *bbox)
    ample = int(np.ceil((xmax - xmin) / resolucio))
    alt = int(np.ceil((ymax - ymin) / resolucio))
    return crs, from_origin(xmin, ymax, resolucio, resolucio), (alt, ample)


def llegeix_pas(items, crs, transform, forma):
    """Llegeix les 4 bandes de tots els tiles del pas i les enganxa a la quadrícula comuna.
    Retorna un diccionari banda -> matriu (reflectància per a B04/B06/B11, classe per a SCL)."""
    bandes = {}
    alt, ample = forma
    limits = rasterio.transform.array_bounds(alt, ample, transform)  # (oest, sud, est, nord)
    for asset, nom in BANDES.items():
        mosaic = np.zeros(forma, np.float32)
        for item in items:
            with rasterio.open(item.assets[asset].href) as src:
                # només es baixa la finestra del tile que toca el rectangle
                b = transform_bounds(crs, src.crs, *limits)
                finestra = from_bounds(*b, transform=src.transform).round_offsets().round_lengths()
                dades = src.read(1, window=finestra, boundless=True, fill_value=0)
                tros = np.zeros(forma, np.float32)
                reproject(
                    dades, tros,
                    src_transform=src.window_transform(finestra), src_crs=src.crs,
                    dst_transform=transform, dst_crs=crs,
                    # SCL és una classe: veí més proper. B04 (10 m) es promitja a 20 m.
                    resampling=Resampling.nearest if nom == "SCL" else Resampling.average,
                    src_nodata=0, dst_nodata=0,
                )
            mosaic = np.where(mosaic == 0, tros, mosaic)  # on el primer tile no té dades, el segon
        # Element84 ja ha tret l'offset de -1000 de la baseline 04.00: reflectància = DN / 10000
        bandes[nom] = mosaic if nom == "SCL" else mosaic / 10000.0
    return bandes


def pixel_a_latlon(files, columnes, crs, transform):
    """Centre de píxel (fila, columna) -> (lat, lon) WGS84."""
    x, y = rasterio.transform.xy(transform, files, columnes, offset="center")
    lon, lat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform(x, y)
    return np.asarray(lat), np.asarray(lon)
