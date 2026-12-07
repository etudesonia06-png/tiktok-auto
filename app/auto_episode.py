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
PROMPT = """Tu es un auteur de sketchs comiques TikTok francophones qui cumulent des millions de vues, et réalisateur
de courts métrages d'animation 3D façon Pixar. Compte : {account}. Public : France, 16-35 ans, fan d'humour football,
de rivalités amicales entre pays (France, Algérie, Maroc, Tunisie, Sénégal…) et des sujets du moment.

ÉTAPE 1 : parmi les tendances ci-dessous, repère les 3 sujets au plus fort potentiel de vues aujourd'hui
(actualité très partagée, émotion forte, débat léger). Pour chacun, imagine une idée de sketch.
ÉTAPE 2 : garde l'idée la PLUS DRÔLE (retournement inattendu, absurde, auto-dérision, situation que tout le monde vit)
et écris-la. Ne mets que le sketch final dans le JSON.

Règles du sketch (20 à 30 secondes, 9 à 11 plans de 2 à 4 s chacun) :
- 2 personnages FICTIFS très faciles à distinguer : âge, corpulence, coiffure, couleur de tenue et voix TOUT opposés
  (ex. grand mince jeune en bleu / petit rond moustachu âgé en vert). Jamais de vraie personne, aucun logo, aucune marque.
- Plan 1 (action) : accroche visuelle ET phrase choc dans la 1re seconde, qui donne envie de voir la suite.
- Toutes les 3-4 s : une relance (réplique qui claque, réaction exagérée, quiproquo).
- Au moins 2 plans "reaction" (sans réplique, 1 s) : visage qui se décompose, regard caméra, fou rire, choc.
- Dernier plan (action, décor "end") : chute vraiment drôle et inattendue, que personne ne voit venir.
- Répliques : français parlé naturel et percutant, 2 à 10 mots, 45 à 65 mots au total, humour fraternel jamais méchant,
  rien de politique, choquant ou vulgaire.
- "shot" : "wide" (les deux, plan large), "close_a" (gros plan du personnage a), "close_b" (gros plan de b), "end" (décor final, les deux).
  Alterne les plans : jamais deux fois de suite le même.
- "motion" (EN ANGLAIS, pour les plans action et reaction) : mouvement physique précis et visible pendant 3 s,
  corps, bras, tête et visage (ex: "the tall young man jumps and throws both arms in the air screaming, the short old man drops his tea cup, fast camera push in").
- "look" (EN ANGLAIS) : description précise et constante, 25 mots max, avec la couleur dominante de la tenue.
- "setting" / "setting_end" (EN ANGLAIS) : décor précis et lumineux, sans texte.
Sujets déjà traités récemment (à éviter) : {recent}
Ce qui marche le mieux sur le compte : {insights}
Tendances et actualités du jour :
{cands}

Réponds UNIQUEMENT avec ce JSON :
{{
 "candidates": ["sujet 1", "sujet 2", "sujet 3"],
 "topic": "sujet retenu", "why": "pourquoi il peut faire beaucoup de vues (1 phrase)",
 "title": "titre court (max 6 mots)",
 "hook": "texte choc à l'écran pendant la 1re seconde (max 5 mots, MAJUSCULES)",
 "characters": [
   {{"id": "a", "name": "PRÉNOM", "voice": "homme|femme|enfant|vieux", "color": "#hex", "look": "..."}},
   {{"id": "b", "name": "PRÉNOM", "voice": "homme|femme|enfant|vieux", "color": "#hex", "look": "..."}}
 ],
 "setting": "décor principal", "setting_end": "décor de la chute",
 "scenes": [
   {{"type": "action|talk|reaction", "shot": "wide|close_a|close_b|end", "speaker": "a|b",
     "line": "réplique (vide pour reaction)", "motion": "...", "onscreen": "1 à 3 mots en gros (optionnel)",
     "reaction": "aucune|rire|choc|tremble"}}
 ],
 "description": "description TikTok avec une question qui fait commenter + 1 ou 2 émojis",
 "hashtags": ["#pourtoi", "4 autres hashtags français pertinents"],
 "best_time": "19:30"
}}"""


SCRIPT_MODELS = [m.strip() for m in os.getenv("GEMINI_SCRIPT_MODELS", "").split(",") if m.strip()]


def _gemini(parts, temperature=0.95, models=None):
    last = None
    for model in (models or []) + config.GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(4):  # 503 = surcharge passagère du service gratuit : on réessaie en patientant
            try:
                r = requests.post(url, params={"key": config.GEMINI_API_KEY}, timeout=75, json={
                    "contents": [{"parts": parts}],
                    "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}})
                if r.status_code != 200:
                    if r.status_code == 404:
                        REPORT.setdefault("gemini_erreurs", []).append(f"{model}: inexistant")
                        break  # modèle inexistant : suivant
                    raise RuntimeError(f"HTTP {r.status_code} {r.text[:200]}")
                txt = "".join(p.get("text", "") for p in r.json()["candidates"][0]["content"]["parts"] if not p.get("thought"))
                REPORT.setdefault("modeles_gemini", []).append(model)
                return json.loads(re.sub(r"^```(json)?|```$", "", txt.strip(), flags=re.M))
            except Exception as e:
                last = f"{model}: {e}"
                REPORT.setdefault("gemini_erreurs", []).append(re.sub(r"key=[^&\s]+", "key=***", last)[:160])
                if "429" in str(e) or "403" in str(e):
                    break  # quota ou accès refusé pour ce modèle : suivant
                if attempt >= 1 and not re.search(r"HTTP 5\d\d|timed out|Timeout", str(e)):
                    break
                time.sleep(5 * 2 ** attempt)
    raise RuntimeError(last)


def demo_script():
    return validate({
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
            {"type": "action", "shot": "wide", "speaker": "a", "line": "Non non non… pas EUX !",
             "motion": "the young man on the left jumps off the sofa grabbing his head in shock, the old man on the right spills his popcorn, camera shakes",
             "reaction": "choc"},
            {"type": "talk", "shot": "close_b", "speaker": "b", "line": "Calme-toi, c'est juste un tirage."},
            {"type": "talk", "shot": "close_a", "speaker": "a", "line": "On joue contre les champions !", "onscreen": "LES CHAMPIONS"},
            {"type": "reaction", "shot": "close_b", "speaker": "b", "line": "", "motion": "the old man slowly raises one eyebrow and smirks"},
            {"type": "talk", "shot": "wide", "speaker": "b", "line": "Moi, je les ai déjà battus."},
            {"type": "talk", "shot": "close_a", "speaker": "a", "line": "Toi ? Quand ça ?!", "reaction": "choc"},
            {"type": "action", "shot": "end", "speaker": "b", "line": "À la console. En mode facile.",
             "motion": "the old man proudly shows a video game controller and dances, the young man falls back laughing, camera pulls back",
             "onscreen": "EN MODE FACILE", "reaction": "rire"}],
        "description": "Il a vraiment battu les champions 😂 Et toi, ton équipe a tiré qui ? 👇",
        "hashtags": ["#pourtoi", "#football", "#humour", "#coupedefrance", "#dessinanime"],
        "best_time": "19:30"})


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
            s = _gemini([{"text": prompt}], models=SCRIPT_MODELS)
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
    sc = []
    for x in s.get("scenes", []):
        x["type"] = x.get("type") if x.get("type") in ("action", "talk", "reaction") else "talk"
        x["line"] = str(x.get("line") or "").strip()
        if x["type"] != "reaction" and not x["line"]:
            continue
        x["speaker"] = x.get("speaker") if x.get("speaker") in ids else "a"
        x["shot"] = x.get("shot") if x.get("shot") in ("wide", "close_a", "close_b", "end") else (
            "end" if x.get("where") == "end" else "wide")
        if x["type"] in ("action", "reaction") and not x.get("motion"):
            x["motion"] = "both characters react with big exaggerated expressions and lively gestures"
        sc.append(x)
    if sum(1 for x in sc if x["line"]) < 4:
        raise ValueError("scénario trop court")
    s["characters"], s["scenes"] = ch, sc[:12]
    tags = [t if t.startswith("#") else "#" + t for t in s.get("hashtags", [])][:5]
    s["hashtags"] = tags or ["#pourtoi"]
    s.setdefault("best_time", "19:30")
    s.setdefault("hook", s.get("title", "").upper())
    return s


# --------------------------------------------------------------------------- images
QUALITY = ("masterpiece 3D animated feature film still, Pixar Disney DreamWorks style, octane render, subsurface skin, "
           "ultra sharp focus, crisp details, expressive big eyes, appealing stylized proportions, cinematic rim lighting, "
           "vibrant colors, characters fully clothed, no text, no letters, no logo, no watermark")
STYLE = ("{q}. Two very different cartoon characters side by side facing the camera, medium shot from head to knees, "
         "LEFT: {a}. RIGHT: {b}. Setting: {setting}. Both mouths closed, clear well-lit faces.")
CLOSE = ("{q}. Close-up portrait from chest up of one cartoon character: {look}. Looking at the camera, "
         "mouth closed, face well lit and centered in the upper half. Background: {setting}, softly blurred.")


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
    diag = {"compte_format_ok": hexid(acc), "longueur_jeton": len(tok), "jeton_identique_au_compte": tok == acc,
            "jeton_ressemble_a_un_identifiant": hexid(tok)}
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


def _sharpen(dest: Path):
    from PIL import ImageFilter
    im = Image.open(dest).convert("RGB")
    im.filter(ImageFilter.UnsharpMask(1.6, 70, 2)).save(dest, quality=95)


def gen_image(prompt: str, dest: Path, seed: int, w=768, h=1344) -> bool:
    if _cloudflare(prompt, dest, seed):
        _sharpen(dest)
        REPORT.setdefault("images_source", []).append("cloudflare")
        return True
    REPORT.setdefault("images_source", []).append("pollinations")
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


def rig_image(path: Path, ids=("a", "b")) -> dict | None:
    """Rig {a: {...}, b: {...}} au format pays.py, à partir des visages les plus gros (gauche = a).
    Pour un gros plan, ids=("a",) : un seul visage attendu."""
    import cv2
    img = cv2.imread(str(path))
    h, w = img.shape[:2]
    faces = _faces_yunet(img)
    src = "yunet"
    n = len(ids)
    if len(faces) < n:
        faces, src = _faces_gemini(path, w, h), "gemini"
    faces = sorted(faces, key=lambda f: -f["box"][2] * f["box"][3])[:n]
    if not faces:
        log(f"visages {path.name}", False, "aucun visage")
        return None
    faces.sort(key=lambda f: f["box"][0])
    pairs = list(zip(ids, faces))
    if len(faces) < n:  # un seul visage trouvé sur un plan à deux : on l'attribue selon sa position
        f = faces[0]
        pairs = [(ids[0] if f["box"][0] + f["box"][2] / 2 < w / 2 else ids[-1], f)]
        log(f"visages {path.name}", True, f"{src} : 1 visage sur {n} (rig partiel)")
    rig = {"_partiel": len(faces) < n}
    for cid, f in pairs:
        x, y, fw, fh = f["box"]
        mx, my = f["mouth"]
        mw = max(f["mw"] * 1.15, fw * 0.12)
        er = max(6, fw * 0.11)
        x, y, fw, fh, mx, my, mw, er = (float(v) for v in (x, y, fw, fh, mx, my, mw, er))
        rig[cid] = {"m": [mx, my], "lip": my - fh * 0.03, "chin": min(h - 1.0, my + fh * 0.2), "mw": mw,
                    "head": [x + fw / 2, y + fh * 0.45], "r": fw * 0.62,
                    "eyes": [[float(ex), float(ey), er, er * 0.65] for ex, ey in f["eyes"]]}
    if not rig["_partiel"]:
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
    toks = [t for t in (os.getenv("HF_TOKEN") or None, None) if t is not None] + [None]
    if REPORT.get("hf_token_epuise"):
        toks = [None]
    prompt = (f"3D Pixar style animation, {motion}, natural expressive body movement, arms and legs moving, "
              "lively facial expressions, smooth motion, consistent characters, cinematic")
    last = ""
    for ti, tok in enumerate(dict.fromkeys(toks)):
        for space in SPACES:
            try:
                try:
                    cl = Client(space, hf_token=tok, verbose=False)
                except TypeError:
                    cl = Client(space, token=tok, verbose=False)
                job = cl.submit(input_image=handle_file(str(image)), prompt=prompt, steps=6, negative_prompt=NEG,
                                duration_seconds=seconds, guidance_scale=1, guidance_scale_2=1,
                                seed=random.randint(1, 99999), randomize_seed=False, api_name="/generate_video")
                res = job.result(timeout=420)
                vp = res[0] if isinstance(res, (list, tuple)) else res
                if isinstance(vp, dict):
                    vp = vp.get("video") or vp.get("path")
                dest.write_bytes(Path(vp).read_bytes())
                log(f"clip {dest.name}", True, f"{space} ({'compte Hugging Face' if tok else 'quota anonyme'})")
                return True
            except Exception as e:
                last = f"{space} ({'jeton' if tok else 'anonyme'}): {e}"
                if "quota" in str(e).lower() or "limit" in str(e).lower():
                    if tok:
                        REPORT["hf_token_epuise"] = True
                    break
    log(f"clip {dest.name}", False, last)
    return False


def noemoji(t: str) -> str:
    """Les polices des textes à l'écran n'ont pas d'émojis : on les retire (ils restent dans la légende)."""
    return re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]", "", t or "").strip()


# --------------------------------------------------------------------------- épisode complet
SHOT_IMG = {"wide": "W", "close_a": "CA", "close_b": "CB", "end": "E"}


def build_episode(script: dict, epdir: Path) -> dict | None:
    """Crée les images (plan large, gros plans, décor final), les rigs et les plans animés, puis l'épisode pays.py."""
    epdir.mkdir(parents=True, exist_ok=True)
    chars = {c["id"]: c for c in script["characters"]}
    seed = random.randint(1, 10 ** 6)
    setting, setting_end = script.get("setting", ""), script.get("setting_end") or script.get("setting", "")
    need = {SHOT_IMG[x["shot"]] for x in script["scenes"]} | {"W"}
    plan = {"W": (STYLE.format(q=QUALITY, a=chars["a"]["look"], b=chars["b"]["look"], setting=setting), ("a", "b")),
            "CA": (CLOSE.format(q=QUALITY, look=chars["a"]["look"], setting=setting), ("a",)),
            "CB": (CLOSE.format(q=QUALITY, look=chars["b"]["look"], setting=setting), ("b",)),
            "E": (STYLE.format(q=QUALITY, a=chars["a"]["look"], b=chars["b"]["look"], setting=setting_end), ("a", "b"))}
    imgs, rigs = {}, {}
    for key in ("W", "CA", "CB", "E"):
        if key not in need:
            continue
        prompt, ids = plan[key]
        p = epdir / f"{key}.jpg"
        best = None
        for k in range(3):  # jusqu'à 3 essais pour obtenir tous les visages
            pk = epdir / f"{key}_{k}.jpg"
            if gen_image(prompt, pk, seed + k * 7 + len(key)):
                rig = rig_image(pk, ids)
                if rig and (best is None or len(rig) > len(best[1])):
                    best = (pk, rig)
                if rig and not rig.get("_partiel"):
                    break
        if best:
            best[0].replace(p)
            rig = {k_: v for k_, v in best[1].items() if not k_.startswith("_")}
            imgs[key], rigs[key] = p.name, rig
        log(f"image {key}", key in imgs)
    if "W" not in imgs:  # pas de plan large : on se sert d'un gros plan ou du décor final
        for k in ("E", "CA", "CB"):
            if k in imgs:
                imgs["W"], rigs["W"] = imgs[k], rigs[k]
                break
    if "W" not in imgs:
        return None
    for key in ("CA", "CB", "E"):
        if key not in imgs:  # secours : plan large
            imgs[key], rigs[key] = imgs["W"], rigs["W"]
    sizes = {k: list(Image.open(epdir / v).size) for k, v in imgs.items()}
    used = {"homme": 0, "femme": 0, "enfant": 0, "vieux": 0}
    characters = {}
    for cid in ("a", "b"):
        c = chars[cid]
        kind = c.get("voice") if c.get("voice") in VOICES else "homme"
        v, rate, pitch = VOICES[kind][used[kind] % len(VOICES[kind])]
        used[kind] += 1
        col = str(c.get("color", "#2d5feb")).lstrip("#")
        try:
            rgb = [int(col[i:i + 2], 16) for i in (0, 2, 4)]
        except Exception:
            rgb = [45, 95, 235]
        characters[cid] = {"name": noemoji(c.get("name", cid)).upper()[:14], "voice": v, "rate": rate, "pitch": pitch,
                           "color": rgb, "fallback_voice": "fr-FR-DeniseNeural" if kind == "femme" else "fr-FR-HenriNeural"}
    # plans animés par l'IA : d'abord l'accroche et la chute, puis les réactions et actions
    n = len(script["scenes"])
    order = sorted(range(n), key=lambda i: (0 if i in (0, n - 1) else 1 if script["scenes"][i]["type"] != "talk" else 2, i))
    max_clips = int(os.getenv("MAX_AI_CLIPS", "4"))
    want = [i for i in order if script["scenes"][i]["type"] != "talk" or i in (0, n - 1)][:max_clips]
    clips = {}
    for i in want:
        sc = script["scenes"][i]
        img = SHOT_IMG[sc["shot"]]
        cp = epdir / f"clip_{i}.mp4"
        motion = sc.get("motion") or "the character talks with lively gestures and big facial expressions"
        if animate_clip(epdir / imgs[img], motion, cp, 3.5):
            clips[i] = cp.name
    scenes = []
    cams = ["punch", "speaker", "orbit", "speaker", "punch", "slowpush"]
    for i, sc in enumerate(script["scenes"]):
        img = SHOT_IMG[sc["shot"]]
        items = []
        if i == 0:
            items += [["pop", 0.0, noemoji(script.get("hook", ""))[:28], 112, [255, 230, 40], 1120, [20, 20, 40, 230], 1.7],
                      ["sfx", 0.0, "whoosh"], ["shake", 0.0, 0.6]]
        if sc.get("onscreen") and i > 0:
            items.append(["pop", 0.1, noemoji(sc["onscreen"])[:30], 92, [255, 255, 255], 1130, [215, 30, 45, 240], 1.6])
        if sc["type"] == "reaction" and not sc["line"]:
            items += [["sfx", 0.0, "pop"], ["shake", 0.0, 0.5] if sc.get("reaction") in ("choc", "tremble") else ["wait", 0.0],
                      ["wait", 1.0]]
            if sc.get("reaction") == "rire":
                items.append(["laugh", 0.8])
        else:
            opts = {"shake": True} if sc.get("reaction") in ("choc", "tremble") else {}
            items.append(["line", sc["speaker"], noemoji(sc["line"]), opts])
            if sc.get("reaction") == "rire":
                items.append(["laugh", 0.9])
        if i == n - 1:
            items += [["sfx", 0.0, "cheer"], ["wait", 0.6]]
        cam = "clip" if i in clips else ("slowpush" if img in ("CA", "CB") and i % 2 else cams[i % len(cams)])
        scenes.append({"id": f"s{i}", "img": img, "camera": cam, "clip": clips.get(i), "items": items})
    ep = {"slug": "auto_" + re.sub(r"[^a-z0-9]+", "_", script["title"].lower())[:40].strip("_"),
          "title": script["title"], "description": script.get("description", script["title"]),
          "hashtags": script["hashtags"], "best_time": script.get("best_time", "19:30"),
          "watermark": "HUMOUR · PERSONNAGES FICTIFS", "characters": characters,
          "images": imgs, "image_size": sizes["W"], "image_sizes": sizes, "rigs": rigs, "scenes": scenes}
    REPORT["plans"] = [f"{s['img']}{'+IA' if s.get('clip') else ''}" for s in scenes]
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
