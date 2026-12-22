"""
Domain: Huforree Studio Asset Vault Auto-Indexer, Semantic Search & Studio Audio/Image Mastering Broker.
Public: DEFAULT_VAULT_DIR, scan_and_index_vault, load_vault_catalog, search_vault, master_audio_file, export_android_mipmaps
Depends: datetime, json, os, pathlib, re, shutil, subprocess, typing, zipfile
CalledBy: routers.delivery_routes, tools.play_release
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_VAULT_DIR = Path(
    os.environ.get("STUDIO_VAULT_DIR") or (Path(__file__).resolve().parent.parent / "studio_vault")
)
INBOX_FOLDER = "00_INBOX_THA_VAO_DAY"
CATALOG_FILENAME = "catalog.json"

AUDIO_EXTS = frozenset({".mp3", ".wav", ".ogg", ".m4a", ".flac"})
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg"})
FONT_EXTS = frozenset({".ttf", ".otf"})

_SYNONYMS: dict[str, tuple[str, ...]] = {
    "btn": ("button", "ui"),
    "button": ("btn", "ui"),
    "click": ("tap", "ui", "press"),
    "tap": ("click", "ui"),
    "back": ("close", "cancel", "ui"),
    "bgm": ("music", "loop", "background"),
    "music": ("bgm", "loop"),
    "chill": ("lofi", "calm", "relax", "dreamcore"),
    "dreamcore": ("chill", "ambient", "music"),
    "coin": ("star", "reward", "collect"),
    "reward": ("fanfare", "win", "celebrate", "gift"),
    "milestone": ("chime", "ding", "levelup", "achievement"),
    "correct": ("success", "pass", "ok", "good"),
    "hit": ("wrong", "hurt", "fail", "damage", "crash"),
    "jump": ("hop", "bounce", "leap"),
    "dino": ("mascot", "character", "dinosaur"),
    "icon": ("badge", "ui"),
    "bg": ("background", "parallax", "sky"),
    "panel": ("card", "frame", "dialog", "ui"),
}


def _find_ffmpeg() -> str:
    for candidate in (
        os.environ.get("FFMPEG_BIN", ""),
        str(Path.home() / ".local" / "bin" / "ffmpeg"),
        shutil.which("ffmpeg") or "",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return ""


def _tokenize_name(rel_path: str) -> list[str]:
    """Extract clean semantic tokens from folder pack names + filenames (supports CamelCase, snake_case, hyphens)."""
    stem = re.sub(r"\.[a-z0-9]+$", "", rel_path, flags=re.I)
    # Split CamelCase boundaries
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", stem)
    parts = re.split(r"[^a-zA-Z0-9\u00C0-\u1EF9]+", spaced.lower())
    tags: list[str] = []
    stop = {"00", "inbox", "tha", "vao", "day", "audio", "graphics", "assets", "pack", "free", "vol", "v1", "v2"}
    for p in parts:
        if len(p) < 2 or p.isdigit() or p in stop:
            continue
        if p not in tags:
            tags.append(p)
        for syn in _SYNONYMS.get(p, ()):
            if syn not in tags:
                tags.append(syn)
    return tags


def _probe_audio(path: Path, ffmpeg_bin: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"duration_sec": None, "mean_db": None, "max_db": None}
    if not ffmpeg_bin:
        return meta
    try:
        proc = subprocess.run(
            [ffmpeg_bin, "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        err = proc.stderr or ""
        dm = re.search(r"Duration:\s*(\d+):(\d+):([0-9.]+)", err)
        if dm:
            meta["duration_sec"] = round(
                int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3)), 2
            )
        m1 = re.search(r"mean_volume:\s*([-0-9.]+)\s*dB", err)
        m2 = re.search(r"max_volume:\s*([-0-9.]+)\s*dB", err)
        if m1:
            meta["mean_db"] = round(float(m1.group(1)), 1)
        if m2:
            meta["max_db"] = round(float(m2.group(1)), 1)
    except Exception:
        pass
    return meta


def _probe_image(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {"width": None, "height": None, "has_alpha": False, "dominant_colors": []}
    if path.suffix.lower() == ".svg":
        meta["has_alpha"] = True
        return meta
    try:
        from PIL import Image

        with Image.open(path) as im:
            w, h = im.size
            meta["width"] = w
            meta["height"] = h
            has_alpha = False
            if "A" in im.getbands():
                alpha = im.getchannel("A")
                lo, _ = alpha.getextrema()
                has_alpha = lo < 250
            meta["has_alpha"] = has_alpha
            # Fast dominant color extraction on tiny thumbnail (ignoring transparent pixels)
            rgba = im.convert("RGBA")
            rgba.thumbnail((48, 48))
            pixels = [px[:3] for px in rgba.getdata() if px[3] > 140]
            if pixels:
                buckets: dict[tuple[int, int, int], int] = {}
                for r, g, b in pixels:
                    key = ((r // 32) * 32, (g // 32) * 32, (b // 32) * 32)
                    buckets[key] = buckets.get(key, 0) + 1
                top = sorted(buckets.items(), key=lambda kv: -kv[1])[:2]
                meta["dominant_colors"] = [f"#{r:02x}{g:02x}{b:02x}" for (r, g, b), _ in top]
    except Exception:
        pass
    return meta


def _classify_asset(rel_low: str, ext: str, audio_meta: dict[str, Any], img_meta: dict[str, Any]) -> str:
    if ext in FONT_EXTS:
        return "font"
    if ext in AUDIO_EXTS:
        if "/voices/" in f"/{rel_low}" or "voice" in rel_low:
            return "voice"
        if "/bgm/" in f"/{rel_low}" or "bgm" in rel_low or "music" in rel_low:
            return "bgm"
        if "/sfx/" in f"/{rel_low}" or "sfx" in rel_low:
            return "sfx"
        dur = audio_meta.get("duration_sec")
        if dur is not None and dur >= 15.0:
            return "bgm"
        return "sfx"
    if ext in IMAGE_EXTS:
        if "/ui_buttons/" in f"/{rel_low}" or any(k in rel_low for k in ("btn", "button", "panel", "frame", "slider")):
            return "ui_button"
        if "/characters/" in f"/{rel_low}" or any(k in rel_low for k in ("dino", "mascot", "char", "hero", "sprite")):
            return "character"
        if "/backgrounds/" in f"/{rel_low}" or any(k in rel_low for k in ("background", "parallax", "sky", "banner")):
            return "background"
        if "/icons/" in f"/{rel_low}" or "icon" in rel_low:
            return "icon"
        w = img_meta.get("width") or 0
        h = img_meta.get("height") or 0
        if w > 0 and h > 0 and (w / h >= 1.55 or h / w >= 1.55) and max(w, h) >= 720:
            return "background"
        return "icon"
    return "other"


def _unpack_inbox_zips(vault_dir: Path) -> list[str]:
    """Automatically extract any `.zip` bundles dropped into `00_INBOX_THA_VAO_DAY/`."""
    inbox = vault_dir / INBOX_FOLDER
    if not inbox.is_dir():
        return []
    unpacked: list[str] = []
    for zpath in sorted(inbox.glob("*.zip")):
        target_dir = inbox / zpath.stem
        marker = target_dir / ".unpacked_ok"
        if marker.is_file():
            continue
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(zpath) as zf:
                for member in zf.infolist():
                    if member.is_dir():
                        continue
                    # Prevent ZipSlip traversal
                    clean_rel = Path(member.filename)
                    if clean_rel.is_absolute() or ".." in clean_rel.parts:
                        continue
                    if any(p.startswith("__MACOSX") or p.startswith(".") for p in clean_rel.parts):
                        continue
                    dest = (target_dir / clean_rel).resolve()
                    if not str(dest).startswith(str(target_dir.resolve())):
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zf.read(member.filename))
            marker.write_text("ok", encoding="utf-8")
            unpacked.append(zpath.name)
        except Exception:
            continue
    return unpacked


def scan_and_index_vault(
    vault_dir: Path | str = DEFAULT_VAULT_DIR,
    *,
    unpack_zips: bool = True,
) -> dict[str, Any]:
    """Scan `/data/studio_vault`, inspect every audio/image/font asset, and build semantic `catalog.json`."""
    vdir = Path(vault_dir)
    vdir.mkdir(parents=True, exist_ok=True)
    unpacked = _unpack_inbox_zips(vdir) if unpack_zips else []
    ffmpeg_bin = _find_ffmpeg()

    items: list[dict[str, Any]] = []
    counts_by_kind: dict[str, int] = {}

    for root, dirs, files in os.walk(vdir):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__MACOSX")
        for fname in sorted(files):
            if fname.startswith(".") or fname == CATALOG_FILENAME:
                continue
            fpath = Path(root) / fname
            ext = fpath.suffix.lower()
            if ext not in AUDIO_EXTS and ext not in IMAGE_EXTS and ext not in FONT_EXTS:
                continue
            rel = str(fpath.relative_to(vdir)).replace("\\", "/")
            rel_low = rel.lower()

            audio_meta = _probe_audio(fpath, ffmpeg_bin) if ext in AUDIO_EXTS else {}
            img_meta = _probe_image(fpath) if ext in IMAGE_EXTS else {}
            kind = _classify_asset(rel_low, ext, audio_meta, img_meta)
            tags = _tokenize_name(rel)
            if kind not in tags:
                tags.append(kind)
            if img_meta.get("has_alpha") and "alpha" not in tags:
                tags.append("alpha")
            if rel_low.startswith(INBOX_FOLDER.lower()):
                tags.append("inbox")

            # Pack name = top subfolder inside inbox or category folder
            parts = rel.split("/")
            pack = parts[1] if (len(parts) >= 3 and parts[0].lower() == INBOX_FOLDER.lower()) else (parts[0] if len(parts) >= 2 else "root")

            entry: dict[str, Any] = {
                "path": rel,
                "name": fpath.name,
                "kind": kind,
                "ext": ext,
                "size_bytes": fpath.stat().st_size,
                "pack": pack,
                "tags": tags,
            }
            if audio_meta:
                entry.update({k: v for k, v in audio_meta.items() if v is not None})
            if img_meta:
                entry.update({k: v for k, v in img_meta.items() if v is not None and v != []})
            items.append(entry)
            counts_by_kind[kind] = counts_by_kind.get(kind, 0) + 1

    catalog = {
        "version": 1,
        "vault_dir": str(vdir),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "total_assets": len(items),
        "counts_by_kind": counts_by_kind,
        "unpacked_zips": unpacked,
        "assets": items,
    }
    (vdir / CATALOG_FILENAME).write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    return catalog


def load_vault_catalog(vault_dir: Path | str = DEFAULT_VAULT_DIR) -> dict[str, Any]:
    vdir = Path(vault_dir)
    cpath = vdir / CATALOG_FILENAME
    if cpath.is_file():
        try:
            return json.loads(cpath.read_text(encoding="utf-8"))
        except Exception:
            pass
    return scan_and_index_vault(vdir)


def search_vault(
    *,
    query: str = "",
    kind: str = "",
    require_alpha: bool = False,
    vault_dir: Path | str = DEFAULT_VAULT_DIR,
    max_results: int = 12,
) -> dict[str, Any]:
    """Semantic + metadata search over `catalog.json` so AI Agents pick the exact right asset in <10ms."""
    catalog = load_vault_catalog(vault_dir)
    q_tokens = _tokenize_name(query) if query.strip() else []
    kind_filter = (kind or "").strip().lower()

    scored: list[tuple[int, dict[str, Any]]] = []
    for item in catalog.get("assets", []):
        if kind_filter and item.get("kind") != kind_filter:
            continue
        if require_alpha and not item.get("has_alpha"):
            continue
        if not q_tokens:
            score = 1
        else:
            item_tags = set(item.get("tags") or [])
            haystack = f"{item.get('path', '')} {item.get('pack', '')}".lower()
            score = 0
            for tok in q_tokens:
                if tok in item_tags:
                    score += 10
                elif tok in haystack:
                    score += 5
            if score == 0:
                continue
        if item.get("has_alpha"):
            score += 2
        scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["path"]))
    results = [dict(item, match_score=sc) for sc, item in scored[: max(1, min(max_results, 50))]]
    return {
        "query": query,
        "kind": kind_filter or "all",
        "total_in_vault": catalog.get("total_assets", 0),
        "counts_by_kind": catalog.get("counts_by_kind", {}),
        "results": results,
    }


def master_audio_file(
    src: Path | str,
    dst: Path | str,
    *,
    role: str = "game_sfx",
    max_duration_sec: float | None = None,
) -> dict[str, Any]:
    """Master any vault audio file to Huforree Studio loudness standards (BGM -18 LUFS | UI -15.5 dB | SFX -13.5 dB | Voice -12.5 dB)."""
    ffmpeg_bin = _find_ffmpeg()
    if not ffmpeg_bin:
        raise RuntimeError("Không tìm thấy ffmpeg để chuẩn hóa âm thanh.")
    src_p = Path(src)
    dst_p = Path(dst)
    dst_p.parent.mkdir(parents=True, exist_ok=True)

    if role == "bgm":
        dur_args = ["-t", str(max_duration_sec)] if max_duration_sec else []
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(src_p), *dur_args,
                "-af", "loudnorm=I=-18:TP=-2.0:LRA=9",
                "-ar", "44100", "-ac", "2", "-codec:a", "libmp3lame", "-b:a", "112k", str(dst_p),
            ],
            check=True,
        )
    else:
        target_rms = {"ui_sfx": -15.5, "game_sfx": -13.5, "voice_male": -12.5, "voice_female": -12.5}.get(role, -13.5)
        pre_af = "silenceremove=start_periods=1:start_threshold=-45dB,highpass=f=80"
        if role == "voice_male":
            pre_af += ",equalizer=f=2400:t=q:w=1.2:g=2.5"
        probe = _probe_audio(src_p, ffmpeg_bin)
        cur_rms = probe.get("mean_db") if probe.get("mean_db") is not None else -16.0
        gain = max(-14.0, min(16.0, target_rms - cur_rms))
        dur_args = ["-t", str(max_duration_sec)] if max_duration_sec else []
        codec_args = (
            ["-ar", "24000", "-ac", "1", "-codec:a", "libmp3lame", "-b:a", "64k"]
            if dst_p.suffix.lower() == ".mp3"
            else ["-ar", "44100", "-ac", "1", "-c:a", "libvorbis", "-q:a", "5"]
        )
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(src_p), *dur_args,
                "-af", f"{pre_af},volume={gain:.2f}dB,alimiter=limit=0.84:attack=2:release=35",
                *codec_args, str(dst_p),
            ],
            check=True,
        )

    after = _probe_audio(dst_p, ffmpeg_bin)
    return {"ok": True, "dst": str(dst_p), "role": role, "size_bytes": dst_p.stat().st_size, **after}


def export_android_mipmaps(src: Path | str, android_res_dir: Path | str) -> list[str]:
    """Export 5 standard Android mipmap launcher icons from a master square artwork."""
    from PIL import Image, ImageOps

    sizes = {
        "mipmap-mdpi": 48,
        "mipmap-hdpi": 72,
        "mipmap-xhdpi": 96,
        "mipmap-xxhdpi": 144,
        "mipmap-xxxhdpi": 192,
    }
    resample = getattr(Image, "Resampling", Image).LANCZOS
    written: list[str] = []
    with Image.open(src) as im:
        im = im.convert("RGBA")
        for folder, px in sizes.items():
            out = Path(android_res_dir) / folder / "ic_launcher.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            ImageOps.fit(im, (px, px), method=resample, centering=(0.5, 0.5)).save(out, format="PNG", optimize=True)
            written.append(str(out))
    return written
