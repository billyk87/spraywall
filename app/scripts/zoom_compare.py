"""zoom comparison: the same region of the photo and of the vector wall, side by side.

This is the check that matters for hold fidelity — at full-wall scale every
shape looks fine; at 2x the bad rectangles and misplaced bolts are obvious.

    /workspace/.venv/bin/python3 scripts/zoom_compare.py x0 y0 x1 y1 [out.png]

Coordinates are in rectified wall space (1584x2000).
"""
import subprocess
import sys
from pathlib import Path

SITE = Path("/data/home/Homelab/projects/spraywall-dev")
SVG = SITE / "wall.svg"
PHOTO = SITE / "rectified.jpg"
RENDER = Path("/tmp/_wall_render.png")


def ensure_render(width=1584):
    PY = "/workspace/.venv/bin/python3"
    cmd = [PY, "-c",
           "import cairosvg;"
           f"cairosvg.svg2png(url={str(SVG)!r}, write_to={str(RENDER)!r},"
           f" output_width={width})"]
    env = {"PYTHONPATH": "/tmp/svgrender", "PATH": "/usr/bin:/bin"}
    subprocess.run(cmd, check=True, env=env)


def main():
    from PIL import Image, ImageDraw

    args = [int(a) for a in sys.argv[1:5]]
    x0, y0, x1, y1 = args
    out = sys.argv[5] if len(sys.argv) > 5 else "/tmp/zoom_compare.png"
    ensure_render()
    photo = Image.open(PHOTO).convert("RGB")
    vector = Image.open(RENDER).convert("RGB").resize(photo.size, Image.LANCZOS)

    w, h = x1 - x0, y1 - y0
    scale = max(2, int(1400 / max(w, 1)))
    a = photo.crop((x0, y0, x1, y1)).resize((w * scale, h * scale), Image.LANCZOS)
    b = vector.crop((x0, y0, x1, y1)).resize((w * scale, h * scale), Image.LANCZOS)

    gap = 12
    comp = Image.new("RGB", (a.width * 2 + gap, a.height), (10, 12, 16))
    comp.paste(a, (0, 0))
    comp.paste(b, (a.width + gap, 0))
    d = ImageDraw.Draw(comp)
    d.text((6, 4), "photo", fill=(255, 255, 255))
    d.text((a.width + gap + 6, 4), "vector", fill=(255, 255, 255))
    comp.save(out)
    print(f"{comp.size} -> {out}   region {x0},{y0} {x1},{y1} at {scale}x")


if __name__ == "__main__":
    main()
