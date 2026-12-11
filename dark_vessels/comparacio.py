"""Creuament de les deteccions del satèl·lit amb les posicions AIS.

Una posició AIS es pot comparar amb la imatge si:
- és a menys de AIS_MAX_DESFASE_MIN minuts de l'adquisició. El radi de cerca creix amb el que pot
  haver navegat el vaixell en aquest temps: R = RADI_BASE_M + v·|Δt|;
- o bé el vaixell està parat (v < VELOCITAT_FONDEJAT_KN, fondejat o amarrat). Aleshores es fa servir
  R = RADI_BASE_M encara que la posició sigui d'un altre moment. És una suposició: el vaixell podria
  haver arribat o marxat entre l'adquisició i la posició AIS.

RADI_BASE_M (200 m) cobreix l'error de geolocalització de Sentinel-2 (~10 m), la mida de la quadrícula
(20 m) i la distància entre l'antena GPS i el centre del vaixell (fins a ~200 m en un vaixell gran).

Assignació un a un: primer les parelles més properes (greedy).
Resultat de cada detecció:
- "amb AIS": hi ha una posició AIS compatible;
- "dark (candidat)": no n'hi ha cap, i hi ha dades AIS del moment de l'adquisició. És un vaixell que no
  transmet, o que transmet però no és a les dades (cobertura del receptor, vaixell petit...);
- "sense verificar": no n'hi ha cap, però tampoc hi ha cap posició AIS a ±AIS_MAX_DESFASE_MIN de
  l'adquisició (només vaixells parats). No es pot dir si és dark o si simplement ja ha marxat;
- "sense AIS": no hi ha cap font AIS disponible.
"""

import numpy as np
import pandas as pd

NUS_A_MS = 0.514444
R_TERRA = 6371000.0


def distancia_m(lat1, lon1, lat2, lon2):
    """Distància de haversine (m) entre dos conjunts de punts (broadcasting)."""
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dp = p2 - p1
    dl = np.radians(lon2 - lon1)
    a = np.sin(dp / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * R_TERRA * np.arcsin(np.sqrt(a))


def ais_comparables(ais, instant, config):
    """Selecciona les posicions AIS útils per a una adquisició i hi afegeix el radi de cerca."""
    dt = (ais.TIMESTAMP - instant).dt.total_seconds()
    proper = dt.abs() <= config["AIS_MAX_DESFASE_MIN"] * 60
    parat = ais.SPEED < config["VELOCITAT_FONDEJAT_KN"]
    sel = ais[proper | parat].copy()
    sel["desfase_min"] = dt[proper | parat] / 60
    sel["radi_m"] = np.where(
        proper[proper | parat],
        config["RADI_BASE_M"] + sel.SPEED * NUS_A_MS * dt[proper | parat].abs(),
        config["RADI_BASE_M"],
    )
    # una sola posició per vaixell: la més propera en el temps a l'adquisició
    # (l'AIS de classe A emet cada 2-10 s quan navega: sense això un vaixell tindria centenars de files)
    sel = sel.loc[sel.desfase_min.abs().groupby(sel.MMSI).idxmin()]
    return sel.reset_index(drop=True)


def creua(deteccions, ais, instant, config):
    """Afegeix a cada detecció l'estat i, si en té, el vaixell AIS. Retorna (deteccions, AIS no detectats)."""
    det = pd.DataFrame(deteccions)
    det["estat"] = "dark (candidat)"
    det["MMSI"] = pd.NA
    det["NAME"] = ""
    det["distancia_ais_m"] = np.nan
    if ais is None:
        det["estat"] = "sense AIS"
        return det, None

    sel = ais_comparables(ais, instant, config)
    if not (sel.desfase_min.abs() <= config["AIS_MAX_DESFASE_MIN"]).any():
        det["estat"] = "sense verificar"
    if sel.empty or det.empty:
        return det, sel

    d = distancia_m(det.lat.values[:, None], det.lon.values[:, None],
                    sel.LATITUDE.values[None, :], sel.LONGITUDE.values[None, :])
    d[d > sel.radi_m.values[None, :]] = np.inf
    usat_ais = np.zeros(len(sel), bool)
    # greedy: la parella més propera primer
    for k in np.argsort(d, axis=None):
        i, j = np.unravel_index(k, d.shape)
        if not np.isfinite(d[i, j]):
            break
        if det.at[i, "estat"] == "amb AIS" or usat_ais[j]:
            continue
        det.loc[i, ["estat", "MMSI", "NAME", "distancia_ais_m"]] = [
            "amb AIS", sel.at[j, "MMSI"], sel.at[j, "NAME"] if "NAME" in sel else "", d[i, j]]
        usat_ais[j] = True
    return det, sel[~usat_ais]
