import rasterio
from rasterio.warp import transform as warp_transform
import matplotlib.pyplot as plt
import sys
import numpy as np
import math

def show_geotiff(tif_path, downsample_normalize=True, title=""):
    with rasterio.open(tif_path) as src:
        img = src.read(1)
        transform = src.transform
        src_crs = src.crs

        fig, ax = plt.subplots()
        im = ax.imshow(img, cmap='gray')
        plt.colorbar(im)
        plt.title(title)

        clicked_coords = []

        def onclick(event):
            if event.inaxes != ax:
                return
            x_pix, y_pix = int(event.xdata), int(event.ydata)
            val = img[y_pix, x_pix]

            # Average value in the 8 pixels around it
            avg_val = np.mean(img[max(0, y_pix-1):y_pix+2, max(0, x_pix-1):x_pix+2])

            x_proj, y_proj = rasterio.transform.xy(transform, y_pix, x_pix)
            lons, lats = warp_transform(src_crs, "EPSG:4326", [x_proj], [y_proj])
            lon, lat = lons[0], lats[0]

            print(f"Clicked pixel: ({x_pix}, {y_pix})")
            print(f"Coordinates (Lat, Lon): ({lat:.6f}, {lon:.6f})")
            print(f"Pixel Value: {val}")
            print(f"Average Value (3x3 window): {avg_val:.2f}")
            clicked_coords.append((lat, lon, val))
            plt.close(fig)  # close after one click
            target_lat = 17.034261
            target_lon = 78.183078
            y = 111320.0
            x = 111320.0 * math.cos(math.radians(target_lat))
            error_y = abs(lat - target_lat) * y
            error_x= abs(lon - target_lon) * x
            error_total = math.hypot(error_x,error_y) # Distancia total
            print(f"Error lat : {error_lat_m:.2f} m")
            print(f"Error lon : {error_lon_m:.2f} m")
            print(f"Error total (distancia): {error_total_m:.2f} m")
            

        cid = fig.canvas.mpl_connect('button_press_event', onclick)
        plt.show()  # waits for the user to click

        if clicked_coords:
            return clicked_coords[0]
        else:
            return None



if __name__ == "__main__":
    """ 
        Usage: python utils.py <path_to_geotiff>. 
        E.g python utils.py S2B_MSIL2A_20250107T051119_N0511_R019_T43QHU_20250107T080132_green.tif
    """
    show_geotiff(sys.argv[1])