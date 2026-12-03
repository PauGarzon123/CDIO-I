"""Sessió 18: línia de costa amb les imatges green i nir distorsionades pel professor.

1. Quina distorsió hi ha: es compara cada imatge distorsionada amb l'original (mateix producte SAFE, Element84):
   - geomètrica: diferència de la transformació afí + correlació de fase dels píxels;
   - radiomètrica: recta DN_distorsionat = g * DN_original + o.
2. Línia de costa (NDWI = 0, contorn subpíxel) i RMSE contra el ground truth de l'ICGC (ortofoto 09-06-2021),
   amb transectes perpendiculars cada 10 m com a error_estimator.py del professor.

Ús:  python costa_distorsio.py [--dir ~/Descargas]
"""

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.windows import from_bounds
from scipy.interpolate import splev, splprep
from shapely.geometry import LineString, MultiLineString, MultiPoint, Point
from skimage.measure import find_contours
from skimage.registration import phase_cross_correlation

BASE_DIR = Path(__file__).resolve().parent
PRODUCTE = "S2A_MSIL2A_20210611T104021_N0500_R008_T31TDF_20230315T174209"
ORIGINAL = ("https://sentinel-cogs.s3.us-west-2.amazonaws.com/sentinel-s2-l2a-cogs/"
            "31/T/DF/2021/6/S2A_31TDF_20210611_1_L2A/{}.tif")
BANDES = {"green": "B03", "nir": "B08"}
GT = BASE_DIR.parent / "superresolution/input-groundtruth/Shoreline_Llobregat_OrtoICGC-20210609_utm31N_xy.csv"
MARGE = 400          # m al voltant del ground truth
ESPAIAT = 10         # m entre transectes
LONG_TRANSECTE = 200 # m (±100); l'error esperat amb la distorsió és de desenes de metres
RESULTATS = BASE_DIR / "resultats_costa"


def mesura_distorsio(dist, orig):
    """Desplaçament (m) i recta radiomètrica de `dist` respecte a `orig` (rasterio datasets)."""
    de = dist.transform.c - orig.transform.c
    dn = dist.transform.f - orig.transform.f
    # Correlació de fase sobre la matriu de píxels: si dona 0, els píxels no s'han mogut, només la georeferència.
    finestres = [(1000, 1000), (1000, 8000), (5000, 5000), (8000, 1500), (8500, 8500)]
    despl_px, g_o = [], []
    for fila, col in finestres:
        w = rasterio.windows.Window(col, fila, 1024, 1024)
        o = orig.read(1, window=w).astype(float)
        d = dist.read(1, window=w).astype(float)
        sh, _, _ = phase_cross_correlation(o, d, upsample_factor=20)
        despl_px.append(sh)
        m = o > 1
        g_o.append(np.polyfit(o[m], d[m], 1))
    return de, dn, np.array(despl_px), np.array(g_o)


def ground_truth():
    xy = np.loadtxt(GT, delimiter="\t", skiprows=1)
    # treu punts repetits consecutius (splprep no els accepta)
    keep = np.r_[True, np.any(np.diff(xy, axis=0) != 0, axis=1)]
    return xy[keep]


def llegeix(src, bounds, transform_geo=None):
    """Llegeix la finestra `bounds` (UTM) amb la georeferència del fitxer (o una altra, si es dona)."""
    if transform_geo is None:
        transform_geo = src.transform
    w = from_bounds(*bounds, transform=transform_geo).round_offsets().round_lengths()
    a = src.read(1, window=w).astype(float)
    t = rasterio.windows.transform(w, transform_geo)
    return a, t


def contorn_costa(green, nir, t, gt_line):
    """Contorn NDWI = 0 (subpíxel) més llarg a prop del ground truth, en coordenades UTM."""
    ndwi = (green - nir) / np.maximum(green + nir, 1)
    linies = []
    for c in find_contours(ndwi, 0.0):
        if len(c) < 20:
            continue
        # find_contours dona (fila, col) amb centre de píxel a enters -> +0.5 per passar a coordenades afins
        x = t.c + (c[:, 1] + 0.5) * t.a
        y = t.f + (c[:, 0] + 0.5) * t.e
        linia = LineString(np.column_stack([x, y]))
        if linia.distance(gt_line) < 150:
            linies.append(linia)
    return MultiLineString(linies), ndwi


def transectes(gt):
    tck, _ = splprep([gt[:, 0], gt[:, 1]], s=0)
    n = int(LineString(gt).length / ESPAIAT)
    u = np.linspace(0, 1, n)
    x, y = splev(u, tck)
    dx, dy = splev(u, tck, der=1)
    nrm = np.column_stack([-np.array(dy), np.array(dx)])
    nrm /= np.linalg.norm(nrm, axis=1)[:, None]
    return np.column_stack([x, y]), nrm


def distancies(punts, normals, costa):
    """Distància amb signe al llarg de cada transecte (positiu = cap a la normal)."""
    out = []
    for p, nv in zip(punts, normals):
        a = p - nv * LONG_TRANSECTE / 2
        b = p + nv * LONG_TRANSECTE / 2
        inter = LineString([a, b]).intersection(costa)
        if inter.is_empty:
            out.append(np.nan)
            continue
        pts = [inter] if isinstance(inter, Point) else list(getattr(inter, "geoms", []))
        pts = [q for q in pts if isinstance(q, Point)]
        if not pts:
            out.append(np.nan)
            continue
        v = np.array([[q.x - p[0], q.y - p[1]] for q in pts])
        k = np.argmin(np.linalg.norm(v, axis=1))
        out.append(float(v[k] @ nv))
    return np.array(out)


def main(dir_dist):
    RESULTATS.mkdir(exist_ok=True)
    fitxers = {b: Path(dir_dist).expanduser() / f"{PRODUCTE}_{b}_distorted.tif" for b in BANDES}
    D = {b: rasterio.open(f) for b, f in fitxers.items()}
    O = {b: rasterio.open(ORIGINAL.format(B)) for b, B in BANDES.items()}

    print("=== 1. Distorsió introduïda ===")
    distorsio = {}
    for b in BANDES:
        de, dn, px, go = mesura_distorsio(D[b], O[b])
        distorsio[b] = (de, dn, go[:, 0].mean(), go[:, 1].mean())
        print(f"{b}: georeferència desplaçada {de:+.0f} m est, {dn:+.0f} m nord (|d| = {np.hypot(de, dn):.1f} m)")
        print(f"      píxels desplaçats (correlació de fase, 5 finestres): {np.abs(px).max():.2f} px com a màxim")
        print(f"      radiometria: DN_dist = {go[:, 0].mean():.4f}·DN_orig {go[:, 1].mean():+.1f}"
              f"  (= {go[:, 1].mean() / 10000:+.3f} de reflectància)")

    gt = ground_truth()
    gt_line = LineString(gt)
    xmin, ymin = gt.min(0) - MARGE
    xmax, ymax = gt.max(0) + MARGE
    bounds = (xmin, ymin, xmax, ymax)
    punts, normals = transectes(gt)

    # Casos. Cada banda es llegeix amb la georeferència que diu el fitxer, sobre la mateixa finestra UTM.
    og, t0 = llegeix(O["green"], bounds)
    on, _ = llegeix(O["nir"], bounds)
    dg, tg = llegeix(D["green"], bounds)
    dnir, tn = llegeix(D["nir"], bounds)
    assert tg == tn, "les dues bandes haurien de quedar a la mateixa quadrícula"
    k = {b: distorsio[b][3] for b in BANDES}
    g = {b: distorsio[b][2] for b in BANDES}
    # Correcció: radiometria invertida i georeferència original (la que tenia el producte)
    cg, tc = llegeix(D["green"], bounds, O["green"].transform)
    cn, _ = llegeix(D["nir"], bounds, O["nir"].transform)
    cg = (cg - k["green"]) / g["green"]
    cn = (cn - k["nir"]) / g["nir"]
    # Només geomètrica / només radiomètrica, per separar els dos efectes
    casos = {
        "original": (og, on, t0),
        "distorsionada": (dg, dnir, tg),
        "només radiometria corregida": ((dg - k["green"]) / g["green"], (dnir - k["nir"]) / g["nir"], tg),
        "només geometria corregida": (*[llegeix(D[b], bounds, O[b].transform)[0] for b in BANDES], tc),
        "corregida": (cg, cn, tc),
    }

    print("\n=== 2. Línia de costa vs ground truth (ICGC 09-06-2021) ===")
    print(f"{'cas':30s} {'RMSE':>8s} {'biaix':>8s} {'std':>7s} {'vàlids':>7s}")
    fig, axs = plt.subplots(1, 2, figsize=(14, 6))
    resum = []
    for i, (nom, (gr, ni, t)) in enumerate(casos.items()):
        costa, ndwi = contorn_costa(gr, ni, t, gt_line)
        d = distancies(punts, normals, costa)
        v = d[np.isfinite(d)]
        rmse = np.sqrt(np.mean(v ** 2)) if len(v) else np.nan
        resum.append((nom, rmse, v.mean(), v.std(), len(v), len(d)))
        print(f"{nom:30s} {rmse:7.2f}m {v.mean():+7.2f}m {v.std():6.2f}m {len(v):4d}/{len(d)}")
        for j, ln in enumerate(costa.geoms):
            axs[0].plot(*ln.xy, color=f"C{i}", lw=1, label=nom if j == 0 else None)
        axs[1].plot(d, color=f"C{i}", lw=1, label=nom)
    axs[0].plot(gt[:, 0], gt[:, 1], "k--", lw=1.5, label="ground truth ICGC")
    axs[0].set_aspect("equal"); axs[0].legend(fontsize=8); axs[0].set_title("Línia de costa (NDWI = 0)")
    axs[0].set_xlabel("E UTM 31N (m)"); axs[0].set_ylabel("N (m)")
    axs[1].axhline(0, color="k", lw=0.5); axs[1].legend(fontsize=8)
    axs[1].set_xlabel(f"transecte (cada {ESPAIAT} m)"); axs[1].set_ylabel("distància amb signe (m)")
    axs[1].set_title("Distància al ground truth")
    fig.tight_layout(); fig.savefig(RESULTATS / "costa_distorsio.png", dpi=150)

    with open(RESULTATS / "costa_distorsio.csv", "w") as f:
        f.write("cas,rmse_m,biaix_m,std_m,valids,transectes\n")
        for r in resum:
            f.write(",".join([r[0]] + [f"{x:.3f}" if isinstance(x, float) else str(x) for x in r[1:]]) + "\n")
        for b, (de, dn, gg, oo) in distorsio.items():
            f.write(f"# {b}: desplaçament {de:+.0f} E {dn:+.0f} N m; DN = {gg:.4f}·DN + {oo:.1f}\n")
    print(f"\nResultats a {RESULTATS}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="~/Descargas", help="carpeta amb els *_distorted.tif")
    main(ap.parse_args().dir)
