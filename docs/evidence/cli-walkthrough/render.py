"""Draw each walkthrough step as a PNG."""

import json
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

out = Path(sys.argv[1])
steps = json.loads((out / "steps.json").read_text())
font = ImageFont.truetype("/usr/share/fonts/redhat-vf/RedHatMono[wght].ttf", 15)
title_font = ImageFont.truetype("/usr/share/fonts/redhat-vf/RedHatMono[wght].ttf", 17)
for index, step in enumerate(steps, start=1):
    lines = []
    for raw in step["text"].rstrip("\n").split("\n"):
        lines += textwrap.wrap(
            raw, 118, subsequent_indent="  ", replace_whitespace=False, drop_whitespace=False
        ) or [""]
    width, line_h = 1120, 20
    height = 60 + line_h * len(lines) + 20
    img = Image.new("RGB", (width, height), (24, 26, 33))
    d = ImageDraw.Draw(img)
    d.text((20, 16), step["title"], font=title_font, fill=(120, 200, 255))
    for n, line in enumerate(lines):
        color = (230, 230, 230)
        if line.startswith("[host-"):
            color = (150, 230, 150)
        elif line.startswith("(exit"):
            color = (255, 200, 120) if step["exit"] else (150, 230, 150)
        d.text((20, 52 + n * line_h), line, font=font, fill=color)
    img.save(out / f"{index:02d}.png", optimize=True)
print(len(steps))
