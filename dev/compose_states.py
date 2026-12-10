"""Crop the Clawd block (bars + Clawd section, no account rows) out of the
full-screen previews and put the states side by side: dev/out/clawd-states.png."""
from PIL import Image
import sys

STATES = ["connected", "away", "unpaired"]
BOX = (1570, 88, 1908, 350)   # x0, y0, x1, y1 of the card region
tiles = [Image.open(f"dev/out/clawd-{s}.png").convert("RGB").crop(BOX) for s in STATES]
for s, t in zip(STATES, tiles):
    t.save(f"dev/out/clawd-{s}-crop.png")
w, h = tiles[0].size
sheet = Image.new("RGB", (w * len(tiles) + 12 * (len(tiles) - 1), h), (20, 20, 20))
for i, t in enumerate(tiles):
    sheet.paste(t, (i * (w + 12), 0))
sheet.save("dev/out/clawd-states.png")
