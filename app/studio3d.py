"""Studio 3D : sketch quotidien de 25 s max avec les 3 personnages récurrents (Momo, Léo le lion, Kiki) au stade.

  python -m app.studio3d prepare  OUT     → tendances, scénario Gemini, voix, visèmes, plans → OUT/spec.json + audio
  python -m app.studio3d shard    OUT i n → OUT/spec_i.json (tranche d'images pour la machine i sur n)
  python -m app.studio3d assemble OUT     → images Blender + sous-titres + son → vidéo, Telegram, historique

Le rendu Blender (app/studio_scene.py) est réparti sur plusieurs machines GitHub gratuites en parallèle.
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import config
from . import pays
from .pays import SR

FPS = int(os.getenv("STUDIO_FPS", "24"))
W, H = 1080, 1920
MAX_DUR = float(os.getenv("STUDIO_MAX_DUR", "32"))
MIN_DUR = float(os.getenv("STUDIO_MIN_DUR", "26"))
REPORT: dict = {"etapes": []}
TTS = os.getenv("STUDIO_TTS", "piper")  # piper (licence CC BY 4.0) ou edge (ancien)

CAST = [
    {"id": "momo", "name": "MOMO", "type": "supporter", "x": -1.35, "scale": 1.06, "girth": 0.95,
     "colors": ["#c1272d", "#006233"], "skin": "#c68642", "style": "bonnet_moustache", "pants": "#1b1d24",
     "voice": "fr-FR-RemyMultilingualNeural", "rate": "+8%", "pitch": "+0Hz", "tag": [193, 39, 45],
     "piper": {"model": "upmc", "speaker": "pierre", "length": 0.85, "pitch": 0}},
    {"id": "leo", "name": "LÉO", "type": "lion", "x": 0.0, "scale": 1.0,
     "colors": ["#ffffff", "#1fa34a", "#f6c21c"],
     "voice": "fr-FR-HenriNeural", "rate": "+4%", "pitch": "-8Hz", "tag": [240, 150, 20],
     "piper": {"model": "upmc", "speaker": "pierre", "length": 0.95, "pitch": -3}},
    {"id": "kiki", "name": "KIKI", "type": "supporter", "x": 1.35, "scale": 0.92, "girth": 1.08, "belly": 1.12,
     "colors": ["#00853f", "#fdef42"], "skin": "#8d5524", "style": "puffs", "hair": "#120c08", "pants": "#2b2140",
     "voice": "fr-FR-DeniseNeural", "rate": "+7%", "pitch": "+3Hz", "tag": [0, 133, 63],
     "piper": {"model": "siwis", "speaker": None, "length": 0.85, "pitch": 1.5}},
]
IDS = [c["id"] for c in CAST]
EMOTIONS = ["neutre", "joie", "rire", "colere", "choc", "triste", "malin", "blase", "peur"]
ACTIONS = ["saute", "celebre", "danse", "tombe", "evanouit", "facepalm", "pointe", "tete_mains", "croise",
           "haussement", "applaudit", "pleure", "court", "fier", "tremble"]
SHOTS = ["large", "gros_plan", "plan_moyen", "contre_plongee", "zoom_choc", "plongee"]


def log(step, ok, info=""):
    info = re.sub(r"(key|token)=[^&\s]+", r"\1=***", str(info))[:300]
    REPORT["etapes"].append({"etape": step, "ok": bool(ok), "info": info})
    print(f"[studio] {step} : {'OK' if ok else 'ÉCHEC'} {info}")


# ===================================================================== scénario
PROMPT = """Tu écris pour la chaîne TikTok {account} une série comique en animation 3D avec 3 personnages RÉCURRENTS
qui regardent le foot ensemble au bord du terrain d'un grand stade :
- MOMO (id "momo") : grand supporter moustachu, maillot rouge et vert, sûr de lui, de mauvaise foi, parle vite.
- LÉO (id "leo") : la mascotte lion, voix grave, flegmatique, lâche des répliques sèches qui tuent.
- KIKI (id "kiki") : supportrice petite et énergique, maillot vert et jaune, la plus maline, a toujours le dernier mot.

Choisis LE sujet du jour au plus fort potentiel de vues parmi les tendances ci-dessous (foot de préférence, sinon un
sujet que tout le monde partage) et écris le sketch le plus drôle possible. Fais d'abord 3 idées dans "idees",
puis développe la meilleure.

RÈGLE D'OR : le sketch se passe ENTIÈREMENT entre Momo, Léo et Kiki, debout au bord d'un terrain boueux, avec un ballon.
L'actualité n'est qu'un PRÉTEXTE dont ils parlent ; tout ce qui est drôle doit leur ARRIVER À EUX, à l'écran
(pari perdu, prédiction ratée, démonstration de geste technique qui finit dans la boue, danse de victoire, chant, jalousie…).
INTERDIT de commenter quelque chose qu'on ne voit pas (animal, joueur, arbitre, écran, téléphone, objet absent).
Le texte d'accroche ("hook") décrit ce qu'on VOIT ou ce que dit le personnage, jamais un élément absent.

Règles (vidéo de 28 à 31 secondes au total) :
- 12 à 15 scènes courtes. Une scène = une réplique d'un seul personnage (4 à 11 mots), ou une "reaction" muette.
- 80 à 95 mots au total. Français parlé, naturel, percutant, compréhensible par tous. Humour bienveillant,
  jamais vulgaire, politique ou méchant ; aucune vraie personne imitée, aucune marque.
- Scène 1 : accroche immédiate (moins de 2 s) : phrase choc ou situation absurde + action physique forte.
- Une relance comique toutes les 3 secondes : mauvaise foi, quiproquo, réaction exagérée, retournement.
- Avant-dernière scène : on croit que c'est fini. Dernière scène : chute vraiment inattendue (souvent KIKI ou LÉO),
  qui donne envie de commenter.
- Pour chaque scène : l'émotion des 3 personnages et, si utile, une action physique (1 ou 2 personnages).
Émotions possibles : {emotions}
Actions possibles : {actions}
Plans caméra possibles : {shots} (alterne, jamais deux fois le même d'affilée ; "zoom_choc" pour une réaction choc).
Sujets déjà traités (à éviter) : {recent}
Ce qui marche sur le compte : {insights}
Tendances et actualités du jour :
{cands}

Réponds UNIQUEMENT avec ce JSON :
{{
 "idees": ["idée 1", "idée 2", "idée 3"],
 "topic": "sujet retenu", "why": "pourquoi il peut faire beaucoup de vues",
 "title": "titre court (max 6 mots)", "hook": "texte choc à l'écran (max 4 mots, MAJUSCULES)",
 "scenes": [
   {{"speaker": "momo|leo|kiki", "line": "réplique (vide si reaction)", "shot": "gros_plan",
     "emotions": {{"momo": "joie", "leo": "blase", "kiki": "malin"}},
     "actions": {{"momo": "saute"}}, "onscreen": "1 à 3 mots en gros (optionnel)",
     "sfx": "aucun|ooh|rire|sifflet|boing|tambour"}}
 ],
 "description": "description TikTok avec une question qui pousse à commenter + 1 ou 2 émojis",
 "hashtags": ["#pourtoi", "4 autres hashtags français pertinents"],
 "best_time": "19:30"
}}"""


def demo_script():
    return validate({
        "topic": "Le penalty le plus long du monde", "why": "démonstration hors ligne",
        "title": "Le penalty de Momo", "hook": "IL A RATÉ ÇA ?!",
        "scenes": [
            {"speaker": "momo", "line": "NON ! Il a raté le penalty !", "shot": "zoom_choc",
             "emotions": {"momo": "choc", "leo": "blase", "kiki": "choc"}, "actions": {"momo": "tete_mains"}, "sfx": "ooh"},
            {"speaker": "leo", "line": "Il a tiré dans la tribune.", "shot": "gros_plan",
             "emotions": {"momo": "triste", "leo": "blase", "kiki": "rire"}},
            {"speaker": "momo", "line": "C'est le vent ! Y a du vent !", "shot": "plan_moyen",
             "emotions": {"momo": "colere", "leo": "neutre", "kiki": "malin"}, "actions": {"momo": "pointe"},
             "onscreen": "LE VENT"},
            {"speaker": "kiki", "line": "Momo… le stade a un toit.", "shot": "gros_plan",
             "emotions": {"momo": "choc", "leo": "malin", "kiki": "malin"}, "actions": {"kiki": "croise"}},
            {"speaker": "momo", "line": "", "shot": "zoom_choc",
             "emotions": {"momo": "choc", "leo": "rire", "kiki": "joie"}, "sfx": "boing"},
            {"speaker": "momo", "line": "Alors c'est la faute du gardien !", "shot": "contre_plongee",
             "emotions": {"momo": "colere", "leo": "blase", "kiki": "blase"}, "actions": {"momo": "fier"}},
            {"speaker": "leo", "line": "Y avait pas de gardien.", "shot": "gros_plan",
             "emotions": {"momo": "peur", "leo": "blase", "kiki": "rire"}},
            {"speaker": "kiki", "line": "C'était l'entraînement. Il tirait tout seul.", "shot": "large",
             "emotions": {"momo": "triste", "leo": "rire", "kiki": "rire"},
             "actions": {"momo": "evanouit", "leo": "applaudit"}, "sfx": "rire", "onscreen": "TOUT SEUL"},
        ],
        "description": "Momo a toujours une excuse 😂 Et toi, c'est quoi ta pire excuse ? 👇",
        "hashtags": ["#pourtoi", "#football", "#humour", "#penalty", "#animation3d"], "best_time": "19:30"})


def validate(s):
    sc = []
    for x in s.get("scenes", []):
        x["speaker"] = str(x.get("speaker", "")).lower() if str(x.get("speaker", "")).lower() in IDS else "momo"
        x["line"] = re.sub(r"[\U0001F000-\U0001FFFF\u2600-\u27BF\uFE0F\u200D]", "", str(x.get("line") or "")).strip()
        x["shot"] = x.get("shot") if x.get("shot") in SHOTS else "gros_plan"
        emo = x.get("emotions") or {}
        x["emotions"] = {c: (emo.get(c) if emo.get(c) in EMOTIONS else "neutre") for c in IDS}
        act = x.get("actions") or {}
        x["actions"] = {c: a for c, a in act.items() if c in IDS and a in ACTIONS}
        x["sfx"] = x.get("sfx") if x.get("sfx") in ("ooh", "rire", "sifflet", "boing", "tambour") else ""
        sc.append(x)
    if sum(1 for x in sc if x["line"]) < 4:
        raise ValueError("scénario trop court")
    for i in range(1, len(sc)):  # jamais deux fois le même plan d'affilée
        if sc[i]["shot"] == sc[i - 1]["shot"] and sc[i]["speaker"] == sc[i - 1]["speaker"]:
            sc[i]["shot"] = "plan_moyen" if sc[i]["shot"] != "plan_moyen" else "gros_plan"
    s["scenes"] = sc[:16]
    s["hashtags"] = [t if t.startswith("#") else "#" + t for t in s.get("hashtags", [])][:5] or ["#pourtoi"]
    s.setdefault("best_time", "19:30")
    s["hook"] = re.sub(r"[\U0001F000-\U0001FFFF☀-➿️]", "", s.get("hook") or s.get("title", "")).strip().upper()
    return s


KEYWORDS = [(r"\bsaut|\bsaute", "saute"), (r"\btomb|\bchute|\bglisse", "tombe"), (r"\bdans[eé]", "danse"),
            (r"\bregard|\bl[àa]-bas|\bvoil[àa]", "pointe"), (r"\bapplaud|\bbravo", "applaudit"),
            (r"\bpleur|\bsnif", "pleure"), (r"\bcour[sr]|\bfonce", "court"), (r"\bévanou|\bmalaise", "evanouit"),
            (r"\bbut+\b|\bgaga+l|\bvictoire|\bchampion", "celebre"), (r"\bboue|\bsale", "haussement")]


def enforce_actions(s):
    """Une réplique qui décrit un geste le fait faire au BON personnage :
    « je glisse » → celui qui parle ; « tu tombes / Momo tombe / c'est tomber… » (à quelqu'un) → la personne visée."""
    names = {"momo": "momo", "léo": "leo", "leo": "leo", "kiki": "kiki"}
    prev = None
    for x in s["scenes"]:
        low = x["line"].lower()
        if x["line"] and not x["actions"]:
            act = next((a for pat, a in KEYWORDS if re.search(pat, low)), None)
            if act:
                who = next((names[n] for n in names if re.search(rf"\b{n}\b", low) and names[n] != x["speaker"]), None)
                if not who and re.search(r"\b(je|j'|moi|on)\b", low):
                    who = x["speaker"]
                if not who and re.search(r"\b(tu|t'|toi|ton|ta|tes)\b", low) or (not who and prev and prev != x["speaker"]):
                    who = prev if prev and prev != x["speaker"] else None
                if who:
                    x["actions"][who] = act
        if x["line"]:
            prev = x["speaker"]  # le destinataire de la réplique suivante = celui qui vient de parler
    return s


QA_PROMPT = """Tu es le directeur artistique et le correcteur d'une série TikTok d'animation 3D (Momo, Léo le lion, Kiki,
toujours au bord d'un terrain de foot boueux dans un stade). Voici le scénario JSON proposé :
{script}

Vérifie et CORRIGE :
1. Orthographe, grammaire, accents et ponctuation française PARFAITS dans chaque réplique (elles deviennent les sous-titres).
2. Cohérence : l'histoire se comprend du début à la fin, chaque réplique répond à la précédente, la chute découle de l'histoire.
3. Chaque action physique correspond EXACTEMENT à ce qui est dit ET est faite par le BON personnage, dans la même scène :
   si KIKI dit à MOMO « tu vas tomber dans la boue », c'est MOMO qui a l'action "tombe" ; si quelqu'un dit qu'il saute,
   c'est lui qui "saute". La chute finale doit être MONTRÉE par une action visible du personnage concerné.
   Les émotions collent aux répliques (celui qui se fait piéger : "choc" ou "triste" ; celui qui gagne : "malin" ou "rire").
4. Rien qui ne puisse pas être montré : uniquement les 3 personnages, le stade, la pelouse boueuse, le ballon, la foule.
   Si le gag repose sur quelque chose qu'on ne voit pas (un animal, un joueur, un arbitre, un écran…), RÉÉCRIS le sketch
   pour que le gag arrive à Momo, Léo ou Kiki devant la caméra. Le "hook" ne doit parler que de ce qu'on voit.
5. Humour : chaque réplique doit être claire et drôle ; remplace les répliques faibles ou incompréhensibles.
6. Durée : 80 à 95 mots au total, 12 à 15 scènes, accroche dès la 1re seconde, chute inattendue.
Donne une note de 0 à 10 (qualité d'un sketch pro) au scénario CORRIGÉ.
Réponds UNIQUEMENT avec le JSON complet corrigé (même format), avec en plus "note" (nombre) et "corrections" (liste courte)."""


def review_script(s):
    from . import auto_episode
    best = s
    for rnd_ in range(2):
        try:
            payload = {k: v for k, v in best.items() if k not in ("idees", "note", "corrections")}
            r = auto_episode._gemini([{"text": QA_PROMPT.format(script=json.dumps(payload, ensure_ascii=False))}],
                                     temperature=0.4)
            note = float(r.get("note", 0))
            r2 = validate(r)
            r2["note"], r2["corrections"] = note, r.get("corrections", [])
            log("relecture scénario", True, f"note {note}/10 : {'; '.join(map(str, r2['corrections']))[:200]}")
            best = r2
            if note >= 9:
                break
        except Exception as e:
            log("relecture scénario", False, e)
            break
    REPORT["note_scenario"] = best.get("note")
    return best


def write_script():
    from . import analytics, auto_episode, trends
    cands = trends.get_trends()
    log("tendances", len(cands) > 8, f"{len(cands)} sujets")
    if config.OFFLINE or not config.GEMINI_API_KEY:
        log("scénario", False, "Gemini non configuré : démonstration")
        return enforce_actions(demo_script())
    hist = analytics.load_history()
    prompt = PROMPT.format(account=config.ACCOUNT, emotions=", ".join(EMOTIONS), actions=", ".join(ACTIONS),
                           shots=", ".join(SHOTS), recent=", ".join(h.get("topic", "") for h in hist[-14:]) or "aucun",
                           insights=analytics.insights() or "accroche dès la 1re seconde",
                           cands="\n".join(f"- {c['topic']} ({c.get('traffic', '')})" for c in cands[:45]))
    for attempt in range(3):
        try:
            s = validate(auto_episode._gemini([{"text": prompt}]))
            log("scénario", True, f"{s['title']} — {s.get('why', '')}")
            s = enforce_actions(review_script(s))
            REPORT["gemini"] = auto_episode.REPORT.get("modeles_gemini", [])[-2:]
            return s
        except Exception as e:
            log("scénario", False, f"essai {attempt + 1} : {e}")
    return demo_script()


# ===================================================================== préparation
def frame_env(a, nf):
    hop = SR // FPS
    rms = np.array([np.sqrt(np.mean(a[i * hop:(i + 1) * hop] ** 2)) if i * hop < len(a) else 0.0 for i in range(nf)])
    if rms.max() > 0:
        rms = np.clip(rms / (np.percentile(rms[rms > 0], 90) + 1e-6), 0, 1)
    rms[rms < 0.1] = 0
    return rms


def prepare(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    script = write_script()
    REPORT["script"] = {k: script.get(k) for k in ("topic", "why", "title", "hook", "idees")}
    chars = {c["id"]: c for c in CAST}
    # ---- voix (une par réplique) et durées ; on allonge le sketch s'il est trop court,
    #      on coupe des scènes du milieu s'il dépasse MAX_DUR
    for essai in range(3):
        clips = synth_clips(script, chars, out)
        est = sum(_plan_len(script, clips, i) for i in range(len(clips))) + 1.3
        log("durée estimée", est >= MIN_DUR, f"{est:.1f} s (essai {essai + 1})")
        if est >= MIN_DUR or essai == 2 or config.OFFLINE or not config.GEMINI_API_KEY:
            break
        script = lengthen_script(script, MIN_DUR + 2 - est)

    def plan_len(i):
        return _plan_len(script, clips, i)
    keep = list(range(len(script["scenes"])))
    while sum(plan_len(i) for i in keep) + 1.2 > MAX_DUR and len(keep) > 5:
        keep.pop(len(keep) - 2)  # on garde l'accroche et la chute
    scenes = [script["scenes"][i] for i in keep]
    clips = [clips[i] for i in keep]
    _old_prepare_rest(out, script, scenes, clips, t_start)


def _plan_len(script, clips, i):
    a = clips[i][0]
    base = (len(a) / SR + 0.3) if a is not None else 0.9
    if any(x in ("saute", "tombe", "evanouit", "celebre", "danse") for x in script["scenes"][i]["actions"].values()):
        base = max(base, 1.6)
    return base


LENGTHEN = """Voici un sketch TikTok en JSON. À la lecture, il ne dure que {cur:.0f} secondes : il doit en faire 28 à 30.
Ajoute {n} scènes (répliques de 5 à 10 mots, ou réactions) AVANT les deux dernières scènes, pour une relance comique
de plus (mauvaise foi, quiproquo, retournement) qui garde la même histoire, les mêmes personnages et la même chute.
Ne change pas les autres scènes. Même format JSON complet en réponse, rien d'autre.
{script}"""


def lengthen_script(script, missing_s):
    from . import auto_episode
    n = max(2, min(5, int(missing_s / 2.2) + 1))
    cur = MIN_DUR + 2 - missing_s
    try:
        payload = {k: v for k, v in script.items() if k not in ("idees", "note", "corrections")}
        r = validate(auto_episode._gemini([{"text": LENGTHEN.format(cur=cur, n=n, script=json.dumps(payload, ensure_ascii=False))}],
                                          temperature=0.5))
        if len(r["scenes"]) > len(script["scenes"]):
            for k in ("topic", "why", "title", "hook", "description", "hashtags", "best_time"):
                r[k] = script.get(k, r.get(k))
            log("allongement", True, f"+{len(r['scenes']) - len(script['scenes'])} scènes")
            return enforce_actions(r)
    except Exception as e:
        log("allongement", False, str(e))
    return script


def synth_clips(script, chars, out):
    clips = []
    for i, sc in enumerate(script["scenes"]):
        if sc["line"]:
            c = chars[sc["speaker"]]
            if TTS == "piper" and not os.getenv("PAYS_TEST_AUDIO"):
                from . import piper_voice
                pp = c["piper"]
                a, _ = piper_voice.synth(sc["line"], pp["model"], pp.get("speaker"), pp.get("length", 1.0), sr=SR,
                                         pitch=pp.get("pitch", 0))
                words = []
            else:
                ch = {"voice": c["voice"], "rate": c["rate"], "pitch": c["pitch"],
                      "fallback_voice": "fr-FR-DeniseNeural" if c["id"] == "kiki" else "fr-FR-HenriNeural"}
                a, words = pays.synth_line(sc["line"], ch, out / f"v{i}.mp3", i)
            a = pays.clean_voice(a)
            clips.append((a, pays.align_words(sc["line"], words, len(a) / SR)))
        else:
            clips.append((None, []))
    return clips


def _old_prepare_rest(out, script, scenes, clips, t_start):
    def plan_len(i):
        return _plan_len({"scenes": scenes}, clips, i)
    # ---- frise : temps, plans, émotions, actions, bouches
    t = 0.0
    lines, timeline, shots, actions, shakes, sfx_ev, pops = [], [], [], [], [], [], []
    for i, (sc, (a, words)) in enumerate(zip(scenes, clips)):
        s0 = t
        if a is not None:
            t0 = t + (0.04 if i == 0 else 0.2)
            lines.append({"who": sc["speaker"], "t0": t0, "t1": t0 + len(a) / SR, "text": sc["line"],
                          "words": [(t0 + w0, t0 + w1, w) for w0, w1, w in words], "audio": a, "scene": i})
            t = t0 + len(a) / SR
        t = max(t + 0.08, s0 + plan_len(i))
        if i == len(scenes) - 1:
            t += 1.3  # temps de réaction après la chute + appel à s'abonner
        timeline.append((s0, t))
    total = t
    nf = int(round(total * FPS))
    emo = {c: ["neutre"] * nf for c in IDS}
    for i, (sc, (s0, s1)) in enumerate(zip(scenes, timeline)):
        f0, f1 = int(s0 * FPS), min(nf - 1, int(s1 * FPS))
        for c in IDS:
            emo[c][f0:f1 + 1] = [sc["emotions"][c]] * (f1 - f0 + 1)
        for c, act in sc["actions"].items():
            actions.append([c, act, f0 + 2, f1])
        subj = next(iter(sc["actions"]), sc["speaker"]) if not sc["line"] else sc["speaker"]
        # la caméra montre toujours celui qui parle pendant sa réplique ; si une action est faite par un autre,
        # on cadre large pour voir les deux. Coupe sur la réaction d'un autre seulement APRÈS la réplique.
        others_act = [c for c in sc["actions"] if c != subj]
        kind = sc["shot"] if not others_act else "large"  # une action d'un autre personnage doit être à l'image
        if i == 0 and not others_act:  # accroche : plan dynamique, jamais un plan large fixe
            kind = "zoom_choc" if not sc["actions"] else "contre_plongee"
        big = {"tombe", "evanouit", "saute", "celebre", "danse", "court"}
        if any(a in big for a in sc["actions"].values()) and kind not in ("large",):
            kind = "plan_moyen" if not others_act else "large"  # une grande action se filme en plan moyen ou large
        ln_end = next((int(l["t1"] * FPS) for l in lines if l["scene"] == i), f0)
        if sc["line"] and f1 - ln_end >= int(0.7 * FPS) and i < len(scenes) - 1:
            other = next((c for c in IDS if c != subj and sc["emotions"][c] in ("choc", "rire", "colere", "peur", "malin")),
                         IDS[(IDS.index(subj) + 1) % 3])
            shots += [{"start": f0, "end": ln_end + 2, "type": kind, "subject": subj},
                      {"start": ln_end + 3, "end": f1, "type": "gros_plan", "subject": other}]
        else:
            shots.append({"start": f0, "end": f1, "type": kind, "subject": subj})
        if "choc" in sc["emotions"].values() or any(a in ("tombe", "evanouit", "saute") for a in sc["actions"].values()):
            shakes.append([f0 + 2, f0 + 12])
        if i == 0:
            sfx_ev += [(0.0, "boom"), (0.0, "whoosh")]
            pops.append({"t0": 0.0, "t1": 1.9, "text": script["hook"], "color": [255, 225, 40], "box": [15, 15, 30]})
        elif i % 2 == 0:
            sfx_ev.append((s0 - 0.1, "whoosh"))
        if sc["sfx"]:
            sfx_ev.append((s0 + 0.05, sc["sfx"]))
        if any(a in ("tombe", "evanouit") for a in sc["actions"].values()):
            sfx_ev.append((s0 + 0.5, "splash"))  # plouf dans la boue
        if sc.get("onscreen") and i > 0:
            pops.append({"t0": s0 + 0.1, "t1": min(s1, s0 + 1.7), "text": str(sc["onscreen"]).upper()[:24],
                         "color": [255, 255, 255], "box": [215, 30, 45]})
    shots[-1]["end"] = nf - 1
    REPORT["controle_plans"] = check_shots(shots, lines)
    pops.append({"t0": total - 1.35, "t1": total, "text": "LA SUITE ? ABONNE-TOI", "color": [255, 255, 255],
                 "box": [20, 110, 230], "cta": True})
    sfx_ev.append((timeline[-1][0] + 0.3, "cheer"))
    # ---- bouches : enveloppe de la voix × visèmes
    mo = {c: np.zeros(nf) for c in IDS}
    mw = {c: np.ones(nf) for c in IDS}
    speaker_at = [""] * nf
    for ln in lines:
        f0 = int(ln["t0"] * FPS)
        n = int(len(ln["audio"]) / SR * FPS) + 1
        e = frame_env(ln["audio"], n)
        for k in range(n):
            if f0 + k < nf:
                mo[ln["who"]][f0 + k] = max(mo[ln["who"]][f0 + k], e[k])
                speaker_at[f0 + k] = ln["who"]
        for w0, w1, w in ln["words"]:
            vs = pays.visemes(w)
            a_, b_ = int(w0 * FPS), max(int(w0 * FPS) + 1, int(w1 * FPS))
            for f in range(a_, min(b_, nf)):
                o, wd = vs[min(len(vs) - 1, int((f - a_) / max(1, b_ - a_) * len(vs)))]
                mo[ln["who"]][f] *= 0.3 + 0.95 * o
                mw[ln["who"]][f] = wd
    for c in IDS:
        mo[c] = np.clip(np.convolve(mo[c], [0.25, 0.5, 0.25], "same"), 0, 1)
        mw[c] = np.convolve(mw[c], [0.25, 0.5, 0.25], "same")
    # ---- spec Blender
    spec = {"fps": FPS, "width": int(os.getenv("STUDIO_W", "1080")), "height": int(os.getenv("STUDIO_H", "1920")),
            "samples": int(os.getenv("STUDIO_SAMPLES", "24")), "total_frames": nf, "seed": 11,
            "cast": [{k: v for k, v in c.items() if k not in ("voice", "rate", "pitch", "tag", "name", "piper")} for c in CAST],
            "crowd_colors": ["#c1272d", "#006233", "#00853f", "#fdef42"],
            "mouth_open": {c: [round(float(v), 3) for v in mo[c]] for c in IDS},
            "mouth_width": {c: [round(float(v), 3) for v in mw[c]] for c in IDS},
            "emotion": emo, "speaker_at": speaker_at, "actions": actions, "shots": shots, "shakes": shakes}
    (out / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    # ---- son final
    audio = mix_audio(lines, sfx_ev, total)
    pays_wav(out / "audio.wav", audio)
    meta = {"script": {k: v for k, v in script.items() if k != "scenes"}, "total": total, "nf": nf,
            "lines": [{k: v for k, v in ln.items() if k != "audio"} for ln in lines], "pops": pops,
            "scenes": [{"t0": a, "t1": b, "speaker": s["speaker"], "line": s["line"], "shot": s["shot"]}
                       for s, (a, b) in zip(scenes, timeline)]}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    REPORT.update(duree=round(total, 1), images=nf, plans=len(shots), preparation_s=round(time.time() - t_start))
    (out / "report.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=1), encoding="utf-8")
    log("préparation", True, f"{total:.1f} s, {nf} images, {len(shots)} plans")


def check_shots(shots, lines):
    """Vérifie que celui qui parle est à l'image pendant (presque) toute sa réplique."""
    bad = []
    for ln in lines:
        f0, f1 = int(ln["t0"] * FPS), int(ln["t1"] * FPS)
        seen = 0
        for f in range(f0, f1 + 1):
            sh = next((x for x in shots if x["start"] <= f <= x["end"]), None)
            if sh and (sh["subject"] == ln["who"] or sh["type"] in ("large", "plan_moyen", "plongee")):
                seen += 1
        if seen < 0.9 * (f1 - f0 + 1):
            bad.append(ln["text"])
    return {"ok": not bad, "repliques_hors_champ": bad}


def boom():
    t = np.arange(int(0.6 * SR)) / SR
    return (np.sin(2 * np.pi * 55 * t * (1 - 0.4 * t)) * np.exp(-t * 6) * 0.9
            + pays._bp(np.random.randn(len(t)), 120, 1) * np.exp(-t * 20) * 0.3)


def boing():
    t = np.arange(int(0.5 * SR)) / SR
    f = 220 + 160 * np.sin(2 * np.pi * 7 * t) * np.exp(-t * 4)
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 5) * 0.45


def mix_audio(lines, sfx_ev, total):
    n = int((total + 0.3) * SR)
    voice = np.zeros(n)
    for ln in lines:
        s = int(ln["t0"] * SR); e = min(n, s + len(ln["audio"]))
        voice[s:e] += ln["audio"][:e - s]
    act = np.convolve((np.abs(voice) > 0.02).astype(float), np.ones(int(0.25 * SR)) / int(0.25 * SR), "same")
    duck = 1 - 0.55 * np.clip(act * 3, 0, 1)
    crowd = pays.sfx("tvcrowd", L=n / SR)[:n]
    crowd = np.pad(crowd, (0, n - len(crowd))) * 2.2
    mus = pays.music(total + 0.3)[:n]
    mus = np.pad(mus, (0, n - len(mus))) * 0.28
    fx = np.zeros(n)
    for t0, kind in sfx_ev:
        if kind == "boom":
            x = boom()
        elif kind == "boing":
            x = boing()
        elif kind == "ooh":
            x = pays._bp(pays.sfx("cheer", L=1.4), 420, 1.2) * 1.4
        elif kind == "rire":
            x = sum(pays.laugh(f, 1.2, k) for k, f in enumerate((150, 210, 260))) * 0.35
        elif kind == "sifflet":
            x = pays.sfx("whistle")
        elif kind == "tambour":
            x = boom() * 0.7
        elif kind == "splash":
            t_ = np.arange(int(0.5 * SR)) / SR
            x = pays._bp(np.random.randn(len(t_)), 380, 0.8) * np.exp(-t_ * 7) * 0.9 + boom()[:len(t_)] * 0.5
        else:
            x = pays.sfx(kind)
        s = max(0, int(t0 * SR)); e = min(n, s + len(x))
        fx[s:e] += x[:e - s]
    mix = voice * 1.0 + (crowd + mus) * duck + fx * 0.8
    return np.tanh(mix * 1.1) / np.tanh(1.1) * 0.95


def pays_wav(path, x):
    import wave
    y = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(y.tobytes())


def shard(out: Path, i: int, n: int):
    spec = json.loads((out / "spec.json").read_text())
    nf = spec["total_frames"]
    if os.getenv("STUDIO_PREVIEW"):  # aperçu : une image par machine, réparties sur la vidéo
        spec["frames_list"] = [max(1, int((i + 0.5) / n * nf))]
    else:
        per = -(-nf // n)
        spec["frame_start"], spec["frame_end"] = i * per + 1, min(nf, (i + 1) * per)
    (out / f"spec_{i}.json").write_text(json.dumps(spec), encoding="utf-8")
    print(spec.get("frames_list") or (spec["frame_start"], spec["frame_end"]))


# ===================================================================== assemblage
class Overlay:
    def __init__(self, meta):
        self.meta = meta
        fd = config.ROOT / "assets" / "fonts"
        self.f_sub = pays.font(fd / "DejaVuSans-Bold.ttf", 50)
        self.f_name = pays.font(fd / "ArchivoBlack-Regular.ttf", 32)
        self.f_pop = pays.font(fd / "Anton-Regular.ttf", 104)
        self.f_wm = pays.font(fd / "DejaVuSans-Bold.ttf", 22)
        self.tags = {c["id"]: (c["name"], tuple(c["tag"])) for c in CAST}
        self.logo = None
        lp = config.ROOT / "assets" / "logo_586.jpg"
        if lp.exists():  # vrai logo 586 AI (photo de profil TikTok), en pastille ronde discrète
            sz = 128
            lg = Image.open(lp).convert("RGBA").resize((sz, sz), Image.LANCZOS)
            m = Image.new("L", (sz, sz), 0); ImageDraw.Draw(m).ellipse((0, 0, sz - 1, sz - 1), fill=230)
            lg.putalpha(m)
            ring = Image.new("RGBA", (sz + 8, sz + 8), (0, 0, 0, 0))
            ImageDraw.Draw(ring).ellipse((0, 0, sz + 7, sz + 7), fill=(255, 255, 255, 170))
            ring.alpha_composite(lg, (4, 4))
            self.logo = ring

    def draw(self, im: Image.Image, t: float) -> Image.Image:
        d = ImageDraw.Draw(im, "RGBA")
        d.text((W / 2, 1480), "HUMOUR · PERSONNAGES FICTIFS", font=self.f_wm, fill=(255, 255, 255, 120), anchor="mm")
        if self.logo is not None:
            im.alpha_composite(self.logo, (56, 210))
        for p in self.meta["pops"]:
            if p["t0"] <= t < p["t1"]:
                k = min(1.0, (t - p["t0"]) / 0.18)
                s = pays.ease_out_back(k)
                self.pop(im, p, s)
        cur = None
        for ln in self.meta["lines"]:  # une seule réplique à la fois : la plus récente commencée
            if ln["t0"] - 0.05 <= t < ln["t1"] + 0.3:
                cur = ln
        if cur:
            self.subtitle(im, d, cur, t)
        return im

    def pop(self, im, p, s):
        txt = p["text"]
        tmp = Image.new("RGBA", (W, 240), (0, 0, 0, 0))
        dd = ImageDraw.Draw(tmp)
        bb = dd.textbbox((0, 0), txt, font=self.f_pop)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        bx0, by0 = (W - tw) / 2 - 34, 120 - th / 2 - 26
        dd.rounded_rectangle((bx0, by0, bx0 + tw + 68, by0 + th + 52), 26, fill=(*p["box"], 235))
        dd.text((W / 2, 120), txt, font=self.f_pop, fill=(*p["color"], 255), anchor="mm",
                stroke_width=6, stroke_fill=(0, 0, 0, 255))
        if s <= 0:
            return
        tmp = tmp.resize((max(1, int(W * s)), max(1, int(240 * s))), Image.LANCZOS)
        im.alpha_composite(tmp, (int((W - tmp.width) / 2), int(1040 - tmp.height / 2)))

    def subtitle(self, im, d, ln, t):
        words = [w for _, _, w in ln["words"]] or ln["text"].split()
        cur = max([i for i, (a, _, _) in enumerate(ln["words"]) if a <= t] or [0])
        rows, row = [], []
        for i, w in enumerate(words):  # 2 lignes max, 860 px de large
            test = " ".join(x for _, x in row + [(i, w)])
            if row and d.textlength(test, font=self.f_sub) > 860:
                rows.append(row); row = []
            row.append((i, w))
        rows.append(row)
        rows = rows[-2:] if len(rows) > 2 else rows
        lh = 68
        y0 = 1300 - len(rows) * lh / 2
        maxw = max(d.textlength(" ".join(w for _, w in r), font=self.f_sub) for r in rows)
        d.rounded_rectangle((W / 2 - maxw / 2 - 30, y0 - 16, W / 2 + maxw / 2 + 30, y0 + len(rows) * lh + 10), 24,
                            fill=(10, 10, 18, 190))
        name, col = self.tags[ln["who"]]
        nw = d.textlength(name, font=self.f_name)
        nx, ny = W / 2 - maxw / 2 - 18, y0 - 62
        d.rounded_rectangle((nx, ny, nx + nw + 36, ny + 48), 14, fill=(*col, 255))
        d.text((nx + 18, ny + 24), name, font=self.f_name, fill=(255, 255, 255, 255), anchor="lm")
        for r, row in enumerate(rows):
            line = " ".join(w for _, w in row)
            x = W / 2 - d.textlength(line, font=self.f_sub) / 2
            y = y0 + r * lh + lh / 2 - 6
            for i, w in row:
                ww = d.textlength(w, font=self.f_sub)
                if i == cur and t <= ln["t1"] + 0.05:
                    d.rounded_rectangle((x - 8, y - 32, x + ww + 8, y + 32), 12, fill=(255, 214, 10, 255))
                    d.text((x, y), w, font=self.f_sub, fill=(15, 15, 20, 255), anchor="lm")
                else:
                    d.text((x, y), w, font=self.f_sub, fill=(255, 255, 255, 255), anchor="lm",
                           stroke_width=2, stroke_fill=(0, 0, 0, 255))
                x += ww + d.textlength(" ", font=self.f_sub)


def assemble(out: Path, frames_dir: Path):
    from . import analytics, publish
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    rep = json.loads((out / "report.json").read_text(encoding="utf-8")) if (out / "report.json").exists() else {}
    REPORT.update(rep)
    files = sorted(frames_dir.rglob("f_*.jpg"), key=lambda p: int(re.findall(r"(\d+)", p.stem)[-1]))
    nf = meta["nf"]
    if not files:
        raise RuntimeError("aucune image rendue")
    by_idx = {int(re.findall(r"(\d+)", p.stem)[-1]): p for p in files}
    missing = [f for f in range(1, nf + 1) if f not in by_idx]
    log("images 3D", len(missing) < nf * 0.02, f"{len(by_idx)}/{nf} images, {len(missing)} manquantes")
    ov = Overlay(meta)
    slug = re.sub(r"[^a-z0-9]+", "_", meta["script"]["title"].lower()).strip("_")[:40] or "studio"
    silent = out / "video_noaudio.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "17",
                           "-pix_fmt", "yuv420p", str(silent)], stdin=subprocess.PIPE)
    last = None
    for f in range(1, nf + 1):
        p = by_idx.get(f) or last
        if p is None:
            p = files[0]
        last = p
        im = Image.open(p).convert("RGB")
        if im.size != (W, H):
            im = im.resize((W, H), Image.LANCZOS).filter(ImageFilter.UnsharpMask(1.2, 60, 2))
        im = ov.draw(im.convert("RGBA"), (f - 1) / FPS).convert("RGB")
        ff.stdin.write(im.tobytes())
    ff.stdin.close(); ff.wait()
    video = out / f"{slug}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(silent), "-i", str(out / "audio.wav"), "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "192k", "-af", "loudnorm=I=-14:TP=-1.5:LRA=9", "-shortest",
                    "-movflags", "+faststart", str(video)], check=True)
    silent.unlink(missing_ok=True)
    from .auto_episode import contact_sheet
    contact_sheet(video, out / "apercu.jpg")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf", "scale=540:960", "-c:v", "libx264", "-crf", "30",
                    "-preset", "veryfast", "-c:a", "aac", "-b:a", "96k", str(out / "apercu_540.mp4")])
    qa = quality_check(out, video, meta, len(missing), nf)
    REPORT["controle_final"] = qa
    s = meta["script"]
    post = publish.write_post({"title": s["title"], "description": s.get("description", s["title"]),
                               "hashtags": s.get("hashtags", ["#pourtoi"]), "best_time": s.get("best_time", "19:30"),
                               "mode": "studio3d", "topic": s.get("topic")}, video, out / "publication.json")
    sent = False
    extra = f"🎬 Studio 3D · contrôle qualité : {qa.get('note', '?')}/10"
    if not qa["envoyer"]:
        log("telegram", False, "vidéo bloquée par le contrôle qualité : " + "; ".join(qa["problemes"])[:200])
        alert(f"⚠️ Vidéo du jour refusée par le contrôle qualité ({'; '.join(qa['problemes'])[:300]}). Je la refais.")
    elif not os.getenv("STUDIO_NO_TELEGRAM"):
        sent = publish.send_telegram(video, post, extra)
        log("telegram", sent)
    analytics.add_history({"date": datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d"), "title": s["title"],
                           "topic": s.get("topic"), "mode": "studio3d", "engine": "blender-studio",
                           "duration": round(meta["total"], 1), "video": video.name, "caption": post["caption"],
                           "best_time": post["best_time"], "status": "en attente de validation", "telegram": sent})
    (out / "report.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=1), encoding="utf-8")
    return video


def alert(text):
    import requests
    tok = os.getenv("TELEGRAM_BOT_TOKEN")
    if not tok:
        return
    try:
        from .publish import _chat_id
        base = f"https://api.telegram.org/bot{tok}"
        cid = _chat_id(base)
        if cid:
            requests.post(f"{base}/sendMessage", data={"chat_id": cid, "text": text}, timeout=30)
    except Exception as e:
        print(f"[studio] alerte : {e}")


QA_VISION = """Tu es le contrôleur qualité exigeant d'une série TikTok d'animation 3D. Personnages attendus, identiques partout :
MOMO (grand, moustache, bonnet vert, maillot rouge et vert), LÉO (mascotte lion, maillot blanc), KIKI (petite, chignon et
tresses, maillot vert et jaune), au bord d'un terrain boueux dans un stade. Voici 8 images de la vidéo, dans l'ordre,
avec la réplique entendue à ce moment :
{lines}
Vérifie : personnages reconnaissables et cohérents, celui qui parle est bien à l'image, action visible cohérente avec la
réplique, sous-titres lisibles sans faute et ne cachant pas les visages, aucun élément étrange ou sans rapport, image nette.
Réponds UNIQUEMENT en JSON : {{"note": 0-10, "problemes": ["..."], "points_forts": ["..."]}}"""


def voice_check(pcm16k, meta):
    """Réécoute de la piste finale par Whisper (gratuit, local) et comparaison avec les répliques écrites.
    Renvoie un score 0-1 (1 = tout est compris), ou None si Whisper n'est pas installé."""
    try:
        import unicodedata
        from difflib import SequenceMatcher
        from faster_whisper import WhisperModel
    except ImportError:
        return None

    def norm(x):
        x = unicodedata.normalize("NFD", x.lower())
        x = "".join(c for c in x if unicodedata.category(c) != "Mn")
        return re.sub(r"[^a-z0-9 ]+", " ", x).split()
    try:
        asr = WhisperModel(os.getenv("STUDIO_WHISPER", "small"), device="cpu", compute_type="int8")
        heard = " ".join(seg.text for seg in asr.transcribe(pcm16k, language="fr", beam_size=3)[0])
        ref = " ".join(l["text"] for l in meta["lines"])
        score = round(SequenceMatcher(None, norm(ref), norm(heard)).ratio(), 3)
        REPORT["voix_entendues"] = heard[:600]
        log("réécoute des voix", score >= 0.7, f"score {score}")
        return score
    except Exception as e:
        log("réécoute des voix", False, str(e))
        return None


def quality_check(out: Path, video: Path, meta: dict, missing: int, nf: int) -> dict:
    """Contrôle avant envoi : technique (images, durée, son, sous-titres) + regard de Gemini sur 8 images."""
    import base64
    import io
    probs = []
    if missing > nf * 0.02:
        probs.append(f"{missing} images 3D manquantes")
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                               capture_output=True, text=True).stdout.strip() or 0)
    if not (MIN_DUR - 2 <= dur <= MAX_DUR + 1.0):
        probs.append(f"durée {dur:.1f} s")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True).stdout
    pcm = np.frombuffer(raw, np.int16).astype(np.float32) / 32768
    if len(pcm) == 0 or np.sqrt(np.mean(pcm ** 2)) < 0.02:
        probs.append("son absent ou trop faible")
    if REPORT.get("controle_plans", {}).get("repliques_hors_champ"):
        probs.append("réplique dite hors champ")
    intel = voice_check(pcm, meta)
    if intel is not None and intel < float(os.getenv("STUDIO_VOIX_MIN", "0.7")):
        probs.append(f"voix peu compréhensibles (score {intel:.2f})")
    res = {"duree": round(dur, 1), "problemes_techniques": list(probs), "intelligibilite_voix": intel}
    note = None
    if config.GEMINI_API_KEY and not config.OFFLINE:
        try:
            from . import auto_episode
            parts, desc = [], []
            for k in range(8):
                t = dur * (k + 0.5) / 8
                png = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                                      "-vf", "scale=540:960", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                                     capture_output=True).stdout
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(png).decode()}})
                ln = next((l for l in meta["lines"] if l["t0"] - 0.1 <= t <= l["t1"] + 0.3), None)
                desc.append(f"image {k + 1} ({t:.1f} s) : " + (f"{ln['who'].upper()} dit « {ln['text']} »" if ln else "silence"))
            r = auto_episode._gemini(parts + [{"text": QA_VISION.format(lines="\n".join(desc))}], temperature=0.2)
            note = float(r.get("note", 0))
            res.update(note=note, problemes_vus=r.get("problemes", [])[:6], points_forts=r.get("points_forts", [])[:4])
        except Exception as e:
            res["vision"] = f"indisponible : {e}"[:200]
    seuil = float(os.getenv("STUDIO_QA_MIN", "6"))
    if note is not None and note < seuil:
        probs.append(f"note Gemini {note}/10 : " + "; ".join(res.get("problemes_vus", []))[:200])
    res["problemes"], res["envoyer"] = probs, not probs
    log("contrôle final", not probs, json.dumps(res, ensure_ascii=False)[:300])
    return res


def assemble_preview(out: Path, frames_dir: Path):
    """Aperçu rapide : planche des images rendues (sans son ni Telegram)."""
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    ov = Overlay(meta)
    files = sorted(frames_dir.rglob("f_*.jpg"), key=lambda p: int(re.findall(r"(\d+)", p.stem)[-1]))
    ims = []
    for p in files:
        f = int(re.findall(r"(\d+)", p.stem)[-1])
        im = Image.open(p).convert("RGB").resize((W, H), Image.LANCZOS)
        ims.append(ov.draw(im.convert("RGBA"), (f - 1) / FPS).convert("RGB").resize((270, 480), Image.LANCZOS))
    if ims:
        sheet = Image.new("RGB", (270 * min(6, len(ims)), 480 * ((len(ims) + 5) // 6)))
        for i, im in enumerate(ims):
            sheet.paste(im, (270 * (i % 6), 480 * (i // 6)))
        sheet.save(out / "apercu.jpg", quality=85)
        if files:
            Image.open(files[len(files) // 2]).convert("RGB").save(out / "image_pleine.jpg", quality=90)


if __name__ == "__main__":
    cmd, out = sys.argv[1], Path(sys.argv[2])
    if cmd == "prepare":
        try:
            prepare(out)
        except Exception as e:
            import traceback
            log("préparation", False, f"{e} | {traceback.format_exc()[-400:]}")
            out.mkdir(parents=True, exist_ok=True)
            (out / "report.json").write_text(json.dumps(REPORT, ensure_ascii=False, indent=1), encoding="utf-8")
            raise
    elif cmd == "shard":
        shard(out, int(sys.argv[3]), int(sys.argv[4]))
    elif cmd == "assemble":
        frames = Path(sys.argv[3]) if len(sys.argv) > 3 else out / "frames"
        (assemble_preview if os.getenv("STUDIO_PREVIEW") else assemble)(out, frames)
