"""Banc d'essai des voix Piper : hauteur, débit et intelligibilité (relecture par Whisper).
Usage : python tools/test_voix.py OUT"""
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import piper_voice as pv  # noqa: E402

import os
PHRASES = [
    "Ce penalty, je l'aurais mis les yeux fermés, je te le jure !",
    "Momo, tu as glissé dans la boue devant tout le stade.",
    "Attends, c'est quoi cette perruque qui s'envole ?",
    "Bon. Le vent a marqué. Nous, toujours zéro.",
]


def norm(s):
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]+", " ", s).split()


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    from faster_whisper import WhisperModel
    asr = WhisperModel("small", device="cpu", compute_type="int8")
    # VOIX = "modele:locuteur:vitesse:demi-tons,..." (ex. "upmc:pierre:0.9:-3")
    sel = os.getenv("VOIX", "")
    if sel:
        cands = []
        for v in sel.split(","):
            m, spk, L, pt = (v.split(":") + ["", "1.0", "0"])[:4]
            cands.append((m, spk or None, float(L), float(pt)))
    else:
        cands = [("siwis", None, 1.0, 0.0)] + [("mls", s, 1.0, 0.0) for s in list(pv.speakers("mls"))[:125]]
    rows = []
    for model, s, L, pt in cands:
        try:
            acc, f0s, rates, audio, heard = [], [], [], [], []
            for p in PHRASES:
                a, sr = pv.synth(p, model, s, L, pitch=pt)
                audio.append(a)
                f0s.append(pv.f0_median(a, sr))
                rates.append(len(p.split()) / (len(a) / sr))
                from scipy.signal import resample_poly
                a16 = resample_poly(a, 16000, sr).astype("float32")
                txt = " ".join(seg.text for seg in asr.transcribe(a16, language="fr", beam_size=3)[0])
                acc.append(SequenceMatcher(None, norm(p), norm(txt)).ratio()); heard.append(txt)
            name = (f"{model}_{s}" if s is not None else model) + f"_x{L}_p{pt:g}"
            rows.append({"voix": name, "texte_entendu": " | ".join(heard), "model": model, "speaker": s, "vitesse": L, "f0": round(sum(f0s) / len(f0s)),
                         "mots_s": round(sum(rates) / len(rates), 2), "intelligibilite": round(sum(acc) / len(acc), 3)})
            print(rows[-1], flush=True)
            import numpy as np
            pv.save_mp3(np.concatenate(audio), sr, out / f"{name}.mp3")
        except Exception as e:
            print(f"{model} {s} : {e}", flush=True)
    rows.sort(key=lambda r: -r["intelligibilite"])
    (out / "rapport_voix.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    keep = {r["voix"] for r in rows[:40]}
    for f in out.glob("*.mp3"):
        if f.stem not in keep:
            f.unlink()
    (out / "tmp.wav").unlink(missing_ok=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
