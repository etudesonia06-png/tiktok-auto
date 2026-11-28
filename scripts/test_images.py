"""Essai rapide des descriptions d'images (mode développement) : génère quelques images et une planche."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image  # noqa: E402

from app import aistudio  # noqa: E402

VARIANTS = [
    "Anthropomorphic {fruit} character, 3D Pixar Disney animation style. The character's head IS a huge {fruit} "
    "fruit ({head}) with no human hair and no human skin on the head: big cartoon eyes, eyebrows, nose and mouth "
    "are part of the fruit surface. {body}. Facing the camera, mouth closed, chest-up portrait. Background: a "
    "sunny garden with flowers, blurred. Cinematic lighting, 8k.",
    "3D animated movie still, Pixar style: a {fruit}-headed {gender}. Her or his whole head is a realistic {fruit} "
    "({head}), the cartoon face (big eyes, small nose, lips) sits directly on the fruit skin, no hair. {body}. "
    "Looking at the camera, mouth closed, medium close-up. Blurred cozy kitchen background, warm light, 8k.",
]
FRUIT_NAMES = {"fraise": "strawberry", "pomme": "apple", "citron": "lemon", "orange": "orange"}

out = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/ap")
out.mkdir(parents=True, exist_ok=True)
files = []
for vi, tpl in enumerate(VARIANTS):
    for cid in ("fraise", "pomme"):
        f = aistudio.FRUITS[cid]
        p = tpl.format(fruit=FRUIT_NAMES[cid], head=f["head"], body=f["body"], gender=f["gender"])
        dest = out / f"v{vi}_{cid}.jpg"
        src = aistudio.fetch_image(p, aistudio.char_seed(cid), dest)
        print(f"variante {vi} {cid} : {src or 'ECHEC'}")
        if src:
            files.append(dest)
ims = [Image.open(f).convert("RGB").resize((270, 480)) for f in files]
sheet = Image.new("RGB", (270 * max(1, len(ims)), 480))
for i, im in enumerate(ims):
    sheet.paste(im, (i * 270, 0))
sheet.save(out / "s.jpg", quality=60)
