"""Sessió 19: quan tornarà a fotografiar Sentinel-2 l'EETAC i quan podrem baixar la imatge.

Tres maneres independents de preveure la propera adquisició, i després es creuen:
  a) Sèrie històrica: dates passades al catàleg STAC -> cicle de 10 dies per satèl·lit i òrbita.
  b) Plans d'adquisició publicats per l'ESA (KML a plans/).
  c) Propagació d'òrbita amb TLE (SGP4, skyfield): moments en què l'EETAC cau dins de la franja
     de 290 km, és a dir, angle fora del nadir <= ~10,3°, i de dia.
Una adquisició "amb èxit" també necessita poc núvol: probabilitat climatològica (històric de desembre)
i, per als propers dies, la previsió meteorològica d'Open-Meteo.
Finalment, latència: temps entre la captura i la publicació al catàleg (camp `created`).

Ús:  python previsio.py            (fa servir config.json)
"""

import glob
import json
import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
import requests
from pystac_client import Client
from shapely.geometry import Point, Polygon
from skyfield.api import EarthSatellite, load, wgs84

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
CONFIG = json.load(open(BASE_DIR / "config.json"))
OUT_DIR = BASE_DIR / "resultats"
LON, LAT = CONFIG["POINT"]
ARA = datetime.fromisoformat(CONFIG["NOW"]).replace(tzinfo=timezone.utc) if CONFIG.get("NOW") \
    else datetime.now(timezone.utc)
HORITZO = ARA + timedelta(days=CONFIG["HORIZON_DAYS"])
NUVOLS_OK = CONFIG["MAX_CLOUD_COVER_PERCENTAGE"]

SWATH_KM = 290.0          # amplada de la franja del MSI
ALTITUD_KM = 786.0        # altitud nominal de Sentinel-2
NORAD = {"S2A": 40697, "S2B": 42063, "S2C": 60989}


def angle_maxim_nadir():
    """Angle fora del nadir que correspon a mitja franja (145 km) tenint en compte la curvatura."""
    R = 6371.0
    gamma = (SWATH_KM / 2) / R                     # angle al centre de la Terra
    # triangle centre Terra - satèl·lit - punt: tan(eta) = R sin(gamma) / (R + h - R cos(gamma))
    return math.degrees(math.atan2(R * math.sin(gamma), R + ALTITUD_KM - R * math.cos(gamma)))


# ------------------------------------------------------------------ a) històric
def historic():
    cat = Client.open("https://earth-search.aws.element84.com/v1")
    items = []
    inici = datetime.fromisoformat(CONFIG["HISTORY_START"])
    while inici < ARA.replace(tzinfo=None):
        fi = min(inici + timedelta(days=120), ARA.replace(tzinfo=None))
        s = cat.search(collections=["sentinel-2-l2a"], intersects=Point(LON, LAT).__geo_interface__,
                       datetime=f"{inici:%Y-%m-%d}/{fi:%Y-%m-%d}", limit=500)
        items += list(s.items())
        inici = fi
    files = []
    for it in items:
        p = it.properties
        files.append({
            "satellit": it.id[:3], "tile": p.get("s2:mgrs_tile") or it.id[4:9],
            "datetime": pd.Timestamp(it.datetime), "orbita": p.get("sat:relative_orbit") or int(re.search(r"_R(\d{3})_", p["s2:product_uri"]).group(1)),
            "nuvols": p.get("eo:cloud_cover"), "nodata": p.get("s2:nodata_pixel_percentage"),
            "created": pd.Timestamp(p.get("created")),
        })
    df = pd.DataFrame(files)
    # Un mateix pas pot sortir en més d'un tile (solapament): ens quedem un per satèl·lit i minut
    df["pas"] = df["datetime"].dt.floor("min")
    df = df.sort_values("nodata").drop_duplicates(["satellit", "pas"]).sort_values("datetime")
    df["latencia_h"] = (df["created"] - df["datetime"]).dt.total_seconds() / 3600
    return df.reset_index(drop=True)


def previsio_historica(df):
    """Cada satèl·lit repeteix la traça cada 10 dies (143 òrbites): última data + k·10 dies,
    separat per òrbita relativa (l'EETAC el veuen dues òrbites)."""
    prev = []
    for (sat, orb), g in df.groupby(["satellit", "orbita"]):
        ultima = g["datetime"].max()
        # descartem combinacions que fa més de 40 dies que no apareixen (satèl·lit retirat o fora de servei)
        if (ARA - ultima).days > 40:
            continue
        t = ultima
        while t < HORITZO:
            t += timedelta(days=10)
            if t >= ARA:
                prev.append({"satellit": sat, "orbita": int(orb), "data": t})
    return pd.DataFrame(prev).sort_values("data").reset_index(drop=True)


# ------------------------------------------------------------------ b) plans de l'ESA
def plans():
    ns = {"kml": "http://www.opengis.net/kml/2.2"}
    pt = Point(LON, LAT)
    files = []
    for kml in sorted(glob.glob(str(BASE_DIR / "plans" / "*.kml"))):
        sat = Path(kml).name[:3].upper()
        for pm in ET.parse(kml).getroot().findall(".//kml:Placemark", ns):
            b = pm.find(".//kml:TimeSpan/kml:begin", ns)
            e = pm.find(".//kml:TimeSpan/kml:end", ns)
            c = pm.find(".//kml:Polygon//kml:coordinates", ns)
            if b is None or e is None or c is None:
                continue
            punts = [tuple(map(float, t.split(",")[:2])) for t in c.text.split()]
            if len(punts) < 3 or not Polygon(punts).contains(pt):
                continue
            dades = {d.get("name"): (d.findtext("kml:value", default="", namespaces=ns) or "").strip()
                     for d in pm.findall(".//kml:Data", ns)}
            inici = pd.Timestamp(b.text.strip()).tz_localize("UTC")
            files.append({"satellit": sat, "inici": inici, "fi": pd.Timestamp(e.text.strip()).tz_localize("UTC"),
                          "mode": dades.get("Mode"), "orbita": dades.get("OrbitRelative") or dades.get("RelativeOrbit")})
    df = pd.DataFrame(files)
    # Els plans de dues setmanes es solapen: eliminem duplicats
    return df.drop_duplicates(["satellit", "inici"]).sort_values("inici").reset_index(drop=True)


# ------------------------------------------------------------------ c) TLE
def tle_actuals():
    """Baixa els TLE de CelesTrak (i els desa a tle.txt per poder repetir el càlcul)."""
    linies = []
    for sat, n in NORAD.items():
        r = requests.get("https://celestrak.org/NORAD/elements/gp.php",
                         params={"CATNR": n, "FORMAT": "TLE"}, timeout=30)
        r.raise_for_status()
        l = [x.strip() for x in r.text.splitlines() if x.strip()]
        linies += [sat, l[1], l[2]]
    (BASE_DIR / "tle.txt").write_text("\n".join(linies) + "\n")
    return {linies[i]: (linies[i + 1], linies[i + 2]) for i in range(0, len(linies), 3)}


def passos_tle(tles):
    """Busca els mínims de l'angle fora del nadir sobre l'EETAC i es queda amb els que
    cauen dins de la franja i de dia (Sentinel-2 només fotografia de dia, pas descendent)."""
    ts = load.timescale()
    eph = load(str(BASE_DIR / "de421.bsp"))
    sol, terra = eph["sun"], eph["earth"]
    lloc = wgs84.latlon(LAT, LON)
    eta_max = angle_maxim_nadir()
    pas_s = 20
    n = int((HORITZO - ARA).total_seconds() / pas_s)
    instants = [ARA + timedelta(seconds=i * pas_s) for i in range(n)]
    t = ts.from_datetimes(instants)
    resultats = []
    for sat, (l1, l2) in tles.items():
        es = EarthSatellite(l1, l2, sat, ts)
        p_sat = es.at(t).position.km                    # posició (GCRS)
        p_lloc = lloc.at(t).position.km
        a_terra = -p_sat                                  # del satèl·lit cap al centre de la Terra
        a_lloc = p_lloc - p_sat
        cos_eta = np.sum(a_terra * a_lloc, axis=0) / (np.linalg.norm(a_terra, axis=0) * np.linalg.norm(a_lloc, axis=0))
        eta = np.degrees(np.arccos(np.clip(cos_eta, -1, 1)))
        # mínims locals de l'angle (= moment de màxima aproximació a cada pas)
        # elevació del satèl·lit vista des de l'EETAC: si és negativa, el punt és darrere de la Terra
        # (a les antípodes l'angle fora del nadir també és petit)
        elev = (es - lloc).at(t).altaz()[0].degrees
        idx = np.where((eta[1:-1] < eta[:-2]) & (eta[1:-1] <= eta[2:]) & (elev[1:-1] > 0))[0] + 1
        for i in idx:
            alt_sol = (terra + lloc).at(t[i]).observe(sol).apparent().altaz()[0].degrees
            # el pas descendent és el que va de nord a sud: la latitud del satèl·lit baixa
            lat_ara = wgs84.subpoint_of(es.at(t[i])).latitude.degrees
            lat_seg = wgs84.subpoint_of(es.at(t[i + 1])).latitude.degrees
            resultats.append({"satellit": sat, "instant": pd.Timestamp(instants[i]), "angle_nadir": eta[i],
                              "sol_elev": alt_sol, "descendent": lat_seg < lat_ara,
                              "a_la_franja": eta[i] <= eta_max})
    df = pd.DataFrame(resultats)
    return df, eta_max


# ------------------------------------------------------------------ núvols
def probabilitat_climatologica(df_hist):
    """Fracció d'adquisicions històriques de desembre i gener amb núvols < llindar."""
    hivern = df_hist[df_hist["datetime"].dt.month.isin([12, 1])]
    return (hivern["nuvols"] < NUVOLS_OK).mean(), len(hivern)


def previsio_meteo(dates):
    """Nuvolositat prevista (Open-Meteo, sense clau) a l'hora de cada pas, si cau dins dels 16 dies."""
    r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=30, params={
        "latitude": LAT, "longitude": LON, "hourly": "cloud_cover", "forecast_days": 16, "timezone": "UTC"})
    r.raise_for_status()
    h = r.json()["hourly"]
    serie = pd.Series(h["cloud_cover"], index=pd.to_datetime(h["time"]).tz_localize("UTC"))
    return [serie.get(d.floor("h"), np.nan) for d in dates]


# ------------------------------------------------------------------ programa
if __name__ == "__main__":
    OUT_DIR.mkdir(exist_ok=True)
    print(f"EETAC ({LAT:.4f} N, {LON:.4f} E) | ara {ARA:%Y-%m-%d %H:%M} UTC | horitzó {HORITZO:%Y-%m-%d}")

    # a) Històric
    print("\n=== a) Sèrie històrica (catàleg STAC Element84) ===")
    hist = historic()
    hist.to_csv(OUT_DIR / "historic.csv", index=False)
    print(f"{len(hist)} passos des de {CONFIG['HISTORY_START']}")
    for (sat, orb), g in hist.groupby(["satellit", "orbita"]):
        dif = g["datetime"].diff().dt.total_seconds().dropna() / 86400
        print(f"  {sat} òrbita {int(orb):3d}: {len(g):3d} passos, interval mediana {dif.median():4.1f} dies, "
              f"hora mitjana {g['datetime'].dt.hour.mean() + g['datetime'].dt.minute.mean() / 60:5.2f} h UTC, "
              f"últim {g['datetime'].max():%Y-%m-%d}")
    tot = hist["datetime"].diff().dt.total_seconds().dropna() / 86400
    ultim_any = hist[hist["datetime"] > ARA - timedelta(days=365)]
    dif_any = ultim_any["datetime"].diff().dt.total_seconds().dropna() / 86400
    print(f"  Revisita (tots els satèl·lits, últim any): mediana {dif_any.median():.1f} dies, "
          f"màxim {dif_any.max():.1f} dies")
    prev_h = previsio_historica(hist)

    # b) Plans
    print("\n=== b) Plans d'adquisició de l'ESA ===")
    pl = plans()
    pl_fut = pl[(pl["inici"] >= ARA) & (pl["inici"] < HORITZO)]
    cobertura = pl.groupby("satellit")["fi"].max()
    for sat, fi in cobertura.items():
        print(f"  {sat}: plans publicats fins a {fi:%Y-%m-%d}")

    # c) TLE
    print("\n=== c) Propagació d'òrbita (TLE de CelesTrak + SGP4) ===")
    tles = tle_actuals()
    for sat, (l1, _) in tles.items():
        any_ep, dia = 2000 + int(l1[18:20]), float(l1[20:32])
        print(f"  {sat}: època TLE {datetime(any_ep, 1, 1) + timedelta(days=dia - 1):%Y-%m-%d %H:%M} UTC")
    passos, eta_max = passos_tle(tles)
    passos.to_csv(OUT_DIR / "passos_tle.csv", index=False)
    bons = passos[passos["a_la_franja"] & (passos["sol_elev"] > 0) & passos["descendent"]]
    print(f"  Angle màxim fora del nadir per a una franja de {SWATH_KM:.0f} km: {eta_max:.1f}°")
    dies = (HORITZO - ARA).days
    print(f"  Passos per sobre de l'horitzó (criteri del pass_forecaster.py, 0°): {len(passos)} "
          f"({len(passos) / dies / len(tles):.1f} al dia per satèl·lit); dins la franja, de dia i descendents: {len(bons)}")

    # Creuament de les tres fonts
    print("\n=== Previsió combinada (properes adquisicions sobre l'EETAC) ===")
    p_clima, n_clima = probabilitat_climatologica(hist)
    files = []
    for _, b in bons.iterrows():
        # mateix satèl·lit i l'instant del TLE cau dins del segment planificat (marge 2 min)
        marge = pd.Timedelta(minutes=2)
        en_pla = pl[(pl["satellit"] == b["satellit"]) & (pl["inici"] - marge <= b["instant"]) &
                    (b["instant"] <= pl["fi"] + marge)]
        pla_publicat = cobertura.get(b["satellit"], pd.Timestamp.min.tz_localize("UTC")) >= b["instant"]
        en_hist = prev_h[(prev_h["satellit"] == b["satellit"]) &
                         ((prev_h["data"] - b["instant"]).abs() < pd.Timedelta(hours=1))]
        files.append({
            "satellit": b["satellit"], "instant_utc": b["instant"].floor("s"),
            "angle_nadir": round(b["angle_nadir"], 1),
            "tle": "sí", "pla_esa": ("sí " + en_pla.iloc[0]["mode"]) if len(en_pla) else ("no" if pla_publicat else "sense pla"),
            "historic": "sí" if len(en_hist) else "no",
            "orbita": int(en_hist.iloc[0]["orbita"]) if len(en_hist) else None,
        })
    comb = pd.DataFrame(files)
    # Passos que el pla dona i el TLE no (per si de cas)
    for _, p in pl_fut.iterrows():
        dins = (comb["satellit"] == p["satellit"]) & (comb["instant_utc"] >= p["inici"] - pd.Timedelta(minutes=2)) & \
               (comb["instant_utc"] <= p["fi"] + pd.Timedelta(minutes=2))
        if comb.empty or not dins.any():
            comb.loc[len(comb)] = {"satellit": p["satellit"], "instant_utc": p["inici"], "angle_nadir": None,
                                   "tle": "no", "pla_esa": "sí " + p["mode"], "historic": "?", "orbita": None}
    comb = comb.sort_values("instant_utc").reset_index(drop=True)
    comb["nuvols_previstos_%"] = previsio_meteo(comb["instant_utc"])

    # Latència
    lat = hist[hist["datetime"] > ARA - timedelta(days=180)]["latencia_h"]
    lat_med, lat_p90 = lat.median(), lat.quantile(0.9)
    comb["disponible_mediana"] = (comb["instant_utc"] + pd.Timedelta(hours=lat_med)).dt.floor("min")
    comb["disponible_p90"] = (comb["instant_utc"] + pd.Timedelta(hours=lat_p90)).dt.floor("min")
    pd.set_option("display.width", 200)
    print(comb.to_string(index=False))
    comb.to_csv(OUT_DIR / "previsio.csv", index=False)

    print(f"\nProbabilitat climatològica de cel net (núvols < {NUVOLS_OK} %, desembre-gener): "
          f"{p_clima:.0%} ({n_clima} passos històrics)")
    confirmats = comb[comb["pla_esa"].str.startswith("sí") & (comb["tle"] == "sí")]
    seg = confirmats.iloc[0] if len(confirmats) else comb.iloc[0]
    print(f"Propera adquisició (confirmada per pla + TLE): {seg['satellit']} el {seg['instant_utc']:%Y-%m-%d %H:%M} UTC, "
          f"núvols previstos {seg['nuvols_previstos_%']}")
    exit_prev = comb[(comb["tle"] == "sí") & (comb["nuvols_previstos_%"] < NUVOLS_OK)]
    if len(exit_prev):
        e = exit_prev.iloc[0]
        print(f"Propera amb èxit probable (núvols previstos < {NUVOLS_OK} %): {e['satellit']} el "
              f"{e['instant_utc']:%Y-%m-%d %H:%M} UTC ({e['nuvols_previstos_%']:.0f} %)")

    print("\n=== Latència fins que es pot baixar (L2A a Element84, últims 6 mesos) ===")
    print(f"  mediana {lat_med:.1f} h, percentil 90 {lat_p90:.1f} h, mínim {lat.min():.1f} h, màxim {lat.max():.1f} h")
    for sat, g in hist[hist["datetime"] > ARA - timedelta(days=180)].groupby("satellit"):
        print(f"  {sat}: mediana {g['latencia_h'].median():.1f} h ({len(g)} passos)")

    # Figures
    fig, axs = plt.subplots(2, 1, figsize=(11, 7))
    for sat, m in (("S2A", "o"), ("S2B", "s"), ("S2C", "^")):
        g = hist[hist["satellit"] == sat]
        axs[0].scatter(g["datetime"], g["nuvols"], marker=m, s=14, label=sat)
    axs[0].axhline(NUVOLS_OK, color="gray", ls="--", lw=1)
    axs[0].set_ylabel("Núvols al tile (%)")
    axs[0].set_title("Adquisicions històriques sobre l'EETAC")
    axs[0].legend()
    axs[1].hist(lat.clip(upper=72), bins=36, color="tab:blue")
    axs[1].axvline(lat_med, color="black", label=f"mediana {lat_med:.1f} h")
    axs[1].set_xlabel("Latència captura → publicació L2A a Element84 (h)")
    axs[1].set_ylabel("Passos")
    axs[1].legend()
    fig.tight_layout()
    fig.savefig(OUT_DIR / "historic_latencia.png", dpi=120)
    print(f"\nResultats a {OUT_DIR}")
