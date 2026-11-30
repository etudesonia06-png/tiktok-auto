"""Vidéos « pays personnifiés » (style Pixar) à partir d'images fixes, voix par personnage.

Pour chaque épisode (dossier episodes/<nom>/ avec images + episode.json) :
  1. voix françaises naturelles Microsoft Edge (gratuites), une voix par personnage ;
  2. animation 2,5D des images : bouche calée sur l'audio réel, têtes, clignements,
     gestes, drapeaux, poignées de main, caméra qui suit celui qui parle ;
  3. sous-titres dynamiques mot par mot (horodatage fourni par Edge), textes chocs ;
  4. musique (synthétisée, libre de droits) très en dessous des voix, bruitages, loudnorm -14 LUFS ;
  5. MP4 1080x1920 30 i/s H.264 + AAC.

    python -m app.pays episodes/france_algerie_vaisselle      # rendu d'un épisode
    PAYS_TEST_AUDIO=1 python -m app.pays episodes/...        # test sans réseau (voix de test)
"""
import asyncio
import json
import math
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy import signal
from scipy.io import wavfile

from . import config

W, H, FPS, SR = 1080, 1920, 30, 44100
FONTS = config.FONT_DIR
F_ANTON = str(FONTS / "Anton-Regular.ttf")
F_ARCH = str(FONTS / "ArchivoBlack-Regular.ttf")
F_BOLD = str(FONTS / "DejaVuSans-Bold.ttf")
DONE_FILE = config.DATA_DIR / "pays_done.json"
_fc = {}


def font(p, s):
    if (p, s) not in _fc:
        _fc[(p, s)] = ImageFont.truetype(p, s)
    return _fc[(p, s)]


def smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def ease_out_back(t):
    c1 = 1.9
    return 1 + (c1 + 1) * (t - 1) ** 3 + c1 * (t - 1) ** 2


# --------------------------------------------------------------------------- voix
async def _edge(text, mp3, voice, rate, pitch):
    import edge_tts
    try:
        com = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, boundary="WordBoundary")
    except TypeError:
        com = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    words = []
    with open(mp3, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                s = ch["offset"] / 1e7
                words.append((s, s + ch["duration"] / 1e7, ch["text"]))
    if os.path.getsize(mp3) < 2000:
        raise RuntimeError("audio vide")
    return words


def _decode(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def _test_voice(text, f0, seed):
    """Voix de test (hors ligne uniquement) : syllabes voisées, pour vérifier la synchro et le mixage."""
    rng = random.Random(seed)
    words = text.split()
    out, t, wt = [], 0.0, []
    for w in words:
        n = max(1, len(re.findall(r"[aeiouyéèêàâôîû]+", w.lower())))
        ws = t
        for _ in range(n):
            L = rng.uniform(0.13, 0.18)
            tt = np.arange(int(L * SR)) / SR
            ph = np.cumsum(f0 * (1 + 0.05 * np.sin(2 * np.pi * 4 * tt))) / SR
            src = (ph % 1) * 2 - 1
            b, a = signal.iirpeak(rng.choice([700, 500, 350]), 3, SR)
            v = signal.lfilter(b, a, src) * np.sin(np.pi * tt / L) ** 0.7
            out.append(v); t += L
        wt.append((ws, t, w))
        gap = 0.25 if w[-1] in ".!?" else 0.06
        out.append(np.zeros(int(gap * SR))); t += gap
    a = np.concatenate(out)
    return a / (np.abs(a).max() + 1e-6) * 0.6, wt


def synth_line(text, ch, path, seed):
    """Renvoie (audio float32 mono SR, mots [(début, fin, texte)])."""
    clean = text.replace("...", "…")
    if os.getenv("PAYS_TEST_AUDIO"):
        return _test_voice(text, 140 if ch.get("pitch", "+0Hz").startswith("+") else 105, seed)
    last = None
    for voice in [ch["voice"], ch.get("fallback_voice"), config.VOICE]:
        if not voice:
            continue
        for attempt in range(3):
            try:
                words = asyncio.run(asyncio.wait_for(
                    _edge(clean, path, voice, ch.get("rate", "+0%"), ch.get("pitch", "+0Hz")), timeout=60))
                return _decode(path), words
            except Exception as e:  # réseau, voix indisponible…
                last = e
                print(f"[pays] voix {voice} essai {attempt + 1} : {e}")
    raise RuntimeError(f"Edge TTS indisponible : {last}")


def _tokens(text):
    out = []
    for tok in text.split():
        if out and re.fullmatch(r"[!?:;»…,.]+", tok):
            out[-1] += "\u00a0" + tok  # « vol manifeste ! » : la ponctuation reste collée au mot
        else:
            out.append(tok)
    return out


def align_words(text, words, dur):
    toks = _tokens(text)
    if words and len(words) == len(toks):
        return [(s, e, tok) for (s, e, _), tok in zip(words, toks)]
    if words:  # Edge découpe parfois autrement : on répartit les jetons sur la plage parlée
        a, b = words[0][0], words[-1][1]
    else:
        a, b = 0.05, max(0.3, dur - 0.1)
    wts = [max(len(re.sub(r"\W", "", t)), 2) for t in toks]
    tot, acc, out = sum(wts), 0, []
    for tok, w in zip(toks, wts):
        s = a + (b - a) * acc / tot; acc += w
        out.append((s, a + (b - a) * acc / tot, tok))
    return out


# --------------------------------------------------------------------------- sons
def _bp(x, f, q):
    b, a = signal.iirpeak(min(f, SR / 2 - 100), q, SR)
    return signal.lfilter(b, a, x)


def sfx(kind, L=None):
    rnd = np.random.randn
    if kind == "pop":
        t = np.arange(int(0.09 * SR)) / SR
        return np.sin(2 * np.pi * (500 * t + 4000 * t * t)) * np.exp(-t * 40) * 0.5
    if kind == "whoosh":
        t = np.arange(int(0.4 * SR)) / SR
        b, a = signal.butter(2, [600, 5000], "bandpass", fs=SR)
        return signal.lfilter(b, a, rnd(len(t))) * np.sin(np.pi * t / 0.4) ** 2 * 0.3
    if kind == "whistle":
        out = []
        for L_ in (0.18, 0.55):
            t = np.arange(int(L_ * SR)) / SR
            x = np.sin(2 * np.pi * 2950 * t) * (0.6 + 0.4 * np.sign(np.sin(2 * np.pi * 32 * t)))
            out += [x * np.minimum(1, np.minimum(t / 0.01, (L_ - t) / 0.03)) * 0.3, np.zeros(int(0.08 * SR))]
        return np.concatenate(out)
    if kind == "clap":
        t = np.arange(int(0.12 * SR)) / SR
        return _bp(rnd(len(t)), 1500, 1.5) * np.exp(-t * 45) * 1.0
    if kind in ("cheer", "tvcrowd"):
        L = L or 2.4
        t = np.arange(int(L * SR)) / SR
        fs = (350, 700, 1100, 1600) if kind == "cheer" else (400, 800, 1500)
        x = sum(_bp(rnd(len(t)), f * random.uniform(0.9, 1.1), 3) * (0.6 + 0.4 * np.sin(2 * np.pi * random.uniform(0.3, 4) * t))
                for f in fs)
        x = x / (np.abs(x).max() + 1e-6)
        env = np.clip(t / 0.25, 0, 1) * np.clip((L - t) / 0.8, 0, 1)
        return x * env * (0.45 if kind == "cheer" else 0.12)
    return np.zeros(10)


def laugh(f0, L, seed):
    rng = random.Random(seed)
    out = np.zeros(int(L * SR)); t, i = 0.02, 0
    while t < L - 0.2:
        n = int(0.13 * SR); tt = np.arange(n) / SR
        ph = np.cumsum(f0 * (1.15 - 0.04 * i) * (1 + 0.04 * np.sin(2 * np.pi * 6 * tt))) / SR
        src = (ph % 1) * 2 - 1
        v = _bp(src, 780, 4) + 0.6 * _bp(src, 1250, 6) + np.random.randn(n) * 0.3
        s = int(t * SR); out[s:s + n] += (v * np.sin(np.pi * np.clip(tt / 0.13, 0, 1)) ** 1.5)[:len(out) - s]
        t += 0.17 + rng.uniform(-0.02, 0.03); i += 1
    return out / (np.abs(out).max() + 1e-6) * 0.5


def music(total):
    beat = 60 / 126; n = int(total * SR) + SR; out = np.zeros(n)

    def add(x, t):
        s = int(t * SR)
        if s < n:
            e = min(n, s + len(x)); out[s:e] += x[:e - s]

    def tone(f, L, kind, dec, amp):
        t = np.arange(int(L * SR)) / SR
        x = ((f * t) % 1) * 2 - 1 if kind == "saw" else np.sign(np.sin(2 * np.pi * f * t)) if kind == "sq" else \
            np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t)
        return x * np.exp(-t * dec) * amp
    t = np.arange(int(0.15 * SR)) / SR
    kick = np.sin(2 * np.pi * 90 * t * np.exp(-t * 8)) * np.exp(-t * 30) * 0.8
    t = np.arange(int(0.25 * SR)) / SR
    doum = np.sin(2 * np.pi * 95 * t * (1 - 0.3 * t)) * np.exp(-t * 14) * 0.45
    t = np.arange(int(0.08 * SR)) / SR
    tek = (_bp(np.random.randn(len(t)), 3200, 3) * 0.6 + np.sin(2 * np.pi * 900 * t)) * np.exp(-t * 60) * 0.25
    b, a = signal.butter(2, 7000, "highpass", fs=SR)
    t = np.arange(int(0.05 * SR)) / SR
    hat = signal.lfilter(b, a, np.random.randn(len(t))) * np.exp(-t * 70) * 0.2
    prog = [(48, [60, 64, 67]), (43, [59, 62, 67]), (45, [60, 64, 69]), (41, [60, 65, 69])]
    mel = [72, 76, 79, 76, 74, 72, 74, 76, 79, 81, 79, 76, 74, 72, 71, 72]
    mf = lambda m: 440 * 2 ** ((m - 69) / 12)
    for i in range(int(total / beat) + 2):
        t0 = i * beat; root, ch = prog[(i // 4) % 4]
        add(kick, t0); add(hat, t0); add(hat * 0.6, t0 + beat / 2)
        if i % 4 in (0, 2): add(doum, t0)
        if i % 4 in (1, 3): add(tek, t0); add(tek * 0.7, t0 + beat / 2)
        for k, off in enumerate((0, 0.5)):
            add(tone(mf(root - 12 + (12 if (i + k) % 2 else 0)), beat * 0.45, "saw", 9, 0.2), t0 + off * beat)
        add(sum(tone(mf(m), beat * 0.3, "sq", 14, 0.04) for m in ch), t0 + beat * 0.5)
        if (i // 16) % 2 == 1:
            add(tone(mf(mel[i % 16]), beat * 0.6, "sine", 7, 0.12), t0)
    b, a = signal.butter(2, 5000, "lowpass", fs=SR)
    return np.tanh(signal.lfilter(b, a, out) * 1.2) * 0.5


# --------------------------------------------------------------------------- timeline
def build_timeline(ep, epdir, work):
    chars = ep["characters"]
    t = 0.0
    ev = dict(lines=[], pops=[], sfx=[], scenes=[], laughs=[], shakes=[], music_up=None)
    voice = []
    for sc in ep["scenes"]:
        s0 = t
        if s0 > 0 and len(ev["scenes"]) % 2 == 1:  # un « whoosh » une coupe sur deux (montage rapide)
            ev["sfx"].append((t - 0.12, "whoosh", None))
        for it in sc["items"]:
            k = it[0]
            if k == "wait":
                t += it[1]
            elif k == "pop":
                _, dt, txt, sz, fill, y, box, life = it
                ev["pops"].append(dict(t0=t + dt, t1=t + dt + life, text=txt, size=sz, fill=tuple(fill), y=y,
                                       box=tuple(box) if box else None, sc=len(ev["scenes"])))
                ev["sfx"].append((t + dt, "pop", None))
            elif k == "sfx":
                ev["sfx"].append((t + it[1], it[2], None))
            elif k == "shake":
                ev["shakes"].append((t + it[1], t + it[2]))
            elif k == "music_up":
                ev["music_up"] = t
            elif k == "line":
                who, text = it[1], it[2]
                opts = it[3] if len(it) > 3 else {}
                i = len(ev["lines"])
                audio, words = synth_line(text, chars[who], work / f"line_{i:02d}.mp3", i)
                # retire les silences de début/fin
                nz = np.where(np.abs(audio) > 0.01)[0]
                if len(nz):
                    a0 = max(0, nz[0] - int(0.03 * SR)); a1 = min(len(audio), nz[-1] + int(0.08 * SR))
                    words = [(s - a0 / SR, e - a0 / SR, w) for s, e, w in words]
                    audio = audio[a0:a1]
                dur = len(audio) / SR
                start = t + 0.05
                voice.append((who, start, audio))
                ln = dict(t0=t, t1=start + dur + 0.05, who=who, text=text, astart=start,
                          words=[(start + s, start + e, w) for s, e, w in align_words(text, words, dur)])
                ev["lines"].append(ln)
                if opts.get("shake"):
                    ev["shakes"].append((ln["t0"], ln["t1"] + 0.4))
                if opts.get("sfx_end"):
                    ev["sfx"].append((ln["t1"] - 0.15, opts["sfx_end"], None))
                t = ln["t1"] + 0.22
            elif k == "laugh":
                ev["laughs"].append((t, t + it[1])); t += it[1]
        clip = None
        if sc.get("clip") and (epdir / sc["clip"]).exists():
            cap = cv2.VideoCapture(str(epdir / sc["clip"]))
            n_, fps_ = cap.get(cv2.CAP_PROP_FRAME_COUNT), cap.get(cv2.CAP_PROP_FPS) or 16
            cap.release()
            if n_ > 4:
                clip = dict(path=str(epdir / sc["clip"]), dur=n_ / fps_)
                t = max(t, s0 + clip["dur"] * 0.97)  # le plan animé est montré en entier
        ev["scenes"].append(dict(id=sc["id"], img=sc["img"], camera=sc.get("camera", "speaker"), t0=s0, t1=t, clip=clip))
    ev["total"] = t
    ev["char_ids"] = list(chars)
    if ev["music_up"] is None:
        ev["music_up"] = t
    return ev, voice


VIS = [("eau", .7, .74), ("ou", .62, .7), ("au", .75, .76), ("on", .6, .78), ("an", .9, .95), ("oi", .8, .85),
       ("ai", .6, 1.12), ("ei", .55, 1.12), ("in", .5, 1.1), ("o", .72, .76), ("u", .5, .7), ("y", .5, 1.1),
       ("i", .48, 1.15), ("é", .6, 1.12), ("è", .66, 1.08), ("ê", .66, 1.08), ("e", .5, 1.0), ("a", 1.0, 1.0),
       ("à", 1.0, 1.0), ("â", 1.0, 1.0), ("m", .06, .96), ("b", .06, .96), ("p", .06, .96),
       ("f", .25, 1.02), ("v", .25, 1.02), ("w", .5, .75), ("l", .55, 1.0), ("ch", .45, .82), ("j", .45, .85)]


def visemes(word):
    """Suite (ouverture, largeur) de la bouche pour un mot français (règles simples graphème → visème)."""
    w = re.sub(r"[^a-zàâäéèêëîïôöùûüç]", "", word.lower())
    w = re.sub(r"(e|es|ent|s|t|d|x)$", lambda m: "" if len(w) > 3 else m.group(0), w) or w
    out, i = [], 0
    while i < len(w):
        for g, o, wd in VIS:
            if w.startswith(g, i):
                out.append((o, wd)); i += len(g); break
        else:
            out.append((.45, 1.0)); i += 1
    return out or [(.5, 1.0)]


def clean_voice(a):
    """Voix plus claire : coupe les graves parasites, léger relief vers 3 kHz, niveau constant."""
    b, a_ = signal.butter(2, 80, "highpass", fs=SR); a = signal.lfilter(b, a_, a)
    b, a_ = signal.iirpeak(3200, 1.2, SR); a = a + 0.25 * signal.lfilter(b, a_, a)
    rms = np.sqrt(np.mean(a[np.abs(a) > 0.01] ** 2)) if np.any(np.abs(a) > 0.01) else 0.1
    return np.tanh(a * (0.12 / (rms + 1e-6)) * 1.3) / 1.3


def build_audio(ev, voice, dest):
    total = ev["total"]; n = int((total + 0.5) * SR); nf = int(total * FPS) + 3
    vtrack = np.zeros(n)
    envs = {}
    voice = [(w, s_, clean_voice(a)) for w, s_, a in voice]  # chaque réplique nettoyée et au même niveau
    for who, start, a in voice:
        s = int(start * SR); e = min(n, s + len(a)); vtrack[s:e] += a[:e - s]
    # enveloppes bouche par personnage, calculées sur l'audio réel
    ids = list(ev.get("char_ids") or ["fr", "dz"])
    for who in {w for w, _, _ in voice} | set(ids):
        tr = np.zeros(n)
        for w, start, a in voice:
            if w == who:
                s = int(start * SR); e = min(n, s + len(a)); tr[s:e] += a[:e - s]
        env = np.zeros(nf)
        hop = SR // FPS
        for f in range(nf):
            c = int((f + 1.2) * hop)  # légère anticipation : la bouche s'ouvre juste avant le son
            seg = tr[max(0, c - hop):c + hop]
            env[f] = np.sqrt(np.mean(seg ** 2)) if len(seg) else 0
        envs[who] = env
    laughs = np.zeros(n)
    for i, (a, b) in enumerate(ev["laughs"]):
        for j, (who, f0) in enumerate(zip(ids[:2], (165, 125))):
            x = laugh(f0, b - a, i * 10 + j); s = int((a + 0.07 * j) * SR); e = min(n, s + len(x))
            laughs[s:e] += x[:e - s]
            hop = SR // FPS
            for f in range(int(a * FPS), min(nf, int(b * FPS))):
                c = int(f * hop) - s
                seg = x[max(0, c - hop):c + hop] if 0 <= c < len(x) else np.zeros(1)
                envs.setdefault(who, np.zeros(nf))[f] = max(envs[who][f], np.sqrt(np.mean(seg ** 2)) * 1.4)
    for who, e in envs.items():
        p = np.percentile(e[e > 1e-4], 92) if np.any(e > 1e-4) else 1
        e = np.clip(e / p, 0, 1)
        e[e < 0.12] = 0
        envs[who] = e
    # forme de la bouche selon les lettres prononcées (visèmes), calée sur l'horodatage des mots
    widths = {who: np.ones(nf) for who in envs}
    for ln in ev["lines"]:
        who = ln["who"]
        for s_, e_, w_ in ln["words"]:
            vs = visemes(w_); f0, f1 = int(s_ * FPS), max(int(s_ * FPS) + 1, int(e_ * FPS))
            for f in range(f0, min(f1, nf)):
                o, wd = vs[min(len(vs) - 1, int((f - f0) / max(1, f1 - f0) * len(vs)))]
                envs[who][f] *= 0.35 + 0.9 * o
                widths[who][f] = wd
    for who in envs:
        envs[who] = np.clip(np.convolve(envs[who], [0.25, 0.5, 0.25], "same"), 0, 1)
        widths[who] = np.convolve(widths[who], [0.25, 0.5, 0.25], "same")
    ev["mouth_w"] = widths
    fx = np.zeros(n)
    for t, k, _ in ev["sfx"]:
        if k == "tvcrowd":
            sc = next((s for s in ev["scenes"] if s["t0"] <= t + 0.01 < s["t1"]), ev["scenes"][-1])
            x = sfx(k, sc["t1"] - t)
        else:
            x = sfx(k)
        s = max(0, int(t * SR)); e = min(n, s + len(x)); fx[s:e] += x[:e - s]
    mus = music(total)[:n]
    mus = np.pad(mus, (0, max(0, n - len(mus))))
    # musique : environ -24 dB sous la voix pendant les répliques, -14 dB entre les répliques
    speech = vtrack[np.abs(vtrack) > 0.02]
    v_rms = np.sqrt(np.mean(speech ** 2)) if len(speech) else 0.1
    m_rms = np.sqrt(np.mean(mus ** 2)) + 1e-6
    act = np.convolve(np.abs(vtrack) > 0.02, np.ones(int(0.25 * SR)) / int(0.25 * SR), "same")
    act = np.clip(act * 4, 0, 1)
    db = -14 + (-24 + 14) * act
    t_ = np.arange(n) / SR
    db = np.where(t_ >= ev["music_up"], db + 4, db)
    gain = v_rms / m_rms * 10 ** (db / 20) * np.clip((total - t_) / 1.0, 0, 1)
    mix = vtrack + laughs * v_rms / 0.2 * 0.6 + fx * v_rms / 0.2 * 0.6 + mus * gain
    mix = mix / (np.abs(mix).max() + 1e-6) * 0.9
    wavfile.write(str(dest), SR, (np.stack([mix, mix], 1) * 32767).astype(np.int16))
    return envs


# --------------------------------------------------------------------------- animation
class Animator:
    def __init__(self, ep, epdir, ev, envs):
        self.ep, self.ev, self.envs = ep, ev, envs
        iw, ih = ep.get("image_size", [941, 1672])
        self.kx, self.ky = W / iw, H / ih
        self.kk = {k: (W / v[0], H / v[1]) for k, v in ep.get("image_sizes", {}).items()}
        self.base = {}
        for k, f in ep["images"].items():
            im = Image.open(epdir / f).convert("RGB").resize((W, H), Image.LANCZOS)
            im = im.filter(ImageFilter.UnsharpMask(1.2, 40, 2))
            self.base[k] = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
        self.GX, self.GY = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
        self.cache = {}
        self.col = {k: tuple(v["color"]) for k, v in ep["characters"].items()}
        self.names = {k: v["name"] for k, v in ep["characters"].items()}
        self.clips = {}
        for sc in ev["scenes"]:
            if sc.get("clip") and sc["clip"]["path"] not in self.clips:
                cap = cv2.VideoCapture(sc["clip"]["path"]); fr = []
                while True:
                    ok, im = cap.read()
                    if not ok:
                        break
                    fr.append(im)
                cap.release()
                self.clips[sc["clip"]["path"]] = (fr, cap.get(cv2.CAP_PROP_FPS) or 16)

    def clip_frame(self, clip, st):
        """Image du plan animé par l'IA, recadrée en 1080x1920 (interpolée entre 2 images)."""
        fr, fps = self.clips[clip["path"]]
        fps = len(fr) / clip["dur"] if clip["dur"] else fps
        x = min(st * fps, len(fr) - 1.001); i = int(x); a = x - i
        im = fr[i] if a < 0.05 or i + 1 >= len(fr) else cv2.addWeighted(fr[i], 1 - a, fr[i + 1], a, 0)
        h, w = im.shape[:2]; tw = h * W / H
        if w > tw:
            x0 = int((w - tw) / 2); im = im[:, x0:x0 + int(tw)]
        else:
            th = w * H / W; y0 = int((h - th) / 2); im = im[y0:y0 + int(th)]
        im = cv2.resize(im, (W, H), interpolation=cv2.INTER_CUBIC)
        return cv2.filter2D(im, -1, np.array([[0, -0.25, 0], [-0.25, 2, -0.25], [0, -0.25, 0]], np.float32))

    def P(self, x, y):
        return x * self.kx, y * self.ky

    def box(self, cx, cy, rx, ry):
        return (slice(int(max(0, cy - ry)), int(min(H, cy + ry))), slice(int(max(0, cx - rx)), int(min(W, cx + rx))))

    def gshift(self, DX, DY, cx, cy, sig, dx, dy):
        sy, sx = self.box(cx, cy, sig * 3, sig * 3)
        g = np.exp(-((self.GX[sy, sx] - cx) ** 2 + (self.GY[sy, sx] - cy) ** 2) / (2 * sig * sig))
        DX[sy, sx] += g * dx; DY[sy, sx] += g * dy

    def head(self, DX, DY, rig, ang, tx, ty):
        cx, cy = self.P(*rig["head"]); r = rig["r"] * self.kx; sig = r * 0.8
        sy, sx = self.box(cx, cy + r * 0.3, sig * 2.6, sig * 2.6)
        gx, gy = self.GX[sy, sx] - cx, self.GY[sy, sx] - cy
        w = np.exp(-(gx ** 2 / (2 * sig ** 2) + gy ** 2 / (2 * (sig * 1.1) ** 2)))
        c, s = math.cos(ang), math.sin(ang)
        DX[sy, sx] += w * (c * gx - s * gy - gx + tx); DY[sy, sx] += w * (s * gx + c * gy - gy + ty)

    def jaw(self, DX, DY, rig, o, wk=1.0):
        if o <= 0.01 and abs(wk - 1) < 0.02:
            return
        mx, _ = self.P(*rig["m"]); lip = rig["lip"] * self.ky; chin = rig["chin"] * self.ky; mw = rig["mw"] * self.kx
        span = chin - lip; J = o * rig.get("jk", 0.24) * span
        sy, sx = self.box(mx, (lip + chin + span) / 2, mw * 2.6, (chin + span - lip) / 2 + 10)
        gx, gy = self.GX[sy, sx], self.GY[sy, sx]
        wx = np.exp(-0.5 * ((gx - mx) / (mw * 0.95)) ** 2)
        a = lip + 0.32 * span
        p = np.where(gy < lip, 0, np.where(gy < a, (gy - lip) / (a - lip),
                     np.where(gy < chin, 1, np.clip(1 - (gy - chin) / (0.9 * span), 0, 1))))
        p = p * p * (3 - 2 * p)
        DY[sy, sx] += J * wx * p
        DX[sy, sx] += -(gx - mx) * (0.06 * o + (1 - wk) * 0.45 * min(1, o * 3)) * wx * p

    def blink(self, MY, rig, b):
        if b <= 0.01:
            return
        for ex, ey, rx, ry in rig.get("eyes", []):
            ex, ey = self.P(ex, ey); rx, ry = rx * self.kx * 1.25, ry * self.ky * 1.15
            top = ey - ry; hb = ry * 0.9; yl = top + b * 2 * ry * 0.95
            sy, sx = self.box(ex, ey, rx * 1.1, ry * 2.2)
            gx, gy = self.GX[sy, sx], self.GY[sy, sx]
            m = np.clip(1 - ((gx - ex) / rx) ** 2, 0, 1) ** 0.6
            inside = (gy >= top - hb) & (gy <= yl)
            src = (top - hb) + (gy - (top - hb)) * (hb / max(1e-3, yl - (top - hb)))
            MY[sy, sx] += m * (np.where(inside, src, gy) - gy)

    def flag(self, DX, DY, cx, cy, r, d, t):
        cx, cy = self.P(cx, cy); r = r * self.kx
        sy, sx = self.box(cx, cy, r * 1.6, r * 1.6)
        gx, gy = self.GX[sy, sx], self.GY[sy, sx]
        w = np.exp(-((gx - cx) ** 2 + (gy - cy) ** 2) / (2 * (r * 0.7) ** 2))
        ph = 2 * np.pi * 1.6 * t - d * (gx - cx) * 0.035
        DY[sy, sx] += w * 7 * np.sin(ph); DX[sy, sx] += w * 3 * np.cos(ph)

    @staticmethod
    def blink_val(i, t):
        per = 3.1 + 0.6 * i; ph = (t + 0.9 + 1.1 * i) % per
        return ph / 0.06 if ph < 0.06 else 1 - (ph - 0.06) / 0.08 if ph < 0.14 else 0.0

    # ---- overlays
    def blend(self, frame, rgba, x, y):
        h, w = rgba.shape[:2]; x0, y0 = int(x), int(y)
        cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
        if cx1 <= cx0 or cy1 <= cy0:
            return
        src = rgba[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
        a = src[..., 3:4].astype(np.float32) / 255
        dst = frame[cy0:cy1, cx0:cx1].astype(np.float32)
        frame[cy0:cy1, cx0:cx1] = (dst * (1 - a) + src[..., :3].astype(np.float32) * a).astype(np.uint8)

    def paste(self, frame, im, cx, cy, s, rot=0):
        if s <= 0.02:
            return
        im2 = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.BILINEAR)
        if rot:
            im2 = im2.rotate(rot, Image.BICUBIC, expand=True)
        a = np.asarray(im2.convert("RGBA"))[..., [2, 1, 0, 3]]
        self.blend(frame, a, cx - im2.width / 2, cy - im2.height / 2)

    def text_img(self, text, fnt, size, fill, stroke=10, box=None, pad=26, maxw=1020):
        f = font(fnt, size)
        bb = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), text, font=f, stroke_width=stroke)
        w, h = bb[2] - bb[0] + 2 * pad, bb[3] - bb[1] + 2 * pad
        im = Image.new("RGBA", (w + 20, h + 20), (0, 0, 0, 0))
        sh = Image.new("RGBA", im.size, (0, 0, 0, 0)); d = ImageDraw.Draw(sh)
        if box:
            d.rounded_rectangle([14, 16, w + 14, h + 16], 22, fill=(0, 0, 0, 140))
        else:
            d.text((pad - bb[0] + 14, pad - bb[1] + 16), text, font=f, fill=(0, 0, 0, 170), stroke_width=stroke, stroke_fill=(0, 0, 0, 170))
        im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(6)))
        d = ImageDraw.Draw(im)
        if box:
            d.rounded_rectangle([6, 6, w + 6, h + 6], 22, fill=box)
        d.text((pad - bb[0] + 6, pad - bb[1] + 6), text, font=f, fill=fill, stroke_width=stroke, stroke_fill=(15, 10, 20))
        if im.width > maxw:
            im = im.resize((maxw, int(im.height * maxw / im.width)), Image.LANCZOS)
        return im

    def subtitle(self, ln, wi):
        key = ("sub", ln["t0"], wi)
        if key in self.cache:
            return self.cache[key]
        f = font(F_BOLD, 58)
        toks = [w for _, _, w in ln["words"]]
        toks = [w.replace("?", "?") for w in toks]
        tmp = ImageDraw.Draw(Image.new("RGB", (1, 1))); sp = tmp.textlength(" ", font=f)
        lines, cur = [[]], 0
        for i, w_ in enumerate(toks):
            lw = tmp.textlength(w_, font=f)
            nxt_punct = i + 1 < len(toks) and toks[i + 1] in ("?", "!", "?!", ":", ";")
            if lines[-1] and cur + sp + lw > 860 and w_ not in ("?", "!", "?!", ":", ";"):
                lines.append([]); cur = 0
            lines[-1].append((i, w_, lw)); cur += (sp if cur else 0) + lw
        lh = 74; bw = 920; bh = 74 + lh * len(lines) + 26
        im = Image.new("RGBA", (bw + 30, bh + 30), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
        col = self.col[ln["who"]]
        d.rounded_rectangle([10, 38, bw + 10, bh + 10], 30, fill=(10, 10, 20, 205), outline=col + (255,), width=5)
        nf = font(F_ARCH, 38); name = self.names[ln["who"]]; nw = d.textlength(name, font=nf)
        d.rounded_rectangle([40, 0, 40 + nw + 44, 66], 22, fill=col + (255,))
        d.text((62, 33), name, font=nf, fill=(255, 255, 255), anchor="lm", stroke_width=3, stroke_fill=(10, 10, 20))
        for li, row in enumerate(lines):
            tw = sum(x[2] for x in row) + sp * (len(row) - 1)
            x = 10 + bw / 2 - tw / 2; y = 38 + 52 + lh * li
            for i, w_, lw in row:
                if i == wi:
                    d.rounded_rectangle([x - 8, y - 4, x + lw + 8, y + lh - 14], 12, fill=(255, 218, 40, 255))
                    d.text((x, y), w_, font=f, fill=(20, 15, 25))
                else:
                    d.text((x, y), w_, font=f, fill=(255, 255, 255))
                x += lw + sp
        self.cache[key] = im
        return im

    def render(self, fi):
        ev, ep = self.ev, self.ep
        t = fi / FPS
        sc = next((s for s in ev["scenes"] if s["t0"] <= t < s["t1"]), ev["scenes"][-1])
        st = t - sc["t0"]; rigs = ep["rigs"][sc["img"]]
        self.kx, self.ky = self.kk.get(sc["img"], (self.kx, self.ky))
        ln = next((l for l in ev["lines"] if l["t0"] <= t < l["t1"]), None)
        speaker = ln["who"] if ln else None
        laughing = any(a <= t < b for a, b in ev["laughs"])
        if sc.get("clip"):
            return self.overlays(self.camera(self.clip_frame(sc["clip"], st), sc, st, t, ln, speaker, rigs, laughing),
                                 sc, t, ln)
        DX = np.zeros((H, W), np.float32); DY = np.zeros((H, W), np.float32)
        cids = [k for k in rigs if k in ep["characters"]]
        for idx, cid in enumerate(cids):
            rig = rigs[cid]; e = float(self.envs.get(cid, np.zeros(1))[fi]) if fi < len(self.envs.get(cid, [])) else 0.0
            ph = 1.7 * idx
            ang = math.radians(0.7 * math.sin(2 * math.pi * 0.33 * t + ph)); tx = 0.0
            ty = 2.5 * math.sin(2 * math.pi * 0.5 * t + ph)
            if cid == speaker:
                lt = t - ln["t0"]
                ang += math.radians(1.8 * math.sin(2 * math.pi * 0.8 * lt + ph))
                ty += 5 * e * math.sin(2 * math.pi * 2.3 * lt); tx += 4 * math.sin(2 * math.pi * 0.6 * lt)
            elif speaker:
                sx_ = rigs[speaker]["head"][0]
                ang += math.radians(1.2 if sx_ > rig["head"][0] else -1.2) * -1 * smooth((t - ln["t0"]) / 0.5)
            if laughing or sc["camera"] == "walk":
                ty += 7 * abs(math.sin(2 * math.pi * (3.6 if laughing else 1.8) * t + ph))
                if laughing:
                    ang += math.radians(2.0 * math.sin(2 * math.pi * 1.1 * t + ph))
            self.head(DX, DY, rig, ang, tx, ty)
            mw_ = self.ev.get("mouth_w", {}).get(cid)
            wk = float(mw_[fi]) if (mw_ is not None and fi < len(mw_) and cid == speaker) else 1.0
            self.jaw(DX, DY, rig, e if (cid == speaker or laughing) else 0.0, wk)
        for cid, x, y, r in rigs.get("hands", []):
            amp = 1.0 if speaker == cid else 0.25; k_ = 1 if x > 300 else -1
            self.gshift(DX, DY, *self.P(x, y), r * self.kx * 0.55,
                        amp * 14 * math.sin(2 * math.pi * 1.3 * t + k_), amp * 12 * math.sin(2 * math.pi * 1.7 * t + k_ * 0.7))
        if "chinhand" in rigs:
            x, y, r = rigs["chinhand"]
            other = [c for c in cids if c != cids[-1]]
            tap = 4 * math.sin(2 * math.pi * 2.0 * t) if speaker in other else 0
            self.gshift(DX, DY, *self.P(x, y), r * self.kx * 0.6, 0, tap)
        if "clasp" in rigs:
            x, y, r = rigs["clasp"]; shake = 0.0
            for a, b in ev["shakes"]:
                if a <= t < b:
                    shake = 15 * math.sin(2 * math.pi * 3.2 * (t - a)) * min(1, (t - a) / 0.2)
            if laughing:
                shake = 9 * math.sin(2 * math.pi * 3.6 * t)
            self.gshift(DX, DY, *self.P(x, y), r * self.kx * 0.6, 0, shake)
        for f in rigs.get("flags", []):
            self.flag(DX, DY, f[0], f[1], f[2], f[3], t)
        MX = self.GX - DX; MY = self.GY - DY
        for idx, cid in enumerate(cids):
            self.blink(MY, rigs[cid], self.blink_val(idx, t))
        frame = cv2.remap(self.base[sc["img"]], MX, MY, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        if "heart" in rigs:
            hx, hy = self.P(*rigs["heart"]); sy, sx = self.box(hx, hy, 260, 260)
            g = np.exp(-((self.GX[sy, sx] - hx) ** 2 + (self.GY[sy, sx] - hy) ** 2) / (2 * 110 ** 2)) * (0.25 + 0.25 * math.sin(2 * math.pi * 1.2 * t))
            frame[sy, sx] = np.clip(frame[sy, sx].astype(np.float32) + g[..., None] * np.array([180, 200, 255]), 0, 255).astype(np.uint8)
        return self.overlays(self.camera(frame, sc, st, t, ln, speaker, rigs, laughing), sc, t, ln)

    def camera(self, frame, sc, st, t, ln, speaker, rigs, laughing):
        ev = self.ev
        z = 1.04 + 0.02 * math.sin(2 * math.pi * 0.07 * t); cx, cy = W / 2, H / 2
        if st < 0.35:
            z += 0.12 * (1 - smooth(st / 0.35))
        if speaker and sc["camera"] in ("speaker", "punch") and speaker in rigs:
            lt = t - ln["t0"]; hx, hy = self.P(*rigs[speaker]["head"])
            if sc["camera"] == "punch":  # zoom sec sur celui qui parle
                k = smooth(lt / 0.12); z = max(z, 1.06 + 0.13 * k)
                cx = W / 2 + (hx - W / 2) * 0.7 * k; cy = H / 2 + (hy + 330 - H / 2) * 0.6 * k
            else:
                z = max(z, 1.04 + 0.14 * smooth(lt / 0.4))
                cx = W / 2 + (hx - W / 2) * 0.6 * smooth(lt / 0.4); cy = H / 2 + (hy + 250 - H / 2) * 0.5 * smooth(lt / 0.4)
        if sc["camera"] == "orbit":
            z = 1.14 + 0.03 * st; cx = W / 2 + 70 * math.sin(st * 0.9 - 0.8); cy = H / 2 - 40
        if sc["camera"] == "clip":
            z = 1.0 + 0.015 * st
        if sc["camera"] == "slowpush":
            z = max(z, 1.02 + 0.04 * st)
        if sc["camera"] == "slowzoom":
            z = 1.0 + 0.05 * st
        if sc["camera"] == "walk":
            z = 1.02 + 0.03 * st; cy = H / 2 - 6 * abs(math.sin(2 * math.pi * 1.8 * t))
        if laughing:
            cx += 6 * math.sin(t * 40); cy += 5 * math.cos(t * 37)
        for a, b in ev["shakes"]:
            if a <= t < b:
                k = 1 - (t - a) / max(0.01, b - a)
                cx += 14 * k * math.sin(t * 61); cy += 11 * k * math.cos(t * 53); z = max(z, 1.03)
        cw, ch = W / z, H / z
        x0 = min(max(cx - cw / 2, 0), W - cw); y0 = min(max(cy - ch / 2, 0), H - ch)
        if rigs and sc["camera"] != "clip":  # ne jamais couper le haut des têtes
            tops = [self.P(*r["head"])[1] - r["r"] * self.kx * 1.2 for r in rigs.values() if isinstance(r, dict) and "head" in r]
            if tops:
                y0 = max(0.0, min(y0, min(tops)))
        frame = cv2.warpAffine(frame, np.array([[z, 0, -x0 * z], [0, z, -y0 * z]], np.float32), (W, H),
                               flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        for s in ev["scenes"][1:]:
            dt = t - s["t0"]
            if -0.12 <= dt < 0.12:
                p = 1 - abs(dt) / 0.12
                frame = np.roll(cv2.blur(frame, (int(5 + 90 * p) | 1, 1)), int((1 if dt < 0 else -1) * 140 * p), axis=1)
                if dt >= 0:
                    frame = cv2.addWeighted(frame, 1 - 0.25 * p, np.full_like(frame, 255), 0.25 * p, 0)
        return frame

    def overlays(self, frame, sc, t, ln):
        ev, ep = self.ev, self.ep
        if "wm" not in self.cache:
            self.cache["wm"] = self.text_img(ep.get("watermark", "HUMOUR · PERSONNAGES FICTIFS"), F_ARCH, 26, (255, 255, 255), stroke=0, box=(0, 0, 0, 120), pad=12)
        hook_pop = any(p["t0"] <= t < p["t1"] and 1180 <= p["y"] <= 1420 for p in ev["pops"]) and sc is ev["scenes"][0]
        self.paste(frame, self.cache["wm"], W / 2, 1262 if not hook_pop else 1095, 1.0)
        for p in ev["pops"]:
            if p["t0"] <= t < p["t1"] and ev["scenes"][p["sc"]] is sc:
                key = ("pop", p["text"])
                if key not in self.cache:
                    self.cache[key] = self.text_img(p["text"], F_BOLD if p["size"] < 60 else F_ANTON, p["size"], p["fill"],
                                                    stroke=7 if p["size"] < 60 else 11, box=p["box"])
                pt = t - p["t0"]
                s = ease_out_back(min(1, pt / 0.26)) if pt < 0.26 else 1.0
                if p["t1"] - t < 0.15:
                    s *= (p["t1"] - t) / 0.15
                self.paste(frame, self.cache[key], W / 2, p["y"], max(0.02, s), 2.5 * math.sin(pt * 2.2) if p["size"] >= 100 else 0)
        if ln:
            wi = -1
            for i, (a, b, _) in enumerate(ln["words"]):
                if t >= a - 0.03:
                    wi = i
            im = self.subtitle(ln, max(0, wi))
            s = 0.88 + 0.12 * ease_out_back(min(1, (t - ln["t0"]) / 0.18))
            y = 1080 if sc["camera"] == "walk" else 1330
            self.paste(frame, im, W / 2, y + im.height / 2, s)
        return frame


# --------------------------------------------------------------------------- production
def produce(epdir: Path, outdir: Path) -> Path:
    epdir = Path(epdir); ep = json.loads((epdir / "episode.json").read_text(encoding="utf-8"))
    outdir.mkdir(parents=True, exist_ok=True); work = outdir / "work_pays"; work.mkdir(exist_ok=True)
    random.seed(11); np.random.seed(11)
    print(f"[pays] {ep['title']} : voix…")
    ev, voice = build_timeline(ep, epdir, work)
    print(f"[pays] durée {ev['total']:.1f} s, {len(ev['lines'])} répliques")
    wav = work / "mix.wav"
    envs = build_audio(ev, voice, wav)
    anim = Animator(ep, epdir, ev, envs)
    nfr = int(ev["total"] * FPS)
    vtmp = work / "video.mp4"
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
                          "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                          "-pix_fmt", "yuv420p", str(vtmp)], stdin=subprocess.PIPE)
    for fi in range(nfr):
        p.stdin.write(anim.render(fi).tobytes())
        if fi % 300 == 0:
            print(f"[pays] image {fi}/{nfr}", flush=True)
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError("encodage vidéo")
    final = outdir / f"{ep['slug']}.mp4"
    tmp = outdir / f"{ep['slug']}.tmp.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(vtmp), "-i", str(wav), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100", "-c:a", "aac", "-b:a", "192k",
                    "-shortest", "-movflags", "+faststart", str(tmp)], check=True)
    tmp.replace(final)
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    json.dump({"lines": [{k: v for k, v in l.items()} for l in ev["lines"]], "total": ev["total"]},
              open(outdir / f"{ep['slug']}_timeline.json", "w"), ensure_ascii=False, indent=1, default=float)
    return final


def pending() -> list[Path]:
    done = json.loads(DONE_FILE.read_text()) if DONE_FILE.exists() else []
    root = config.ROOT / "episodes"
    return [d for d in sorted(root.glob("*")) if (d / "episode.json").exists() and d.name not in done] if root.exists() else []


def mark_done(epdir: Path):
    done = json.loads(DONE_FILE.read_text()) if DONE_FILE.exists() else []
    done.append(Path(epdir).name)
    DONE_FILE.parent.mkdir(parents=True, exist_ok=True)
    DONE_FILE.write_text(json.dumps(done, ensure_ascii=False, indent=1))


def run_pending(publish_mod) -> list[Path]:
    """Produit et envoie sur Telegram chaque épisode pas encore fait."""
    out = []
    for d in pending():
        ep = json.loads((d / "episode.json").read_text(encoding="utf-8"))
        try:
            video = produce(d, config.OUT_DIR / f"pays_{d.name}")
        except Exception as e:
            print(f"[pays] échec {d.name} : {e}")
            continue
        script = {"title": ep["title"], "description": ep["description"], "hashtags": ep["hashtags"],
                  "best_time": ep.get("best_time", "19:30"), "mode": "pays", "topic": ep["title"]}
        post = publish_mod.write_post(script, video, video.with_suffix(".json"))
        if publish_mod.send_telegram(video, post):
            mark_done(d); out.append(video)  # marqué fait seulement s'il est bien arrivé sur Telegram
        else:
            print(f"[pays] {d.name} : envoi Telegram échoué, nouvel essai à la prochaine exécution")
    return out


if __name__ == "__main__":
    v = produce(Path(sys.argv[1]), Path(sys.argv[2]) if len(sys.argv) > 2 else config.OUT_DIR / "pays_test")
    print("OK", v)
