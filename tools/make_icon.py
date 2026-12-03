"""Génère assets/icon.png et assets/icon.ico (avion blanc sur fond bleu)."""
from pathlib import Path
from PIL import Image, ImageDraw

S = 1024
out = Path(__file__).resolve().parent.parent / "assets"
out.mkdir(exist_ok=True)

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
# fond : dégradé bleu nuit -> bleu ciel dans un carré arrondi
grad = Image.new("RGBA", (S, S))
gd = ImageDraw.Draw(grad)
for y in range(S):
    t = y / S
    c = (int(18 + 40 * t), int(52 + 90 * t), int(110 + 110 * t), 255)
    gd.line([(0, y), (S, y)], fill=c)
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([40, 40, S - 40, S - 40], radius=220, fill=255)
img.paste(grad, (0, 0), mask)

d = ImageDraw.Draw(img)
cx = S / 2
# avion vu de dessus, nez vers le haut
plane = [
    (cx, 170),                     # nez
    (cx + 42, 240), (cx + 42, 430),
    (cx + 330, 560), (cx + 330, 625),   # aile droite
    (cx + 42, 560), (cx + 42, 730),
    (cx + 140, 800), (cx + 140, 850),   # empennage droit
    (cx, 815),
    (cx - 140, 850), (cx - 140, 800),
    (cx - 42, 730), (cx - 42, 560),
    (cx - 330, 625), (cx - 330, 560),
    (cx - 42, 430), (cx - 42, 240),
]
d.polygon(plane, fill=(255, 255, 255, 255))
img.save(out / "icon.png")
img.resize((256, 256), Image.LANCZOS).save(
    out / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
)
print("ok", out)
