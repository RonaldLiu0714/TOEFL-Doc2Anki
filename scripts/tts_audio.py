"""Optional offline/CLI TTS synthesis for TOEFL Doc2Anki media packaging."""

import hashlib
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_EDGE_VOICE = "en-US-AriaNeural"
DEFAULT_MACOS_VOICE = "Samantha"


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


def audio_filename(word, ext=".mp3"):
    """Deterministic ASCII filename safe for Anki media and [sound:...] validation."""
    cleaned = " ".join(word.strip().split()).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")[:32] or "word"
    digest = hashlib.sha1(cleaned.encode("utf-8")).hexdigest()[:8]
    return f"toefl-tts-{slug}-{digest}{ext}"


def _run_edge(word, target, voice):
    voice_name = voice or DEFAULT_EDGE_VOICE
    exe = shutil.which("edge-tts")
    cmd = [exe] if exe else [sys.executable, "-m", "edge_tts"]
    cmd += ["--voice", voice_name, "--text", word, "--write-media", str(target)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"edge-tts failed for {word!r}: {res.stderr.strip()}")


def _run_macos(word, target, voice):
    voice_name = voice or DEFAULT_MACOS_VOICE
    say_bin = shutil.which("say")
    ffmpeg_bin = shutil.which("ffmpeg")
    afconvert_bin = shutil.which("afconvert")
    with tempfile.TemporaryDirectory() as tmp:
        aiff_path = Path(tmp) / "speech.aiff"
        res = subprocess.run(
            [say_bin, "-v", voice_name, "-o", str(aiff_path), "--", word],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"macOS say failed for {word!r}: {res.stderr.strip()}")
        if target.suffix == ".mp3" and ffmpeg_bin:
            conv = subprocess.run(
                [ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(aiff_path),
                 "-codec:a", "libmp3lame", "-qscale:a", "4", str(target)],
                capture_output=True,
                text=True,
            )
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


def synthesize_word(word, out_dir, engine="auto", voice=None, cache_dir=None):
    """Synthesize pronunciation audio for a single word/phrase and return its file Path."""
    resolved = available_engine(engine)
    if resolved == "edge":
        ext = ".mp3"
    else:
        ext = ".mp3" if shutil.which("ffmpeg") else ".m4a"
    fname = audio_filename(word, ext=ext)

    out_path = Path(out_dir) / fname
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path = Path(cache_dir) / fname if cache_dir else None

    if cache_path and cache_path.is_file() and cache_path.stat().st_size > 0:
        shutil.copy2(cache_path, out_path)
        return out_path

    if resolved == "edge":
        _run_edge(word, out_path, voice)
    else:
        _run_macos(word, out_path, voice)

    if not out_path.is_file() or out_path.stat().st_size == 0:
        raise RuntimeError(f"TTS produced empty audio for {word!r}: {out_path}")

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_path, cache_path)
    return out_path
