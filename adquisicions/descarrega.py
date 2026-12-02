"""Sessió 19: quan arriben a terra (i a l'ESA) les dades d'una adquisició sobre l'EETAC.

Enunciat: Sentinel-2B passa per Castelldefels a les 10:49 UTC i continua cap al pol sud. Descarrega a
Troll (Antàrtida) a 560 Mbps. Dades en brut: 0,05 MB/km², franja de 6500 km x 300 km. El que no càpiga
al primer pas per Troll es descarrega a Svalbard. Enllaç de 10 Gbps de les estacions als centres de l'ESA.

Ús:
  python descarrega.py                          escenari de l'enunciat: S2B, 27-11-2026, TLE del professor
  python descarrega.py --sat S2A --data 2026-12-04T10:49 --tle tle.txt     una adquisició prevista
"""

import argparse
from datetime import datetime, timedelta, timezone

from skyfield.api import EarthSatellite, load, wgs84

TROLL = (-72.0096263, 2.5509001)      # lat, lon (config troll_27_11_26 del bdse-cdio1)
SVALBARD = (78.2298, 15.4078)         # SvalSat, Platåberget
TAXA_MBPS = 560.0
DENSITAT_MB_KM2 = 0.05
FRANJA_KM = (6500.0, 300.0)
ENLLAC_ESA_GBPS = 10.0

# TLE de Sentinel-2B que fa servir el professor (projectes eetac_27_11_26 i troll_27_11_26)
TLE_PROFESSOR = ("1 42063U 17013A   26329.60614010  .00000433  00000-0  18199-3 0  9998",
                 "2 42063  98.5716  42.0797 0001140  90.4352 269.6961 14.30817067507728")


def passos(sat, ts, lloc, inici, hores, mascara_deg):
    """Passos del satèl·lit per sobre de `mascara_deg` d'elevació (skyfield.find_events)."""
    t0 = ts.from_datetime(inici)
    t1 = ts.from_datetime(inici + timedelta(hours=hores))
    t, ev = sat.find_events(wgs84.latlon(*lloc), t0, t1, altitude_degrees=mascara_deg)
    resultat, entrada = [], None
    for ti, e in zip(t, ev):
        if e == 0:
            entrada = ti.utc_datetime()
        elif e == 2 and entrada is not None:
            resultat.append((entrada, ti.utc_datetime()))
            entrada = None
    return resultat


def calcula(sat, ts, adquisicio, mascara_deg):
    volum_mb = DENSITAT_MB_KM2 * FRANJA_KM[0] * FRANJA_KM[1]
    volum_mbit = volum_mb * 8
    t_total = volum_mbit / TAXA_MBPS
    print(f"Volum: {DENSITAT_MB_KM2} MB/km² x {FRANJA_KM[0]:.0f} x {FRANJA_KM[1]:.0f} km = {volum_mb:,.0f} MB "
          f"= {volum_mbit:,.0f} Mbit")
    print(f"Temps de descàrrega a {TAXA_MBPS:.0f} Mbps: {t_total:.0f} s = {t_total / 60:.1f} min")
    print(f"Màscara d'elevació de les estacions: {mascara_deg:.0f}°")

    troll = passos(sat, ts, TROLL, adquisicio, 6, mascara_deg)
    if not troll:
        print("Cap pas per Troll a les 6 h següents")
        return
    t_ini, t_fi = troll[0]
    durada = (t_fi - t_ini).total_seconds()
    baixat = min(volum_mbit, durada * TAXA_MBPS)
    resta = volum_mbit - baixat
    print(f"\nTroll: pas {t_ini:%H:%M:%S} -> {t_fi:%H:%M:%S} UTC ({durada:.0f} s = {durada / 60:.1f} min)")
    print(f"  baixa {baixat:,.0f} Mbit ({baixat / volum_mbit:.0%}), en falten {resta:,.0f} Mbit "
          f"({resta / TAXA_MBPS:.0f} s)")

    if resta <= 0:
        fi_terra = t_ini + timedelta(seconds=volum_mbit / TAXA_MBPS)
        fi_ultim_tros = baixat
    else:
        candidats = passos(sat, ts, SVALBARD, t_fi, 6, mascara_deg)
        s_ini, s_fi = next((p for p in candidats if p[0] >= t_fi), candidats[0])
        s_durada = (s_fi - s_ini).total_seconds()
        print(f"Svalbard: pas {s_ini:%H:%M:%S} -> {s_fi:%H:%M:%S} UTC ({s_durada:.0f} s = {s_durada / 60:.1f} min)")
        if resta / TAXA_MBPS > s_durada:
            print("  ATENCIÓ: tampoc no hi cap tot en aquest pas")
        fi_terra = s_ini + timedelta(seconds=resta / TAXA_MBPS)
        fi_ultim_tros = resta
    print(f"\nTotes les dades a terra: {fi_terra:%Y-%m-%d %H:%M:%S} UTC "
          f"({(fi_terra - adquisicio).total_seconds() / 60:.0f} min després de l'adquisició)")

    # Enllaç a l'ESA. 10 Gbps > 560 Mbps: l'estació pot reenviar mentre rep (streaming), i aleshores les dades
    # arriben a l'ESA pràcticament alhora. Si l'estació espera a tenir el tros sencer (store-and-forward):
    t_esa = fi_ultim_tros / (ENLLAC_ESA_GBPS * 1000)
    fi_esa = fi_terra + timedelta(seconds=t_esa)
    print(f"A l'ESA (store-and-forward, últim tros de {fi_ultim_tros:,.0f} Mbit a {ENLLAC_ESA_GBPS:.0f} Gbps = "
          f"{t_esa:.1f} s): {fi_esa:%H:%M:%S} UTC")
    print(f"A l'ESA (streaming): ~{fi_terra:%H:%M:%S} UTC (el retard de l'enllaç és negligible)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Temps de descàrrega d'una adquisició de Sentinel-2")
    ap.add_argument("--sat", default="S2B")
    ap.add_argument("--data", default="2026-11-27T10:49", help="instant de l'adquisició (UTC)")
    ap.add_argument("--tle", help="fitxer amb nom + 2 línies per satèl·lit (tle.txt); per defecte el del professor")
    ap.add_argument("--mascara", type=float, default=0.0, help="elevació mínima a les estacions (graus)")
    args = ap.parse_args()

    ts = load.timescale()
    if args.tle:
        linies = [l.strip() for l in open(args.tle) if l.strip()]
        tles = {linies[i]: (linies[i + 1], linies[i + 2]) for i in range(0, len(linies), 3)}
        l1, l2 = tles[args.sat]
    else:
        l1, l2 = TLE_PROFESSOR
    sat = EarthSatellite(l1, l2, args.sat, ts)
    adquisicio = datetime.fromisoformat(args.data).replace(tzinfo=timezone.utc)
    print(f"{args.sat}, adquisició sobre l'EETAC {adquisicio:%Y-%m-%d %H:%M} UTC\n")
    calcula(sat, ts, adquisicio, args.mascara)
