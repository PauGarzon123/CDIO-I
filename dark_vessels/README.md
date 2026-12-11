# v0.9 Dark vessels

Detecta els vaixells que es veuen a les imatges de Sentinel-2 i els creua amb les posicions AIS de [VesselFinder](https://www.vesselfinder.com/). Els vaixells que el satèl·lit veu però que no són al registre AIS són candidats a **dark vessels**: vaixells que no transmeten la seva posició.

```bash
cd dark_vessels
export VESSELFINDER_KEY=la_nostra_clau     # opcional: sense clau només es fa la detecció
python dark_vessels.py
```

El programa demana dues coses:
- **la zona**: un rectangle amb latitud mínima, latitud màxima, longitud mínima i longitud màxima, en graus decimals;
- **el període**: data d'inici i data final, en format AAAA-MM-DD.

Exemple (badia d'Algesires): 36.03, 36.18, −5.45, −5.25, del 2026-11-16 al 2026-11-16.

![Diagrama d'arquitectura](diagrama_arquitectura.png)

## Fitxers

| Fitxer | Què fa |
|---|---|
| `dark_vessels.py` | Programa principal: demana la zona i les dates, fa el bucle per imatge i desa els resultats. |
| `sentinel.py` | Cerca STAC (Element84) i lectura de B06, B04, B11 i SCL en una quadrícula UTM de 20 m. Si cal, fa el mosaic de diversos tiles. |
| `deteccio.py` | Màscara de mar i detecció de vaixells. |
| `ais.py` | Posicions AIS: API de VesselFinder (`livedata`) o un CSV. |
| `ais_dinamarca.py` | Converteix l'AIS històric danès (gratuït) al CSV de l'aplicatiu. |
| `comparacio.py` | Creuament de les deteccions amb l'AIS i classificació de cada detecció. |
| `config.json` | Llindars i paràmetres (vegeu més avall). |
| `resultats/` | `<data>_<satèl·lit>.png`, `<data>_<satèl·lit>_deteccions.csv` i `resum.csv`. |

## El nostre filtre: R = B06, G = B04, B = B11

| Canal | Banda | Longitud d'ona | Resolució |
|---|---|---|---|
| R | B06 (red edge) | 740 nm | 20 m |
| G | B04 (vermell) | 665 nm | 10 m → 20 m |
| B | B11 (SWIR) | 1610 nm | 20 m |

L'aigua absorbeix gairebé tot l'infraroig: a B06 i B11 el mar surt negre (reflectància < 0,01). En canvi, un vaixell reflecteix:
- a la composició surt com un punt **blanc o gris**, perquè és brillant a les tres bandes;
- la vegetació surt **rosa/magenta**: molt de B06 i de B11, poc de B04;
- les zones urbanes surten blanques.

Com que B06 i B11 són de 20 m, la imatge final és de 20 m. B04 (10 m) es promitja a 20 m.

## Detecció (`deteccio.py`)

El fons del mar canvia molt d'una escena a una altra:
- **Algesires (16-11):** Sol a 34°, mar en calma, B06 sobre el mar = 0,0001;
- **Skagen (22-11):** Sol a 12°, mar mogut, B06 = 0,018 ± 0,004 i milers de crestes d'escuma.

Amb llindars fixos, a Skagen sortien 1914 "vaixells". Per això la detecció és **relativa al fons local**:

1. **Terra:** objectes grans (≥ 100 px o > 25 px de llarg) amb B11 > 0,03, més els píxels sense dades, eixamplats 2 px (40 m). L'aigua és fosca al SWIR. La SCL no serveix per a la terra: al port d'Algesires marca molls com a aigua.
2. **Fons local:** mediana i σ robusta (1,4826·MAD) de B06 i B11 sobre el mar, per blocs de 64 px (1,3 km), interpolades.
3. **Candidat:** contrast a B06 respecte al fons > max(0,03; 8σ).
4. **Filtres de cada objecte:**
   - **mida:** < 100 px i ≤ 25 px de llarg;
   - **costa:** no pot tocar la terra;
   - **núvol:** menys del 50 % de núvol SCL;
   - **quocient SWIR** = contrast B11 / contrast B06 ≥ 0,5. Un casc metàl·lic reflecteix al SWIR (~0,7); l'escuma de les ones absorbeix (~0,25);
   - **difusió de la vora:** contrast mitjà en un anell de 40–120 m al voltant / contrast de l'objecte < 0,06. Un vaixell té la vora neta; un núvol petit que la SCL no ha marcat la té difusa (0,07–0,40).
5. **Posició:** centre ponderat pel contrast (subpíxel), passat a latitud i longitud.

Els vaixells amarrats als molls toquen la terra i **no es detecten**. Normalment són vaixells en port, amb AIS.

## Creuament amb AIS (`comparacio.py`)

Per a cada adquisició, una posició AIS és comparable en dos casos:
- **És a ±30 min de l'adquisició.** El radi de cerca és R = 200 m + v·|Δt|.
- **El vaixell està parat** (v < 0,5 nusos). El radi és R = 200 m.

L'assignació és un a un, començant per les parelles més properes.

| Estat | Significat |
|---|---|
| `amb AIS` | Hi ha una posició AIS compatible. |
| `dark (candidat)` | No n'hi ha cap, tot i haver-hi AIS del moment de l'adquisició. |
| `sense verificar` | No hi ha cap posició AIS a ±30 min (només vaixells parats). No es pot saber si és dark. |
| `sense AIS` | No hi ha cap font AIS (falta la clau). |

També es llisten les posicions AIS que no tenen cap detecció a prop.

## Limitacions de l'API de VesselFinder

Llegit a la documentació el 10-12-2026:
- **No té històric.** `livedata` només retorna l'última posició de cada vaixell. Per a una imatge de fa hores o dies, només es poden comparar els vaixells que continuen parats; els altres surten com a `sense verificar`.
- **No accepta coordenades.** La zona de `livedata` la fixa la subscripció, i el filtre pel nostre rectangle es fa al programa.
- **És de pagament:** funciona per crèdits i cal una clau (`userkey`).
- **Latència de Sentinel-2:** la L2A tarda unes 6,6 h (mediana) a ser al catàleg (sessió 19). Encara que consultem VesselFinder tan bon punt surt la imatge, l'AIS ja és d'unes hores després.

Per fer una verificació completa cal AIS històric de l'hora de l'adquisició. Es pot posar en un CSV amb `"AIS_FONT": "csv"`. Ha de tenir les columnes de l'API: `MMSI`, `TIMESTAMP` (UTC), `LATITUDE`, `LONGITUDE` i `SPEED` (nusos), i opcionalment `NAME`.

## config.json

| Paràmetre | Valor | Què és |
|---|---|---|
| `MAX_CLOUD_COVER_PERCENTAGE` | 20 | núvols màxims del tile (%) |
| `RESOLUCIO_M` | 20 | mida del píxel de treball |
| `B11_TERRA` | 0,03 | per sobre, el píxel pot ser terra |
| `BLOC_FONS_PX` | 64 | mida dels blocs del fons local |
| `C06_MIN`, `K_SIGMA` | 0,03, 8 | contrast mínim a B06: max(C06_MIN, K_SIGMA·σ) |
| `QUOCIENT_SWIR_MIN` | 0,5 | contrast B11 / contrast B06 mínim |
| `DIFUSIO_MAX` | 0,06 | difusió màxima de la vora |
| `AREA_MAX_PX`, `EXTENSIO_MAX_PX` | 100, 25 | a partir d'aquí l'objecte és terra |
| `MARGE_COSTA_PX` | 2 | marge al voltant de la terra |
| `AIS_FONT` | `csv` | `vesselfinder` o `csv` (per defecte `csv`: prova de Skagen amb l'AIS danès inclòs al repositori) |
| `AIS_CSV` | `ais_skagen_2026-11-22.csv` | fitxer per a `AIS_FONT = csv` |
| `AIS_MAX_DESFASE_MIN` | 30 | finestra temporal AIS |
| `RADI_BASE_M` | 200 | radi d'aparellament base |
| `VELOCITAT_FONDEJAT_KN` | 0,5 | per sota, el vaixell es considera parat |

## AIS històric real: Agència Marítima Danesa

`ais_dinamarca.py` converteix l'AIS gratuït de http://aisdata.ais.dk (un zip per dia, ~570 MB, aigües daneses) al format de l'aplicatiu. Llegeix el zip en streaming i només guarda la zona i la finestra temporal:

```bash
python ais_dinamarca.py aisdk-2026-11-22.zip --bbox 57.60 57.80 10.45 10.85 \
       --instant "2026-11-22 10:44:41" --finestra 30 -o ais_skagen_2026-11-22.csv
# config.json: "AIS_FONT": "csv"
```

## Proves

### Prova real: Skagen (Dinamarca), 22-11-2026, Sentinel-2C 10:44:41 UTC

AIS real de l'Agència Marítima Danesa: 83 vaixells a la zona a ±30 min. Es fa servir la posició més propera a l'hora de la foto; la mediana del desfasament és de 4 s.

![Skagen](resultats/2026-11-22_sentinel-2c.png)

- **7 deteccions:**
  - **6 amb AIS**, a 16–112 m de la seva posició AIS. Són 4 petrolers i 2 mercants (*Stena Promise*, *Hilda Knutsen*, *Alfa Finlandia*, *Dan Sabia*, *Trackhound*, *Alma*).
  - **1 "dark"**: una taca difusa al costat d'uns núvols petits. Per l'aspecte, segurament és un núvol i no un vaixell.
- **77 vaixells AIS sense detecció:**
  - **67** són al port de Skagen o a tocar de la costa (46 pesquers amarrats). No es poden detectar per disseny, perquè toquen la terra.
  - **6** són fora de la imatge, a la vora.
  - **4 són a mar oberta i no s'han detectat:**
    - dos remolcadors: un de petit, i un altre a 350 m del port;
    - el *Amak Swan* (petrolier) i el *Sky Dolphin* (mercant): són visibles a la imatge (contrast 0,12–0,16), però el filtre SWIR els rebutja (quocient 0,33 i 0,20). Navegaven a 10 i 5,5 nusos, i l'estela d'escuma abaixa el quocient. A més, la SCL els marca com a núvol.
- **Resum a mar oberta:**
  - **precisió:** 6 de 7 deteccions són vaixells reals; l'altra probablement és un núvol;
  - **exhaustivitat:** 6 de 10 vaixells AIS (6 de 8 si comptem només els mercants i petroliers).
- **Per què no s'ha afinat més:** amb l'AIS com a referència, hi ha més de 100 objectes sense AIS (escuma) amb el mateix quocient i contrast que els dos vaixells perduts. Si s'afluixa el filtre per recuperar-los, entren desenes de falsos vaixells. Com que és un aplicatiu de verificació, s'ha prioritzat la precisió. Tampoc s'ha volgut ajustar els llindars a la mateixa escena que fa de prova.

### Algesires (Espanya), 16-11-2026, mar en calma

- **35 vaixells, tots a l'aigua:** s'ha revisat a la figura.
- **Sense AIS real:** no n'hi ha de gratuït per a Espanya.
- **Creuament amb AIS sintètic:**
  - Muntatge: es treuen 10 deteccions, les altres es mouen fins a 100 m i ±5 min, i s'afegeixen 3 vaixells inexistents.
  - Resultat: classifica bé tots els casos: amb AIS, dark i AIS sense detecció.

### API de VesselFinder

- **Clau falsa:** retorna `Invalid Userkey!` i el programa continua només amb la detecció.
- **No provat amb dades reals:** no tenim clau.
