"""
Domain: Self-Evolving Institutional Memory & Ratchet OS Lessons Ledger.
Public: CANONICAL_STUDIO_LESSONS, load_lessons, record_lesson, select_lessons_for_context, render_lessons_block, get_ledger_stats
Depends: datetime, json, pathlib, re, typing
CalledBy: core.spec_kit, routers.delivery_routes
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LESSONS_FILENAME = "company_lessons.json"

# Canonical studio battle-scar lessons forged from real Play Store & real-device engineering.
# Every critical bug is allowed to happen ONCE; after that it becomes a permanent rule and/or 0-token gate.
CANONICAL_STUDIO_LESSONS: tuple[dict[str, Any], ...] = (
    {
        "id": "L-001",
        "title": "Monotonic worldDistance Parallax (Zero % 2π Teleport Stutter)",
        "symptom": "Endless runner hills, clouds, trees, and ground pebbles snap backwards every 0.6s.",
        "root_cause": "Horizontal background scroll derived from `runPhase % (2 * pi)` resets to 0 every cycle, and gameplay rebuilds the entire Scaffold 60fps.",
        "rule": "Use monotonic `worldDistance` with seamless modulo `tileWidth` per parallax layer (`0.08x/0.18x/0.42x/1.0x`) and isolate 60fps Canvas in its own `RepaintBoundary`.",
        "tags": ["flutter", "game", "runner", "canvas", "ux"],
        "gate_id": "GATE-17",
        "severity": "high",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-002",
        "title": "Android SoundPool (<15ms) for All UI & Game SFX",
        "symptom": "Button clicks have 80-250ms lag/delay or drop silently on rapid taps and tab switches.",
        "root_cause": "Allocating a fresh `AudioTrack.Builder().build()` + synthesizing PCM on every tap blocks AudioFlinger and leaks tracks.",
        "rule": "Preload short `.ogg`/`.wav` SFX into `android.media.SoundPool` (`maxStreams=8`) at startup for <15ms latency, and wire tap SFX on every button & tab switch.",
        "tags": ["flutter", "android", "game", "audio"],
        "gate_id": "GATE-16",
        "severity": "high",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-003",
        "title": "Loudness Mastering Parity Across BGM, SFX & Voices",
        "symptom": "Male voice sounds noticeably quieter than female voice; some Pixabay SFX blast 6x louder than clicks/jumps.",
        "root_cause": "Raw TTS and third-party SFX differ by 12-16 dB RMS, and phone speakers roll off deep male frequencies (<200 Hz).",
        "rule": "Master every audio asset before bundling: BGM `-18 LUFS`, UI clicks `-15.5 dB`, Gameplay SFX `-13.5 dB`, Male/Female voices matched to `-12.5 dB` active RMS (+2.5 dB @ 2.4 kHz presence EQ for male).",
        "tags": ["audio", "game", "flutter", "tts"],
        "gate_id": "",
        "severity": "medium",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-004",
        "title": "Bulletproof Infinite BGM Loop + onResume Recovery",
        "symptom": "Background music stops permanently after playing 1 cycle (~65s) or after closing a fullscreen AdMob ad.",
        "root_cause": "Some Samsung Android 13 devices drop `MediaPlayer.isLooping` on VBR MP3s, and `onPause` stops BGM without `onResume` resuming when `bgmWanted` is true.",
        "rule": "Set `player.isLooping = true` AND attach `setOnCompletionListener { seekTo(0); start() }`, plus track `bgmWanted` to auto-resume cleanly in `MainActivity.onResume()`.",
        "tags": ["android", "audio", "flutter", "game"],
        "gate_id": "",
        "severity": "medium",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-005",
        "title": "Native C++ ONNX/Sherpa Input Shape Sanitizer (Zero SIGABRT)",
        "symptom": "App hard-crashes after 1-5 minutes of gameplay (`SIGABRT Ort::Exception: /encoder_embed/conv/7/Conv Invalid input shape: {2,39}`).",
        "root_cause": "Silence trimmer outputs clips <200ms (<3200 samples at 16kHz); Dart `try/catch` cannot catch a native C++ `abort()` inside `libonnxruntime.so`.",
        "rule": "Sanitize every native ASR input before `acceptWaveform`/`decode`: reject `<3200` samples, clean NaN/Inf, zero-pad `<8000` samples to `8000` (`0.50s`), cap at `8.0s`.",
        "tags": ["flutter", "android", "ai", "speech", "onnx"],
        "gate_id": "GATE-15",
        "severity": "critical",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 2,
    },
    {
        "id": "L-006",
        "title": "Streaming Low-RAM Cloud Archive Extraction (<30 MB RAM)",
        "symptom": "First-launch download of a 25 MB `.tar.bz2` AI model spikes Dart heap to ~230 MB and risks OOM on 3-4 GB phones.",
        "root_cause": "`BZip2Decoder().decodeBytes` + `TarDecoder().decodeBytes` holds compressed, tar, and extracted byte buffers in RAM simultaneously.",
        "rule": "Always stream-extract cloud archives via `InputFileStream` + `OutputFileStream` with atomic `.tmp` rename into `ApplicationSupportDirectory` (never `cacheDir`), deleting temp archives immediately.",
        "tags": ["flutter", "android", "cloud", "ai", "performance"],
        "gate_id": "GATE-11",
        "severity": "high",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-007",
        "title": "Two-Layer Blocking AI Boot Gate + Friendly Rotating Intro Tips",
        "symptom": "Users tap Play before Sherpa-ONNX finishes loading into RAM, or think technical 'Extracting...' text means the app froze.",
        "root_cause": "Boot screen called `unawaited(recognizer.warmUp())` and unlocked HomeScreen immediately.",
        "rule": "Block inside `CloudBootLoadingScreen` until BOTH cloud files AND `await recognizer.warmUp()` finish, rotating friendly feature tips every 5s (no raw 'giải nén' jargon) + add a HomeScreen safety overlay.",
        "tags": ["flutter", "ux", "ai", "cloud"],
        "gate_id": "GATE-14",
        "severity": "high",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-008",
        "title": "Extensible Pronunciation Focus Profile (Strict Target, Homophone-Tolerant Fillers)",
        "symptom": "Vietnamese ASR transcribes filler word 'đâm chồi' as 'đâm trồi', unfairly failing users who pronounced target N/L perfectly.",
        "root_cause": "Exact character comparison on non-target filler words penalizes Northern homophone pairs (`ch/tr`, `s/x`, `r/d/gi`) that general ASR cannot separate.",
        "rule": "Use an extensible `PronunciationFocus` enum (`nl`, `trCh`, `sX`, `rDGi`): enforce 100% strictness on active target consonants while normalizing non-target regional homophones.",
        "tags": ["flutter", "speech", "ai", "vietnamese"],
        "gate_id": "",
        "severity": "medium",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-009",
        "title": "First-30s Mobile UX Hierarchy & Zero Stacked Dialogs",
        "symptom": "Players can't find Play immediately, tap fallback tap-mode above mic permission, or face 2 stacked popups after daily check-in.",
        "root_cause": "Action hierarchy inverted and reward celebration opened before dismissing parent check-in dialog.",
        "rule": "Put a big 'PLAY NOW' CTA on Tab 0 Home + a dedicated Center Play Tab; place primary permission CTA ON TOP of secondary fallback; close parent dialog BEFORE opening celebration popup; provide dual BGM & SFX sliders.",
        "tags": ["flutter", "ux", "game", "mobile"],
        "gate_id": "",
        "severity": "high",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-010",
        "title": "Real Gameplay Challenge (No Answer Spoiling + Clear Visual Telegraphing)",
        "symptom": "Highlighting the correct lane/answer removes challenge, while obstacles blend into background.",
        "root_cause": "Over-eager UI hints spoiled answers and obstacle sprites lacked contrast or telegraphing.",
        "rule": "Never pre-highlight the answer in active gameplay; make hero & obstacles high-contrast with crisp outlines, and telegraph incoming obstacles ~0.8s ahead with a blinking red `!` indicator at top/bottom lane.",
        "tags": ["game", "ux", "canvas", "flutter"],
        "gate_id": "",
        "severity": "medium",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-011",
        "title": "Production AdMob Hygiene (Compact Banner + 180s Rewarded Timeout)",
        "symptom": "Oversized 100dp banner eats gameplay space; 62-second multi-stage rewarded video hits 60s timeout and drops x2 reward.",
        "root_cause": "Used `getLargeAnchoredAdaptiveBannerAdSize` and hardcoded `timeout(Duration(seconds: 60))` in `showRewarded`.",
        "rule": "Always use `getCurrentOrientationAnchoredAdaptiveBannerAdSize` (~50-60dp) or `AdSize.banner`, set `showRewarded` timeout >= 180s, declare Ads + Advertising ID on Play Console, and publish `app-ads.txt`.",
        "tags": ["flutter", "android", "admob", "monetization"],
        "gate_id": "GATE-12,GATE-13",
        "severity": "high",
        "source_project": "Khung Long Luyen N/L",
        "occurrences": 1,
    },
    {
        "id": "L-012",
        "title": "Play Store Release Readiness & Narrow CI NDK/Pub Caching",
        "symptom": "Play Console warns DEX obfuscation 0% & Edge-to-Edge; GitHub Actions takes 10 min because broad `/sdk/ndk` cache exceeds limit.",
        "root_cause": "R8 minify disabled, app label kept `v3`, and broad NDK folder (~4 GB) skipped by `actions/cache`.",
        "rule": "Strip `v2/v3/test` from production `android:label`, keep real launcher icons (>10 KB xxxhdpi), plan R8 + `enableEdgeToEdge()`, and cache strictly `/ndk/28.*`, `/cmake/3.22.1`, and `~/.pub-cache`.",
        "tags": ["android", "ci", "play-release", "flutter"],
        "gate_id": "PREFLIGHT-PROD",
        "severity": "medium",
        "source_project": "Huforree Studio",
        "occurrences": 2,
    },
)


def _ledger_path(data_dir: Path | str | None) -> Path | None:
    if not data_dir:
        return None
    return Path(data_dir) / LESSONS_FILENAME


def _normalize_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, str):
        items = re.split(r"[,;\s]+", raw_tags)
    elif isinstance(raw_tags, (list, tuple, set)):
        items = [str(x) for x in raw_tags]
    else:
        items = []
    out: list[str] = []
    for t in items:
        clean = t.strip().lower()
        if clean and clean not in out:
            out.append(clean)
    return out


def load_lessons(data_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Return canonical studio lessons merged with any dynamic lessons stored in `<data_dir>/company_lessons.json`."""
    merged: dict[str, dict[str, Any]] = {
        item["id"]: dict(item) for item in CANONICAL_STUDIO_LESSONS
    }
    path = _ledger_path(data_dir)
    if path and path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            dynamic_items = raw.get("lessons", raw) if isinstance(raw, dict) else raw
            if isinstance(dynamic_items, list):
                for entry in dynamic_items:
                    if not isinstance(entry, dict):
                        continue
                    lid = str(entry.get("id") or "").strip()
                    if not lid:
                        continue
                    merged[lid] = {
                        "id": lid,
                        "title": str(entry.get("title") or "").strip(),
                        "symptom": str(entry.get("symptom") or "").strip(),
                        "root_cause": str(entry.get("root_cause") or "").strip(),
                        "rule": str(entry.get("rule") or "").strip(),
                        "tags": _normalize_tags(entry.get("tags")),
                        "gate_id": str(entry.get("gate_id") or "").strip(),
                        "severity": str(entry.get("severity") or "medium").strip().lower(),
                        "source_project": str(entry.get("source_project") or "").strip(),
                        "occurrences": max(1, int(entry.get("occurrences") or 1)),
                        "created_at": str(entry.get("created_at") or ""),
                    }
        except Exception:
            pass
    return list(merged.values())


def record_lesson(
    data_dir: Path | str,
    *,
    title: str,
    rule: str,
    symptom: str = "",
    root_cause: str = "",
    tags: list[str] | str = (),
    gate_id: str = "",
    severity: str = "medium",
    source_project: str = "",
    lesson_id: str = "",
) -> dict[str, Any]:
    """Persist a new battle-scar lesson (or increment occurrences if it recurs, flagging Ratchet escalation)."""
    clean_title = (title or "").strip()
    clean_rule = (rule or "").strip()
    if not clean_title or not clean_rule:
        raise ValueError("Lesson requires non-empty `title` and `rule`.")

    path = _ledger_path(data_dir)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)

    all_lessons = load_lessons(data_dir)
    by_id = {x["id"]: x for x in all_lessons}
    now_iso = datetime.now(timezone.utc).isoformat()

    # Match existing by explicit id or case-insensitive title
    target_id = (lesson_id or "").strip()
    if not target_id:
        low_title = clean_title.lower()
        for existing in all_lessons:
            if existing["title"].lower() == low_title:
                target_id = existing["id"]
                break

    if target_id and target_id in by_id:
        item = dict(by_id[target_id])
        item["occurrences"] = int(item.get("occurrences") or 1) + 1
        item["rule"] = clean_rule
        if symptom:
            item["symptom"] = symptom.strip()
        if root_cause:
            item["root_cause"] = root_cause.strip()
        if gate_id:
            item["gate_id"] = gate_id.strip()
        if tags:
            item["tags"] = sorted(set(item.get("tags", [])) | set(_normalize_tags(tags)))
        if source_project:
            item["source_project"] = source_project.strip()
        item["updated_at"] = now_iso
    else:
        # Allocate next sequential ID L-013, L-014...
        max_num = 0
        for lid in by_id:
            m = re.match(r"^L-(\d+)$", lid)
            if m:
                max_num = max(max_num, int(m.group(1)))
        new_id = target_id or f"L-{max_num + 1:03d}"
        item = {
            "id": new_id,
            "title": clean_title,
            "symptom": symptom.strip(),
            "root_cause": root_cause.strip(),
            "rule": clean_rule,
            "tags": _normalize_tags(tags) or ["general"],
            "gate_id": gate_id.strip(),
            "severity": (severity or "medium").strip().lower(),
            "source_project": source_project.strip() or "Huforree Studio",
            "occurrences": 1,
            "created_at": now_iso,
        }

    # Save dynamic overrides/additions only (keeps canonical updates clean)
    canonical_ids = {c["id"] for c in CANONICAL_STUDIO_LESSONS}
    dynamic: list[dict[str, Any]] = []
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            existing_dyn = raw.get("lessons", raw) if isinstance(raw, dict) else raw
            if isinstance(existing_dyn, list):
                dynamic = [d for d in existing_dyn if isinstance(d, dict) and d.get("id") != item["id"]]
        except Exception:
            dynamic = []
    dynamic.append(item)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "canonical_count": len(canonical_ids),
                "lessons": dynamic,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    result = dict(item)
    result["needs_gate_escalation"] = bool(item["occurrences"] >= 2 and not item.get("gate_id"))
    return result


def select_lessons_for_context(
    *,
    stack_id: str | None = None,
    product_type: str = "",
    hint_text: str = "",
    tags: list[str] | None = None,
    data_dir: Path | str | None = None,
    max_items: int = 6,
) -> list[dict[str, Any]]:
    """Select the highest-relevance studio lessons for a project context without bloating prompts."""
    blob = f"{stack_id or ''} {product_type or ''} {hint_text or ''} {' '.join(tags or [])}".lower()
    inferred_tags = set(_normalize_tags(tags or []))
    if any(k in blob for k in ("flutter", "dart", "android", "mobile")):
        inferred_tags.update({"flutter", "android", "mobile", "ux"})
    if any(k in blob for k in ("game", "runner", "puzzle", "khủng long", "gốm", "arcade", "trò chơi")):
        inferred_tags.update({"game", "canvas", "audio", "ux"})
    if any(k in blob for k in ("voice", "speech", "mic", "giọng", "ngọng", "sherpa", "onnx", "audio", "tts")):
        inferred_tags.update({"speech", "onnx", "ai", "audio", "cloud"})
    if any(k in blob for k in ("admob", "quảng cáo", "ads", "play", "store", "production")):
        inferred_tags.update({"admob", "monetization", "play-release"})

    severity_weight = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    scored: list[tuple[int, dict[str, Any]]] = []
    for lesson in load_lessons(data_dir):
        ltags = set(lesson.get("tags") or [])
        overlap = len(ltags & inferred_tags)
        if inferred_tags and overlap == 0:
            continue
        score = overlap * 10 + severity_weight.get(lesson.get("severity", "medium"), 2) + min(3, int(lesson.get("occurrences") or 1))
        scored.append((score, lesson))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [item for _, item in scored[: max(1, max_items)]]


def render_lessons_block(
    *,
    stack_id: str | None = None,
    product_type: str = "",
    hint_text: str = "",
    data_dir: Path | str | None = None,
    max_items: int = 6,
) -> str:
    """Render a compact Markdown section of relevant studio lessons for Spec-Kit / Agent prompts."""
    selected = select_lessons_for_context(
        stack_id=stack_id,
        product_type=product_type,
        hint_text=hint_text,
        data_dir=data_dir,
        max_items=max_items,
    )
    if not selected:
        return ""
    lines = ["## Institutional Battle-Scar Lessons (Ratchet OS)"]
    for item in selected:
        gate_badge = f" [{item['gate_id']}]" if item.get("gate_id") else ""
        lines.append(f"- **{item['id']}{gate_badge} · {item['title']}**: {item['rule']}")
    return "\n".join(lines)


def get_ledger_stats(data_dir: Path | str | None = None) -> dict[str, Any]:
    """Compute Ratchet OS maturity metrics: how many lessons are locked by 0-token gates vs prompt-only."""
    lessons = load_lessons(data_dir)
    total = len(lessons)
    gated = sum(1 for x in lessons if bool(x.get("gate_id")))
    escalations = [
        {"id": x["id"], "title": x["title"], "occurrences": x.get("occurrences", 1)}
        for x in lessons
        if int(x.get("occurrences") or 1) >= 2 and not x.get("gate_id")
    ]
    return {
        "total_lessons": total,
        "gate_enforced_count": gated,
        "prompt_only_count": total - gated,
        "ratchet_coverage_pct": round((gated / total) * 100, 1) if total else 0.0,
        "escalation_candidates": escalations,
    }
