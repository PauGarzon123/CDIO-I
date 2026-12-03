#!/usr/bin/env python3

import zipfile
import subprocess
import tempfile
import gzip
import shutil
import re

from pathlib import Path

import pandas as pd
import numpy as np
import georinex as gr

from pyproj import Transformer


# ============================================================
# CONFIGURACION
# ============================================================

ROOT = Path(__file__).parent.resolve()

INPUT_DIR = ROOT / "input"
OUTPUT_DIR = ROOT / "output"

ROVER_FILE = INPUT_DIR / "LONAS2.obs"

OUTPUT_CSV = OUTPUT_DIR / "resultado_ppk.csv"
QUALITY_CSV = OUTPUT_DIR / "ppk_quality.csv"
POS_FILE = OUTPUT_DIR / "solution.pos"


# ============================================================
# DESCOMPRESION ZIP
# ============================================================

def extract_zips(zip_files, output_dir):

    print("\n[1] DESCOMPRIMIENDO ZIP")

    for zip_file in zip_files:

        print(f"Extrayendo: {zip_file.name}")

        with zipfile.ZipFile(zip_file, "r") as z:
            z.extractall(output_dir)


# ============================================================
# DESCOMPRESION GZ
# ============================================================

def decompress_gzip(directory):

    print("\n[2] DESCOMPRIMIENDO GZ")

    for file in Path(directory).rglob("*"):

        if file.is_file() and file.name.lower().endswith(".gz"):

            output = file.with_suffix("")

            print(f"Descomprimiendo: {file.name}")

            with gzip.open(file, "rb") as f_in:
                with open(output, "wb") as f_out:
                    shutil.copyfileobj(f_in, f_out)


# ============================================================
# CONVERSION HATANAKA CRX
# ============================================================

def convert_crx(directory):

    print("\n[3] CONVERSION CRX")

    crx_files = list(Path(directory).rglob("*.crx"))

    for file in crx_files:

        print(f"Convirtiendo: {file.name}")

        result = subprocess.run(
            ["crx2rnx", str(file)],
            capture_output=True,
            text=True
        )

        if result.returncode != 0:

            raise RuntimeError(
                f"Error convirtiendo {file.name}:\n"
                f"{result.stderr}"
            )


# ============================================================
# BUSQUEDA DE ARCHIVOS
# ============================================================

def identify_base_files(directory):

    print("\n[4] IDENTIFICANDO RINEX")

    files = [
        f for f in Path(directory).rglob("*")
        if f.is_file()
    ]

    obs_extensions = (
        ".obs",
        ".o",
        ".24o",
        ".23o",
        ".22o",
        ".21o"
    )

    nav_extensions = (
        ".nav",
        ".n",
        ".24n",
        ".23n",
        ".22n",
        ".gnav",
        ".g",
        ".24g",
        ".23g",
        ".rnx"
    )

    obs_files = [
        f for f in files
        if f.name.lower().endswith(obs_extensions)
    ]

    nav_files = [
        f for f in files
        if f.name.lower().endswith(nav_extensions)
    ]

    # Evitar duplicados
    obs_files = list(dict.fromkeys(obs_files))
    nav_files = list(dict.fromkeys(nav_files))

    print("\nObservaciones:")

    for f in obs_files:
        print(" ", f.name)

    print("\nNavegacion:")

    for f in nav_files:
        print(" ", f.name)

    if len(obs_files) != 1:

        raise RuntimeError(
            f"Se esperaba un unico OBS de Garraf. "
            f"Encontrados: {len(obs_files)}. "
            "Si hay dos segmentos horarios, deben "
            "unirse correctamente antes del PPK."
        )

    if not nav_files:

        raise RuntimeError(
            "No se encontraron archivos de navegacion."
        )

    return obs_files[0], nav_files


# ============================================================
# DURACION DE LA MEDICION
# ============================================================

def recording_duration(obs_file):

    print("\n[5] CALCULANDO DURACION")

    obs = gr.load(str(obs_file))

    times = pd.to_datetime(obs.time.values)

    if len(times) < 2:

        raise RuntimeError(
            "El archivo OBS no contiene suficientes epocas."
        )

    duration = (
        times.max() - times.min()
    ).total_seconds()

    print(f"Duracion: {duration:.2f} segundos")

    return duration


# ============================================================
# PROCESAMIENTO PPK ESTATICO
# ============================================================

def process_ppk(rover, base, nav_files, output_pos):

    print("\n[6] EJECUTANDO RTKLIB")

    command = [

        "rnx2rtkp",

        "-p", "3",       # Static positioning
        "-f", "2",       # Dual frequency
        "-m", "10",      # Elevation mask

        "-o", str(output_pos),

        str(rover),
        str(base),

        *[str(f) for f in nav_files]

    ]

    print("\nComando:")
    print(" ".join(command))

    result = subprocess.run(
        command,
        capture_output=True,
        text=True
    )

    if result.stdout:
        print(result.stdout)

    if result.stderr:
        print(result.stderr)

    if result.returncode != 0:

        raise RuntimeError(
            "Error ejecutando RTKLIB."
        )

    if not output_pos.exists():

        raise RuntimeError(
            "RTKLIB no ha generado solution.pos"
        )

    print("\nProcesamiento terminado.")


# ============================================================
# LECTURA SOLUCION POS
# ============================================================

def read_solution(pos_file):

    print("\n[7] LEYENDO SOLUCIONES")

    solutions = []

    with open(pos_file, "r") as f:

        for line in f:

            if line.startswith("%") or not line.strip():
                continue

            fields = line.split()

            try:

                lat = float(fields[2])
                lon = float(fields[3])
                height = float(fields[4])

                status = int(fields[5])

                # 1 = FIX
                # 2 = FLOAT

                if status in (1, 2):

                    solutions.append({

                        "latitude": lat,
                        "longitude": lon,
                        "height": height,
                        "status": status

                    })

            except (ValueError, IndexError):
                continue

    if not solutions:

        raise RuntimeError(
            "No se encontraron soluciones FIX/FLOAT. "
            "No se puede garantizar una solucion PPK."
        )

    df = pd.DataFrame(solutions)

    print(f"Epocas validas: {len(df)}")

    print(f"FIX: {(df.status == 1).sum()}")

    print(f"FLOAT: {(df.status == 2).sum()}")

    return df


# ============================================================
# COORDENADAS GEODESICAS A ECEF
# ============================================================

def calculate_coordinates(solutions):

    print("\n[8] CALCULANDO COORDENADAS")

    transformer_to_ecef = Transformer.from_crs(
        "EPSG:4979",
        "EPSG:4978",
        always_xy=True
    )

    transformer_to_geodetic = Transformer.from_crs(
        "EPSG:4978",
        "EPSG:4979",
        always_xy=True
    )

    x, y, z = transformer_to_ecef.transform(

        solutions["longitude"].values,
        solutions["latitude"].values,
        solutions["height"].values

    )

    # Promedio ECEF

    X = np.mean(x)
    Y = np.mean(y)
    Z = np.mean(z)

    # ECEF a coordenadas geodesicas

    lon, lat, height = transformer_to_geodetic.transform(
        X, Y, Z
    )

    return {

        "latitude (degrees)": lat,

        "longitude (degrees)": lon,

        "height (meters)": height,

        "X (meters)": X,

        "Y (meters)": Y,

        "Z (meters)": Z

    }


# ============================================================
# ESTADISTICAS
# ============================================================

def calculate_quality(solutions):

    total = len(solutions)

    fix = int(
        (solutions["status"] == 1).sum()
    )

    floating = int(
        (solutions["status"] == 2).sum()
    )

    quality = {

        "valid epochs": total,

        "FIX epochs": fix,

        "FLOAT epochs": floating,

        "FIX percentage": 100 * fix / total,

        "FLOAT percentage": 100 * floating / total,

        "std latitude (degrees)": (
            solutions["latitude"].std()
        ),

        "std longitude (degrees)": (
            solutions["longitude"].std()
        ),

        "std height (meters)": (
            solutions["height"].std()
        )

    }

    return pd.DataFrame([quality])


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 60)

    print("       GNSS STATIC PPK PROCESSING")

    print("=" * 60)

    # Crear output

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    # Comprobar rover

    if not ROVER_FILE.exists():

        raise FileNotFoundError(
            f"No existe el rover: {ROVER_FILE}"
        )

    # Buscar ZIP

    zip_files = sorted(
        INPUT_DIR.glob("*.zip")
    )

    if len(zip_files) != 2:

        raise RuntimeError(
            f"Se esperaban dos ZIP de Garraf. "
            f"Encontrados: {len(zip_files)}"
        )

    print("\nROVER:", ROVER_FILE.name)

    print("\nZIP:")

    for f in zip_files:
        print(" ", f.name)

    # Crear directorio temporal

    with tempfile.TemporaryDirectory() as temp:

        temp_dir = Path(temp)

        # Descomprimir ZIP

        extract_zips(
            zip_files,
            temp_dir
        )

        # Descomprimir GZ

        decompress_gzip(
            temp_dir
        )

        # Convertir CRX

        convert_crx(
            temp_dir
        )

        # Identificar archivos base

        base, nav_files = identify_base_files(
            temp_dir
        )

        print("\nBASE:", base.name)

        # Duracion

        duration = recording_duration(
            ROVER_FILE
        )

        # Procesamiento PPK

        process_ppk(

            ROVER_FILE,
            base,
            nav_files,
            POS_FILE

        )

        # Leer soluciones

        solutions = read_solution(
            POS_FILE
        )

        # Coordenadas

        coordinates = calculate_coordinates(
            solutions
        )

        # Resultado principal

        result = {

            **coordinates,

            "recording duration (seconds)": duration,

            "processing method": "PPK"

        }

        df = pd.DataFrame([result])

        df.to_csv(

            OUTPUT_CSV,

            index=False,

            float_format="%.8f"

        )

        # Calidad

        quality = calculate_quality(
            solutions
        )

        quality.to_csv(
            QUALITY_CSV,
            index=False
        )

        # Mostrar resultados

        print("\n" + "=" * 60)

        print("              RESULTADO FINAL")

        print("=" * 60)

        print(
            df.to_string(index=False)
        )

        print("\nESTADISTICAS DE CALIDAD")

        print(
            quality.to_string(index=False)
        )

        print("\nARCHIVOS GENERADOS")

        print(f"CSV: {OUTPUT_CSV}")

        print(f"QUALITY: {QUALITY_CSV}")

        print(f"POS: {POS_FILE}")

        print("\nPROCESAMIENTO FINALIZADO")


if __name__ == "__main__":

    main()
