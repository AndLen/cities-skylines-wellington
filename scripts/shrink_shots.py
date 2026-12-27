"""Shrink full-size game screenshots (3840 px PNG, about 13 MB) to JPEGs of agent size: 1568 px
on the long side, about 0.3 MB. Claude sees no more than that of a picture, so nothing a reviewer
uses is lost. game.shot does this to every shot it takes unless full=True (map_views.py's
pictures for the user). Also rewrites
.png to .jpg in any places.json and review_args.json in the folder. Runs on all cores; a picture
already converted is skipped, so it can be stopped and run again.

    python scripts/shrink_shots.py FOLDER [FOLDER ...]
"""
import glob, os, sys
from concurrent.futures import ProcessPoolExecutor
from PIL import Image

LONG = 1568       # Claude's image reader scales anything larger down to this
QUALITY = 85


def save_agent(img, path):
    """Save a PIL image as an agent-sized JPEG: RGB, long side at most LONG. Any extension on
    path is replaced with .jpg. Returns the path written."""
    path = os.path.splitext(path)[0] + ".jpg"
    img = img.convert("RGB")
    k = LONG / max(img.width, img.height)
    if k < 1:
        img = img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    img.save(path, "JPEG", quality=QUALITY)
    return path


def one(p):
    j = p[:-4] + ".jpg"
    size = os.path.getsize(p)
    im = Image.open(p).convert("RGB")
    k = LONG / max(im.width, im.height)
    if k < 1:
        im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
    im.save(j + ".tmp", "JPEG", quality=QUALITY)
    os.replace(j + ".tmp", j)
    os.remove(p)
    return size, os.path.getsize(j)


def shrink(folder):
    pngs = sorted(glob.glob(os.path.join(folder, "*.png")))
    before = after = 0
    with ProcessPoolExecutor(max(1, (os.cpu_count() or 4) - 2)) as ex:
        for k, (b, a) in enumerate(ex.map(one, pngs, chunksize=4), 1):
            before += b; after += a
            if k % 50 == 0 or k == len(pngs):
                print(f"  {folder}: {k}/{len(pngs)}", flush=True)
    for name in ("places.json", "review_args.json"):
        f = os.path.join(folder, name)
        if os.path.exists(f):
            s = open(f, encoding="utf-8").read()
            open(f, "w", encoding="utf-8").write(s.replace(".png", ".jpg"))
    print(f"{folder}: {len(pngs)} pictures, {before / 1e9:.2f} GB to {after / 1e9:.2f} GB")


if __name__ == "__main__":
    for f in sys.argv[1:]:
        shrink(f)
