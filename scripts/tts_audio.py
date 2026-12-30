#!/usr/bin/env python3
"""Optional offline/CLI TTS synthesis for TOEFL Doc2Anki media packaging."""

import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_EDGE_VOICE = "en-US-AriaNeural"
DEFAULT_EDGE_RATE = "-12%"
MACOS_PREFERRED_VOICES = (
    "Ava (Premium)",
    "Ava (Enhanced)",
    "Zoe (Premium)",
    "Zoe (Enhanced)",
    "Samantha (Enhanced)",
    "Samantha",
)
DEFAULT_MACOS_VOICE = "Ava (Premium)"
DEFAULT_MACOS_RATE = 150
DEFAULT_MACOS_PHRASE_RATE = 145
MIN_VALID_AUDIO_BYTES = 1024
MIN_VALID_AUDIO_DURATION = 0.15

TTS_PRESETS = {
    "ava-vocab": {
        "engine": "macos",
        "voice": "Ava (Premium)",
        "fallback_voices": MACOS_PREFERRED_VOICES,
        "rate": 150,
        "phrase_rate": 145,
        "mp3_qscale": 2,
        "lead_in_ms": 60,
        "description": (
            "Offline macOS Ava (Premium) vocabulary preset "
            "(150 WPM words / 145 WPM phrases, 60ms lead-in, HQ MP3)"
        ),
    },
    "ava-slow": {
        "engine": "macos",
        "voice": "Ava (Premium)",
        "fallback_voices": MACOS_PREFERRED_VOICES,
        "rate": 135,
        "phrase_rate": 130,
        "mp3_qscale": 2,
        "lead_in_ms": 60,
        "description": (
            "Slower macOS Ava (Premium) preset "
            "(135 WPM words / 130 WPM phrases, 60ms lead-in, HQ MP3)"
        ),
    },
}

_VOICE_LINE_RE = re.compile(r"^(.+?)\s{2,}[a-z]{2}_[A-Z]{2}\b")


def list_macos_voices():
    """Return installed macOS voice names from `say -v '?'` (empty if unavailable)."""
    if sys.platform != "darwin":
        return []
    say_bin = shutil.which("say")
    if not say_bin:
        return []
    res = subprocess.run([say_bin, "-v", "?"], capture_output=True, text=True)
    if res.returncode != 0:
        return []
    voices = []
    seen = set()
    for line in res.stdout.splitlines():
        m = _VOICE_LINE_RE.match(line.strip())
        if m:
            name = m.group(1).strip()
            if name and name not in seen:
                seen.add(name)
                voices.append(name)
    return voices


def resolve_macos_voice(preferred=None, fallback_voices=MACOS_PREFERRED_VOICES, strict=False):
    """Pick an installed macOS voice, preferring Ava (Premium) and other natural voices."""
    installed = list_macos_voices()
    installed_set = set(installed)

    if preferred:
        if preferred in installed_set:
            return preferred
        if strict:
            sample = ", ".join(installed[:10]) if installed else "(none detected)"
            raise RuntimeError(
                f"macOS voice {preferred!r} not found. Installed voices include: {sample}"
            )
        if not installed:
            return preferred

    for candidate in fallback_voices:
        if candidate in installed_set:
            return candidate
    if installed:
        return installed[0]
    return preferred or "Samantha"


def available_engine(preferred="auto"):
    """Return 'edge' or 'macos' based on local environment availability."""
    has_edge = bool(shutil.which("edge-tts") or importlib.util.find_spec("edge_tts"))
    has_macos = (
        sys.platform == "darwin"
        and bool(shutil.which("say"))
        and bool(shutil.which("ffmpeg") or shutil.which("afconvert"))
    )
    if preferred == "edge":
        if not has_edge:
            raise RuntimeError("edge-tts not found. Install it or use --with-tts macos.")
        return "edge"
    if preferred == "macos":
        if not has_macos:
            raise RuntimeError("macOS TTS requires 'say' plus 'ffmpeg' or 'afconvert'.")
        return "macos"
    if preferred != "auto":
        raise ValueError(f"Unsupported TTS engine: {preferred!r}")
    if has_edge:
        return "edge"
    if has_macos:
        return "macos"
    raise RuntimeError(
        "No TTS engine available. Install edge-tts or run on macOS with say + ffmpeg/afconvert."
    )


def audio_filename(word, ext=".mp3", profile_key=None):
    """Deterministic ASCII filename safe for Anki media and [sound:...] validation."""
    cleaned = " ".join(word.strip().split()).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")[:32] or "word"
    hash_input = cleaned if profile_key is None else f"{cleaned}\0{profile_key}"
    digest = hashlib.sha1(hash_input.encode("utf-8")).hexdigest()[:8]
    return f"toefl-tts-{slug}-{digest}{ext}"


def validate_audio_file(path, engine="macos"):
    """Verify generated audio is non-trivial and decodable; remove corrupt files on failure."""
    target = Path(path)
    sandbox_hint = (
        " On macOS, running `say` inside a restricted sandbox can silently produce empty audio; "
        "run outside the sandbox."
        if engine == "macos"
        else ""
    )
    if not target.is_file():
        raise RuntimeError(f"TTS audio file missing: {target}.{sandbox_hint}")
    size = target.stat().st_size
    if size < MIN_VALID_AUDIO_BYTES:
        target.unlink(missing_ok=True)
        raise RuntimeError(
            f"TTS produced invalid/too-small audio ({size} bytes < {MIN_VALID_AUDIO_BYTES}): "
            f"{target.name}.{sandbox_hint}"
        )
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        res = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_name",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(target),
            ],
            capture_output=True,
            text=True,
        )
        duration = 0.0
        streams = []
        if res.returncode == 0:
            try:
                info = json.loads(res.stdout or "{}")
                streams = info.get("streams") or []
                duration = float((info.get("format") or {}).get("duration") or 0.0)
            except (ValueError, TypeError):
                streams = []
        if res.returncode != 0 or not streams or duration < MIN_VALID_AUDIO_DURATION:
            target.unlink(missing_ok=True)
            detail = (res.stderr or "").strip() or f"streams={len(streams)}, duration={duration:.3f}s"
            raise RuntimeError(
                f"TTS audio failed ffprobe integrity check ({detail}): {target.name}.{sandbox_hint}"
            )


def _run_edge(word, target, voice, rate=None):
    voice_name = voice or DEFAULT_EDGE_VOICE
    exe = shutil.which("edge-tts")
    cmd = [exe] if exe else [sys.executable, "-m", "edge_tts"]
    cmd += ["--voice", voice_name]
    if rate is not None and str(rate).strip():
        cmd.append(f"--rate={str(rate).strip()}")
    cmd += ["--text", word, "--write-media", str(target)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"edge-tts failed for {word!r}: {res.stderr.strip()}")


def _run_macos(word, target, voice, rate=None, mp3_qscale=2, lead_in_ms=60):
    voice_name = voice or DEFAULT_MACOS_VOICE
    say_bin = shutil.which("say")
    ffmpeg_bin = shutil.which("ffmpeg")
    afconvert_bin = shutil.which("afconvert")
    with tempfile.TemporaryDirectory() as tmp:
        aiff_path = Path(tmp) / "speech.aiff"
        say_cmd = [say_bin, "-v", voice_name]
        if rate is not None:
            say_cmd += ["-r", str(int(rate))]
        say_cmd += ["-o", str(aiff_path), "--", word]
        res = subprocess.run(say_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"macOS say failed for {word!r}: {res.stderr.strip()}")
        if target.suffix == ".mp3" and ffmpeg_bin:
            ff_cmd = [ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(aiff_path)]
            if lead_in_ms and int(lead_in_ms) > 0:
                ff_cmd += ["-af", f"adelay={int(lead_in_ms)}:all=1"]
            ff_cmd += ["-codec:a", "libmp3lame", "-qscale:a", str(int(mp3_qscale)), str(target)]
            conv = subprocess.run(ff_cmd, capture_output=True, text=True)
        elif afconvert_bin:
            conv = subprocess.run(
                [afconvert_bin, "-f", "m4af", "-d", "aac", str(aiff_path), str(target)],
                capture_output=True,
                text=True,
            )
        else:
            raise RuntimeError("No audio converter found (ffmpeg or afconvert required).")
        if conv.returncode != 0:
            raise RuntimeError(f"Audio conversion failed for {word!r}: {conv.stderr.strip()}")


def resolve_tts_settings(word, engine="auto", voice=None, rate=None, preset=None):
    """Resolve effective engine, voice, rate, encoding quality, and lead-in padding."""
    preset_cfg = None
    if preset is not None:
        if preset not in TTS_PRESETS:
            raise ValueError(f"Unknown TTS preset {preset!r}. Available: {', '.join(sorted(TTS_PRESETS))}")
        preset_cfg = TTS_PRESETS[preset]

    requested_engine = preset_cfg["engine"] if (preset_cfg and engine == "auto") else engine
    resolved = available_engine(requested_engine)
    is_phrase = " " in word.strip()

    if resolved == "macos":
        if voice:
            effective_voice = resolve_macos_voice(voice, strict=True)
        elif preset_cfg:
            effective_voice = resolve_macos_voice(
                preset_cfg.get("voice"),
                fallback_voices=preset_cfg.get("fallback_voices", MACOS_PREFERRED_VOICES),
                strict=False,
            )
        else:
            effective_voice = resolve_macos_voice(None, fallback_voices=MACOS_PREFERRED_VOICES, strict=False)

        if rate is not None:
            effective_rate = int(rate)
        elif preset_cfg:
            effective_rate = int(preset_cfg["phrase_rate"] if is_phrase else preset_cfg["rate"])
        else:
            effective_rate = DEFAULT_MACOS_PHRASE_RATE if is_phrase else DEFAULT_MACOS_RATE

        mp3_qscale = int(preset_cfg.get("mp3_qscale", 2)) if preset_cfg else 2
        lead_in_ms = int(preset_cfg.get("lead_in_ms", 60)) if preset_cfg else 60
        ext = ".mp3" if shutil.which("ffmpeg") else ".m4a"
    else:
        effective_voice = voice or (preset_cfg.get("edge_voice") if preset_cfg else None) or DEFAULT_EDGE_VOICE
        if rate is not None:
            effective_rate = str(rate).strip()
        elif preset_cfg and preset_cfg.get("edge_rate"):
            effective_rate = str(preset_cfg["edge_rate"]).strip()
        else:
            effective_rate = DEFAULT_EDGE_RATE
        mp3_qscale = 0
        lead_in_ms = 0
        ext = ".mp3"

    profile_key = f"{resolved}:{effective_voice}:{effective_rate}:q{mp3_qscale}:pad{lead_in_ms}"
    return {
        "engine": resolved,
        "voice": effective_voice,
        "rate": effective_rate,
        "mp3_qscale": mp3_qscale,
        "lead_in_ms": lead_in_ms,
        "ext": ext,
        "profile_key": profile_key,
    }


def synthesize_word(word, out_dir, engine="auto", voice=None, cache_dir=None, rate=None, preset=None):
    """Synthesize pronunciation audio for a single word/phrase and return its file Path."""
    cfg = resolve_tts_settings(word, engine=engine, voice=voice, rate=rate, preset=preset)
    fname = audio_filename(word, ext=cfg["ext"], profile_key=cfg["profile_key"])

    out_path = Path(out_dir) / fname
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path = Path(cache_dir) / fname if cache_dir else None

    if cache_path and cache_path.is_file():
        try:
            validate_audio_file(cache_path, engine=cfg["engine"])
        except RuntimeError:
            pass
        else:
            shutil.copy2(cache_path, out_path)
            return out_path

    if cfg["engine"] == "edge":
        _run_edge(word, out_path, cfg["voice"], rate=cfg["rate"])
    else:
        _run_macos(
            word,
            out_path,
            cfg["voice"],
            rate=cfg["rate"],
            mp3_qscale=cfg["mp3_qscale"],
            lead_in_ms=cfg["lead_in_ms"],
        )

    validate_audio_file(out_path, engine=cfg["engine"])

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_path, cache_path)
    return out_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list-presets", action="store_true", help="List built-in TTS presets and exit")
    parser.add_argument("--preset", choices=tuple(TTS_PRESETS), help="Built-in TTS preset (e.g. ava-vocab)")
    parser.add_argument("--engine", default="auto", choices=("auto", "edge", "macos"))
    parser.add_argument("--voice", help="Override voice name")
    parser.add_argument("--rate", help="Override speaking rate (WPM for macOS, e.g. 150; percent for edge, e.g. -12%%)")
    parser.add_argument("--out-dir", default=".", help="Output directory for generated audio files")
    parser.add_argument("--cache-dir", help="Optional reusable TTS cache directory")
    parser.add_argument("words", nargs="*", help="Words or phrases to synthesize")
    args = parser.parse_args()

    if args.list_presets:
        for name, cfg in TTS_PRESETS.items():
            print(f"{name}: {cfg['description']}")
        return
    if not args.words:
        parser.error("Provide one or more words/phrases to synthesize, or pass --list-presets.")

    try:
        for word in args.words:
            cfg = resolve_tts_settings(
                word,
                engine=args.engine,
                voice=args.voice,
                rate=args.rate,
                preset=args.preset,
            )
            path = synthesize_word(
                word,
                args.out_dir,
                engine=args.engine,
                voice=args.voice,
                cache_dir=args.cache_dir,
                rate=args.rate,
                preset=args.preset,
            )
            print(
                f"{word!r} -> {path} ({path.stat().st_size} bytes | "
                f"{cfg['engine']} / {cfg['voice']} / rate={cfg['rate']})"
            )
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
