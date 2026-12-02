"""Sessió 18 (part 2): L1C (sense correcció atmosfèrica) contra L2A (calibrat).

Per a les 10 dates de geometria.py:
  1. baixa el retall L1C de red, green, blue i nir del bucket públic de Google Cloud
     (els L1C d'AWS són "requester pays" i Copernicus demana compte),
  2. compara formats i continguts: mida dels fitxers, rangs de valors, píxels blancs i negres,
  3. compara el RMSE geomètric L1C vs L2A amb el mateix detector,
  4. compara els subproductes disponibles (assets del catàleg),
  5. calibració radiomètrica pròpia (mètode de la recta empírica, "empirical line") per passar de
     L1C (reflectància TOA) a L2A (reflectància BOA) i la valida amb leave-one-out.

Ús: python l1c.py
"""

import csv
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import geopandas as gpd
import matplotlib
import numpy as np
import rasterio
import requests
from pystac_client import Client
from rasterio.mask import mask
from rasterio.warp import transform as warp_transform

import geometria as geo

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
L2A_DIR = BASE_DIR / "imatges"
L1C_DIR = BASE_DIR / "imatges_l1c"
OUT_DIR = BASE_DIR / "resultats_l1c"
POLYGON_FILE = BASE_DIR / "polygon.geojson"

GCS = "https://storage.googleapis.com/gcp-public-data-sentinel-2"
GCS_API = "https://storage.googleapis.com/storage/v1/b/gcp-public-data-sentinel-2/o"
BAND_FILE = {"blue": "B02", "green": "B03", "red": "B04", "nir": "B08"}
BANDS = geo.BANDS


# ---------------------------------------------------------------- descàrrega L1C
def llista_gcs(prefix):
    """Llista els fitxers del bucket amb aquest prefix: {nom: mida en bytes}."""
    r = requests.get(GCS_API, params={"prefix": prefix, "fields": "items(name,size)", "maxResults": 500},
                     timeout=60)
    r.raise_for_status()
    return {o["name"]: int(o["size"]) for o in r.json().get("items", [])}


def baixa_l1c(catalog, l2a_id):
    """Busca el L1C equivalent a un L2A i en baixa el retall de les 4 bandes.
    Retorna un diccionari amb la informació del producte."""
    l1c_id = l2a_id.replace("_L2A", "_L1C")
    item = catalog.get_collection("sentinel-2-l1c").get_item(l1c_id)
    safe = item.properties["s2:product_uri"]  # S2B_MSIL1C_..._T44QKD_....SAFE
    tile = re.search(r"_T(\d{2})(\w)(\w{2})_", safe).groups()
    prefix = f"tiles/{tile[0]}/{tile[1]}/{tile[2]}/{safe}/"
    fitxers = llista_gcs(prefix)

    # Metadades del producte: offset radiomètric i valor de quantificació
    mtd = requests.get(f"{GCS}/{prefix}MTD_MSIL1C.xml", timeout=60).text
    arrel = ET.fromstring(mtd)
    quant = float(next(arrel.iter("QUANTIFICATION_VALUE")).text)
    offsets = {int(e.get("band_id")): float(e.text) for e in arrel.iter("RADIO_ADD_OFFSET")}

    gdf = gpd.read_file(POLYGON_FILE)
    L1C_DIR.mkdir(exist_ok=True)
    mides = {}
    for band, codi in BAND_FILE.items():
        nom = next(n for n in fitxers if n.endswith(f"_{codi}.jp2") and "/IMG_DATA/" in n)
        mides[band] = fitxers[nom]
        out = L1C_DIR / f"{l1c_id}_{band}.tif"
        if out.exists():
            continue
        with rasterio.open(f"{GCS}/{nom}") as src:
            data, transform = mask(src, gdf.to_crs(src.crs).geometry, crop=True)
            profile = {"driver": "GTiff", "dtype": data.dtype, "count": 1, "height": data.shape[1],
                       "width": data.shape[2], "crs": src.crs, "transform": transform, "nodata": 0}
        with rasterio.open(out, "w", **profile) as dst:
            dst.write(data)

    # band_id del MTD: 0=B01, 1=B02, 2=B03, 3=B04, ..., 7=B08
    band_id = {"blue": 1, "green": 2, "red": 3, "nir": 7}
    return {
        "l1c_id": l1c_id, "safe": safe, "quant": quant,
        "offset": {b: offsets.get(band_id[b], 0.0) for b in BANDS},
        "mida_jp2": mides, "assets": sorted(item.assets),
    }


# ---------------------------------------------------------------- lectura i panells
def llegeix(path):
    with rasterio.open(path) as src:
        return src.read(1).astype(float), src.read_masks(1) > 0, src.transform, src.crs


def reflectancia_l2a(dn):
    # Element84 ja ha tret l'offset BOA de +1000 (earthsearch:boa_offset_applied = True):
    # reflectància = DN / 10000. Ho comprovem: el panell negre en blau dona DN ~840 (si
    # l'offset hi fos, sortiria reflectància negativa).
    return dn / 10000.0


def reflectancia_l1c(dn, info, band):
    # Des de la baseline 04.00 (gener 2022) el L1C porta un offset: rho = (DN + offset) / quant
    return (dn + info["offset"][band]) / info["quant"]


def panells(img, valid, col, fila):
    """Valor mitjà dels quatre panells del tauler: 3x3 píxels centrats a 3 px del creuament
    en diagonal. Retorna (blanc, negre) com la mitjana dels dos panells més clars i més foscos."""
    valors = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            c, f = int(col + sx * 3), int(fila + sy * 3)
            tros = img[f - 1:f + 2, c - 1:c + 2][valid[f - 1:f + 2, c - 1:c + 2]]
            valors.append(tros.mean())
    valors.sort()
    return np.mean(valors[2:]), np.mean(valors[:2])


def mascara_target(valid, col, fila, radi=7):
    """Píxels vàlids dins del target (radi en píxels al voltant del creuament)."""
    files, cols = np.indices(valid.shape)
    return valid & ((cols + 0.5 - col) ** 2 + (files + 0.5 - fila) ** 2 <= radi ** 2)


# ---------------------------------------------------------------- programa
if __name__ == "__main__":
    OUT_DIR.mkdir(exist_ok=True)
    catalog = Client.open("https://earth-search.aws.element84.com/v1")

    ids = sorted({p.name.rsplit("_", 1)[0] for p in L2A_DIR.glob("*_L2A_*.tif")})
    print(f"{len(ids)} productes L2A: baixant els L1C equivalents (Google Cloud, només el retall)")
    infos = {}
    for l2a_id in ids:
        infos[l2a_id] = baixa_l1c(catalog, l2a_id)
        print(f"  {infos[l2a_id]['safe']}  offset {infos[l2a_id]['offset']['red']:+.0f}")

    # --- 1) Formats i mides -------------------------------------------------------
    print("\n=== 1. Formats i mides ===")
    l2a_item = catalog.get_collection("sentinel-2-l2a").get_item(ids[0])
    mida_cog = {b: int(requests.head(l2a_item.assets[b].href, timeout=60).headers["content-length"])
                for b in BANDS}
    info0 = infos[ids[0]]
    print(f"Producte de referència: {ids[0]}")
    print(f"{'banda':6s} {'L1C JP2 (tile)':>15s} {'L2A COG (tile)':>15s} {'L1C retall':>11s} {'L2A retall':>11s}")
    files_mides = []
    for b in BANDS:
        r1 = (L1C_DIR / f"{info0['l1c_id']}_{b}.tif").stat().st_size
        r2 = (L2A_DIR / f"{ids[0]}_{b}.tif").stat().st_size
        print(f"{b:6s} {info0['mida_jp2'][b] / 1e6:12.1f} MB {mida_cog[b] / 1e6:12.1f} MB "
              f"{r1 / 1e3:8.1f} kB {r2 / 1e3:8.1f} kB")
        files_mides.append([b, info0["mida_jp2"][b], mida_cog[b], r1, r2])
    print("L1C: JPEG2000 (compressió amb pèrdues de l'ESA), uint16, nodata 0, offset +1000.")
    print("L2A d'Element84: Cloud Optimized GeoTIFF (deflate), uint16, nodata 0, offset ja tret.")

    # --- 2) Rangs de valors i píxels blancs/negres --------------------------------
    print("\n=== 2. Valors: rang i panells blanc/negre (mitjana de les 10 dates) ===")
    files_panells = []
    centres = {}  # posició del creuament a cada imatge L2A (del detector de geometria)
    for l2a_id in ids:
        for b in BANDS:
            img, valid, _, _ = llegeix(L2A_DIR / f"{l2a_id}_{b}.tif")
            r = geo.mesura(L2A_DIR / f"{l2a_id}_{b}.tif")
            centres[(l2a_id, b)] = (r["col"], r["fila"])
    print(f"{'banda':6s} {'L1C DN min..max':>17s} {'L2A DN min..max':>17s} "
          f"{'blanc TOA':>10s} {'blanc BOA':>10s} {'negre TOA':>10s} {'negre BOA':>10s}")
    for b in BANDS:
        rang1, rang2, bl1, bl2, ne1, ne2 = [], [], [], [], [], []
        for l2a_id in ids:
            info = infos[l2a_id]
            i1, v1, _, _ = llegeix(L1C_DIR / f"{info['l1c_id']}_{b}.tif")
            i2, v2, _, _ = llegeix(L2A_DIR / f"{l2a_id}_{b}.tif")
            rang1 += [i1[v1].min(), i1[v1].max()]
            rang2 += [i2[v2].min(), i2[v2].max()]
            col, fila = centres[(l2a_id, b)]
            w1, k1 = panells(i1, v1, col, fila)
            w2, k2 = panells(i2, v2, col, fila)
            bl1.append(reflectancia_l1c(w1, info, b))
            ne1.append(reflectancia_l1c(k1, info, b))
            bl2.append(reflectancia_l2a(w2))
            ne2.append(reflectancia_l2a(k2))
        fila_t = [b, min(rang1), max(rang1), min(rang2), max(rang2),
                  np.mean(bl1), np.mean(bl2), np.mean(ne1), np.mean(ne2)]
        files_panells.append(fila_t)
        print(f"{b:6s} {min(rang1):7.0f}..{max(rang1):<7.0f}  {min(rang2):7.0f}..{max(rang2):<7.0f}  "
              f"{np.mean(bl1):9.3f} {np.mean(bl2):10.3f} {np.mean(ne1):10.3f} {np.mean(ne2):10.3f}")
    print("(reflectàncies: TOA = L1C a dalt de l'atmosfera, BOA = L2A a terra)")

    # --- 3) RMSE geomètric L1C vs L2A -------------------------------------------
    print("\n=== 3. RMSE geomètric L1C vs L2A ===")
    res1 = [geo.mesura(p) for p in sorted(L1C_DIR.glob("*.tif"))]
    res2 = [geo.mesura(p) for p in sorted(L2A_DIR.glob("*.tif")) if geo.info_fitxer(p)]
    t1, t2 = geo.taula(res1), geo.taula(res2)
    print(f"{'':14s} {'L1C':>8s} {'L2A':>8s}")
    files_geo = []
    for k in t1:
        print(f"{k:14s} {t1[k][0]:6.2f} m {t2[k][0]:6.2f} m")
        files_geo.append([k, t1[k][0], t2[k][0], t1[k][1]])
    dif = [math.hypot(a["d_est_m"] - c["d_est_m"], a["d_nord_m"] - c["d_nord_m"])
           for a, c in zip(sorted(res1, key=lambda r: (r["data"], r["banda"])),
                           sorted(res2, key=lambda r: (r["data"], r["banda"])))]
    print(f"Diferència de posició L1C-L2A per imatge: mitjana {np.mean(dif):.2f} m, màxim {np.max(dif):.2f} m")

    # --- 4) Subproductes ---------------------------------------------------------
    print("\n=== 4. Subproductes (assets del catàleg) ===")
    a1 = set(info0["assets"])
    a2 = {a for a in l2a_item.assets if not a.endswith("-jp2")}
    print("Comuns:", ", ".join(sorted(a1 & a2)))
    print("Només L2A:", ", ".join(sorted(a2 - a1)), " (SCL = classificació d'escena, AOT = aerosols, WVP = vapor d'aigua)")
    print("Només L1C:", ", ".join(sorted(a1 - a2)), " (B10 cirrus: L2A el fa servir i no el distribueix)")

    # --- 5) Calibració radiomètrica: recta empírica ------------------------------
    # Per a cada banda: rho_BOA = guany * rho_TOA + offset. Els coeficients s'ajusten amb els píxels
    # del target (panells blanc i negre i les vores) de 9 dates i s'apliquen a la desena (leave-one-out),
    # que fa el paper de la imatge nova. La L2A fa de "mesura de terra" perquè les mesures de camp de
    # Shadnagar no són públiques i RadCalNet no inclou aquest lloc.
    print("\n=== 5. Calibració radiomètrica L1C -> L2A (recta empírica, leave-one-out) ===")
    parelles = {}  # (id, banda) -> (rho_toa, rho_boa) dels píxels del target
    for l2a_id in ids:
        info = infos[l2a_id]
        for b in BANDS:
            i1, v1, _, _ = llegeix(L1C_DIR / f"{info['l1c_id']}_{b}.tif")
            i2, v2, _, _ = llegeix(L2A_DIR / f"{l2a_id}_{b}.tif")
            m = mascara_target(v1 & v2, *centres[(l2a_id, b)])
            parelles[(l2a_id, b)] = (reflectancia_l1c(i1[m], info, b), reflectancia_l2a(i2[m]))

    print(f"{'banda':6s} {'guany':>6s} {'offset':>7s} | RMSE vs L2A: {'sense corr.':>11s} {'recta LOO':>10s}")
    files_cal = []
    exemple = {}
    for b in BANDS:
        x_all = np.concatenate([parelles[(i, b)][0] for i in ids])
        y_all = np.concatenate([parelles[(i, b)][1] for i in ids])
        guany, off = np.polyfit(x_all, y_all, 1)
        err_toa, err_cal = [], []
        for prova in ids:
            x = np.concatenate([parelles[(i, b)][0] for i in ids if i != prova])
            y = np.concatenate([parelles[(i, b)][1] for i in ids if i != prova])
            g, o = np.polyfit(x, y, 1)
            xt, yt = parelles[(prova, b)]
            err_toa.append(xt - yt)
            err_cal.append(g * xt + o - yt)
        r_toa = geo.rmse(np.concatenate(err_toa))
        r_cal = geo.rmse(np.concatenate(err_cal))
        files_cal.append([b, guany, off, r_toa, r_cal])
        exemple[b] = (x_all, y_all, guany, off)
        print(f"{b:6s} {guany:6.3f} {off:+7.4f} | {r_toa:23.4f} {r_cal:10.4f}")
    print("(RMSE en unitats de reflectància; 0.01 = 1 % de reflectància)")

    # --- Figures i CSV -----------------------------------------------------------
    fig, axs = plt.subplots(1, 4, figsize=(17, 4.3))
    colors = {"red": "tab:red", "green": "tab:green", "blue": "tab:blue", "nir": "tab:purple"}
    for ax, b in zip(axs, BANDS):
        x, y, g, o = exemple[b]
        ax.scatter(x, y, s=4, alpha=0.4, color=colors[b])
        xx = np.linspace(0, 0.6, 2)
        ax.plot(xx, xx, "k--", lw=0.8, label="y = x")
        ax.plot(xx, g * xx + o, color="black", lw=1.5, label=f"BOA = {g:.2f}·TOA {o:+.3f}")
        ax.set_xlim(0, 0.6)
        ax.set_ylim(0, 0.6)
        ax.set_aspect("equal")
        ax.set_title(b)
        ax.set_xlabel("Reflectància TOA (L1C)")
        ax.legend(fontsize=7, loc="upper left")
    axs[0].set_ylabel("Reflectància BOA (L2A)")
    fig.suptitle("Píxels del target, 10 dates: recta empírica L1C → L2A")
    fig.savefig(OUT_DIR / "recta_empirica.png", dpi=120, bbox_inches="tight")
    plt.close(fig)

    # L1C vs L2A del mateix dia, en reflectància i mateixa escala de grisos
    fig, axs = plt.subplots(2, 4, figsize=(13, 6.6))
    info = infos[ids[0]]
    for j, b in enumerate(BANDS):
        i1, v1, _, _ = llegeix(L1C_DIR / f"{info['l1c_id']}_{b}.tif")
        i2, v2, _, _ = llegeix(L2A_DIR / f"{ids[0]}_{b}.tif")
        r1 = np.where(v1, reflectancia_l1c(i1, info, b), np.nan)
        r2 = np.where(v2, reflectancia_l2a(i2), np.nan)
        for ax, im, nom in ((axs[0, j], r1, "L1C TOA"), (axs[1, j], r2, "L2A BOA")):
            h = ax.imshow(im, cmap="gray", vmin=0, vmax=0.5)
            ax.set_title(f"{nom} {b}", fontsize=9)
            ax.set_xticks([])
            ax.set_yticks([])
    fig.colorbar(h, ax=axs, shrink=0.8, label="reflectància")
    fig.suptitle(f"{ids[0]}: el mateix target abans i després de la correcció atmosfèrica")
    fig.savefig(OUT_DIR / "l1c_vs_l2a.png", dpi=110, bbox_inches="tight")
    plt.close(fig)

    def desa(nom, capcalera, files):
        with open(OUT_DIR / nom, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(capcalera)
            w.writerows([[f"{v:.4f}" if isinstance(v, float) else v for v in fila] for fila in files])

    desa("mides.csv", ["banda", "l1c_jp2_tile_B", "l2a_cog_tile_B", "l1c_retall_B", "l2a_retall_B"], files_mides)
    desa("panells.csv", ["banda", "l1c_dn_min", "l1c_dn_max", "l2a_dn_min", "l2a_dn_max",
                         "blanc_toa", "blanc_boa", "negre_toa", "negre_boa"], files_panells)
    desa("rmse_geometria.csv", ["metrica", "rmse_l1c_m", "rmse_l2a_m", "n"], files_geo)
    desa("calibracio.csv", ["banda", "guany", "offset", "rmse_sense_corr", "rmse_recta_loo"], files_cal)
    print(f"\nResultats a {OUT_DIR}")
