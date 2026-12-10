"""Crop the popup card out of the d7 previews and put the states side by side:
dev/out/d7-states.png (why Clawd went away) and dev/out/d7-pairing.png (round 2:
not paired, first pairing, pairing window while connected, connecting).
States are served by dev/fake_link.py."""
from PIL import Image

BOX = (1550, 36, 1916, 460)   # x0, y0, x1, y1 of the popup card


def sheet(states, out):
    tiles = [Image.open(f"dev/out/d7-{s}.png").convert("RGB").crop(BOX) for s in states]
    for s, t in zip(states, tiles):
        t.save(f"dev/out/d7-{s}-crop.png")
    w, h = tiles[0].size
    img = Image.new("RGB", (w * len(tiles) + 12 * (len(tiles) - 1), h), (20, 20, 20))
    for i, t in enumerate(tiles):
        img.paste(t, (i * (w + 12), 0))
    img.save(out)


sheet(["asleep", "standalone", "setup", "restarting", "out_of_reach"], "dev/out/d7-states.png")
sheet(["unpaired", "pairing_first", "pairing", "connecting"], "dev/out/d7-pairing.png")
