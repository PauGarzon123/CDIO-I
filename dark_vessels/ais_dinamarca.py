"""Converteix l'AIS històric de l'Agència Marítima Danesa al format CSV de l'aplicatiu.

Font: http://aisdata.ais.dk (gratuït, un zip per dia, ~600 MB, aigües daneses).
Es llegeix el zip en streaming per trossos i només es guarden les posicions de la zona i de la finestra
temporal, així el CSV resultant és petit.

Ús:
  python ais_dinamarca.py aisdk-2026-11-22.zip --bbox 57.60 57.80 10.45 10.85 \\
         --instant "2026-11-22 10:44" --finestra 30 -o ais.csv
  (bbox: lat_min lat_max lon_min lon_max)
"""

import argparse
import zipfile

import pandas as pd

# columnes del CSV danès -> noms de l'API de VesselFinder (els que llegeix ais.py)
COLUMNES = {
    "# Timestamp": "TIMESTAMP",
    "MMSI": "MMSI",
    "Latitude": "LATITUDE",
    "Longitude": "LONGITUDE",
    "SOG": "SPEED",
    "Navigational status": "NAVSTAT",
    "Ship type": "TYPE",
    "Name": "NAME",
    "Type of mobile": "MOBIL",
}


def converteix(fitxer_zip, bbox, instant, finestra_min, sortida, marge_graus=0.01):
    lat_min, lat_max, lon_min, lon_max = bbox
    t0 = pd.Timestamp(instant) - pd.Timedelta(minutes=finestra_min)
    t1 = pd.Timestamp(instant) + pd.Timedelta(minutes=finestra_min)
    trossos = []
    with zipfile.ZipFile(fitxer_zip) as z:
        nom = next(n for n in z.namelist() if n.endswith(".csv"))
        with z.open(nom) as f:
            for tros in pd.read_csv(f, usecols=list(COLUMNES), chunksize=1_000_000, low_memory=False):
                tros = tros.rename(columns=COLUMNES)
                dins = (tros.LATITUDE.between(lat_min - marge_graus, lat_max + marge_graus)
                        & tros.LONGITUDE.between(lon_min - 2 * marge_graus, lon_max + 2 * marge_graus))
                tros = tros[dins]
                if tros.empty:
                    continue
                tros["TIMESTAMP"] = pd.to_datetime(tros.TIMESTAMP, format="%d/%m/%Y %H:%M:%S")
                trossos.append(tros[tros.TIMESTAMP.between(t0, t1)])
    df = pd.concat(trossos, ignore_index=True)
    # només vaixells (classe A i B): fora estacions base, ajudes a la navegació (boies) i SAR
    df = df[df.MOBIL.isin(["Class A", "Class B"])].drop(columns="MOBIL")
    df["SPEED"] = df.SPEED.fillna(0)
    df.sort_values(["MMSI", "TIMESTAMP"]).to_csv(sortida, index=False)
    print(f"{len(df)} posicions de {df.MMSI.nunique()} vaixells entre {t0:%H:%M} i {t1:%H:%M} -> {sortida}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("zip")
    ap.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("LAT_MIN", "LAT_MAX", "LON_MIN", "LON_MAX"))
    ap.add_argument("--instant", required=True, help="hora de l'adquisició (UTC), p. ex. '2026-11-22 10:44'")
    ap.add_argument("--finestra", type=float, default=30, help="minuts abans i després")
    ap.add_argument("-o", "--sortida", default="ais.csv")
    a = ap.parse_args()
    converteix(a.zip, a.bbox, a.instant, a.finestra, a.sortida)
