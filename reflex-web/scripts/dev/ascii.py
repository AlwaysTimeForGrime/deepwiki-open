import sys
from PIL import Image
import numpy as np

path = sys.argv[1] if len(sys.argv) > 1 else "shots/cdp-shot.png"
im = Image.open(path)
a = np.asarray(im.convert("RGB")).astype(float)
print(im.size, "mean %.1f max %.0f" % (a.mean(), a.max()))
g = np.asarray(im.convert("L").resize((110, 40), Image.BILINEAR))
chars = " .:-=+*#%@"
for row in g:
    print("".join(chars[min(9, int(v) // 26)] for v in row))
