"""Usine à vidéos TikTok — exécution quotidienne.

    python main.py                 # vidéo du jour (série ou tendance selon le jour)
    python main.py --mode series   # forcer un épisode de la série
    python main.py --mode trend    # forcer un sujet tendance
    python main.py --check         # vérifier Gemini et Telegram sans rien produire
    OFFLINE=1 python main.py       # test sans réseau (voix muette, visuels générés)
"""
import argparse
import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app import (aistudio, analytics, animation3d, config, lipsync, music, publish, render, scriptgen, subtitles,
                 tiktok_post, trends, tts, visuals)


def check() -> int:
    print("Vérification de la configuration (aucune valeur secrète n'est affichée)")
    print(f" - Gemini : {'clé présente' if config.GEMINI_API_KEY else 'clé absente (relais gratuit utilisé)'}")
    if not config.OFFLINE:
        for name, fn in scriptgen.providers():
            try:
                fn('Réponds uniquement {"ok": true} en JSON.')
                print(f" - Texte {name} : OK")
            except Exception as e:
                print(f" - Texte {name} : indisponible ({str(e)[:150]})")
    print(f" - Telegram : {publish.check()}")
    print(f" - Pexels (secours) : {'clé présente' if config.PEXELS_API_KEY else 'absente (facultatif)'}")
    print(f" - Blender : {animation3d.blender_bin() or 'absent (mode images)'}")
    return 0


def resend(video: Path) -> int:
    """Relance automatique : envoie la dernière vidéo pas encore reçue sur Telegram."""
    hist = analytics.load_history()
    todo = [h for h in hist if not h.get("telegram")]
    if not todo or not video.exists():
        print("rien à renvoyer")
        return 0
    h = todo[-1]
    post = {"title": h["title"], "caption": h["caption"], "best_time": h.get("best_time", "19:00")}
    if not publish.send_telegram(video, post, f"📦 Vidéo du {h['date']} ({h.get('duration', '?')} s)"):
        print("Telegram toujours indisponible")
        return 0
    for x in hist:
        if x.get("date") <= h["date"]:
            x["telegram"] = True
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    analytics.HISTORY.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ vidéo du {h['date']} envoyée")
    return 0


def fit_duration(script: dict, scenes: list[dict]) -> list[dict]:
    """Au-delà de 90 s, retire des scènes du milieu (jamais l'accroche ni la fin)."""
    hi = config.TARGET_SECONDS[1]
    while sum(s["duration"] for s in scenes) > hi and len(scenes) > 6:
        i = max(range(2, len(scenes) - 2), key=lambda k: scenes[k]["duration"] if not scenes[k].get("onscreen")
                else scenes[k]["duration"] * 0.7)
        print(f"   → scène {i + 1} retirée pour rester sous {hi} s")
        scenes.pop(i)
    script["scenes"] = scenes
    return scenes


def _workdir(reuse: bool = False) -> Path:
    """Dossier de la vidéo du jour ; les étapes « render » et « finish » reprennent celui de « prepare »."""
    slug = datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d")
    ptr = config.OUT_DIR / "current.txt"
    if reuse and ptr.exists():
        slug = ptr.read_text().strip()
    return config.OUT_DIR / slug


def prepare(args) -> dict:
    """Tendances, script, voix, durée. Renvoie le contexte de production (sauvegardé dans work/state.json)."""
    t0 = time.time()
    out = _workdir()
    slug = out.name
    work = out / "work"
    work.mkdir(parents=True, exist_ok=True)
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    (config.OUT_DIR / "current.txt").write_text(slug)

    print("1/6 Tendances du jour…")
    cands = trends.get_trends()
    history = analytics.load_history()
    lo, hi = config.TARGET_SECONDS
    feedback = ""
    for attempt in range(3):
        print("2/6 Script…")
        if args.script:
            script = scriptgen._validate(json.loads(Path(args.script).read_text(encoding="utf-8")))
        else:
            script = scriptgen.generate(cands, history, analytics.insights(), args.mode, feedback)
        print(f"   → {script['title']} ({script.get('mode')}, {len(script['scenes'])} scènes, "
              f"{scriptgen.word_count(script)} mots, décor {script.get('setting')}, "
              f"texte : {script.get('source', '?')})")
        cast = (aistudio if config.ENGINE == "ia" else animation3d).prepare_cast(script)  # orateur + voix
        print("3/6 Voix off…")
        scenes = tts.synthesize(script["scenes"], work)
        total = sum(s["duration"] for s in scenes)
        print(f"   → durée {total:.1f} s")
        if total >= lo or args.script or config.OFFLINE or script.get("source") == "secours":
            break
        words = scriptgen.word_count(script)
        need = int(words * (lo + 8) / max(total, 1))
        feedback = (f"ATTENTION : ton script précédent ne durait que {total:.0f} secondes ({words} mots). "
                    f"Écris-en un autre d'au moins {need} mots (vise {lo + 8} secondes).")
        print(f"   ⚠️ trop court, nouveau script demandé ({need} mots visés)")
    scenes = fit_duration(script, scenes)
    (out / "script.json").write_text(json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8")
    ctx = {"slug": slug, "script": script, "scenes": scenes, "cast": cast, "t0": t0,
           "history_len": len(history), "music": args.music}
    (work / "state.json").write_text(json.dumps(ctx, ensure_ascii=False), encoding="utf-8")
    return ctx


def load_ctx() -> dict:
    return json.loads((_workdir(True) / "work" / "state.json").read_text(encoding="utf-8"))


def finish(ctx: dict, track, engine: str) -> int:
    """Sous-titres, sons, montage, copie privée, Telegram, historique."""
    slug, script, scenes = ctx["slug"], ctx["script"], ctx["scenes"]
    out = config.OUT_DIR / slug
    work = out / "work"
    lo, hi = config.TARGET_SECONDS
    total = sum(s["duration"] for s in scenes)
    if track is None:
        print("4/6 Images et séquences…")
        scenes = visuals.fetch_all(scenes, work)
    print("5/6 Sous-titres, sons et montage…")
    sfx = animation3d.soundscape(scenes, script.get("mode", "football"), work / "sfx.wav")
    ass = subtitles.build(script, scenes, work / "subs.ass")
    subtitles.build_srt(scenes, out / "sous-titres.srt")
    video = out / f"tiktok_{slug}.mp4"
    bgm = Path(ctx["music"]) if ctx.get("music") else None
    if bgm is None and os.getenv("MUSIC", "1") == "1":
        bgm = music.make(total + 1, script.get("mode", "football"), work / "music.wav", seed=ctx.get("history_len", 0))
    render.render(scenes, ass, video, work, bgm, video=track, sfx=sfx)
    script["engine"] = engine

    print("6/6 Publication préparée…")
    post = publish.write_post(script, video, out / "publication.json")
    warn = ""
    if total < lo:
        warn = f"⚠️ Vidéo de {total:.0f} s : plus courte que prévu ({lo}-{hi} s)."
    # Dépôt TikTok en PRIVÉ : uniquement si explicitement activé (TIKTOK_PRIVATE_UPLOAD=1).
    # Rien n'est jamais rendu public sans ta validation.
    tk = {"status": "désactivé (publication manuelle après validation)"}
    if os.getenv("TIKTOK_PRIVATE_UPLOAD", "0") == "1" and tiktok_post.configured():
        print("   → dépôt en PRIVÉ sur TikTok…")
        try:
            tk = tiktok_post.post_private(video, post["caption"])
            print(f"   → TikTok : {tk['status']} (compte {tk.get('account')})")
        except Exception as e:
            tk = {"status": f"échec : {e}"}
            print(f"   ⚠️ TikTok : {e}")
    post["tiktok"] = tk
    (out / "publication.json").write_text(json.dumps(post, ensure_ascii=False, indent=2), encoding="utf-8")
    if tk["status"] in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX"):
        warn = ("✅ Déposée en PRIVÉ sur ton compte TikTok. Pour valider : TikTok → Profil → "
                "la vidéo (cadenas) → ⋯ → Paramètres de confidentialité → « Tout le monde ».\n" + warn).strip()
    print(f"   → vidéo : {total:.1f} s, {video.stat().st_size / 1e6:.1f} Mo, moteur {engine}")
    sent = publish.send_telegram(video, post, warn)
    print(f"   → Telegram : {'envoyée ✅' if sent else 'NON envoyée ❌'}")
    gh_out = os.getenv("GITHUB_OUTPUT")
    if gh_out:  # informe le workflow (copie privée, alerte si Telegram échoue)
        with open(gh_out, "a", encoding="utf-8") as f:
            f.write(f"telegram={'ok' if sent else 'echec'}\nvideo={video}\ntitle={script['title']}\n"
                    f"duration={total:.0f}\nsource={script.get('source', '?')}\n")
    analytics.add_history({"date": slug, "title": script["title"], "topic": script.get("topic"),
                           "mode": script.get("mode"), "engine": engine, "duration": round(total, 1),
                           "video": str(video.relative_to(config.ROOT)) if video.is_relative_to(config.ROOT) else str(video),
                           "caption": post["caption"], "best_time": post["best_time"],
                           "status": "en attente de validation", "telegram": sent,
                           "text_source": script.get("source"),
                           "tiktok": tk.get("status")})
    shutil.rmtree(work, ignore_errors=True)
    print(f"✅ Terminé : {video}")
    if os.getenv("REQUIRE_TELEGRAM") == "1" and not sent:
        print("❌ La vidéo est prête mais n'a pas pu être envoyée sur Telegram")
        return 2
    return 0


def _gh_output(**kw):
    gh_out = os.getenv("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as f:
            for k, v in kw.items():
                f.write(f"{k}={v}\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["football", "series", "trend"])
    ap.add_argument("--script", help="script JSON déjà écrit (optionnel)")
    ap.add_argument("--music", help="musique libre de droits en fond (optionnel)")
    ap.add_argument("--check", action="store_true", help="vérifie Gemini et Telegram puis s'arrête")
    ap.add_argument("--resend", help="renvoie sur Telegram une vidéo déjà produite (dernière non reçue)")
    ap.add_argument("--stage", choices=["prepare", "render", "finish"],
                    help="production répartie sur plusieurs machines (GitHub Actions)")
    ap.add_argument("--chunk", type=int, default=0)
    ap.add_argument("--jobs", type=int, default=1)
    args = ap.parse_args()
    if args.check:
        return check()
    if args.resend:
        return resend(Path(args.resend))

    use3d = config.ENGINE == "blender" and animation3d.blender_bin() is not None
    if args.stage == "prepare":
        ctx = prepare(args)
        work = config.OUT_DIR / ctx["slug"] / "work"
        jobs = 0
        if use3d:
            print("4/6 Préparation du rendu 3D (synchro labiale : " + lipsync.engine() + ")…")
            try:
                p = animation3d.plan(ctx["script"], ctx["scenes"], ctx["cast"], work)
                jobs = p["jobs"]
            except Exception as e:
                print(f"   ⚠️ 3D indisponible : {e}")
        _gh_output(jobs=jobs, matrix=json.dumps(list(range(jobs))), slug=ctx["slug"])
        return 0
    if args.stage == "render":
        animation3d.render_chunk(_workdir(True) / "work", args.chunk, args.jobs)
        return 0
    if args.stage == "finish":
        ctx = load_ctx()
        work = config.OUT_DIR / ctx["slug"] / "work"
        chunks = sorted(work.glob("chunk_*.mp4"))
        track, engine = None, "images"
        expected = json.loads((work / "render_plan.json").read_text())["jobs"] if (work / "render_plan.json").exists() else 0
        if chunks and len(chunks) == expected:
            track, engine = animation3d.assemble(work, chunks), "3d"
        elif expected:
            print(f"   ⚠️ {len(chunks)}/{expected} tranches 3D reçues : passage en mode images")
        return finish(ctx, track, engine)

    # tout-en-un (une seule machine)
    ctx = prepare(args)
    work = config.OUT_DIR / ctx["slug"] / "work"
    track, engine = None, "images"
    if config.ENGINE == "ia" and not config.OFFLINE:
        print("4/6 Images IA (style film d'animation) et animation des visages…")
        try:
            imgs = aistudio.generate_images(ctx["script"], ctx["scenes"], work)
            if sum(1 for p in imgs if p) >= max(1, len(imgs) // 2):
                track = aistudio.render(ctx["script"], ctx["scenes"], ctx["cast"], work, imgs)
                engine = "ia"
            else:
                print("   ⚠️ trop peu d'images IA obtenues : passage en mode images")
        except Exception as e:
            print(f"   ⚠️ moteur IA indisponible, passage en mode images : {e}")
    elif use3d:
        print("4/6 Animation 3D (Blender, synchro labiale : " + lipsync.engine() + ")…")
        try:
            track = animation3d.render(ctx["script"], ctx["scenes"], ctx["cast"], work)
            engine = "3d"
        except Exception as e:
            print(f"   ⚠️ 3D indisponible, passage en mode images : {e}")
    return finish(ctx, track, engine)


if __name__ == "__main__":
    sys.exit(main())
