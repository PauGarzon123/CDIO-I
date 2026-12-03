# Sessió 18: calibració geomètrica i radiomètrica de Sentinel-2

Target de calibració de Shadnagar (Índia), ground truth 17.034261 N, 78.183078 E. És un tauler d'escacs de quatre caselles d'uns 60 m (6 píxels de 10 m); el centre és el creuament de les caselles.

## Com s'executa

```bash
python get_img.py      # cerca, tria 10 dates sense núvols (amb 2A, 2B i 2C) i baixa red/green/blue/nir retallats
python geometria.py    # error geomètric, RMSE i recalibració   (--manual: clic com show_geotiff(); --test: prova sintètica)
python l1c.py          # L1C vs L2A i calibració radiomètrica
```

Resultats: `resultats_geometria/` i `resultats_l1c/` (CSV i figures), GeoTIFF recalibrats a `imatges_recalibrades/`.

## Part 1: error geomètric

### Dates

| Data | Satèl·lit | Tile (zona UTM) |
|---|---|---|
| 2024-03-03 | 2B | 43QHU (43N) |
| 2024-03-23 | 2B | 44QKD (44N) |
| 2025-01-07 | 2B | 44QKD |
| 2025-01-22 | 2C | 43QHU |
| 2025-02-06 | 2B | 44QKD |
| 2025-02-11 | 2C | 44QKD |
| 2025-02-16 | 2B | 44QKD |
| 2025-11-10 | 2A | 44QKD |
| 2026-01-17 | 2C | 43QHU |
| 2026-04-07 | 2C | 44QKD |

Totes amb 0 % de núvols. El target és a 78,18° E, just a la frontera entre les zones UTM 43 i 44, i surt en tiles de les dues.

### Com es troba el centre

`show_geotiff()` dona el píxel on es clica: la precisió és d'un píxel sencer (error de quantització de fins a 7 m, RMSE teòric 4,1 m), més gran que l'error que volem mesurar. Per això `geometria.py` ajusta per mínims quadrats un model del creuament desenfocat a la finestra de 4,5 píxels al voltant del centre:

$$I(x,y) = a + b\,\tanh(u/w)\,\tanh(v/w)$$

on $(u,v)$ són les coordenades respecte al centre $(x_0,y_0)$, girades un angle $\theta$. El resultat $(x_0,y_0)$ és subpíxel. El mode `--manual` continua permetent el clic.

**Validació del detector** (`--test`): 200 taulers sintètics de centre conegut, integrats a píxels de 10 m i amb un 3 % de soroll. Error mitjà 0,86 m, RMSE 1,08 m.

L'error es calcula en metres est/nord sobre el pla tangent al ground truth. No es fa servir la quadrícula UTM, perquè les dues zones estan girades entre elles.

### Resultats

| | RMSE |
|---|---|
| RMSE_red | 2,65 m |
| RMSE_green | 2,83 m |
| RMSE_blue | 2,75 m |
| RMSE_nir | 2,82 m |
| RMSE_2A | 1,90 m (1 data) |
| RMSE_2B | 3,33 m (5 dates) |
| RMSE_2C | 2,09 m (4 dates) |
| **RMSE_global** | **2,76 m** (40 mesures) |

![Centres detectats](resultats_geometria/targets.png)

![Desplaçaments](resultats_geometria/desplacaments.png)

**Per banda: no hi ha diferències.** Totes les bandes donen 2,6–2,8 m, i una ANOVA dona p = 0,98. Les quatre bandes de 10 m estan co-registrades: dins d'una mateixa data es dispersen només 0,2 m.

**Per satèl·lit: 2B surt pitjor (3,3 m) que 2C (2,1 m),** però amb 5 i 4 dates la diferència no és significativa (Welch, p = 0,08). 2A només té una data i no se'n pot dir res.

**Variació temporal: és el factor dominant.** Segons la data, l'error va de 0,8 m (2026-04-07) a 4,5 m (2025-01-07). La dispersió entre dates (1,1 m) és cinc vegades la dispersió entre bandes. Encaixa amb el fet que la georeferenciació depèn de l'actitud i de l'òrbita de cada passada.

**Hi ha un biaix sistemàtic:** el centre surt de mitjana 1,65 m a l'est i 1,74 m al sud del ground truth, en 9 de les 10 dates. Pot ser un biaix del producte o un error del mateix ground truth. Amb aquestes dades no es pot distingir.

Totes les mesures estan per sota d'un píxel (10 m). L'especificació de Sentinel-2 és d'uns 5 m (2σ) de geolocalització absoluta amb GRI, i la complim.

### Recalibració geomètrica bàsica

Corregim el biaix: a cada imatge li restem el desplaçament mitjà est/nord. Si el biaix es calculés amb la mateixa imatge que s'avalua, l'error baixaria a 0 de manera artificial. Per evitar-ho, **el biaix es calcula amb les altres 9 dates (leave-one-out)**, com si fos una imatge nova. La correcció es desa als GeoTIFF de `imatges_recalibrades/`: només canvia la transformació afí; els píxels no es tornen a mostrejar.

| | Abans | Recalibrat (LOO) |
|---|---|---|
| RMSE_red | 2,65 m | 1,43 m |
| RMSE_green | 2,83 m | 1,48 m |
| RMSE_blue | 2,75 m | 1,59 m |
| RMSE_nir | 2,82 m | 1,55 m |
| RMSE_2A | 1,90 m | 0,88 m |
| RMSE_2B | 3,33 m | 1,48 m |
| RMSE_2C | 2,09 m | 1,68 m |
| **RMSE_global** | **2,76 m** | **1,52 m** |

El que queda (~1,5 m) és la variació aleatòria entre dates, que una translació fixa no pot treure.

## Part 2: L1C vs L2A

Els L1C d'Element84 són a un bucket d'AWS *requester pays* (de pagament), i a Copernicus cal un compte. Per això es baixen del bucket públic de Google Cloud (`gcp-public-data-sentinel-2`): `rasterio` llegeix només els blocs del JPEG2000 que toquen el polígon (~1,6 MB per banda en lloc de ~110 MB).

### Formats i mides (producte S2A del 2025-11-10)

| Banda | L1C tile (JP2) | L2A tile (COG) | Retall L1C | Retall L2A |
|---|---|---|---|---|
| red | 114,7 MB | 227,6 MB | 0,9 kB | 0,9 kB |
| green | 103,5 MB | 215,5 MB | 0,9 kB | 0,9 kB |
| blue | 96,9 MB | 209,0 MB | 0,9 kB | 0,9 kB |
| nir | 132,1 MB | 242,8 MB | 0,9 kB | 0,9 kB |

- **L1C**: és el JPEG2000 original de l'ESA, de manera que el tile ocupa la meitat.
- **L2A d'Element84**: està convertit a Cloud Optimized GeoTIFF (deflate, sense pèrdues), que ocupa més però es pot llegir per blocs per HTTP.
- Tots dos productes fan servir uint16 i nodata 0, i tenen la mateixa quadrícula de 10 m.

### Valors (mitjana de les 10 dates)

| Banda | DN L1C | DN L2A | Blanc TOA | Blanc BOA | Negre TOA | Negre BOA |
|---|---|---|---|---|---|---|
| red | 1987–5114 | 802–5317 | 0,349 | 0,448 | 0,122 | 0,105 |
| green | 2002–4555 | 634–4993 | 0,290 | 0,398 | 0,121 | 0,091 |
| blue | 2184–4321 | 534–4512 | 0,267 | 0,347 | 0,136 | 0,080 |
| nir | 2014–5637 | 799–5804 | 0,403 | 0,495 | 0,126 | 0,107 |

**Conversió a reflectància:**
- **L1C**: des de la baseline 04.00, ρ_TOA = (DN − 1000)/10000. El −1000 és `RADIO_ADD_OFFSET`, del MTD del producte.
- **L2A d'Element84**: ρ_BOA = DN/10000. Element84 ja ha tret l'offset (`earthsearch:boa_offset_applied = true`), tot i que els metadades `raster:bands` del STAC encara diuen `offset −0.1`. Si s'aplicés, el panell negre en blau donaria reflectància negativa (DN ≈ 840).

**Píxels negres:** són més foscos a L2A que a L1C, sobretot en blau (0,136 → 0,080). L'atmosfera hi suma llum dispersada (dispersió de Rayleigh i aerosols), més forta com més curta és la longitud d'ona, i la correcció la treu.

**Píxels blancs:** són més clars a L2A. La correcció compensa la llum que l'atmosfera absorbeix i dispersa pel camí, i també l'efecte d'adjacència: el target és petit i està envoltat de terreny més fosc.

Resultat: la correcció atmosfèrica augmenta el contrast del target.

### RMSE geomètric L1C vs L2A

| | L1C | L2A |
|---|---|---|
| RMSE_red | 2,58 m | 2,65 m |
| RMSE_green | 2,77 m | 2,83 m |
| RMSE_blue | 2,69 m | 2,75 m |
| RMSE_nir | 2,74 m | 2,82 m |
| RMSE_2A | 1,86 m | 1,90 m |
| RMSE_2B | 3,25 m | 3,33 m |
| RMSE_2C | 2,02 m | 2,09 m |
| **RMSE_global** | **2,70 m** | **2,76 m** |

**És pràcticament igual.** La posició del centre canvia de mitjana 0,09 m (màxim 0,15 m) entre els dos nivells. La L2A es fa sobre la mateixa quadrícula i la mateixa ortorectificació que la L1C: la correcció atmosfèrica només canvia els valors dels píxels, no la seva posició.

### Subproductes

- **Només L2A**:
  - SCL (classificació d'escena: núvol, ombra, aigua, vegetació…);
  - AOT (gruix òptic d'aerosols);
  - WVP (vapor d'aigua);
  - màscares de núvols i de neu.
- **Només L1C**: B10 (cirrus, 1375 nm). La L2A el fa servir per detectar cirrus i no el distribueix.
- **Comuns**: la resta de bandes, la imatge en color real (TCI) i les metadades.

Sense SCL, amb L1C no es poden filtrar els píxels de núvol, i és el que fan servir els nostres scripts de NDWI.

### Calibració radiomètrica pròpia (L1C → L2A)

Mètode de la **recta empírica** (*empirical line*), el mètode clàssic amb targets de calibració. Per a cada banda,

$$\rho_{BOA} = g\,\rho_{TOA} + o$$

ajustada amb els píxels del target (panells blanc i negre i les vores). Les mesures de camp de Shadnagar no són públiques i RadCalNet no inclou aquest lloc, per això la L2A fa el paper de "mesura de terra". Per avaluar-la honestament, els coeficients s'ajusten amb 9 dates i s'apliquen a la desena (leave-one-out).

| Banda | g | o | RMSE vs L2A sense corregir | RMSE amb la recta (LOO) |
|---|---|---|---|---|
| red | 1,50 | −0,075 | 0,068 | 0,024 |
| green | 1,77 | −0,118 | 0,074 | 0,025 |
| blue | 1,97 | −0,185 | 0,065 | 0,027 |
| nir | 1,39 | −0,067 | 0,062 | 0,018 |

![Recta empírica](resultats_l1c/recta_empirica.png)

![L1C vs L2A](resultats_l1c/l1c_vs_l2a.png)

**La recta redueix l'error a un terç** (de ~0,07 a ~0,02 de reflectància). L'error que queda ve de les diferències d'atmosfera entre dates: a la figura, cada data forma la seva pròpia recta. Per fer-ho bé caldria ajustar la recta per a cada data amb mesures de terra simultànies, o fer servir un model físic com sen2cor.

**Per què l'ofset és negatiu:** l'atmosfera suma llum dispersada, sobretot en blau.

**Per què el guany és >1:** l'atmosfera absorbeix i dispersa part de la llum, i a més hi ha l'efecte d'adjacència.

**sen2cor:** no l'hem executat. Necessita el producte SAFE sencer (~800 MB per data) i la instal·lació de sen2cor.

## Part 3: línia de costa amb les imatges distorsionades

```bash
python costa_distorsio.py --dir ~/Descargas    # carpeta amb els *_distorted.tif del professor
```

Les dues imatges (`..._green_distorted.tif` i `..._nir_distorted.tif`) són el producte S2A del 11-06-2021, tile 31TDF, sencer (10980 × 10980 px, float32). El mateix producte (mateix nom SAFE, baseline N0500) és a Element84 (`S2A_31TDF_20210611_1_L2A`), i això permet comparar-les directament amb l'original.

### Quina distorsió ha introduït el professor

| Banda | Desplaçament est | Desplaçament nord | Mòdul | Radiometria |
|---|---|---|---|---|
| green | **+30 m** | **+20 m** | 36,1 m | DN + 1100 (+0,110 de reflectància) |
| nir | **−50 m** | **−40 m** | 64,0 m | DN + 900 (+0,090 de reflectància) |

- **Geomètrica:** els píxels no s'han mogut: la correlació de fase entre la matriu original i la distorsionada dona 0,00 px a les 5 finestres. El que ha canviat és la **georeferència**: l'origen de la transformació afí. Com que és una translació de píxels sencers, no s'ha remostrejat res. Les dues bandes s'han mogut en sentits oposats, i per tant queden desalineades entre elles 80 m est i 60 m nord (8 × 6 píxels), cosa que espatlla el NDWI.
- **Radiomètrica:** un offset constant, amb guany 1,0000 exacte. Comparant tota la tesela, el 99,999 % dels píxels compleixen exactament DN_dist = DN_orig + 1100 (green) o + 900 (nir). Les úniques excepcions són uns pocs píxels amb DN_orig = 1 (2 en green, 1552 en nir).

### RMSE de la línia de costa

Línia de costa = contorn NDWI = 0 (subpíxel, `find_contours`); ground truth = ortofoto de l'ICGC del 09-06-2021 (dos dies abans de la imatge); transectes perpendiculars cada 10 m (1900 transectes, 19 km de costa del Llobregat a Castelldefels), com a `error_estimator.py`. Distància positiva = cap al mar.

| Cas | RMSE | Biaix | Desviació |
|---|---|---|---|
| Original (Element84) | 9,58 m | +7,88 m | 5,44 m |
| **Distorsionada** | **36,98 m** | +31,26 m | 19,76 m |
| Només radiometria corregida | 49,13 m | +42,11 m | 25,30 m |
| Només geometria corregida | 5,26 m | +0,25 m | 5,25 m |
| Corregida (geometria + radiometria) | 9,58 m | +7,88 m | 5,44 m |

![Costa distorsionada](resultats_costa/costa_distorsio.png)

- **La distorsió multiplica l'error per ~4** (de 9,6 a 37,0 m). Gairebé tot és un biaix: la línia surt desplaçada uns 30 m mar endins.
- **L'efecte dominant és el geomètric.** Amb les bandes desalineades 8 × 6 píxels, el NDWI combina píxels que no corresponen al mateix punt de terra.
- **L'offset radiomètric, sol, desplaça el llindar del NDWI.** Sumar més a green que a nir apuja el NDWI de tots els píxels, i la línia NDWI = 0 es mou. Aplicat a les bandes ben alineades, en aquest cas compensa per casualitat el biaix de +7,9 m que ja té el llindar 0 a la imatge original (RMSE 5,3 m). No és una millora real: demostra que el llindar 0 no és l'òptim per a aquesta costa.
- **Corregint les dues distorsions es recupera exactament el resultat original** (9,58 m), perquè la distorsió és una translació de píxels sencers més un offset constant, totes dues invertibles sense pèrdua.
