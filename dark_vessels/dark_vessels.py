"""v0.9 Dark vessels: vaixells que Sentinel-2 veu i que no són al registre AIS de VesselFinder.

Ús:
  python dark_vessels.py        demana el rectangle (4 coordenades) i les dates

Flux: rectangle + dates -> cerca STAC -> bandes B06/B04/B11 + SCL a 20 m -> detecció de vaixells
      -> posicions AIS (VesselFinder o CSV) -> creuament -> resultats/ (CSV + figura per imatge, resum)
"""

import json
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from rasterio.transform import array_bounds
from rasterio.warp import transform_bounds

import ais as ais_mod
import comparacio
import deteccio
import sentinel

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
RESULTATS_DIR = BASE_DIR / "resultats"


def demana_float(text, minim, maxim):
    while True:
        try:
            v = float(input(text).replace(",", "."))
            if minim <= v <= maxim:
                return v
        except ValueError:
            pass
        print(f"  Ha de ser un número entre {minim} i {maxim}.")


def demana_data(text):
    while True:
        try:
            return date.fromisoformat(input(text).strip())
        except ValueError:
            print("  Format AAAA-MM-DD, per exemple 2026-11-16.")


def demana_zona():
    """Rectangle: latitud i longitud mínimes i màximes (graus decimals, WGS84)."""
    print("Zona de treball (rectangle, graus decimals):")
    while True:
        lat_min = demana_float("  Latitud mínima  (sud): ", -90, 90)
        lat_max = demana_float("  Latitud màxima  (nord): ", -90, 90)
        lon_min = demana_float("  Longitud mínima (oest): ", -180, 180)
        lon_max = demana_float("  Longitud màxima (est): ", -180, 180)
        if lat_min < lat_max and lon_min < lon_max:
            return [lon_min, lat_min, lon_max, lat_max]
        print("  El mínim ha de ser més petit que el màxim. Torna-ho a provar.")


def demana_periode():
    print("Període:")
    while True:
        inici = demana_data("  Data d'inici (AAAA-MM-DD): ")
        final = demana_data("  Data final   (AAAA-MM-DD): ")
        if inici <= final:
            return inici, final
        print("  La data d'inici ha de ser anterior a la final.")


def figura(bandes, det, ais_lliures, crs, transform, titol, fitxer):
    """Composició B06/B04/B11 amb les deteccions: verd = amb AIS, vermell = dark, groc = sense verificar."""
    rgb = np.dstack([bandes["B06"], bandes["B04"], bandes["B11"]])
    rgb = np.clip(rgb / 0.15, 0, 1)  # 0,15 de reflectància = blanc
    fig, ax = plt.subplots(figsize=(10, 10 * rgb.shape[0] / rgb.shape[1] + 0.5))
    ax.imshow(rgb, interpolation="nearest")
    colors = {"amb AIS": "lime", "dark (candidat)": "red", "sense verificar": "yellow", "sense AIS": "yellow"}
    for estat, c in colors.items():
        s = det[det.estat == estat] if len(det) else det
        if len(s):
            ax.scatter(s.columna, s.fila, s=120, facecolors="none", edgecolors=c, lw=1.2, label=f"{estat} ({len(s)})")
    if ais_lliures is not None and len(ais_lliures):
        files, cols = ais_a_pixel(ais_lliures, crs, transform)
        ax.scatter(cols, files, marker="x", s=40, c="cyan", lw=1, label=f"AIS sense detecció ({len(ais_lliures)})")
    ax.set_xlim(-0.5, rgb.shape[1] - 0.5)  # les posicions AIS de fora de la imatge no l'eixamplen
    ax.set_ylim(rgb.shape[0] - 0.5, -0.5)
    ax.set_title(titol)
    ax.set_xticks([]); ax.set_yticks([])
    if len(det) or (ais_lliures is not None and len(ais_lliures)):
        ax.legend(loc="lower right", fontsize=8, framealpha=0.8)
    fig.savefig(fitxer, dpi=150, bbox_inches="tight")
    plt.close(fig)


def ais_a_pixel(df, crs, transform):
    from pyproj import Transformer
    x, y = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform(df.LONGITUDE.values, df.LATITUDE.values)
    cols, files = ~transform * (np.asarray(x), np.asarray(y))
    return np.asarray(files) - 0.5, np.asarray(cols) - 0.5  # mateix conveni que imshow (centre del píxel als enters)


def main():
    with open(CONFIG_FILE) as f:
        config = json.load(f)

    bbox = demana_zona()
    inici, final = demana_periode()

    print("\n[1] Cercant imatges Sentinel-2 L2A...")
    passos = sentinel.cerca_imatges(config, bbox, inici, final)
    print(f"  {len(passos)} passos amb menys d'un {config['MAX_CLOUD_COVER_PERCENTAGE']} % de núvols")
    if not passos:
        return

    crs, transform, forma = sentinel.quadricula(bbox, config["RESOLUCIO_M"])
    # la quadrícula UTM cobreix una mica més que el rectangle: l'AIS es filtra amb els seus límits reals
    bbox_quadricula = transform_bounds(crs, "EPSG:4326", *array_bounds(*forma, transform))

    print("[2] Carregant posicions AIS...")
    ais = ais_mod.carrega_ais(config, bbox_quadricula, BASE_DIR)
    if ais is not None:
        print(f"  {len(ais)} posicions AIS dins de la zona")

    print(f"  Quadrícula: {crs.to_string()}, {forma[1]} x {forma[0]} píxels de {config['RESOLUCIO_M']} m")
    RESULTATS_DIR.mkdir(exist_ok=True)
    resum = []

    for (dia, sat), items in passos.items():
        instant = min(it.datetime for it in items)
        nom = f"{dia}_{sat}"
        print(f"[3] {nom} ({len(items)} tile{'s' if len(items) > 1 else ''})")
        bandes = sentinel.llegeix_pas(items, crs, transform, forma)
        vaixells, _ = deteccio.detecta_vaixells(bandes, config)
        if vaixells:
            lat, lon = sentinel.pixel_a_latlon([v["fila"] for v in vaixells], [v["columna"] for v in vaixells],
                                               crs, transform)
            for v, la, lo in zip(vaixells, lat, lon):
                v["lat"], v["lon"] = float(la), float(lo)
        det, ais_lliures = comparacio.creua(vaixells, ais, instant, config)
        det.insert(0, "data_hora_utc", instant.strftime("%Y-%m-%d %H:%M:%S"))
        det.insert(1, "satellit", sat)

        det.to_csv(RESULTATS_DIR / f"{nom}_deteccions.csv", index=False, float_format="%.6f")
        figura(bandes, det, ais_lliures, crs, transform,
               f"{sat} {instant:%Y-%m-%d %H:%M} UTC — R=B06, G=B04, B=B11", RESULTATS_DIR / f"{nom}.png")
        recompte = det.estat.value_counts().to_dict() if len(det) else {}
        resum.append({"data_hora_utc": f"{instant:%Y-%m-%d %H:%M}", "satellit": sat, "vaixells": len(det),
                      **recompte,
                      "ais_sense_deteccio": 0 if ais_lliures is None else len(ais_lliures)})
        print("    " + ", ".join(f"{k}: {v}" for k, v in recompte.items()) if recompte else "    cap vaixell")

    taula = pd.DataFrame(resum).fillna(0)
    taula.to_csv(RESULTATS_DIR / "resum.csv", index=False)
    print("\nResum:\n" + taula.to_string(index=False))
    print(f"\nResultats a {RESULTATS_DIR}")


if __name__ == "__main__":
    main()
