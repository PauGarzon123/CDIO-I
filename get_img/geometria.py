"""Sessió 18: error geomètric de Sentinel-2 sobre el target de calibració de Shadnagar.

Per a cada imatge descarregada (imatges/*_{red,green,blue,nir}.tif):
  1. troba el centre del target (el creuament del tauler d'escacs) amb precisió subpíxel,
  2. el compara amb el ground truth (17.034261 N, 78.183078 E) en metres est/nord,
  3. calcula RMSE per banda, per satèl·lit, per data i global,
  4. fa una recalibració bàsica: resta el biaix mitjà i torna a calcular el RMSE
     amb validació leave-one-out (la data que s'avalua no entra al càlcul del biaix).

Ús:
  python geometria.py            detecció automàtica (subpíxel)
  python geometria.py --manual   clic a cada imatge, com show_geotiff() del bdse-cdio1
  python geometria.py --test     comprova el detector amb targets sintètics de centre conegut
"""

import argparse
import csv
import math
import re
from collections import defaultdict
from pathlib import Path

import matplotlib
import numpy as np
import rasterio
from rasterio.warp import transform as warp_transform
from scipy.optimize import least_squares

BASE_DIR = Path(__file__).resolve().parent
IMAGES_DIR = BASE_DIR / "imatges"
OUT_DIR = BASE_DIR / "resultats_geometria"
RECAL_DIR = BASE_DIR / "imatges_recalibrades"

# Ground truth: centre del target de calibració de Shadnagar (Índia)
TARGET_LAT = 17.034261
TARGET_LON = 78.183078
R_TERRA = 6371000.0  # m

BANDS = ["red", "green", "blue", "nir"]
SATELLITES = ["A", "B", "C"]
RADI_AJUST = 4.5  # píxels al voltant del centre que entren a l'ajust (les caselles fan ~6 px)


# ---------------------------------------------------------------- utilitats
def info_fitxer(path):
    """S2B_44QKD_20250107_0_L2A_red.tif -> ('B', '44QKD', '2025-01-07', 'red'). També accepta L1C."""
    m = re.match(r"S2([ABC])_(\w{5})_(\d{4})(\d{2})(\d{2})_\d+_L(?:2A|1C)_(\w+)\.tif", path.name)
    if not m:
        return None
    sat, tile, y, mo, d, band = m.groups()
    return sat, tile, f"{y}-{mo}-{d}", band


def desplacament_en(lat, lon):
    """Desplaçament (est, nord) en metres del punt respecte al ground truth.
    Per a distàncies de pocs metres el pla tangent local és exacte de sobres."""
    d_est = math.radians(lon - TARGET_LON) * R_TERRA * math.cos(math.radians(TARGET_LAT))
    d_nord = math.radians(lat - TARGET_LAT) * R_TERRA
    return d_est, d_nord


def rmse(valors):
    valors = np.asarray(valors, dtype=float)
    return float(np.sqrt(np.mean(valors ** 2))) if valors.size else float("nan")


# ---------------------------------------------------------------- detector subpíxel
def model_tauler(p, x, y):
    """Creuament d'un tauler d'escacs desenfocat: a + b·tanh(u/w)·tanh(v/w),
    amb (u, v) els eixos del tauler girats un angle theta respecte a la imatge."""
    a, b, x0, y0, theta, w = p
    dx, dy = x - x0, y - y0
    u = dx * math.cos(theta) + dy * math.sin(theta)
    v = -dx * math.sin(theta) + dy * math.cos(theta)
    return a + b * np.tanh(u / w) * np.tanh(v / w)


def troba_centre(img, valid, col0, fila0):
    """Ajusta model_tauler per mínims quadrats als píxels de prop de (col0, fila0).
    Coordenades en píxels continus: el centre del píxel (i, j) és (j + 0.5, i + 0.5).
    Retorna (col, fila) del centre i el residu RMS de l'ajust."""
    files, cols = np.indices(img.shape)
    x, y = cols + 0.5, files + 0.5
    a_prop = valid & ((x - col0) ** 2 + (y - fila0) ** 2 <= RADI_AJUST ** 2)
    x, y, z = x[a_prop], y[a_prop], img[a_prop].astype(float)

    a0 = np.median(z)
    b0 = (np.percentile(z, 90) - np.percentile(z, 10)) / 2
    millor = None
    # Provem les dues polaritats (blanc a dalt-dreta o a dalt-esquerra) i ens quedem la millor
    for signe in (1, -1):
        p0 = [a0, signe * b0, col0, fila0, 0.0, 1.0]
        res = least_squares(
            lambda p: model_tauler(p, x, y) - z, p0,
            bounds=([-np.inf, -np.inf, col0 - 3, fila0 - 3, -0.6, 0.2],
                    [np.inf, np.inf, col0 + 3, fila0 + 3, 0.6, 5.0]),
        )
        if millor is None or res.cost < millor.cost:
            millor = res
    _, b, xc, yc, _, _ = millor.x
    residu = math.sqrt(2 * millor.cost / len(z)) / abs(b)  # residu relatiu al contrast
    return xc, yc, residu


def clic_centre(img, titol):
    """Mode manual, com show_geotiff() del bdse-cdio1: un clic al centre del target.
    Retorna el centre del píxel clicat (precisió de píxel sencer)."""
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots()
    ax.imshow(img, cmap="gray")
    ax.set_title(titol + "\nClica el centre del target")
    clic = []

    def onclick(event):
        if event.inaxes == ax:
            # imshow posa el centre del píxel j a x = j, per això int(x + 0.5)
            clic.append((int(event.xdata + 0.5) + 0.5, int(event.ydata + 0.5) + 0.5))
            plt.close(fig)

    fig.canvas.mpl_connect("button_press_event", onclick)
    plt.show()
    return clic[0] if clic else None


# ---------------------------------------------------------------- mesura d'una imatge
def mesura(path, manual=False):
    sat, tile, data, band = info_fitxer(path)
    with rasterio.open(path) as src:
        img = src.read(1)
        valid = src.read_masks(1) > 0
        # Ground truth en coordenades UTM de la imatge i en píxels
        gx, gy = warp_transform("EPSG:4326", src.crs, [TARGET_LON], [TARGET_LAT])
        col_gt, fila_gt = ~src.transform * (gx[0], gy[0])

        if manual:
            punt = clic_centre(img, path.name)
            if punt is None:
                return None
            col, fila, residu = punt[0], punt[1], float("nan")
        else:
            col, fila, residu = troba_centre(img, valid, col_gt, fila_gt)

        x, y = src.transform * (col, fila)  # píxel continu -> UTM (m)
        lon, lat = warp_transform(src.crs, "EPSG:4326", [x], [y])
        crs = src.crs.to_string()

    d_est, d_nord = desplacament_en(lat[0], lon[0])
    return {
        "fitxer": path.name, "data": data, "satellit": sat, "tile": tile, "crs": crs, "banda": band,
        "col": col, "fila": fila, "lat": lat[0], "lon": lon[0],
        "d_est_m": d_est, "d_nord_m": d_nord, "error_m": math.hypot(d_est, d_nord),
        "residu_ajust": residu,
    }


# ---------------------------------------------------------------- recalibració
def recalibra(resultats):
    """Recalibració bàsica: el sensor té un biaix sistemàtic (d_est, d_nord) que es pot restar.
    Per no fer trampa, el biaix que corregeix una data es calcula amb les ALTRES 9 dates."""
    dates = sorted({r["data"] for r in resultats})
    for r in resultats:
        altres = [s for s in resultats if s["data"] != r["data"] and s["banda"] == r["banda"]]
        be = np.mean([s["d_est_m"] for s in altres])
        bn = np.mean([s["d_nord_m"] for s in altres])
        r["corr_est_m"], r["corr_nord_m"] = -be, -bn
        r["error_recal_m"] = math.hypot(r["d_est_m"] - be, r["d_nord_m"] - bn)
    return dates


def desa_recalibrades(resultats):
    """Escriu els GeoTIFF amb la georeferenciació corregida (només canvia la transform).
    La correcció est/nord es passa a la quadrícula UTM, que està girada uns graus
    (convergència de meridians) perquè el target és a la vora de les zones 43 i 44."""
    RECAL_DIR.mkdir(exist_ok=True)
    for r in resultats:
        path = IMAGES_DIR / r["fitxer"]
        with rasterio.open(path) as src:
            profile = src.profile.copy()
            data = src.read()
            # punt del ground truth i el mateix punt desplaçat la correcció, tots dos en UTM
            lat_c = TARGET_LAT + math.degrees(r["corr_nord_m"] / R_TERRA)
            lon_c = TARGET_LON + math.degrees(r["corr_est_m"] / (R_TERRA * math.cos(math.radians(TARGET_LAT))))
            xs, ys = warp_transform("EPSG:4326", src.crs, [TARGET_LON, lon_c], [TARGET_LAT, lat_c])
            despl = rasterio.Affine.translation(xs[1] - xs[0], ys[1] - ys[0])
            profile.update(transform=despl * src.transform)
        with rasterio.open(RECAL_DIR / r["fitxer"], "w", **profile) as dst:
            dst.write(data)


# ---------------------------------------------------------------- informe
def taula(resultats, clau_error="error_m"):
    grups = {}
    for band in BANDS:
        grups[f"RMSE_{band}"] = [r[clau_error] for r in resultats if r["banda"] == band]
    for sat in SATELLITES:
        grups[f"RMSE_2{sat}"] = [r[clau_error] for r in resultats if r["satellit"] == sat]
    grups["RMSE_global"] = [r[clau_error] for r in resultats]
    return {k: (rmse(v), len(v)) for k, v in grups.items()}


def figures(resultats):
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    colors = {"red": "tab:red", "green": "tab:green", "blue": "tab:blue", "nir": "tab:purple"}
    marques = {"A": "o", "B": "s", "C": "^"}

    # 1) Núvol de desplaçaments est/nord
    fig, ax = plt.subplots(figsize=(7, 7))
    for r in resultats:
        ax.scatter(r["d_est_m"], r["d_nord_m"], color=colors[r["banda"]], marker=marques[r["satellit"]],
                   s=45, alpha=0.8)
    for band, c in colors.items():
        ax.scatter([], [], color=c, label=band)
    for sat, m in marques.items():
        ax.scatter([], [], color="gray", marker=m, label=f"Sentinel-2{sat}")
    be = np.mean([r["d_est_m"] for r in resultats])
    bn = np.mean([r["d_nord_m"] for r in resultats])
    ax.scatter(be, bn, marker="x", color="black", s=120, label=f"biaix mitjà ({be:.1f}, {bn:.1f}) m")
    ax.add_patch(plt.Rectangle((-5, -5), 10, 10, fill=False, ls="--", color="gray"))
    ax.axhline(0, color="gray", lw=0.5)
    ax.axvline(0, color="gray", lw=0.5)
    ax.set_xlabel("Desplaçament est (m)")
    ax.set_ylabel("Desplaçament nord (m)")
    ax.set_title("Centre detectat respecte al ground truth\n(quadrat discontinu = 1 píxel de 10 m)")
    ax.set_aspect("equal")
    ax.legend(fontsize=8, loc="best")
    fig.savefig(OUT_DIR / "desplacaments.png", dpi=130, bbox_inches="tight")
    plt.close(fig)

    # 2) Evolució temporal de l'error per banda
    fig, ax = plt.subplots(figsize=(10, 4.5))
    for band, c in colors.items():
        fil = sorted((r for r in resultats if r["banda"] == band), key=lambda r: r["data"])
        ax.plot([r["data"] for r in fil], [r["error_m"] for r in fil], "-o", color=c, label=band, ms=4)
    dates = sorted({r["data"] for r in resultats})
    sat_de = {r["data"]: r["satellit"] for r in resultats}
    ax.set_xticks(range(len(dates)))
    ax.set_xticklabels([f"{d}\n2{sat_de[d]}" for d in dates], fontsize=7)
    ax.set_ylabel("Error geomètric (m)")
    ax.set_title("Error per data i banda")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.savefig(OUT_DIR / "error_temporal.png", dpi=130, bbox_inches="tight")
    plt.close(fig)

    # 3) Les 10 imatges (banda red) amb el ground truth i el centre detectat
    reds = sorted((r for r in resultats if r["banda"] == "red"), key=lambda r: r["data"])
    fig, axs = plt.subplots(2, 5, figsize=(17, 7.5))
    for ax, r in zip(axs.flat, reds):
        with rasterio.open(IMAGES_DIR / r["fitxer"]) as src:
            img = src.read(1)
            gx, gy = warp_transform("EPSG:4326", src.crs, [TARGET_LON], [TARGET_LAT])
            cg, fg = ~src.transform * (gx[0], gy[0])
        # extent en píxels continus perquè el centre del píxel j caigui a j + 0.5
        ax.imshow(img, cmap="gray", extent=(0, img.shape[1], img.shape[0], 0))
        ax.plot(cg, fg, "r+", ms=16, mew=2, label="ground truth")
        ax.plot(r["col"], r["fila"], "cx", ms=11, mew=2, label="detectat")
        ax.set_title(f"{r['data']} S2{r['satellit']} {r['tile']}\nerror {r['error_m']:.1f} m", fontsize=9)
        ax.set_xticks([])
        ax.set_yticks([])
    axs.flat[0].legend(fontsize=7, loc="lower left")
    fig.savefig(OUT_DIR / "targets.png", dpi=110, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------- prova del detector
def prova_sintetica(n=200, soroll=0.03, seed=0):
    """Genera taulers d'escacs a 2 m, els integra a píxels de 10 m (com fa el sensor),
    hi afegeix soroll i comprova quant s'equivoca el detector en metres."""
    rng = np.random.default_rng(seed)
    errors = []
    for _ in range(n):
        x0, y0 = rng.uniform(7, 9, 2)  # centre real en píxels de 10 m
        theta = rng.uniform(-0.1, 0.1)
        fi = 5  # subpíxels per píxel
        ys, xs = np.mgrid[0:16 * fi, 0:16 * fi] / fi + 0.5 / fi
        dx, dy = xs - x0, ys - y0
        u = dx * math.cos(theta) + dy * math.sin(theta)
        v = -dx * math.sin(theta) + dy * math.cos(theta)
        fi_res = 0.2 + 0.6 * (np.sign(u) * np.sign(v) > 0)
        img = fi_res.reshape(16, fi, 16, fi).mean(axis=(1, 3))
        img += rng.normal(0, soroll, img.shape)
        xc, yc, _ = troba_centre(img, np.ones_like(img, bool), x0 + rng.uniform(-1, 1), y0 + rng.uniform(-1, 1))
        errors.append(10 * math.hypot(xc - x0, yc - y0))
    errors = np.array(errors)
    print(f"Prova sintètica ({n} targets, soroll {soroll:.0%} del rang): "
          f"error mitjà {errors.mean():.2f} m, RMSE {rmse(errors):.2f} m, màxim {errors.max():.2f} m")
    print(f"Amb un clic (centre de píxel) l'error seria fins a {10 * math.sqrt(0.5):.1f} m "
          f"(RMSE teòric {10 / math.sqrt(6):.1f} m per quantització)")


# ---------------------------------------------------------------- programa
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Error geomètric de Sentinel-2 al target de Shadnagar")
    parser.add_argument("--manual", action="store_true", help="seleccionar el centre amb un clic")
    parser.add_argument("--test", action="store_true", help="validar el detector amb dades sintètiques")
    args = parser.parse_args()

    if args.test:
        prova_sintetica()
        raise SystemExit

    OUT_DIR.mkdir(exist_ok=True)
    fitxers = [p for p in sorted(IMAGES_DIR.glob("*.tif")) if info_fitxer(p)]
    print(f"{len(fitxers)} GeoTIFF a {IMAGES_DIR}")

    resultats = []
    for path in fitxers:
        r = mesura(path, manual=args.manual)
        if r is None:
            print(f"  {path.name}: sense clic, s'ignora")
            continue
        resultats.append(r)
        print(f"  {r['data']} S2{r['satellit']} {r['banda']:5s} | est {r['d_est_m']:+6.2f} m  "
              f"nord {r['d_nord_m']:+6.2f} m | error {r['error_m']:5.2f} m | residu {r['residu_ajust']:.2f}")

    dates = recalibra(resultats)
    desa_recalibrades(resultats)

    abans = taula(resultats, "error_m")
    despres = taula(resultats, "error_recal_m")
    print(f"\n{'':14s} {'abans':>9s} {'recalibrat':>11s}   N")
    for k in abans:
        print(f"{k:14s} {abans[k][0]:7.2f} m {despres[k][0]:9.2f} m  {abans[k][1]:3d}")

    be = np.mean([r["d_est_m"] for r in resultats])
    bn = np.mean([r["d_nord_m"] for r in resultats])
    print(f"\nBiaix mitjà (totes les dates): est {be:+.2f} m, nord {bn:+.2f} m")
    for sat in SATELLITES:
        s = [r for r in resultats if r["satellit"] == sat]
        if s:
            print(f"  S2{sat}: est {np.mean([r['d_est_m'] for r in s]):+.2f} m, "
                  f"nord {np.mean([r['d_nord_m'] for r in s]):+.2f} m  ({len(s) // 4} dates)")
    for tile in sorted({r["tile"] for r in resultats}):
        s = [r for r in resultats if r["tile"] == tile]
        print(f"  tile {tile}: est {np.mean([r['d_est_m'] for r in s]):+.2f} m, "
              f"nord {np.mean([r['d_nord_m'] for r in s]):+.2f} m, RMSE {rmse([r['error_m'] for r in s]):.2f} m")

    with open(OUT_DIR / "geometria.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(resultats[0].keys()))
        w.writeheader()
        w.writerows(resultats)
    with open(OUT_DIR / "rmse.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["metrica", "rmse_m", "rmse_recalibrat_m", "n"])
        for k in abans:
            w.writerow([k, f"{abans[k][0]:.3f}", f"{despres[k][0]:.3f}", abans[k][1]])
    if not args.manual or len(resultats) > 1:
        figures(resultats)
    print(f"\nResultats a {OUT_DIR}, GeoTIFF recalibrats a {RECAL_DIR}")
