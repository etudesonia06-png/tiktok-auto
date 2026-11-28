"""Côté application : prépare la distribution (personnages réutilisables), les voix par personnage,
l'enveloppe de chaque voix pour la synchro labiale, les plans de caméra, lance Blender,
puis assemble les images en vidéo et crée l'ambiance sonore (foule, sifflet, clameur)."""
import json
import math
import os
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

from . import config

SCENE_SCRIPT = Path(__file__).with_name("blender_scene.py")

# Bibliothèque de personnages réutilisables : apparence (pour Blender) + voix (Edge TTS : voix, débit, hauteur)
LIBRARY = {
    "lion": {"type": "lion", "voice": "fr-FR-HenriNeural", "rate": "+6%", "pitch": "-8Hz",
             "colors": ["#ffffff", "#1fa34a", "#f6c21c", "#d62828"], "height": 1.0},
    "supporter_rouge": {"type": "supporter", "voice": "fr-FR-RemyMultilingualNeural", "rate": "+10%", "pitch": "+0Hz",
                        "colors": ["#c1272d", "#006233"], "skin": "#c68642", "hair": "short", "height": 1.0},
    "supporter_vert": {"type": "supporter", "voice": "fr-FR-HenriNeural", "rate": "+14%", "pitch": "+7Hz",
                       "colors": ["#00853f", "#fdef42"], "skin": "#8d5524", "hair": "beard", "height": 0.95},
    "supporter_bleu": {"type": "supporter", "voice": "fr-FR-DeniseNeural", "rate": "+10%", "pitch": "+0Hz",
                       "colors": ["#1d3c8f", "#ffffff"], "skin": "#f1c27d", "hair": "ponytail", "height": 0.92},
    "yanis": {"type": "person", "voice": "fr-FR-RemyMultilingualNeural", "rate": "+6%", "pitch": "+0Hz",
              "colors": ["#2f5d8a", "#e8e8e8"], "skin": "#e0ac69", "hair": "curly", "height": 1.0},
    "nadia": {"type": "person", "voice": "fr-FR-VivienneMultilingualNeural", "rate": "+0%", "pitch": "-2Hz",
              "colors": ["#7b2d5b", "#f2c94c"], "skin": "#c68642", "hair": "scarf", "height": 0.9},
    "amar": {"type": "person", "voice": "fr-FR-HenriNeural", "rate": "-4%", "pitch": "-10Hz",
             "colors": ["#4a4a4a", "#c9a227"], "skin": "#a0522d", "hair": "grey_moustache", "height": 0.98},
    "sofiane": {"type": "person", "voice": "fr-FR-HenriNeural", "rate": "+12%", "pitch": "+6Hz",
                "colors": ["#1b7f5f", "#ffffff"], "skin": "#8d5524", "hair": "cap", "height": 1.02},
}
DEFAULT_CAST = {"football": ["supporter_rouge", "lion", "supporter_vert"],
                "series": ["nadia", "yanis", "sofiane"],
                "trend": ["supporter_bleu", "lion", "supporter_rouge"]}


def blender_bin() -> str | None:
    b = os.getenv("BLENDER_BIN") or shutil.which("blender")
    return b if b and Path(b).exists() else None


def prepare_cast(script: dict) -> list[dict]:
    """Choisit la distribution et attribue un orateur + une voix à chaque scène."""
    mode = script.get("mode", "football")
    ids = []
    for c in script.get("cast", []):
        cid = str(c.get("id", "")).lower()
        if cid in LIBRARY and cid not in ids:
            ids.append(cid)
    if not ids:
        ids = DEFAULT_CAST.get(mode, DEFAULT_CAST["football"])
    ids = ids[:4]
    cast = []
    for cid in ids:
        c = dict(LIBRARY[cid])
        c["id"] = cid
        over = next((x for x in script.get("cast", []) if str(x.get("id", "")).lower() == cid), {})
        if isinstance(over.get("colors"), list) and len(over["colors"]) >= 2:
            c["colors"] = over["colors"]
        cast.append(c)
    voices = {c["id"]: c["voice"] for c in cast}
    for i, sc in enumerate(script["scenes"]):
        sp = str(sc.get("speaker", "")).lower()
        if sp not in voices:
            sp = ids[i % len(ids)] if mode != "series" else ids[min(1, len(ids) - 1)]
        sc["speaker"] = sp
        sc["voice"] = voices[sp]
        sc["rate"] = LIBRARY[sp].get("rate", "")
        sc["pitch"] = LIBRARY[sp].get("pitch", "")
    return cast


def envelope(audio: str, frames: int, fps: int) -> list[float]:
    pcm = subprocess.run(["ffmpeg", "-v", "error", "-i", audio, "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
    hop = 16000 // fps
    out = []
    for f in range(frames):
        seg = x[f * hop:(f + 1) * hop]
        out.append(float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0)
    a = np.array(out)
    if a.max() > 0:
        a = np.clip(a / (np.percentile(a, 95) + 1e-6), 0, 1)
    a = np.convolve(a, [0.25, 0.5, 0.25], mode="same")  # bouche plus douce
    return [round(float(v), 3) for v in a]


def build_spec(script: dict, scenes: list[dict], cast: list[dict], fps: int, w: int, h: int) -> dict:
    from . import lipsync
    total = int(round(sum(s["duration"] for s in scenes) * fps))
    env = {c["id"]: [0.0] * total for c in cast}
    vis = {c["id"]: ["X"] * total for c in cast}
    speaker_at, emo_at, rea_at, ges_at = [""] * total, [""] * total, [""] * total, [""] * total
    shots, start = [], 0
    prev = scenes[0]["speaker"]
    for i, sc in enumerate(scenes):
        n = int(round(sc["duration"] * fps))
        n = min(n, total - start)
        sp = sc["speaker"]
        env[sp][start:start + n] = envelope(sc["audio"], n, fps)
        vis[sp][start:start + n] = list(lipsync.visemes(sc["audio"], n, fps, sc.get("narration", "")))
        speaker_at[start:start + n] = [sp] * n
        emo_at[start:start + n] = [sc.get("emotion", "neutre")] * n
        rea_at[start:start + n] = [sc.get("reaction", "neutre")] * n
        ges_at[start:start + n] = [sc.get("gesture", "explique")] * n
        if i == 0:
            kinds = ["close"] if n < 3.5 * fps else ["close", "wide_push"]   # accroche : gros plan direct
        elif i == len(scenes) - 1:
            kinds = ["close", "wide"]
        else:
            kinds = [["close", "medium", "low", "over"][i % 4]]
            if n > 5.0 * fps:  # longue réplique : plan de réaction ou plan à deux au milieu
                kinds += [["reaction", "two", "close"][i % 3]]
        cut = start
        for k, kind in enumerate(kinds):
            end = start + n - 1 if k == len(kinds) - 1 else start + int(n * (0.55 if len(kinds) == 2 else 1))
            listener = prev if prev != sp else next((c["id"] for c in cast if c["id"] != sp), sp)
            shots.append({"start": cut, "end": max(cut, end), "speaker": sp, "listener": listener, "type": kind})
            cut = end + 1
        prev = sp
        start += n
    last_start = total - int(round(scenes[-1]["duration"] * fps))
    cheer = list(range(max(0, last_start), total)) if script.get("mode") == "football" else []
    crowd = [c["colors"][0] for c in cast if c["type"] == "supporter"][:2] or ["#c1272d", "#006233"]
    emph = [int(round(sum(x["duration"] for x in scenes[:i]) * fps)) for i, x in enumerate(scenes) if x.get("onscreen")]
    return {"fps": fps, "width": w, "height": h, "total_frames": total, "cast": cast,
            "setting": script.get("setting") or {"series": "apartment", "trend": "street"}.get(
                script.get("mode"), "stadium"), "emphasis": emph,
            "envelopes": env, "visemes": {k: "".join(v) for k, v in vis.items()},
            "speaker_at": speaker_at, "emotion_at": emo_at, "reaction_at": rea_at, "gesture_at": ges_at,
            "shots": shots, "cheer_frames": cheer, "crowd_colors": crowd + ["#ffffff"],
            "samples": int(os.getenv("RENDER_SAMPLES", "16")), "seed": abs(hash(script.get("title", ""))) % 1000}


# Qualité visée : vraie HD verticale, 25 images/s réellement rendues (aucun agrandissement)
FPS3D = int(os.getenv("RENDER_FPS", "25"))
SAMPLES_MAX, SAMPLES_MIN = 24, 8
MAX_JOBS = int(os.getenv("RENDER_JOBS_MAX", "20"))        # machines GitHub en parallèle (gratuit, dépôt public)
JOB_MINUTES = float(os.getenv("RENDER_JOB_MINUTES", "150"))  # durée visée par machine


def _run_blender(spec: dict, workdir: Path, frames: Path, timeout_s: int, name: str = "spec.json"):
    spec_path = workdir / name
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    frames.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run([blender_bin(), "-b", "--factory-startup", "-noaudio", "-P", str(SCENE_SCRIPT), "--",
                            str(spec_path), str(frames)], capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Rendu 3D arrêté : plus de {timeout_s // 60} min")
    if r.returncode != 0 or not any(frames.glob("f_*.jpg")):
        raise RuntimeError("Rendu Blender échoué :\n" + (r.stdout[-2500:] + r.stderr[-2500:]))
    return r


def plan(script: dict, scenes: list[dict], cast: list[dict], workdir: Path, jobs_max: int = MAX_JOBS) -> dict:
    """Prépare le rendu : spec complète + test de vitesse en vraie HD, puis choix du nombre de machines et
    du nombre d'échantillons pour tenir dans le temps imparti. Écrit workdir/render_plan.json."""
    import time
    W, H = int(os.getenv("RENDER_WIDTH", config.WIDTH)), int(os.getenv("RENDER_HEIGHT", config.HEIGHT))
    spec = build_spec(script, scenes, cast, FPS3D, W, H)
    total = spec["total_frames"]
    test = dict(spec, samples=SAMPLES_MAX, preview_frames=[total // 3, total // 3 + 1, total // 3 + 2])
    frames = workdir / "speedtest"
    t0 = time.time()
    _run_blender(test, workdir, frames, timeout_s=1800, name="spec_test.json")
    elapsed = time.time() - t0
    stamps = sorted(f.stat().st_mtime for f in frames.glob("f_*.jpg"))
    per = (stamps[-1] - stamps[0]) / max(1, len(stamps) - 1) if len(stamps) >= 2 else elapsed / 3
    per *= 1.15  # marge
    setup = max(60.0, elapsed - per * len(stamps))
    shutil.rmtree(frames, ignore_errors=True)
    budget = JOB_MINUTES * 60 - setup - 300
    samples = SAMPLES_MAX
    jobs = min(jobs_max, max(1, math.ceil(per * total / budget)))
    while per * samples / SAMPLES_MAX * total / jobs > budget and samples > SAMPLES_MIN:
        samples -= 2
    est = per * samples / SAMPLES_MAX * total / jobs + setup
    spec["samples"] = samples
    (workdir / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    p = {"jobs": jobs, "samples": samples, "fps": FPS3D, "frames": total, "sec_per_frame": round(per, 1),
         "minutes_per_job": round(est / 60), "width": W, "height": H}
    (workdir / "render_plan.json").write_text(json.dumps(p), encoding="utf-8")
    print(f"   Test de vitesse HD : {per:.0f} s par image à {SAMPLES_MAX} échantillons (+{setup:.0f} s de préparation)")
    print(f"   Plan : {total} images {W}x{H} à {FPS3D} i/s, {samples} échantillons, "
          f"{jobs} machine(s) en parallèle, environ {est / 60:.0f} min chacune")
    return p


def render_chunk(workdir: Path, index: int, jobs: int) -> Path:
    """Rend la tranche n° index (0..jobs-1) et l'encode en petite vidéo sans perte visible."""
    spec = json.loads((workdir / "spec.json").read_text(encoding="utf-8"))
    total = spec["total_frames"]
    size = math.ceil(total / jobs)
    a, b = index * size + 1, min(total, (index + 1) * size)
    frames = workdir / f"frames_{index:02d}"
    shutil.rmtree(frames, ignore_errors=True)
    spec.update(frame_start=a, frame_end=b)
    _run_blender(spec, workdir, frames, timeout_s=int(JOB_MINUTES * 60 * 1.6), name=f"spec_{index:02d}.json")
    out = workdir / f"chunk_{index:02d}.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", str(spec["fps"]), "-start_number", str(a),
                    "-i", str(frames / "f_%04d.jpg"), "-c:v", "libx264", "-preset", "slow", "-crf", "14",
                    "-pix_fmt", "yuv420p", "-r", str(spec["fps"]), str(out)], check=True)
    shutil.rmtree(frames, ignore_errors=True)
    print(f"   Tranche {index + 1}/{jobs} : images {a} à {b}")
    return out


def assemble(workdir: Path, chunks: list[Path]) -> Path:
    """Recolle les tranches dans l'ordre et applique l'étalonnage final (contraste, vignettage léger)."""
    lst = workdir / "chunks.txt"
    lst.write_text("".join(f"file '{c}'\n" for c in sorted(chunks)), encoding="utf-8")
    out = workdir / "video_noaudio.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                    "-vf", "eq=saturation=1.12:contrast=1.04,vignette=angle=0.35",
                    "-c:v", "libx264", "-preset", "slow", "-crf", "15", "-pix_fmt", "yuv420p", str(out)], check=True)
    return out


def render(script: dict, scenes: list[dict], cast: list[dict], workdir: Path) -> Path:
    """Rendu complet sur une seule machine (tests locaux) : plan + toutes les tranches + assemblage."""
    if not blender_bin():
        raise RuntimeError("Blender introuvable (variable BLENDER_BIN)")
    p = plan(script, scenes, cast, workdir, jobs_max=1)
    return assemble(workdir, [render_chunk(workdir, 0, 1)])


# ---------------------------------------------------------------- effets sonores (générés, libres de droits)
def _write_wav(path: Path, x: np.ndarray, sr: int):
    x = np.clip(x, -1, 1)
    st = (np.stack([x, x], axis=1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(st.tobytes())


def soundscape(scenes: list[dict], mode: str, dest: Path, sr: int = 32000) -> Path:
    """Ambiance de stade (bruit filtré qui ondule), sifflet au début, clameur à la fin, petits « swoosh »
    aux changements de plan. Tout est synthétisé : aucun problème de droits."""
    total = sum(s["duration"] for s in scenes)
    n = int(total * sr)
    rng = np.random.default_rng(3)
    t = np.arange(n) / sr
    out = np.zeros(n, dtype=np.float32)
    if mode in ("football", "trend"):
        noise = rng.standard_normal(n).astype(np.float32)
        # bruit « brun » doux (foule lointaine)
        crowd = np.cumsum(noise)
        crowd -= np.convolve(crowd, np.ones(4000) / 4000, mode="same")
        crowd /= np.abs(crowd).max() + 1e-6
        swell = 0.55 + 0.25 * np.sin(2 * np.pi * t / 7.0) + 0.2 * np.sin(2 * np.pi * t / 2.9)
        out += 0.10 * crowd * swell
        # sifflet d'arbitre
        dur = 0.7
        m = t < dur
        trill = 1 + 0.5 * np.sign(np.sin(2 * np.pi * 28 * t[m]))
        out[m] += 0.22 * np.sin(2 * np.pi * 2900 * t[m]) * trill * np.minimum(1, (dur - t[m]) * 8)
        # clameur sur la dernière scène
        last = scenes[-1]["duration"]
        s0 = int((total - last) * sr)
        k = np.arange(n - s0) / sr
        cheer = rng.standard_normal(n - s0) * np.minimum(1, k / 0.6) * np.exp(-np.maximum(0, k - last + 1.2) * 2)
        out[s0:] += 0.12 * cheer.astype(np.float32)
    # swoosh aux changements de plan
    acc = 0.0
    for sc in scenes[:-1]:
        acc += sc["duration"]
        s0, L = int((acc - 0.12) * sr), int(0.25 * sr)
        if 0 <= s0 < n - L:
            win = np.hanning(L)
            sw = rng.standard_normal(L) * win
            sw = np.convolve(sw, np.ones(12) / 12, mode="same")
            out[s0:s0 + L] += 0.18 * sw.astype(np.float32)
    _write_wav(dest, out, sr)
    return dest
