"""Moteur « IA » : personnages-fruits façon film d'animation (style des vidéos virales de référence).

1. Distribution : personnages récurrents (apparence fixe décrite en détail + voix française attitrée).
2. Images : une image par réplique, générée gratuitement (Pollinations / Flux, sans clé) en 1080x1920 :
   l'orateur au premier plan, face caméra, l'interlocuteur en arrière-plan flou, décor détaillé.
3. Animation (facerig) : synchro labiale sur la voix, clignements, sourcils, hochements, mouvements de caméra,
   30 images/s en Full HD. Aucune carte graphique nécessaire.
"""
import math
import os
import random
import subprocess
import time
import urllib.parse
from pathlib import Path

import numpy as np
import requests

from . import config

FPS = int(os.getenv("AI_FPS", "30"))
W, H = config.WIDTH, config.HEIGHT

STYLE = ("Cinematic still frame from a modern Pixar Disney 3D animated feature film, vertical 9:16 composition. ")
STYLE_END = (" Highly detailed realistic textures, subsurface skin, soft warm cinematic lighting with rim light, "
             "shallow depth of field, vibrant colors, 8k octane render. No text, no letters, no watermark, no logo.")

# personnages récurrents : apparence (anglais, pour l'IA d'image) + voix Edge (voix, débit, hauteur)
FRUITS = {
    "fraise": {"name": "Fraisette", "gender": "f",
               "look": "an elegant woman in her thirties whose head is a big glossy ripe strawberry with tiny golden "
                       "seeds and a crown of fresh green leaves on top, big expressive brown eyes with long eyelashes, "
                       "human nose and full lips, wearing a brown knitted cardigan over a cream floral dress",
               "short": "a strawberry-headed woman in a brown cardigan",
               "voice": "fr-FR-VivienneMultilingualNeural", "rate": "+4%", "pitch": "+0Hz"},
    "pomme": {"name": "Pommeau", "gender": "m",
              "look": "a man in his forties whose head is a big shiny red apple with a short stem and one green leaf "
                      "on top, warm dark eyes, thick eyebrows, a neat short black beard, wearing a navy blue shirt "
                      "with rolled sleeves and beige chino trousers",
              "short": "an apple-headed bearded man in a navy shirt",
              "voice": "fr-FR-HenriNeural", "rate": "+2%", "pitch": "-4Hz"},
    "citron": {"name": "Citronnelle", "gender": "f",
               "look": "a young woman in her twenties whose head is a bright yellow lemon with a small green leaf on "
                       "top, big green eyes with eyelashes, confident sassy smile, wearing a pink short-sleeved dress "
                       "and small gold earrings",
               "short": "a lemon-headed young woman in a pink dress",
               "voice": "fr-FR-DeniseNeural", "rate": "+10%", "pitch": "+4Hz"},
    "banane": {"name": "Bananou", "gender": "m",
               "look": "a goofy young man in his twenties whose head is a ripe yellow banana with a brown tip, big "
                       "cheerful eyes, wide grin, wearing a backwards red cap and a red and white football jersey",
               "short": "a banana-headed young man in a red football jersey",
               "voice": "fr-FR-RemyMultilingualNeural", "rate": "+10%", "pitch": "+3Hz"},
    "orange": {"name": "Mamie Orange", "gender": "f",
               "look": "a sweet grandmother whose head is a round orange with dimpled peel texture and a little leaf "
                       "on top, kind eyes behind round golden glasses, wearing a lavender knitted shawl and a pearl "
                       "necklace",
               "short": "an orange-headed grandmother with glasses",
               "voice": "fr-FR-DeniseNeural", "rate": "-8%", "pitch": "-7Hz"},
    "avocat": {"name": "Avocado", "gender": "m",
               "look": "a laid-back young man whose head is a green avocado with a dark bumpy skin, calm hazel eyes, "
                       "small smirk, wearing a grey hoodie and white earphones around his neck",
               "short": "an avocado-headed young man in a grey hoodie",
               "voice": "fr-FR-RemyMultilingualNeural", "rate": "-2%", "pitch": "-5Hz"},
    "ananas": {"name": "Ananas", "gender": "m",
               "look": "a loud funny man whose head is a golden pineapple with a tall spiky green crown, big eyes, huge "
                       "smile, wearing sunglasses pushed up on his head and a green and white football supporter "
                       "scarf over a white t-shirt",
               "short": "a pineapple-headed man with a football scarf",
               "voice": "fr-FR-HenriNeural", "rate": "+8%", "pitch": "-9Hz"},
    "cerise": {"name": "Cerisette", "gender": "f",
               "look": "a mischievous little girl about eight years old whose head is a shiny dark red cherry with a "
                       "green stem and leaf, huge curious eyes, freckles, wearing yellow overalls",
               "short": "a cherry-headed little girl in yellow overalls",
               "voice": "fr-FR-EloiseNeural", "rate": "+6%", "pitch": "+2Hz"},
}
DEFAULT = {"football": ["ananas", "banane", "citron"], "series": ["fraise", "pomme", "citron"],
           "trend": ["fraise", "pomme", "citron"]}
SETTINGS = {
    "stadium": "the stands of a packed football stadium at night, floodlights, blurred cheering crowd",
    "apartment": "a cozy modern Paris apartment living room in the evening, warm lamps, plants, big window",
    "street": "a charming Paris street at golden hour, cafe terraces, Haussmann buildings",
    "garden": "the sunny garden of a modern house with green lawn, flower bushes and a terrace",
    "kitchen": "a bright family kitchen with wooden table, fruit bowl and morning sunlight",
}
EMO_DESC = {"joie": "smiling happily", "rire": "laughing with joy", "colere": "frowning angrily, annoyed",
            "surprise": "eyebrows raised in shock, wide eyes", "triste": "sad eyes, disappointed",
            "malice": "mischievous smirk, one eyebrow raised", "gene": "awkward embarrassed look",
            "fier": "proud confident look, chin up", "neutre": "calm neutral expression"}
GEST_DESC = {"explique": "explaining with one hand open", "pointe": "pointing a finger",
             "bras_leves": "arms raised in celebration", "haussement": "shrugging with palms up",
             "facepalm": "hand on forehead in disbelief", "croise": "arms crossed",
             "poing": "fist pumped", "repos": "arms relaxed"}
# prosodie : (débit en %, hauteur en Hz) ajoutés selon l'émotion de la réplique
PROSODY = {"colere": (8, 2), "surprise": (6, 7), "triste": (-10, -4), "joie": (5, 4), "rire": (8, 6),
           "malice": (-3, 0), "gene": (-6, -2), "fier": (0, -2), "neutre": (0, 0)}


def _num(s: str) -> int:
    try:
        return int(str(s).replace("%", "").replace("Hz", ""))
    except ValueError:
        return 0


def prepare_cast(script: dict) -> list[dict]:
    """Choisit les personnages et règle la voix de chaque réplique (voix attitrée + émotion)."""
    mode = script.get("mode", "trend")
    ids = []
    for c in script.get("cast", []):
        cid = str(c.get("id", "")).lower()
        if cid in FRUITS and cid not in ids:
            ids.append(cid)
    for sc in script["scenes"]:
        sp = str(sc.get("speaker", "")).lower()
        if sp in FRUITS and sp not in ids:
            ids.append(sp)
    if not ids:
        ids = DEFAULT.get(mode, DEFAULT["trend"])
    ids = ids[:4]
    cast = [dict(FRUITS[i], id=i) for i in ids]
    for i, sc in enumerate(script["scenes"]):
        sp = str(sc.get("speaker", "")).lower()
        if sp not in ids:
            sp = ids[i % len(ids)]
        sc["speaker"] = sp
        f = FRUITS[sp]
        dr, dp = PROSODY.get(sc.get("emotion", "neutre"), (0, 0))
        sc["voice"] = f["voice"]
        sc["rate"] = f"{_num(f['rate']) + dr:+d}%"
        sc["pitch"] = f"{_num(f['pitch']) + dp:+d}Hz"
    return cast


def setting_prompt(script: dict) -> str:
    sp = str(script.get("setting_prompt") or "").strip()
    return sp if len(sp) > 15 else SETTINGS.get(script.get("setting"), SETTINGS["garden"])


def scene_prompt(script: dict, sc: dict, i: int, n: int) -> str:
    sp = FRUITS[sc["speaker"]]
    others = [c for c in script.get("_cast_ids", []) if c != sc["speaker"]]
    lis = FRUITS[sc.get("listener") or (others[0] if others else sc["speaker"])]
    shot = "close-up portrait from the chest up" if (i == 0 or i % 3 == 1) else "medium shot from the waist up"
    p = (STYLE + f"In the foreground, {sp['look']}, {EMO_DESC.get(sc.get('emotion'), '')}, "
         f"{GEST_DESC.get(sc.get('gesture'), '')}, facing the camera with mouth closed, {shot}, "
         "the face large and sharp in the upper middle of the frame. ")
    if lis is not sp:
        p += f"Behind, slightly out of focus: {lis['short']}, {EMO_DESC.get(sc.get('reaction'), '')}. "
    p += f"Setting: {setting_prompt(script)}." + STYLE_END
    return p


# ---------------------------------------------------------------- génération d'images (gratuite)
def _pollinations(prompt: str, seed: int, dest: Path) -> bool:
    q = urllib.parse.quote(prompt[:1800], safe="")
    urls = [f"https://image.pollinations.ai/prompt/{q}?width={W}&height={H}&seed={seed}&model=flux"
            f"&nologo=true&private=true&enhance=false&safe=true"]
    for attempt in range(5):
        for url in urls:
            try:
                r = requests.get(url, timeout=240)
                ct = r.headers.get("content-type", "")
                if r.status_code == 200 and ct.startswith("image") and len(r.content) > 30000:
                    dest.write_bytes(r.content)
                    return True
                msg = r.text[:160] if not ct.startswith("image") else f"{len(r.content)} octets"
                print(f"   [image] essai {attempt + 1} : HTTP {r.status_code} {msg}")
            except Exception as e:
                print(f"   [image] essai {attempt + 1} : {str(e)[:160]}")
        time.sleep(20 + 20 * attempt)
    return False


def generate_images(script: dict, scenes: list[dict], work: Path) -> list[Path | None]:
    import cv2
    from . import facerig
    out = []
    base = random.Random(script.get("title", "")).randint(1, 10 ** 6)
    script["_cast_ids"] = list(dict.fromkeys(sc["speaker"] for sc in scenes))
    for i, sc in enumerate(scenes):
        dest = work / f"ai_{i:02d}.jpg"
        ok, faces = False, 0
        for k in range(3):
            prompt = scene_prompt(script, sc, i, len(scenes))
            if not _pollinations(prompt, base + i * 7 + k * 1000, dest):
                break
            img = cv2.imread(str(dest))
            if img is None:
                continue
            if img.shape[1] != W or img.shape[0] != H:
                img = _cover(img)
                cv2.imwrite(str(dest), img, [cv2.IMWRITE_JPEG_QUALITY, 96])
            faces = len(facerig.detect(img))
            ok = True
            if faces:
                break
            print(f"   [image] scène {i + 1} : aucun visage détecté, nouvel essai")
        print(f"   image {i + 1}/{len(scenes)} : {'OK' if ok else 'ÉCHEC'}, {faces} visage(s)")
        out.append(dest if ok else None)
        time.sleep(3)
    return out


def _cover(img):
    import cv2
    h, w = img.shape[:2]
    s = max(W / w, H / h)
    img = cv2.resize(img, (math.ceil(w * s), math.ceil(h * s)), interpolation=cv2.INTER_LANCZOS4)
    y, x = (img.shape[0] - H) // 2, (img.shape[1] - W) // 2
    return img[y:y + H, x:x + W]


# ---------------------------------------------------------------- animation
VIS = {"X": (0.0, 0.0, 0.0), "A": (0.0, 0.0, 0.1), "B": (0.2, 0.25, 0.0), "C": (0.45, 0.35, 0.0),
       "D": (0.85, 0.15, 0.0), "E": (0.5, 0.0, 0.5), "F": (0.28, 0.0, 0.95), "G": (0.12, 0.15, 0.0),
       "H": (0.4, 0.1, 0.0)}
EMO_FACE = {"joie": (0.8, 0.3), "rire": (1.0, 0.5), "colere": (-0.2, -0.3), "surprise": (0.0, 1.0),
            "triste": (-0.3, 0.2), "malice": (0.6, 0.2), "gene": (0.1, 0.4), "fier": (0.5, 0.0), "neutre": (0.1, 0.0)}


def render(script: dict, scenes: list[dict], cast: list[dict], work: Path, images: list[Path | None]) -> Path:
    """Anime chaque image (visage + caméra) et produit la piste vidéo muette 1080x1920 à 30 i/s."""
    import cv2
    from . import facerig, lipsync
    from .animation3d import envelope
    out = work / "video_noaudio.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "16",
                           "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    rnd = random.Random(7)
    emph_frames = 0
    for i, sc in enumerate(scenes):
        n = int(round(sc["duration"] * FPS))
        path = images[i] if i < len(images) else None
        if path is None:  # secours : image de la scène précédente ou fond uni
            prev = [p for p in images[:i] if p]
            path = prev[-1] if prev else None
        if path is None:
            src = np.full((H, W, 3), 30, np.uint8)
        else:
            src = cv2.imread(str(path))
        faces = facerig.detect(src) if path else []
        rig = [facerig.Face(src, f) for f in faces[:2]]
        if len(rig) == 2 and rig[1].eye_d < 0.35 * rig[0].eye_d:
            rig = rig[:1]
        vis = lipsync.visemes(sc["audio"], n, FPS, sc.get("narration", ""))
        env = envelope(sc["audio"], n, FPS)
        smile0, brow0 = EMO_FACE.get(sc.get("emotion", "neutre"), (0.1, 0.0))
        # caméra : poussée lente vers le visage (accroche plus rapide), ou léger travelling
        fc = rig[0].lm.mean(axis=0) if rig else np.array([W / 2, H * 0.4])
        z0, z1 = (1.0, 1.12) if i == 0 else ((1.02, 1.08) if i % 2 else (1.08, 1.03))
        if i == len(scenes) - 1:
            z0, z1 = 1.06, 1.0
        st = {"open": 0.0, "wide": 0.0, "round": 0.0}
        blink_at = [rnd.randint(int(FPS * 0.6), int(FPS * 2.5))]
        while blink_at[-1] < n:
            blink_at.append(blink_at[-1] + rnd.randint(int(FPS * 2.2), int(FPS * 4.5)))
        lis_blinks = [b + rnd.randint(8, 30) for b in blink_at]
        punch = 6 if sc.get("onscreen") else 0
        for f in range(n):
            t = f / FPS
            o, wd, rd = VIS.get(vis[f] if f < len(vis) else "X", (0, 0, 0))
            amp = env[f] if f < len(env) else 0.0
            if vis[f:f + 1] not in ("A", "X", ""):  # l'ouverture suit aussi l'intensité de la voix
                o = max(o, min(0.9, 0.75 * amp))
            for k, v in (("open", o), ("wide", wd), ("round", rd)):
                st[k] += (v - st[k]) * 0.55
            frame = src.copy()
            if rig:
                b = _blink(f, blink_at)
                talk = {"open": st["open"], "wide": st["wide"], "round": st["round"],
                        "smile": max(-0.3, smile0) * 0.8, "brow": max(0.0, brow0 * 0.6 + 0.5 * amp * (f < FPS)),
                        "blink": b, "nod": 2.2 * amp + 0.6 * math.sin(t * 5.1),
                        "tilt": 1.6 * math.sin(t * 0.9 + i) + 0.8 * math.sin(t * 2.3)}
                rig[0].apply(frame, src, talk)
                if len(rig) > 1:
                    rig[1].apply(frame, src, {"blink": _blink(f, lis_blinks), "tilt": 1.2 * math.sin(t * 0.7 + 2),
                                              "nod": 0.6 * math.sin(t * 1.3), "smile": 0.0})
            u = f / max(1, n - 1)
            u = u * u * (3 - 2 * u)
            z = z0 + (z1 - z0) * u
            if punch and f < punch:
                z *= 1.0 + 0.05 * (1 - f / punch)
            frame = _camera(frame, z, fc, t)
            ff.stdin.write(frame.tobytes())
            emph_frames += 1
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError("encodage de la vidéo IA échoué")
    return out


def _blink(f, starts, length=5):
    for s in starts:
        if s <= f < s + length:
            return math.sin((f - s + 0.5) / length * math.pi)
    return 0.0


def _camera(frame, z, focus, t):
    """Recadrage (zoom vers le visage) + très léger flottement de caméra à l'épaule."""
    import cv2
    cw, ch = W / z, H / z
    cx = np.clip(W / 2 + (focus[0] - W / 2) * 0.6 + 3 * math.sin(t * 0.8), cw / 2, W - cw / 2)
    cy = np.clip(H / 2 + (focus[1] - H / 2) * 0.5 + 3 * math.sin(t * 0.6 + 1), ch / 2, H - ch / 2)
    M = np.array([[z, 0, W / 2 - z * cx], [0, z, H / 2 - z * cy]], dtype=np.float32)
    return cv2.warpAffine(frame, M, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)
