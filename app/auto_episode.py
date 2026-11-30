"""Dessin animé quotidien 100 % automatique (outils gratuits).

1. sujet : tendances Google + actualité Google News (trends.py), choix et scénario par Gemini (offre gratuite) ;
2. images style film d'animation 3D : Pollinations (gratuit, clé facultative POLLINATIONS_API_KEY) ;
3. repérage automatique des visages (bouche, yeux, tête) : OpenCV YuNet, sinon Gemini vision ;
4. vrais plans animés (corps, bras, jambes, caméra) : Wan 2.2 image-vers-vidéo sur Hugging Face ZeroGPU
   (gratuit, environ 3 plans par jour avec un compte gratuit, secret HF_TOKEN) ;
5. plans dialogués : bouche calée sur la voix, têtes, yeux, gestes, caméra (pays.py) ;
6. montage 20-30 s, voix Edge par personnage, sous-titres, bruitages, envoi Telegram.

Chaque étape a un secours : si l'IA vidéo n'est pas disponible, le plan est animé en 2,5D.
Un rapport (sans aucune clé) est écrit dans report.json pour suivre ce qui a marché.
"""
import base64
import json
import os
import random
import re
import time
import urllib.parse
from pathlib import Path

import numpy as np
import requests
from PIL import Image

from . import config

REPORT: dict = {"etapes": []}


def log(step, ok, info=""):
    info = re.sub(r"(key|token)=[^&\s]+", r"\1=***", str(info))[:400]
    REPORT["etapes"].append({"etape": step, "ok": bool(ok), "info": info})
    print(f"[auto] {step} : {'OK' if ok else 'ÉCHEC'} {info}")


# --------------------------------------------------------------------------- voix
VOICES = {
    "homme": [("fr-FR-HenriNeural", "+6%", "+0Hz"), ("fr-FR-RemyMultilingualNeural", "+4%", "-2Hz"),
              ("fr-CA-AntoineNeural", "+4%", "+0Hz"), ("fr-BE-GerardNeural", "+5%", "+0Hz"),
              ("fr-CH-FabriceNeural", "+5%", "+0Hz"), ("fr-CA-JeanNeural", "+3%", "+0Hz")],
    "femme": [("fr-FR-DeniseNeural", "+5%", "+0Hz"), ("fr-FR-VivienneMultilingualNeural", "+4%", "+0Hz"),
              ("fr-FR-EloiseNeural", "+3%", "+0Hz"), ("fr-CA-SylvieNeural", "+4%", "+0Hz"),
              ("fr-BE-CharlineNeural", "+4%", "+0Hz")],
    "enfant": [("fr-FR-EloiseNeural", "+8%", "+25Hz"), ("fr-FR-DeniseNeural", "+10%", "+30Hz")],
    "vieux": [("fr-FR-HenriNeural", "-4%", "-12Hz"), ("fr-CA-AntoineNeural", "-5%", "-10Hz")],
}

# --------------------------------------------------------------------------- scénario
PROMPT = """Tu es le meilleur scénariste de sketchs TikTok francophones en dessin animé 3D (style film Pixar).
Compte : {account}. Public : France, 16-35 ans, fan d'humour football, de rivalités amicales entre pays
(France, Algérie, Maroc, Tunisie, Sénégal…) et de sujets du moment.

Choisis LE sujet du jour au plus fort potentiel de vues parmi les tendances ci-dessous (ou une situation
universelle drôle si rien ne s'y prête) et écris un sketch ORIGINAL de 20 à 30 secondes.
Règles :
- 2 personnages principaux (personnages fictifs : pays personnifiés, supporters, mascottes, famille…), jamais de vraie
  personne imitée, aucun logo officiel, aucune marque, rien de choquant, politique ou méchant : humour fraternel.
- Scène 1 = accroche visuelle et sonore immédiate (action spectaculaire ou phrase choc dès la 1re seconde).
- 6 à 8 scènes très courtes qui s'enchaînent vite, une réaction drôle toutes les 3-4 secondes.
- Répliques en français parlé naturel, 3 à 12 mots chacune, 45 à 70 mots au total.
- Dernière scène = chute vraiment drôle et inattendue (retournement), puis rien d'autre.
- Exactement 2 scènes "action" (la 1re et la dernière de préférence) : mouvement fort du corps entier
  (sauter, tomber, danser, courir, se cacher, s'évanouir, célébrer…). Les autres sont "talk".
- "motion" : description EN ANGLAIS, simple et physique, du mouvement des 2 personnages pendant ~4 s
  (ex: "the man on the left jumps with joy raising both arms, the man on the right facepalms, camera slowly pushes in").
- "look" : description visuelle EN ANGLAIS précise et constante (âge, cheveux, tenue aux couleurs, accessoires).
- "setting" : décor EN ANGLAIS (lieu, lumière, ambiance), sans texte ni écriture.
Sujets déjà traités récemment (à éviter) : {recent}
Ce qui marche le mieux sur le compte : {insights}
Tendances et actualités du jour :
{cands}

Réponds UNIQUEMENT avec ce JSON :
{{
 "topic": "sujet choisi", "why": "pourquoi ce sujet peut faire beaucoup de vues (1 phrase)",
 "title": "titre court (max 6 mots)",
 "hook": "texte choc affiché pendant la 1re seconde (max 5 mots, MAJUSCULES)",
 "characters": [
   {{"id": "a", "name": "NOM COURT", "voice": "homme|femme|enfant|vieux", "color": "#hex", "look": "..."}},
   {{"id": "b", "name": "NOM COURT", "voice": "homme|femme|enfant|vieux", "color": "#hex", "look": "..."}}
 ],
 "setting": "décor principal",
 "setting_end": "décor de la chute (peut être identique)",
 "scenes": [
   {{"type": "action|talk", "where": "main|end", "speaker": "a|b", "line": "réplique", "motion": "...",
     "onscreen": "1 à 4 mots en gros (optionnel)", "reaction": "aucune|rire|choc|tremble"}}
 ],
 "description": "description TikTok avec une question qui fait commenter + 1 ou 2 émojis",
 "hashtags": ["#pourtoi", "4 autres hashtags français pertinents"],
 "best_time": "19:30"
}}"""


def _gemini(parts, temperature=0.95):
    last = None
    for model in config.GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(2):
            try:
                r = requests.post(url, params={"key": config.GEMINI_API_KEY}, timeout=120, json={
                    "contents": [{"parts": parts}],
                    "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}})
                if r.status_code != 200:
                    raise RuntimeError(f"HTTP {r.status_code} {r.text[:200]}")
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(re.sub(r"^```(json)?|```$", "", txt.strip(), flags=re.M))
            except Exception as e:
                last = f"{model}: {e}"
                time.sleep(3)
    raise RuntimeError(last)


def demo_script():
    return {
        "topic": "Le tirage de la Coupe", "why": "démo hors ligne", "title": "Le tirage de la Coupe",
        "hook": "IL A TIRÉ QUI ?!",
        "characters": [
            {"id": "a", "name": "MOMO", "voice": "homme", "color": "#1fa34a",
             "look": "chubby cheerful young man with curly black hair, green football scarf, white and green jersey"},
            {"id": "b", "name": "GÉGÉ", "voice": "vieux", "color": "#2d5feb",
             "look": "old grumpy man with grey moustache, blue beret, blue tracksuit"}],
        "setting": "cozy living room with a big TV showing a football draw, evening lamp light",
        "setting_end": "cozy living room with a big TV, evening lamp light",
        "scenes": [
            {"type": "action", "where": "main", "speaker": "a", "line": "Non non non… pas EUX !",
             "motion": "the young man on the left jumps off the sofa grabbing his head in shock, the old man on the right spills his popcorn, camera shakes",
             "reaction": "choc"},
            {"type": "talk", "where": "main", "speaker": "b", "line": "Calme-toi, c'est juste un tirage au sort.", "reaction": "aucune"},
            {"type": "talk", "where": "main", "speaker": "a", "line": "Juste un tirage ? On joue contre les champions !", "onscreen": "LES CHAMPIONS 😱"},
            {"type": "talk", "where": "main", "speaker": "b", "line": "Et alors ? Moi j'ai déjà battu ces champions.", "reaction": "aucune"},
            {"type": "talk", "where": "main", "speaker": "a", "line": "Toi ? Quand ça ?!", "reaction": "choc"},
            {"type": "action", "where": "end", "speaker": "b", "line": "À la console. En mode facile.",
             "motion": "the old man on the right proudly shows a video game controller and dances, the young man on the left falls back on the sofa laughing, camera pulls back",
             "onscreen": "EN MODE FACILE 🎮", "reaction": "rire"}],
        "description": "Il a vraiment battu les champions 😂 Et toi, ton équipe a tiré qui ? 👇",
        "hashtags": ["#pourtoi", "#football", "#humour", "#coupedefrance", "#dessinanime"],
        "best_time": "19:30"}


def write_script(cands, history, insights) -> dict:
    if config.OFFLINE or not config.GEMINI_API_KEY:
        log("scénario", False, "Gemini non configuré : scénario de démonstration")
        return demo_script()
    recent = ", ".join(h.get("topic", "") for h in history[-14:]) or "aucun"
    lines = "\n".join(f"- {c['topic']} ({c.get('traffic', '')})" for c in cands[:45])
    prompt = PROMPT.format(account=config.ACCOUNT, recent=recent, insights=insights or "accroche dès la 1re seconde",
                           cands=lines)
    for attempt in range(3):
        try:
            s = _gemini([{"text": prompt}])
            s = validate(s)
            log("scénario", True, f"{s['title']} — {s.get('why', '')}")
            return s
        except Exception as e:
            log("scénario", False, f"essai {attempt + 1} : {e}")
    return demo_script()


def validate(s):
    ch = s.get("characters", [])[:2]
    if len(ch) < 2:
        raise ValueError("il faut 2 personnages")
    for i, c in enumerate(ch):
        c["id"] = "ab"[i]
    ids = {"a", "b"}
    sc = [x for x in s.get("scenes", []) if str(x.get("line", "")).strip()]
    if len(sc) < 4:
        raise ValueError("scénario trop court")
    for x in sc:
        x["speaker"] = x.get("speaker") if x.get("speaker") in ids else "a"
        x["type"] = "action" if x.get("type") == "action" and x.get("motion") else "talk"
        x["where"] = "end" if x.get("where") == "end" else "main"
    s["characters"], s["scenes"] = ch, sc[:9]
    tags = [t if t.startswith("#") else "#" + t for t in s.get("hashtags", [])][:5]
    s["hashtags"] = tags or ["#pourtoi"]
    s.setdefault("best_time", "19:30")
    s.setdefault("hook", s.get("title", "").upper())
    return s


# --------------------------------------------------------------------------- images
STYLE = ("3D animated feature film still, Pixar Disney style, vertical 9:16 composition, "
         "exactly two cartoon characters standing side by side facing the camera, visible from head to knees, "
         "character on the LEFT: {a}. character on the RIGHT: {b}. Setting: {setting}. "
         "big expressive eyes, mouths closed, clear faces, soft cinematic lighting, vibrant colors, "
         "highly detailed, no text, no letters, no logo, no watermark")


_CF: dict = {}


def _cf_creds():
    """Identifiants nettoyés (espaces, retours à la ligne) ; détecte une inversion compte/jeton."""
    if "acc" in _CF:
        return _CF["acc"], _CF["tok"]
    acc = re.sub(r"\s", "", os.getenv("CF_ACCOUNT_ID", ""))
    tok = re.sub(r"\s", "", os.getenv("CF_API_TOKEN", "")).removeprefix("Bearer")
    hexid = lambda v: bool(re.fullmatch(r"[0-9a-f]{32}", v))
    if hexid(tok) and not hexid(acc):
        acc, tok = tok, acc
        log("cloudflare", True, "compte et jeton étaient inversés : corrigé")
    diag = {"compte_format_ok": hexid(acc), "longueur_jeton": len(tok)}
    try:
        v = requests.get("https://api.cloudflare.com/client/v4/user/tokens/verify",
                         headers={"Authorization": f"Bearer {tok}"}, timeout=20).json()
        diag["jeton"] = (v.get("result") or {}).get("status") or str(v.get("errors"))[:120]
    except Exception as e:
        diag["jeton"] = f"vérification impossible : {e}"
    REPORT["cloudflare"] = diag
    _CF.update(acc=acc, tok=tok)
    return acc, tok


def _cf_accounts(tok):
    try:
        r = requests.get("https://api.cloudflare.com/client/v4/accounts", headers={"Authorization": f"Bearer {tok}"}, timeout=20)
        return [a["id"] for a in r.json().get("result") or []]
    except Exception:
        return []


def _cloudflare(prompt, dest, seed) -> bool:
    """FLUX.1 schnell sur Cloudflare Workers AI (offre gratuite quotidienne). Image carrée → recadrée en 9:16."""
    acc, tok = _cf_creds()
    if not (acc and tok):
        return False
    try:
        body = {"prompt": prompt.replace("vertical 9:16 composition", "characters close together in the center of the frame"),
                "steps": 8, "seed": seed}
        hdr = {"Authorization": f"Bearer {tok}"}
        url = "https://api.cloudflare.com/client/v4/accounts/{}/ai/run/@cf/black-forest-labs/flux-1-schnell"
        r = requests.post(url.format(acc), headers=hdr, timeout=120, json=body)
        if r.status_code in (401, 403):  # identifiant de compte inversé ou erroné : on le retrouve avec le jeton
            for a in _cf_accounts(tok):
                if a != acc:
                    r = requests.post(url.format(a), headers=hdr, timeout=120, json=body)
                    if r.status_code == 200:
                        _CF["acc"] = a
                        log("cloudflare", True, "identifiant de compte corrigé automatiquement")
                        break
        img = r.json().get("result", {}).get("image") if r.status_code == 200 else None
        if not img:
            log("image cloudflare", False, f"HTTP {r.status_code} {r.text[:150]}")
            return False
        dest.write_bytes(base64.b64decode(img))
        im = Image.open(dest).convert("RGB"); w, h = im.size; tw = int(h * 9 / 16)
        im.crop(((w - tw) // 2, 0, (w - tw) // 2 + tw, h)).resize((tw * 3 // 2, h * 3 // 2), Image.LANCZOS).save(dest, quality=95)
        return True
    except Exception as e:
        log("image cloudflare", False, e)
        return False


def gen_image(prompt: str, dest: Path, seed: int, w=768, h=1344) -> bool:
    if _cloudflare(prompt, dest, seed):
        return True
    key = os.getenv("POLLINATIONS_API_KEY", "")
    q = urllib.parse.quote(prompt[:1500])
    urls = []
    if key:
        urls.append(f"https://gen.pollinations.ai/image/{q}?model=flux&width={w}&height={h}&seed={seed}&nologo=true&key={key}")
    urls.append(f"https://image.pollinations.ai/prompt/{q}?model=flux&width={w}&height={h}&seed={seed}&nologo=true&private=true")
    last = ""
    for attempt in range(3):
        for u in urls:
            try:
                r = requests.get(u, timeout=180)
                if r.status_code == 200 and r.headers.get("content-type", "").startswith("image") and len(r.content) > 20000:
                    dest.write_bytes(r.content)
                    im = Image.open(dest).convert("RGB")
                    if "key=" not in u:  # sans clé : petit logo en bas à droite → on le retire en recadrant
                        W_, H_ = im.size; im = im.crop((int(W_ * 0.03), 0, int(W_ * 0.97), int(H_ * 0.95)))
                    im.save(dest, quality=95)
                    return True
                last = f"HTTP {r.status_code} {r.text[:120] if not r.headers.get('content-type','').startswith('image') else ''}"
            except Exception as e:
                last = str(e)
        time.sleep(47)  # sans clé : 1 image toutes les 45 s
    log("image", False, last)
    return False


# --------------------------------------------------------------------------- visages
YUNET = Path(os.getenv("YUNET_MODEL", config.ROOT / "assets" / "models" / "face_detection_yunet_2023mar.onnx"))


def _faces_yunet(img):
    import cv2
    if not YUNET.exists():
        return []
    h, w = img.shape[:2]
    det = cv2.FaceDetectorYN.create(str(YUNET), "", (w, h), 0.55, 0.3, 50)
    _, faces = det.detect(img)
    out = []
    for f in (faces if faces is not None else []):
        x, y, fw, fh = f[:4]
        le, re_, nose, mr, ml = f[4:6], f[6:8], f[8:10], f[10:12], f[12:14]
        out.append(dict(box=(x, y, fw, fh), eyes=[tuple(le), tuple(re_)], mouth=((mr[0] + ml[0]) / 2, (mr[1] + ml[1]) / 2),
                        mw=abs(ml[0] - mr[0]) / 2, score=float(f[14])))
    return out


def _faces_gemini(path: Path, w, h):
    if not config.GEMINI_API_KEY:
        return []
    b64 = base64.b64encode(path.read_bytes()).decode()
    q = ("Find the faces of the 2 main cartoon characters. For each face return, in coordinates normalized 0-1000 "
         "(x from left, y from top): face box [ymin,xmin,ymax,xmax], left eye [y,x], right eye [y,x], "
         "mouth center [y,x], mouth width (0-1000). JSON only: "
         '[{"box":[...],"eye1":[y,x],"eye2":[y,x],"mouth":[y,x],"mouth_w":n}] sorted from left to right.')
    try:
        res = _gemini([{"inline_data": {"mime_type": "image/jpeg", "data": b64}}, {"text": q}], temperature=0.1)
    except Exception as e:
        log("visages gemini", False, e)
        return []
    out = []
    for f in res if isinstance(res, list) else []:
        try:
            y0, x0, y1, x1 = [v / 1000 for v in f["box"]]
            out.append(dict(box=(x0 * w, y0 * h, (x1 - x0) * w, (y1 - y0) * h),
                            eyes=[(f["eye1"][1] / 1000 * w, f["eye1"][0] / 1000 * h), (f["eye2"][1] / 1000 * w, f["eye2"][0] / 1000 * h)],
                            mouth=(f["mouth"][1] / 1000 * w, f["mouth"][0] / 1000 * h),
                            mw=max(8, f.get("mouth_w", 60) / 1000 * w / 2), score=0.6))
        except Exception:
            continue
    return out


def rig_image(path: Path) -> dict | None:
    """Rig {a: {...}, b: {...}} au format pays.py, à partir des 2 visages les plus gros (gauche = a)."""
    import cv2
    img = cv2.imread(str(path))
    h, w = img.shape[:2]
    faces = _faces_yunet(img)
    src = "yunet"
    if len(faces) < 2:
        faces, src = _faces_gemini(path, w, h), "gemini"
    faces = sorted(faces, key=lambda f: -f["box"][2] * f["box"][3])[:2]
    if len(faces) < 2:
        log(f"visages {path.name}", False, f"{len(faces)} visage(s) trouvé(s)")
        return None
    faces.sort(key=lambda f: f["box"][0])
    rig = {}
    for cid, f in zip("ab", faces):
        x, y, fw, fh = f["box"]
        mx, my = f["mouth"]
        mw = max(f["mw"] * 1.15, fw * 0.12)
        er = max(6, fw * 0.11)
        x, y, fw, fh, mx, my, mw, er = (float(v) for v in (x, y, fw, fh, mx, my, mw, er))
        rig[cid] = {"m": [mx, my], "lip": my - fh * 0.03, "chin": min(h - 1.0, my + fh * 0.2), "mw": mw,
                    "head": [x + fw / 2, y + fh * 0.45], "r": fw * 0.62,
                    "eyes": [[float(ex), float(ey), er, er * 0.65] for ex, ey in f["eyes"]]}
    log(f"visages {path.name}", True, src)
    return rig


# --------------------------------------------------------------------------- vrais plans animés (Wan 2.2)
SPACES = [s.strip() for s in os.getenv("I2V_SPACES", "zerogpu-aoti/wan2-2-fp8da-aoti-faster").split(",") if s.strip()]
NEG = ("static, frozen, motionless, blurry, low quality, deformed face, deformed hands, extra fingers, extra limbs, "
       "text, subtitles, watermark, flicker, morphing characters, changing faces")


def animate_clip(image: Path, motion: str, dest: Path, seconds=4.0) -> bool:
    try:
        from gradio_client import Client, handle_file
    except Exception as e:
        log("clip", False, f"gradio_client absent : {e}")
        return False
    tok = os.getenv("HF_TOKEN") or None
    prompt = (f"3D Pixar style animation, {motion}, natural expressive body movement, arms and legs moving, "
              "lively facial expressions, smooth motion, consistent characters, cinematic")
    last = ""
    for space in SPACES:
        try:
            try:
                cl = Client(space, hf_token=tok, verbose=False)
            except TypeError:
                cl = Client(space, token=tok, verbose=False)
            job = cl.submit(input_image=handle_file(str(image)), prompt=prompt, steps=6, negative_prompt=NEG,
                            duration_seconds=seconds, guidance_scale=1, guidance_scale_2=1, seed=random.randint(1, 99999),
                            randomize_seed=False, api_name="/generate_video")
            res = job.result(timeout=420)
            vp = res[0] if isinstance(res, (list, tuple)) else res
            if isinstance(vp, dict):
                vp = vp.get("video") or vp.get("path")
            dest.write_bytes(Path(vp).read_bytes())
            log(f"clip {dest.name}", True, space)
            return True
        except Exception as e:
            last = f"{space}: {e}"
            if "quota" in str(e).lower() or "runs limit" in str(e).lower():
                break
    log(f"clip {dest.name}", False, last)
    return False


def noemoji(t: str) -> str:
    """Les polices des textes à l'écran n'ont pas d'émojis : on les retire (ils restent dans la légende)."""
    return re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]", "", t or "").strip()


# --------------------------------------------------------------------------- épisode complet
def build_episode(script: dict, epdir: Path) -> dict | None:
    """Crée images + rigs + plans animés et renvoie un épisode au format pays.py (ou None)."""
    epdir.mkdir(parents=True, exist_ok=True)
    chars = script["characters"]
    seed = random.randint(1, 10 ** 6)
    looks = {c["id"]: c["look"] for c in chars}
    imgs, rigs = {}, {}
    for key, setting in (("A", script.get("setting")), ("B", script.get("setting_end") or script.get("setting"))):
        if key == "B" and not any(s["where"] == "end" for s in script["scenes"]):
            continue
        p = epdir / f"{key}.jpg"
        ok = False
        for k in range(3):  # jusqu'à 3 essais pour obtenir 2 visages bien détectés
            if gen_image(STYLE.format(a=looks["a"], b=looks["b"], setting=setting), p, seed + k):
                rig = rig_image(p)
                if rig:
                    imgs[key], rigs[key] = p.name, rig
                    ok = True
                    break
        log(f"image {key}", ok)
    if "A" not in imgs:
        return None
    if "B" not in imgs:
        imgs["B"], rigs["B"] = imgs["A"], rigs["A"]
    size = Image.open(epdir / imgs["A"]).size
    used = {"homme": 0, "femme": 0, "enfant": 0, "vieux": 0}
    characters = {}
    for c in chars:
        kind = c.get("voice") if c.get("voice") in VOICES else "homme"
        v, rate, pitch = VOICES[kind][used[kind] % len(VOICES[kind])]
        used[kind] += 1
        col = c.get("color", "#2d5feb").lstrip("#")
        try:
            rgb = [int(col[i:i + 2], 16) for i in (0, 2, 4)]
        except Exception:
            rgb = [45, 95, 235]
        characters[c["id"]] = {"name": c.get("name", c["id"]).upper()[:14], "voice": v, "rate": rate, "pitch": pitch,
                               "color": rgb, "fallback_voice": "fr-FR-HenriNeural" if kind != "femme" else "fr-FR-DeniseNeural"}
    # plans animés par l'IA (2 au maximum : quota gratuit)
    max_clips = int(os.getenv("MAX_AI_CLIPS", "2"))
    scenes, nclip = [], 0
    for i, sc in enumerate(script["scenes"]):
        img = "B" if sc["where"] == "end" else "A"
        items = []
        clip = None
        if sc["type"] == "action" and nclip < max_clips:
            cp = epdir / f"clip_{i}.mp4"
            if animate_clip(epdir / imgs[img], sc["motion"], cp, float(os.getenv("CLIP_SECONDS", "4"))):
                clip = cp.name
            nclip += 1  # un essai consommé, réussi ou non
        if i == 0:
            items += [["pop", 0.0, noemoji(script.get("hook", ""))[:28], 112, [255, 230, 40], 1120, [20, 20, 40, 230], 1.6],
                      ["sfx", 0.0, "whoosh"], ["shake", 0.0, 0.6]]
        if sc.get("onscreen") and i > 0:
            items.append(["pop", 0.15, noemoji(sc["onscreen"])[:30], 92, [255, 255, 255], 1130, [215, 30, 45, 240], 1.8])
        opts = {}
        if sc.get("reaction") in ("choc", "tremble"):
            opts["shake"] = True
        items.append(["line", sc["speaker"], noemoji(sc["line"]), opts])
        if sc.get("reaction") == "rire":
            items.append(["laugh", 0.9])
        if i == len(script["scenes"]) - 1:
            items += [["sfx", 0.0, "cheer"], ["wait", 0.8]]
        camera = ["speaker", "punch", "speaker", "orbit", "speaker", "punch"][i % 6]
        scenes.append({"id": f"s{i}", "img": img, "camera": "clip" if clip else camera, "clip": clip, "items": items})
    ep = {"slug": "auto_" + re.sub(r"[^a-z0-9]+", "_", script["title"].lower())[:40].strip("_"),
          "title": script["title"], "description": script.get("description", script["title"]),
          "hashtags": script["hashtags"], "best_time": script.get("best_time", "19:30"),
          "watermark": "HUMOUR · PERSONNAGES FICTIFS", "characters": characters,
          "images": {k: v for k, v in imgs.items()}, "image_size": list(size), "rigs": rigs, "scenes": scenes,
          "fast_cuts": True}
    (epdir / "episode.json").write_text(json.dumps(ep, ensure_ascii=False, indent=1), encoding="utf-8")
    return ep


# --------------------------------------------------------------------------- exécution quotidienne
def contact_sheet(video: Path, dest: Path, n=8):
    """Planche de 8 images de la vidéo finale (pour vérifier le rendu sans la télécharger)."""
    import subprocess
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                               capture_output=True, text=True).stdout.strip() or 1)
    ims = []
    for k in range(n):
        t = dur * (k + 0.5) / n
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                              "-vf", "scale=270:480", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True).stdout
        if raw:
            import io
            ims.append(Image.open(io.BytesIO(raw)).convert("RGB"))
    if ims:
        sheet = Image.new("RGB", (270 * len(ims), 480))
        for i, im in enumerate(ims):
            sheet.paste(im, (270 * i, 0))
        sheet.save(dest, quality=80)


def run_daily(publish_mod, analytics_mod, trends_mod, outroot: Path) -> Path | None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from . import pays
    t0 = time.time()
    slug = datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d")
    out = outroot / f"auto_{slug}"
    epdir = out / "episode"
    REPORT.update(date=slug, debut=time.strftime("%H:%M:%S"))
    # présence des secrets (oui/non uniquement, jamais leur valeur)
    REPORT["secrets_presents"] = {k: bool(os.getenv(k)) for k in
                                  ("GEMINI_API_KEY", "CF_ACCOUNT_ID", "CF_API_TOKEN", "HF_TOKEN", "TELEGRAM_BOT_TOKEN")}
    try:
        cands = trends_mod.get_trends()
        log("tendances", len(cands) > 8, f"{len(cands)} sujets candidats")
        script = write_script(cands, analytics_mod.load_history(), analytics_mod.insights())
        REPORT["script"] = {k: script.get(k) for k in ("topic", "why", "title", "hook")}
        ep = build_episode(script, epdir)
        if not ep:
            log("épisode", False, "images ou visages indisponibles : secours sur l'ancienne chaîne")
            return None
        video = pays.produce(epdir, out)
        REPORT["duree"] = round(float(json.loads((out / f"{ep['slug']}_timeline.json").read_text())["total"]), 1)
        nclips = sum(1 for s in ep["scenes"] if s.get("clip"))
        REPORT["plans_animes_ia"] = nclips
        contact_sheet(video, out / "apercu.jpg")
        post = publish_mod.write_post({"title": ep["title"], "description": ep["description"], "hashtags": ep["hashtags"],
                                       "best_time": ep["best_time"], "mode": "dessin_anime", "topic": script.get("topic")},
                                      video, out / "publication.json")
        extra = (f"🎞️ {nclips} plan(s) animé(s) par l'IA (Wan 2.2)" if nclips else
                 "🎞️ Quota d'animation IA épuisé aujourd'hui : plans animés en 2,5D")
        sent = publish_mod.send_telegram(video, post, extra)
        log("telegram", sent)
        analytics_mod.add_history({"date": slug, "title": ep["title"], "topic": script.get("topic"), "mode": "dessin_anime",
                                   "engine": f"auto+{nclips}ia", "duration": REPORT["duree"], "video": video.name,
                                   "caption": post["caption"], "best_time": post["best_time"],
                                   "status": "en attente de validation", "telegram": sent})
        return video
    except Exception as e:
        import traceback
        log("dessin animé", False, f"{e} | {traceback.format_exc()[-300:]}")
        return None
    finally:
        REPORT["duree_traitement_s"] = round(time.time() - t0)
        out.mkdir(parents=True, exist_ok=True)
        (out / "report.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=1), encoding="utf-8")
