#!/usr/bin/env python3
"""Make the dashboard's studio art from Mr. McDonald's "SH Studio" design picture (2688x1152).

  python3 make-studio-art.py "stratus house studio design.png" ../static

Writes two files:
  studio-floor.jpg  the whole office floor. The sample status marks painted into the design
                    are painted out, because the dashboard draws the live ones on top.
  studio-crew.jpg   one sheet with a scene banner and a face for each of the 10 employees,
                    cut from the same floor, for the panel that opens on click.

static/index.html relies on these numbers: BADGES are the status-mark centres in its SPOTS, and
ORDER plus the cell sizes are what its CREW list and crewBg() read the crew sheet with.
Needs Pillow and numpy. Only run when the design picture changes.
"""
import os
import sys

import numpy as np
from PIL import Image, ImageFilter

W, H = 2688, 1152
ORDER = ["inbox", "clipper", "captions", "desk", "courier", "analyst", "scout", "ugc", "sales", "manager"]
# centre of each painted-in status mark
BADGES = {"inbox": (502.9, 347.1), "clipper": (947.6, 355.0), "captions": (1391.3, 347.0), "desk": (1841.8, 347.1),
          "manager": (2485.8, 284.1), "courier": (250.5, 781.5), "analyst": (559.7, 772.3), "scout": (922.0, 772.4),
          "ugc": (1537.3, 781.6), "sales": (1930.3, 772.3)}
BADGE_R = 23
VERTICAL_FILL = {"scout"}          # sits on a window frame edge: fill it top-to-bottom
# scene banner: the part of the floor that shows this employee at work, no neighbours
SCENES = {"inbox": (205, 290, 730, 510), "clipper": (590, 290, 1150, 510), "captions": (1045, 290, 1590, 510),
          "desk": (1490, 290, 2040, 510), "manager": (2110, 222, 2680, 450), "courier": (60, 768, 490, 988),
          "analyst": (495, 728, 930, 948), "scout": (880, 768, 1245, 988), "ugc": (1290, 740, 1760, 960),
          "sales": (1785, 740, 2250, 960)}
# face: centre x, centre y, half size
FACES = {"inbox": (428, 372, 62), "clipper": (862, 380, 66), "captions": (1308, 378, 62), "desk": (1752, 372, 62),
         "manager": (2404, 318, 56), "courier": (190, 836, 68), "analyst": (630, 852, 62), "scout": (1003, 845, 64),
         "ugc": (1462, 852, 66), "sales": (1900, 850, 62)}
CELL_W, CELL_H, FACE = 660, 220, 140      # sheet: 2 x 5 scenes, then 2 x 5 faces
SHEET_W, SHEET_H = CELL_W * 2 + FACE * 2, CELL_H * 5


def paint_out_badges(a):
    for name, (cx, cy) in BADGES.items():
        r = BADGE_R
        x0, y0, n = int(cx) - r - 3, int(cy) - r - 3, 2 * r + 7
        yy, xx = np.mgrid[0:n, 0:n]
        mask = (xx + x0 - cx) ** 2 + (yy + y0 - cy) ** 2 <= r * r
        patch = a[y0:y0 + n, x0:x0 + n].copy()
        if name in VERTICAL_FILL:
            for x in range(n):
                ys = np.nonzero(mask[:, x])[0]
                if len(ys) == 0:
                    continue
                t, b = ys.min() - 1, ys.max() + 1
                top, bot = patch[t, x].copy(), patch[b, x].copy()
                for y in ys:
                    k = (y - t) / float(b - t)
                    patch[y, x] = top * (1 - k) + bot * k
        else:
            patch[mask] = patch[~mask].mean(axis=0)
            for _ in range(600):    # every hidden pixel becomes the average of its neighbours
                avg = (np.roll(patch, 1, 0) + np.roll(patch, -1, 0) + np.roll(patch, 1, 1) + np.roll(patch, -1, 1)) / 4.0
                patch[mask] = avg[mask]
        a[y0:y0 + n, x0:x0 + n] = patch
    return a


def scene_cell(floor, box, hide=None):
    """A 3:1 banner: the employee sharp in the middle, a soft dark copy of the same scene behind."""
    crop = floor.crop(box)
    if hide:        # cover a floor label that falls inside this crop with plain wall from beside it
        (dx0, dy0, dx1, dy1), (sx0, sy0) = hide
        patch = floor.crop((sx0, sy0, sx0 + dx1 - dx0, sy0 + dy1 - dy0))
        soft = Image.new("L", patch.size, 0)
        soft.paste(255, (6, 6, patch.size[0] - 6, patch.size[1] - 6))
        crop.paste(patch, (dx0 - box[0], dy0 - box[1]), soft.filter(ImageFilter.GaussianBlur(4)))
    w = round(crop.size[0] * CELL_H / crop.size[1])
    crop = crop.resize((w, CELL_H), Image.LANCZOS)
    back = crop.resize((CELL_W, CELL_H), Image.BILINEAR).filter(ImageFilter.GaussianBlur(22))
    back = Image.eval(back, lambda v: int(v * 0.42))
    edge = Image.new("L", (w, CELL_H), 0)
    fade = 46
    ramp = np.clip(np.minimum(np.arange(w), np.arange(w)[::-1]) / float(fade), 0, 1) * 255
    edge.putdata(list(np.tile(ramp.astype(np.uint8), CELL_H)))
    if w >= CELL_W:
        return crop.crop(((w - CELL_W) // 2, 0, (w - CELL_W) // 2 + CELL_W, CELL_H))
    back.paste(crop, ((CELL_W - w) // 2, 0), edge)
    return back


def main(src, out_dir):
    im = Image.open(src).convert("RGB")
    if im.size != (W, H):
        sys.exit("Expected a {}x{} picture, got {}x{}".format(W, H, *im.size))
    floor = Image.fromarray(np.clip(paint_out_badges(np.asarray(im).astype(np.float32)), 0, 255).astype(np.uint8))
    floor.save(os.path.join(out_dir, "studio-floor.jpg"), quality=90, subsampling=0, optimize=True)
    sheet = Image.new("RGB", (SHEET_W, SHEET_H), (4, 10, 36))
    # the "Clip Line" floor label sits inside the Inbox Clerk's banner: cover it with the wall next to it
    hide = {"inbox": ((140, 294, 290, 354), (545, 294))}
    for i, k in enumerate(ORDER):
        sheet.paste(scene_cell(floor, SCENES[k], hide.get(k)), ((i % 2) * CELL_W, (i // 2) * CELL_H))
        cx, cy, r = FACES[k]
        face = floor.crop((cx - r, cy - r, cx + r, cy + r)).resize((FACE, FACE), Image.LANCZOS)
        sheet.paste(face, (CELL_W * 2 + (i % 2) * FACE, (i // 2) * FACE))
    sheet.save(os.path.join(out_dir, "studio-crew.jpg"), quality=90, subsampling=0, optimize=True)
    print("wrote studio-floor.jpg and studio-crew.jpg ({}x{}) in {}".format(SHEET_W, SHEET_H, out_dir))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
