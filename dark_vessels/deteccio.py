"""Detecció de vaixells a la composició B06 / B04 / B11.

Idea: sobre el mar, B06 (740 nm) i B11 (1610 nm) són foscos perquè l'aigua absorbeix l'infraroig.
Un vaixell surt com un objecte petit i brillant. Però el fons del mar no és igual a tot arreu: amb el
Sol baix (hivern, latituds altes) i mar mogut, el fons a B06 puja (Skagen, 22-11-2026: 0,018 ± 0,004,
contra 0,0001 a Algesires) i l'escuma de les ones fa milers de punts brillants. Per això:

1. Terra: objectes grans de B11 > B11_TERRA (l'aigua és fosca al SWIR) + píxels sense dades,
   eixamplada MARGE_COSTA_PX. (La SCL no serveix: marca molls com a aigua.)
2. Fons local: mediana i sigma robusta (MAD) de B06 i B11 sobre el mar, per blocs de BLOC_FONS_PX.
3. Candidat: contrast a B06 per sobre del fons > max(C06_MIN, K_SIGMA·sigma).
4. Objectes = candidats connectats. Vaixell si és petit, no toca terra, no és núvol (SCL) i
   contrast_B11 / contrast_B06 >= QUOCIENT_SWIR_MIN. Aquest últim criteri separa vaixells i escuma:
   l'escuma de les ones absorbeix al SWIR (quocient ~0,25) i un casc metàl·lic no (quocient ~0,7).
5. Difusió: contrast mitjà a B06 en un anell de 40-120 m al voltant de l'objecte, dividit pel contrast
   de l'objecte. Un vaixell té la vora neta sobre el mar fosc (< 0,02); un núvol petit que la SCL no ha
   marcat té una vora difusa (0,07-0,40 a Skagen). S'eliminen els objectes amb DIFUSIO_MAX o més.
"""

import numpy as np
from scipy import ndimage as ndi

NUVOLS_SCL = [3, 8, 9, 10]  # ombra de núvol, núvol probabilitat mitjana i alta, cirrus


def fons_local(x, mar, bloc):
    """Mediana i sigma robusta (1,4826·MAD) de `x` sobre el mar, per blocs, interpolades a tota la imatge."""
    alt, ample = x.shape
    nb = (int(np.ceil(alt / bloc)), int(np.ceil(ample / bloc)))
    med = np.full(nb, np.nan)
    sig = np.full(nb, np.nan)
    for i in range(nb[0]):
        for j in range(nb[1]):
            tros = (slice(i * bloc, (i + 1) * bloc), slice(j * bloc, (j + 1) * bloc))
            v = x[tros][mar[tros]]
            if v.size > 200:  # prou píxels de mar per a una estadística fiable
                med[i, j] = np.median(v)
                sig[i, j] = 1.4826 * np.median(np.abs(v - med[i, j]))
    if np.all(np.isnan(med)):
        return np.zeros_like(x), np.full_like(x, np.inf)  # no hi ha mar
    med[np.isnan(med)] = np.nanmedian(med)  # blocs sense mar: valor típic de la imatge
    sig[np.isnan(sig)] = np.nanmedian(sig)
    zoom = (alt / nb[0], ample / nb[1])
    return (ndi.zoom(med, zoom, order=1)[:alt, :ample],
            ndi.zoom(sig, zoom, order=1)[:alt, :ample])


def extensio(etiquetes, n):
    """Costat més llarg (píxels) de la caixa de cada objecte."""
    caixes = ndi.find_objects(etiquetes, max_label=n)
    return np.array([0 if c is None else max(c[0].stop - c[0].start, c[1].stop - c[1].start) for c in caixes])


def difusio_vora(etiquetes, k, caixa, contrast, dins=2, fora=6):
    """Contrast mitjà en un anell de `dins` a `fora` píxels al voltant de l'objecte `k` (caixa: find_objects)."""
    f0, c0 = max(caixa[0].start - fora - 1, 0), max(caixa[1].start - fora - 1, 0)
    tros = (slice(f0, caixa[0].stop + fora + 1), slice(c0, caixa[1].stop + fora + 1))
    obj = etiquetes[tros] == k
    anell = ndi.binary_dilation(obj, iterations=fora) & ~ndi.binary_dilation(obj, iterations=dins)
    return float(np.mean(contrast[tros][anell])) if anell.any() else 0.0


def detecta_vaixells(bandes, config):
    """Retorna (llista de vaixells, màscara de mar). Cada vaixell: fila, columna, àrea, llargada, contrast."""
    b06, b11, scl = bandes["B06"], bandes["B11"], bandes["SCL"]
    valid = scl > 0
    res = config["RESOLUCIO_M"]
    area_max, ext_max = config["AREA_MAX_PX"], config["EXTENSIO_MAX_PX"]

    # 1. Terra: objectes grans brillants al SWIR
    brillant_swir = valid & (b11 > config["B11_TERRA"])
    et, n = ndi.label(brillant_swir, structure=np.ones((3, 3)))
    idx = np.arange(1, n + 1)
    gran = (ndi.sum(brillant_swir, et, idx) >= area_max) | (extensio(et, n) > ext_max)
    terra = np.isin(et, idx[gran]) | ~valid
    terra = ndi.binary_dilation(terra, iterations=config["MARGE_COSTA_PX"])

    # 2. Fons local del mar
    mar_fosc = ~terra & (b11 <= config["B11_TERRA"])
    m06, s06 = fons_local(b06, mar_fosc, config["BLOC_FONS_PX"])
    m11, _ = fons_local(b11, mar_fosc, config["BLOC_FONS_PX"])
    c06, c11 = b06 - m06, b11 - m11

    # 3. Candidats: contrast a B06
    cand = valid & (c06 > np.maximum(config["C06_MIN"], config["K_SIGMA"] * s06))
    # s'eixampla 1 píxel abans d'etiquetar: un vaixell i la seva estela compten com un sol objecte
    et, n = ndi.label(ndi.binary_dilation(cand), structure=np.ones((3, 3)))
    et = np.where(cand, et, 0)
    if n == 0:
        return [], ~terra
    idx = np.arange(1, n + 1)

    # 4. Filtres
    area = ndi.sum(cand, et, idx)
    ext = extensio(et, n)
    toca_terra = ndi.maximum(terra, et, idx) > 0
    frac_nuvol = ndi.mean(np.isin(scl, NUVOLS_SCL), et, idx)
    pic06 = ndi.maximum(c06, et, idx)
    pic11 = ndi.maximum(c11, et, idx)
    quocient = pic11 / np.maximum(pic06, 1e-6)
    es_vaixell = ((area > 0) & (area < area_max) & (ext <= ext_max) & ~toca_terra
                  & (frac_nuvol < 0.5) & (quocient >= config["QUOCIENT_SWIR_MIN"]))
    difusio = np.full(n, np.nan)
    caixes = ndi.find_objects(et, max_label=n)
    for i in np.where(es_vaixell)[0]:
        difusio[i] = difusio_vora(et, i + 1, caixes[i], c06) / pic06[i]
    es_vaixell &= difusio < config["DIFUSIO_MAX"]

    # centre ponderat pel contrast (B06 + B11): precisió subpíxel
    pes = np.where(cand, np.maximum(c06, 0) + np.maximum(c11, 0), 0)
    centres = ndi.center_of_mass(pes, et, idx)
    vaixells = []
    for i in np.where(es_vaixell)[0]:
        fila, col = centres[i]
        vaixells.append({
            "fila": fila,
            "columna": col,
            "area_m2": area[i] * res * res,
            "llargada_m": ext[i] * res,  # costat més llarg de la caixa: aproximat, ±1 píxel
            "contrast_b06": float(pic06[i]),
            "quocient_swir": float(quocient[i]),
            "difusio": float(difusio[i]),
        })
    return vaixells, ~terra
