"""Voix françaises Piper (gratuites, hors ligne, licences compatibles avec la monétisation).

Modèles utilisés (jeux de données sous licence CC BY 4.0, usage commercial autorisé avec mention) :
- fr_FR-siwis-medium : voix féminine (corpus SIWIS, CC BY 4.0)
- fr_FR-upmc-medium  : Pierre (homme) et Jessica (femme) (corpus UPMC/MaryTTS, CC BY-SA 4.0)
- fr_FR-mls-medium   : plusieurs locuteurs (Multilingual LibriSpeech, CC BY 4.0) — testée, peu intelligible, non utilisée
La voix « tom » (AGPL-3.0) est volontairement écartée.
"""
import json
import os
import subprocess
import urllib.request
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR"
MODELS = {
    "siwis": f"{BASE}/siwis/medium/fr_FR-siwis-medium.onnx",
    "mls": f"{BASE}/mls/medium/fr_FR-mls-medium.onnx",
    "upmc": f"{BASE}/upmc/medium/fr_FR-upmc-medium.onnx",  # Pierre (homme) et Jessica (femme), CC BY-SA 4.0
}
CACHE = Path(os.getenv("PIPER_DIR", Path.home() / ".piper"))
_LOADED = {}


def model_path(name: str) -> Path:
    url = MODELS[name]
    CACHE.mkdir(parents=True, exist_ok=True)
    onnx = CACHE / url.rsplit("/", 1)[1]
    for u, p in ((url, onnx), (url + ".json", Path(str(onnx) + ".json"))):
        if not p.exists() or p.stat().st_size < 1000:
            print(f"[piper] téléchargement {p.name}")
            urllib.request.urlretrieve(u, p)
    return onnx


def load(name: str):
    if name not in _LOADED:
        from piper import PiperVoice
        _LOADED[name] = PiperVoice.load(str(model_path(name)))
    return _LOADED[name]


def speakers(name: str) -> dict:
    cfg = json.loads(Path(str(model_path(name)) + ".json").read_text(encoding="utf-8"))
    return cfg.get("speaker_id_map") or {}


def synth(text: str, model: str, speaker=None, length_scale=1.0, noise_scale=0.6, noise_w=0.8, sr=None,
          max_pause=0.14, pitch=0.0):
    """Renvoie (audio float32 mono, fréquence). Compatible piper-tts 1.2 et 1.3."""
    voice = load(model)
    sid = None
    if speaker is not None:
        m = speakers(model)
        sid = m[str(speaker)] if str(speaker) in m else int(speaker)
    try:  # piper-tts >= 1.3
        from piper import SynthesisConfig
        cfg = SynthesisConfig(speaker_id=sid, length_scale=length_scale, noise_scale=noise_scale,
                              noise_w_scale=noise_w)
        chunks = list(voice.synthesize(text, syn_config=cfg))
        a = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        rate = chunks[0].sample_rate
    except ImportError:  # piper-tts 1.2
        raw = b"".join(voice.synthesize_stream_raw(text, speaker_id=sid, length_scale=length_scale,
                                                   noise_scale=noise_scale, noise_w=noise_w))
        a = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
        rate = voice.config.sample_rate
    a = trim(a, rate)
    a = squeeze_pauses(a, rate, max_pause)
    if pitch:
        a = shift_pitch(a, rate, pitch)
    if sr and sr != rate:
        g = np.gcd(int(sr), int(rate))
        a = resample_poly(a, sr // g, rate // g).astype(np.float32)
        rate = sr
    return a, rate


def squeeze_pauses(a, rate, max_pause=0.14, thr=0.015):
    """Raccourcit les silences internes (les voix de livres audio marquent de longues pauses)."""
    if not max_pause:
        return a
    win = int(0.01 * rate)
    n = len(a) // win
    if n < 3:
        return a
    loud = np.sqrt(np.mean(a[:n * win].reshape(n, win) ** 2, axis=1)) > thr
    keep, run, maxw = [], 0, int(max_pause / 0.01)
    for i in range(n):
        run = 0 if loud[i] else run + 1
        if run <= maxw:
            keep.append(a[i * win:(i + 1) * win])
    keep.append(a[n * win:])
    return np.concatenate(keep).astype(np.float32)


def shift_pitch(a, rate, semitones):
    """Change la hauteur sans changer la durée (timbre de personnage : lion plus grave, etc.)."""
    f = 2 ** (semitones / 12)
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes()
    for flt in (f"rubberband=pitch={f:.4f}", f"asetrate={int(rate * f)},aresample={rate},atempo={1 / f:.4f}"):
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-",
                            "-af", flt, "-f", "s16le", "-ar", str(rate), "-ac", "1", "-"], input=pcm, capture_output=True)
        if r.returncode == 0 and r.stdout:
            return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0
    return a


def trim(a, rate, thr=0.012):
    idx = np.where(np.abs(a) > thr)[0]
    if len(idx) == 0:
        return a
    pad = int(0.04 * rate)
    return a[max(0, idx[0] - pad): idx[-1] + pad]


def f0_median(a, rate):
    """Hauteur moyenne de la voix (Hz), par autocorrélation sur les trames voisées."""
    n = int(0.04 * rate); hop = n // 2; out = []
    for i in range(0, len(a) - n, hop):
        x = a[i:i + n] * np.hanning(n)
        if np.sqrt(np.mean(x ** 2)) < 0.02:
            continue
        c = np.correlate(x, x, "full")[n - 1:]
        lo, hi = int(rate / 400), int(rate / 70)
        k = lo + int(np.argmax(c[lo:hi]))
        if c[k] > 0.3 * c[0]:
            out.append(rate / k)
    return float(np.median(out)) if out else 0.0


def save_mp3(a, rate, path: Path):
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16).tobytes()
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "-",
                    "-b:a", "96k", str(path)], input=pcm, check=True)
