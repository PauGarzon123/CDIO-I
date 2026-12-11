"""Posicions AIS dels vaixells: API de VesselFinder o un fitxer CSV.

API de VesselFinder (https://api.vesselfinder.com/docs/):
- autenticació amb el paràmetre `userkey`. La clau es llegeix de la variable d'entorn
  VESSELFINDER_KEY, perquè no acabi pujada a GitHub;
- mètode `livedata`: vaixells de la zona contractada a la subscripció. L'API no accepta coordenades,
  i per això es filtra pel rectangle aquí;
- només dona l'ÚLTIMA posició de cada vaixell. No hi ha cap mètode d'històric;
- els errors arriben amb HTTP 200 i el cos {"error": "..."}.

CSV (per a dades històriques d'una altra font o per a proves): mateixos noms de camp que l'API,
com a mínim MMSI, TIMESTAMP (AAAA-MM-DD HH:MM:SS, UTC), LATITUDE, LONGITUDE i SPEED (nusos).
"""

import os
import numpy as np
import pandas as pd
import requests

URL_API = "https://api.vesselfinder.com/livedata"
CAMPS = ["MMSI", "NAME", "TIMESTAMP", "LATITUDE", "LONGITUDE", "SPEED", "NAVSTAT", "TYPE"]


def ais_vesselfinder(config):
    """Últimes posicions de VesselFinder (mètode livedata)."""
    clau = os.environ.get("VESSELFINDER_KEY")
    if not clau:
        raise RuntimeError("Falta la clau de l'API: export VESSELFINDER_KEY=...")
    # interval: edat màxima de les posicions, en minuts
    params = {"userkey": clau, "format": "json", "interval": config["AIS_MAX_DESFASE_MIN"]}
    r = requests.get(URL_API, params=params, timeout=60)
    r.raise_for_status()
    dades = r.json()
    if isinstance(dades, dict) and "error" in dades:
        raise RuntimeError(f"VesselFinder: {dades['error']}")
    print(f"  VesselFinder: {len(dades)} vaixells, crèdits restants {r.headers.get('X-API-BALANCE-NEW', '?')}")
    return pd.DataFrame([d["AIS"] for d in dades])


def ais_csv(fitxer):
    return pd.read_csv(fitxer)


def carrega_ais(config, bbox, base_dir):
    """Retorna un DataFrame amb les posicions AIS dins del rectangle (pot ser buit) o None si no n'hi ha cap font."""
    font = config["AIS_FONT"]
    try:
        if font == "vesselfinder":
            df = ais_vesselfinder(config)
        elif font == "csv":
            df = ais_csv(base_dir / config["AIS_CSV"])
        else:
            raise ValueError(f"AIS_FONT ha de ser 'vesselfinder' o 'csv', no '{font}'")
    except (RuntimeError, OSError, requests.RequestException) as e:
        print(f"  Sense dades AIS ({e}). Només es farà la detecció.")
        return None

    if df.empty:
        return df
    df = df[[c for c in CAMPS if c in df.columns]].copy()
    df["TIMESTAMP"] = pd.to_datetime(df["TIMESTAMP"].astype(str).str.replace(" UTC", ""), utc=True)
    df["SPEED"] = pd.to_numeric(df.get("SPEED", 0), errors="coerce").fillna(0)
    # marge de RADI_BASE_M al voltant del rectangle: un vaixell detectat a la vora pot tenir l'antena just a fora
    m_lat = config["RADI_BASE_M"] / 111320
    m_lon = m_lat / max(np.cos(np.radians(max(abs(bbox[1]), abs(bbox[3])))), 0.01)
    dins = (df.LONGITUDE.between(bbox[0] - m_lon, bbox[2] + m_lon)
            & df.LATITUDE.between(bbox[1] - m_lat, bbox[3] + m_lat))
    return df[dins].reset_index(drop=True)

