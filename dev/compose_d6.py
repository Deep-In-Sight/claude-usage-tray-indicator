"""Crop the popup card out of the d6 previews (no top bar, so no account or
clock) and put the four states side by side: dev/out/d6-states.png.

States (see dev/fake_link.py): connected, pairing window open while connected,
connected with old firmware (no frame), away (asleep), unpaired."""
from PIL import Image

STATES = ["connected", "pairing", "oldfw", "away", "unpaired"]
BOX = (1550, 36, 1916, 460)   # x0, y0, x1, y1 of the popup card
tiles = [Image.open(f"dev/out/d6-{s}.png").convert("RGB").crop(BOX) for s in STATES]
for s, t in zip(STATES, tiles):
    t.save(f"dev/out/d6-{s}-crop.png")
w, h = tiles[0].size
sheet = Image.new("RGB", (w * len(tiles) + 12 * (len(tiles) - 1), h), (20, 20, 20))
for i, t in enumerate(tiles):
    sheet.paste(t, (i * (w + 12), 0))
sheet.save("dev/out/d6-states.png")
