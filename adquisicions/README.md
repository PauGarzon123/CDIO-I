# Sessió 19: previsió de la propera adquisició de Sentinel-2 a l'EETAC

```bash
python previsio.py
```

`config.json` defineix:
- `POINT`: el punt, lon/lat;
- `HISTORY_START`: on comença l'històric;
- `HORIZON_DAYS`: quants dies endavant es preveu;
- `MAX_CLOUD_COVER_PERCENTAGE`: el llindar de núvols;
- `NOW`: deixar-lo a `null` per fer servir l'hora actual.

Els plans de l'ESA es descarreguen a mà de https://sentinels.copernicus.eu/copernicus/sentinel-2/acquisition-plans i es desen a `plans/`. Els TLE es baixen sols de CelesTrak i es desen a `tle.txt`. Resultats a `resultats/`.

## Mètode

Hi ha tres previsions independents, i després es creuen:

1. **Sèrie històrica.** Es consulten al catàleg STAC d'Element84 totes les L2A sobre l'EETAC des del 2023 (358 passos, sense els duplicats de tiles solapats). Es separen per satèl·lit i òrbita relativa. Cada satèl·lit repeteix la traça cada 10 dies (143 òrbites), de manera que la propera adquisició és l'última + k·10 dies.
2. **Plans de l'ESA.** Es llegeixen els KML de *planned observations* i es guarden els segments que contenen l'EETAC.
3. **Propagació d'òrbita.** Amb els TLE i SGP4 (`skyfield`) es busca el moment de màxima aproximació a cada pas. Perquè compti, el pas ha de complir tres condicions:
   - l'EETAC cau dins de la franja: el MSI fa 290 km d'ample, que des de 786 km d'altitud vol dir un angle fora del nadir de 10,4° com a màxim;
   - és de dia: Sol per sobre de l'horitzó;
   - el pas és descendent.

   El script `pass_forecaster.py` del bdse-cdio1 compta com a pas qualsevol moment en què el satèl·lit és per sobre de l'horitzó (0°). Amb aquest criteri surten 288 passos en 16 dies (6 al dia per satèl·lit), però només 5 poden fotografiar l'EETAC.

Perquè l'adquisició tingui **èxit** cal poc núvol. Es fan servir dues estimacions:
- la **probabilitat climatològica**: fracció de passos històrics de desembre i gener amb menys d'un 20 % de núvols;
- la **previsió meteorològica** d'Open-Meteo per a l'hora del pas.

Finalment, la **latència** es mesura com el temps entre la captura (`datetime`) i la publicació al catàleg (`created`).

## Resultats (2 de desembre de 2026, 16:56 UTC)

### Patró històric

| Satèl·lit | Òrbita relativa | Passos | Interval | Hora UTC |
|---|---|---|---|---|
| S2A | 8 | 133 | 10 dies | 10:49 |
| S2B | 8 | 140 | 10 dies | 10:49 |
| S2C | 8 | 72 | 10 dies | 10:49 |
| S2A/B/C | 51 | 13 en total | irregular | 10:59 |

L'angle fora del nadir és el del pas de 20 s de la cerca més proper al mínim, amb una precisió d'1° aproximadament. L'EETAC el cobreix l'òrbita 8. L'òrbita 51 només hi arriba amb la vora de la franja, i molt poques vegades. Amb tres satèl·lits, la revisita mediana de l'últim any és de **3 dies** (màxim 7).

### Properes adquisicions

| Satèl·lit | Instant (UTC) | Angle nadir | TLE | Pla ESA | Històric | Núvols previstos | Disponible (mediana / p90) |
|---|---|---|---|---|---|---|---|
| S2A | 2026-12-04 10:49 | 4,0° | sí | sí (NOBS) | sí | 86 % | 17:28 / 20:40 |
| S2B | 2026-12-07 10:49 | 4,0° | sí | sí (NOBS) | sí | 85 % | 17:28 / 20:40 |
| S2C | 2026-12-12 10:49 | 4,8° | sí | sí (NOBS) | sí | 26 % | 17:28 / 20:40 |
| S2A | 2026-12-14 10:49 | 4,1° | sí | sense pla encara | sí | 0 % | 17:28 / 20:40 |
| S2B | 2026-12-17 10:49 | 4,2° | sí | sense pla encara | sí | 0 % | 17:28 / 20:40 |

**Les tres fonts coincideixen** en totes les dates en què hi ha pla publicat, i l'hora del TLE coincideix amb la històrica al minut.

- **Propera adquisició:** S2A, 4 de desembre a les 10:49 UTC, però amb un 86 % de núvols previstos.
- **Propera adquisició amb èxit probable:** S2C el 12 de desembre (26 % de núvols previstos, a prop del llindar) o S2A el 14 de desembre. Per a dates a més d'una setmana vista, la previsió de núvols és poc fiable.
- **Probabilitat climatològica:** a l'hivern només un 20 % dels passos tenen menys d'un 20 % de núvols (56 passos de desembre i gener).

### Latència (L2A a Element84, últims 6 mesos)

| | Mediana | P90 | Mín. | Màx. |
|---|---|---|---|---|
| Tots | 6,6 h | 9,9 h | 4,7 h | 15,9 h |
| S2A | 9,3 h | | | |
| S2B | 5,2 h | | | |
| S2C | 6,4 h | | | |

Una imatge captada a les 10:49 UTC es pot baixar habitualment cap a les 17:30 UTC del mateix dia, i gairebé sempre abans de les 21 h. Aquesta latència inclou el processament de l'ESA i la ingesta d'Element84. A Copernicus Data Space la L1C acostuma a estar abans.

![Històric i latència](resultats/historic_latencia.png)

## Descàrrega de les dades a terra (`descarrega.py`)

Enunciat: S2B passa per Castelldefels a les 10:49 UTC del 27-11-2026. Descarrega a Troll a 560 Mbps, i el que no hi capiga, a Svalbard. Dades en brut: 0,05 MB/km², franja de 6500 × 300 km. Enllaç de 10 Gbps de les estacions a l'ESA. Es fa servir el TLE del professor (S2B) i els passos es calculen amb `skyfield.find_events`.

```bash
python descarrega.py                 # escenari de l'enunciat (màscara 0°)
python descarrega.py --mascara 5     # amb una màscara d'elevació més realista
python descarrega.py --sat S2B --data 2026-12-07T10:49 --tle tle.txt   # una adquisició prevista
```

**Volum i temps de descàrrega**

- Volum: 0,05 MB/km² × 6500 km × 300 km = 97 500 MB = 780 000 Mbit
- Temps de descàrrega a 560 Mbps: 780 000 / 560 = 1393 s = 23,2 min

| | Màscara 0° (com `pass_forecaster.py`) | Màscara 5° |
|---|---|---|
| Pas per Troll | 11:14:31 → 11:28:23 (13,9 min) | 11:16:01 → 11:26:51 (10,8 min) |
| Baixat a Troll | 465 820 Mbit (60 %) | 363 987 Mbit (47 %) |
| Falta | 314 180 Mbit = 561 s | 416 013 Mbit = 743 s |
| Pas per Svalbard | 12:11:42 → 12:26:50 (15,1 min) | 12:12:58 → 12:25:34 (12,6 min) |
| **Totes les dades a terra** | **12:21:03 UTC** (92 min després) | **12:25:21 UTC** (96 min després) |
| A l'ESA, store-and-forward | 12:21:34 UTC (+31,4 s) | 12:26:02 UTC (+41,6 s) |

El pas per Troll coincideix al segon amb el pas #7 de `pass_forecaster.py --project troll_27_11_26`.

**El pas per Troll no n'hi ha prou:** dura 13,9 min i en calen 23,2. Svalbard rep la resta a l'òrbita següent, unes 1 h 40 min després.

**L'enllaç de 10 Gbps a l'ESA és unes 18 vegades més ràpid que la baixada de 560 Mbps.** Hi ha dues maneres de fer-ho servir:
- **Store-and-forward:** l'estació espera a tenir el tros sencer i l'envia després, cosa que afegeix 31 s.
- **Streaming:** l'estació reenvia les dades mentre les rep, i arriben a l'ESA pràcticament alhora.

**Comparació amb la latència mesurada:** en el millor cas les dades són a l'ESA ~1,5 h després de la captura, però la L2A apareix al catàleg al cap de 6,6 h (mediana). La diferència (~5 h) és el processament de nivell 0 a L1C i L2A, més la publicació i la ingesta d'Element84.

**Dependència del temps:** una adquisició només és útil si no hi ha núvols. Per això `previsio.py` creua cada pas amb la nuvolositat prevista per Open-Meteo i amb la probabilitat climatològica.
