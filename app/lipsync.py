"""Synchro labiale : formes de bouche (visèmes) image par image à partir de la voix.

1. Rhubarb Lip Sync (libre, gratuit) avec sa reconnaissance « phonétique » indépendante de la langue,
   donc adaptée au français : A (m/b/p bouche fermée), B, C, D (grand ouvert), E (o), F (ou), G (f/v),
   H (l), X (repos).
2. Secours sans logiciel externe : analyse du son (énergie, brillance, part d'aigus) image par image.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np


def rhubarb_bin() -> str | None:
    b = os.getenv("RHUBARB_BIN") or shutil.which("rhubarb")
    return b if b and Path(b).exists() else None


def _rhubarb(audio: str, frames: int, fps: int, text: str = "") -> str | None:
    rb = rhubarb_bin()
    if not rb:
        return None
    wav = str(Path(audio).with_suffix(".lip.wav"))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", audio, "-ac", "1", "-ar", "16000", wav], check=True)
    cmd = [rb, "--recognizer", "phonetic", "-f", "json", "-q", wav]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        cues = json.loads(r.stdout)["mouthCues"]
    except Exception as e:
        print(f"   [lipsync] Rhubarb indisponible ({e}), analyse audio de secours")
        return None
    out = ["X"] * frames
    for c in cues:
        a, b = int(round(c["start"] * fps)), int(round(c["end"] * fps))
        for f in range(max(0, a), min(frames, max(b, a + 1))):
            out[f] = c["value"]
    return "".join(out)


def _features(audio: str, frames: int, fps: int):
    sr = 16000
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", audio, "-f", "s16le", "-ac", "1", "-ar", str(sr), "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    hop = sr // fps
    win = np.hanning(hop * 2)
    rms, bright, hiss = [], [], []
    freqs = np.fft.rfftfreq(hop * 2, 1 / sr)
    for f in range(frames):
        seg = x[f * hop: f * hop + hop * 2]
        if len(seg) < hop * 2:
            seg = np.pad(seg, (0, hop * 2 - len(seg)))
        spec = np.abs(np.fft.rfft(seg * win)) + 1e-9
        e = float(np.sqrt(np.mean(seg ** 2)))
        rms.append(e)
        bright.append(float((spec * freqs).sum() / spec.sum()))
        hiss.append(float(spec[freqs > 4000].sum() / spec.sum()))
    rms = np.array(rms)
    if rms.max() > 0:
        rms = rms / (np.percentile(rms, 95) + 1e-6)
    return np.clip(rms, 0, 1.3), np.array(bright), np.array(hiss)


def _from_audio(audio: str, frames: int, fps: int) -> str:
    """Visèmes approximés : silence -> X, sifflantes -> B/G, voix sombre -> E/F (o, ou),
    voix claire forte -> D/C, faible -> B ; fermetures brèves entre syllabes -> A."""
    rms, bright, hiss = _features(audio, frames, fps)
    out = []
    prev = 0.0
    for f in range(frames):
        e = rms[f]
        if e < 0.08:
            v = "X"
        elif hiss[f] > 0.35 and e < 0.6:
            v = "G" if hiss[f] > 0.5 else "B"
        elif bright[f] < 900 and e > 0.25:
            v = "F" if e < 0.55 else "E"
        elif e > 0.75:
            v = "D"
        elif e > 0.4:
            v = "C"
        else:
            v = "B"
        if prev > 0.45 and e < prev * 0.45 and e > 0.08:  # creux entre deux syllabes : lèvres qui se ferment
            v = "A"
        prev = e
        out.append(v)
    return "".join(out)


def visemes(audio: str, frames: int, fps: int, text: str = "") -> str:
    v = _rhubarb(audio, frames, fps, text)
    return v if v else _from_audio(audio, frames, fps)


def engine() -> str:
    return "Rhubarb (phonétique)" if rhubarb_bin() else "analyse audio"
