"""Crop the popup card out of the d7 previews and put the five "Clawd went
away" states side by side: dev/out/d7-states.png.

States (see dev/fake_link.py): asleep, standalone (on Wi-Fi), setup, restarting, out_of_reach."""
from PIL import Image

STATES = ["asleep", "standalone", "setup", "restarting", "out_of_reach"]
BOX = (1550, 36, 1916, 460)   # x0, y0, x1, y1 of the popup card
tiles = [Image.open(f"dev/out/d7-{s}.png").convert("RGB").crop(BOX) for s in STATES]
for s, t in zip(STATES, tiles):
    t.save(f"dev/out/d7-{s}-crop.png")
w, h = tiles[0].size
sheet = Image.new("RGB", (w * len(tiles) + 12 * (len(tiles) - 1), h), (20, 20, 20))
for i, t in enumerate(tiles):
    sheet.paste(t, (i * (w + 12), 0))
sheet.save("dev/out/d7-states.png")
