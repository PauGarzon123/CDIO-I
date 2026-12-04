import rasterio
import matplotlib.pyplot as plt
import sys
import numpy as np
import csv

from pathlib import Path
from rasterio.warp import transform
from pyproj import Transformer


# =====================================================
# CONVERSION ECEF -> UTM
# =====================================================

def ecef_to_utm(x_ecef, y_ecef, z_ecef, target_crs):

    transformer = Transformer.from_crs(
        "EPSG:4978",
        target_crs,
        always_xy=True
    )

    utm_x, utm_y, utm_z = transformer.transform(
        x_ecef,
        y_ecef,
        z_ecef
    )

    return utm_x, utm_y



# =====================================================
# VISUALIZACION Y SELECCION DE PIXELES
# =====================================================

def show_geotiff(tif_path, downsample_normalize=True, title=""):

    with rasterio.open(tif_path) as src:

        img = src.read(1)
        transform_img = src.transform
        crs = src.crs

        if crs is None:
            raise ValueError("El GeoTIFF no tiene CRS definido.")

        # =================================================
        # REFERENCIA GNSS ECEF (RTKPOST)
        # =================================================

        # Introducir las coordenadas ECEF reales del archivo .pos
        X_ecef = 4797654.3644
        Y_ecef = 166231.1508
        Z_ecef = 4185470.0431


        # Convertir ECEF al CRS del GeoTIFF
        ref_x, ref_y = ecef_to_utm(
            X_ecef,
            Y_ecef,
            Z_ecef,
            crs
        )

        print("\nReferencia GNSS convertida a UTM:")
        print(f"UTM X: {ref_x:.3f}")
        print(f"UTM Y: {ref_y:.3f}")

        # =================================================
        # MOSTRAR IMAGEN
        # =================================================

        fig, ax = plt.subplots(figsize=(10, 8))

        im = ax.imshow(img, cmap='gray')

        plt.colorbar(im)

        ax.set_title(
            title if title else "Haz clic para seleccionar puntos"
        )

        clicked_coords = []

        # =================================================
        # EVENTO CLICK
        # =================================================

        def onclick(event):

            if event.inaxes != ax:
                return

            x_pix = int(event.xdata)
            y_pix = int(event.ydata)

            # Comprobar límites de la imagen
            if not (
                0 <= y_pix < img.shape[0]
                and 0 <= x_pix < img.shape[1]
            ):
                return

            # Valor del píxel
            val = img[y_pix, x_pix]

            # Media de la ventana 3x3
            window = img[
                max(0, y_pix-1):y_pix+2,
                max(0, x_pix-1):x_pix+2
            ]

            avg_val = np.mean(window)

            # =============================================
            # COORDENADAS UTM DEL PIXEL
            # =============================================

            x, y = rasterio.transform.xy(
                transform_img,
                y_pix,
                x_pix
            )

            # =============================================
            # CONVERSION UTM -> LATITUD / LONGITUD
            # =============================================

            longitude, latitude = transform(
                crs,
                "EPSG:4326",
                [x],
                [y]
            )

            lon = longitude[0]
            lat = latitude[0]

            # =============================================
            # CALCULO DX Y DY RESPECTO AL GNSS
            # =============================================

            dx = x - ref_x
            dy = y - ref_y

            # =============================================
            # GUARDAR DATOS DEL PUNTO
            # =============================================

            punto = {

                "punto": len(clicked_coords) + 1,

                "pixel_x": x_pix,
                "pixel_y": y_pix,

                "utm_x": x,
                "utm_y": y,

                "latitud": lat,
                "longitud": lon,

                "dx": dx,
                "dy": dy,

                "valor_pixel": float(val),
                "media_3x3": float(avg_val)
            }

            clicked_coords.append(punto)

            # =============================================
            # MARCAR PUNTO EN LA IMAGEN
            # =============================================

            ax.plot(
                x_pix,
                y_pix,
                'r+',
                markersize=10
            )

            ax.text(
                x_pix + 5,
                y_pix,
                str(punto["punto"]),
                color='yellow',
                fontsize=9
            )

            fig.canvas.draw()

            # =============================================
            # MOSTRAR INFORMACION
            # =============================================

            print(f"\nPunto {punto['punto']}")

            print(f"Pixel: ({x_pix}, {y_pix})")

            print(f"UTM X: {x:.3f}")
            print(f"UTM Y: {y:.3f}")

            print(f"Latitud: {lat:.8f}")
            print(f"Longitud: {lon:.8f}")

            print(f"dx: {dx:.3f} m")
            print(f"dy: {dy:.3f} m")

            print(f"Valor pixel: {val}")
            print(f"Media 3x3: {avg_val:.2f}")

        fig.canvas.mpl_connect(
            'button_press_event',
            onclick
        )

        # Espera hasta cerrar la ventana
        plt.show()

        # =================================================
        # EXPORTAR CSV
        # =================================================

        if clicked_coords:

            csv_path = Path(tif_path).with_name(
                Path(tif_path).stem + "_coordenadas.csv"
            )

            with open(
                csv_path,
                "w",
                newline="",
                encoding="utf-8"
            ) as f:

                writer = csv.DictWriter(
                    f,
                    fieldnames=clicked_coords[0].keys()
                )

                writer.writeheader()
                writer.writerows(clicked_coords)

            print("\n===================================")
            print(f"Puntos guardados: {len(clicked_coords)}")
            print(f"CSV: {csv_path}")
            print("===================================")

        else:

            print("No se ha seleccionado ningún punto.")

        return clicked_coords


# =====================================================
# MAIN
# =====================================================

if __name__ == "__main__":

    if len(sys.argv) < 2:

        print("Uso: python utils.py <ruta_al_geotiff>")
        sys.exit(1)

    show_geotiff(sys.argv[1])
