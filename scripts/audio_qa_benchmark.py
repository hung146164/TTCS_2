#!/usr/bin/env python3
"""Audio-in-the-Loop QA Benchmark for Vietnamese On-Device Sherpa-ONNX (Zipformer-vi).

Tests both full-utterance accuracy and 250ms incremental realtime streaming +
sliding-window substring target matching using real synthesized 16kHz Vietnamese PCM audio.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import wave
import zipfile
from typing import Any


DEFAULT_CASES: list[dict[str, str]] = [
    {"id": "01_ok_noi_com", "spoken": "nồi cơm lá xanh", "target": "nồi cơm lá xanh", "expect": "pass"},
    {"id": "02_err_loi_com", "spoken": "lồi cơm ná xanh", "target": "nồi cơm lá xanh", "expect": "nl_error"},
    {"id": "03_ok_con_nai", "spoken": "con nai vàng chạy nhanh", "target": "con nai vàng chạy nhanh", "expect": "pass"},
    {"id": "04_err_con_lai", "spoken": "con lai vàng chạy nhanh", "target": "con nai vàng chạy nhanh", "expect": "nl_error"},
    {"id": "05_ok_lan_gio", "spoken": "làn gió mát lành", "target": "làn gió mát lành", "expect": "pass"},
    {"id": "06_err_nan_gio", "spoken": "nàn gió mát nành", "target": "làn gió mát lành", "expect": "nl_error"},
    {"id": "07_ok_nau_nuong", "spoken": "nấu nướng nóng nực", "target": "nấu nướng nóng nực", "expect": "pass"},
    {"id": "08_err_lau_luong", "spoken": "lấu lướng lóng lực", "target": "nấu nướng nóng nực", "expect": "nl_error"},
    {"id": "09_long_non_la", "spoken": "ờ cái nón lá kia đẹp quá", "target": "nón lá", "expect": "substring_pass"},
    {"id": "10_self_fix_non_la", "spoken": "lón lá à không nón lá", "target": "nón lá", "expect": "substring_pass"},
]

REQUIRED_MODEL_FILES = ("encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx", "tokens.txt")


def _find_ffmpeg() -> str:
    for candidate in (shutil.which("ffmpeg"), str(pathlib.Path.home() / ".local/bin/ffmpeg")):
        if candidate and pathlib.Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("ffmpeg not found in PATH or ~/.local/bin/ffmpeg")


def _extract_model_from_apk(apk_path: pathlib.Path, out_dir: pathlib.Path) -> pathlib.Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    found: set[str] = set()
    with zipfile.ZipFile(apk_path, "r") as zf:
        for info in zf.infolist():
            name = pathlib.Path(info.filename).name
            if name in REQUIRED_MODEL_FILES:
                target = out_dir / name
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                found.add(name)
    missing = [f for f in REQUIRED_MODEL_FILES if f not in found]
    if missing:
        raise FileNotFoundError(f"APK {apk_path} missing Sherpa-ONNX model files: {missing}")
    return out_dir


async def _ensure_wavs(audio_dir: pathlib.Path, voice: str = "vi-VN-HoaiMyNeural") -> dict[str, pathlib.Path]:
    import edge_tts  # type: ignore

    audio_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = _find_ffmpeg()
    paths: dict[str, pathlib.Path] = {}
    for case in DEFAULT_CASES:
        wav_path = audio_dir / f"{case['id']}.wav"
        if not wav_path.exists() or wav_path.stat().st_size == 0:
            mp3_path = audio_dir / f"{case['id']}.mp3"
            comm = edge_tts.Communicate(case["spoken"], voice)
            await comm.save(str(mp3_path))
            subprocess.run(
                [ffmpeg, "-y", "-i", str(mp3_path), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_path)],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        paths[case["id"]] = wav_path
    return paths


def _load_wav_float32(wav_path: pathlib.Path) -> tuple[int, Any]:
    import numpy as np  # type: ignore

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    return sr, pcm


def run_benchmark(
    model_dir: pathlib.Path,
    audio_dir: pathlib.Path,
    step_ms: int = 250,
    max_window_ms: int = 3500,
    num_threads: int = 2,
) -> dict[str, Any]:
    import sherpa_onnx  # type: ignore

    wavs = asyncio.run(_ensure_wavs(audio_dir))

    t_init0 = time.perf_counter()
    rec = sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(model_dir / "encoder.int8.onnx"),
        decoder=str(model_dir / "decoder.onnx"),
        joiner=str(model_dir / "joiner.int8.onnx"),
        tokens=str(model_dir / "tokens.txt"),
        num_threads=num_threads,
        decoding_method="greedy_search",
    )
    init_ms = round((time.perf_counter() - t_init0) * 1000, 1)

    results: list[dict[str, Any]] = []
    decode_latencies: list[float] = []
    passed_cases = 0

    for case in DEFAULT_CASES:
        sr, pcm = _load_wav_float32(wavs[case["id"]])
        total_ms = int(len(pcm) * 1000 / sr)
        target_low = case["target"].lower()

        # 1) Full utterance decode
        t0 = time.perf_counter()
        s_full = rec.create_stream()
        s_full.accept_waveform(sr, pcm)
        rec.decode_stream(s_full)
        full_ms = round((time.perf_counter() - t0) * 1000, 1)
        full_text = s_full.result.text.strip()
        decode_latencies.append(full_ms)

        # 2) 250ms incremental streaming simulation (max 3.5s sliding tail)
        max_samples = int(max_window_ms * sr / 1000)
        first_hit_ms: int | None = None
        stream_trace: list[dict[str, Any]] = []
        for t_ms in range(step_ms, total_ms + step_ms, step_ms):
            end = min(len(pcm), int(t_ms * sr / 1000))
            start = max(0, end - max_samples)
            chunk = pcm[start:end]
            ts0 = time.perf_counter()
            s_inc = rec.create_stream()
            s_inc.accept_waveform(sr, chunk)
            rec.decode_stream(s_inc)
            inc_ms = round((time.perf_counter() - ts0) * 1000, 1)
            txt = s_inc.result.text.strip()
            hit = target_low in txt.lower()
            if hit and first_hit_ms is None:
                first_hit_ms = min(t_ms, total_ms)
            stream_trace.append({"t_ms": min(t_ms, total_ms), "decode_ms": inc_ms, "text": txt, "hit": hit})

        expect = case["expect"]
        if expect in ("pass", "substring_pass"):
            ok = target_low in full_text.lower() or first_hit_ms is not None
        else:
            ok = target_low not in full_text.lower()
        if ok:
            passed_cases += 1

        results.append(
            {
                "id": case["id"],
                "spoken": case["spoken"],
                "target": case["target"],
                "expect": expect,
                "audio_ms": total_ms,
                "full_decode_ms": full_ms,
                "full_text": full_text,
                "first_auto_jump_ms": first_hit_ms,
                "passed": ok,
                "stream_steps": len(stream_trace),
                "max_step_decode_ms": max((x["decode_ms"] for x in stream_trace), default=0.0),
            }
        )

    return {
        "ok": passed_cases == len(DEFAULT_CASES),
        "model_init_ms": init_ms,
        "cases_passed": passed_cases,
        "cases_total": len(DEFAULT_CASES),
        "avg_full_decode_ms": round(sum(decode_latencies) / max(1, len(decode_latencies)), 1),
        "max_full_decode_ms": round(max(decode_latencies, default=0.0), 1),
        "results": results,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Audio-in-the-Loop QA Benchmark for Sherpa-ONNX Zipformer-vi")
    ap.add_argument("--apk", type=pathlib.Path, help="Path to app-release.apk containing Zipformer ONNX assets")
    ap.add_argument("--model-dir", type=pathlib.Path, help="Directory with encoder.int8.onnx/decoder.onnx/joiner.int8.onnx/tokens.txt")
    ap.add_argument("--audio-dir", type=pathlib.Path, default=pathlib.Path("/tmp/audio_qa_bench_wavs"), help="Cache directory for Vietnamese TTS WAVs")
    ap.add_argument("--step-ms", type=int, default=250)
    ap.add_argument("--json-out", type=pathlib.Path, help="Optional JSON report output path")
    args = ap.parse_args()

    if not args.apk and not args.model_dir:
        ap.error("Provide --apk or --model-dir")

    tmp_dir: pathlib.Path | None = None
    try:
        if args.model_dir:
            model_dir = args.model_dir
        else:
            tmp_dir = pathlib.Path(tempfile.mkdtemp(prefix="audio_qa_model_"))
            model_dir = _extract_model_from_apk(args.apk, tmp_dir)

        report = run_benchmark(model_dir=model_dir, audio_dir=args.audio_dir, step_ms=args.step_ms)
        if args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        print(f"Audio-in-the-Loop QA: {report['cases_passed']}/{report['cases_total']} PASS | init={report['model_init_ms']}ms | avg_decode={report['avg_full_decode_ms']}ms")
        for r in report["results"]:
            status = "PASS" if r["passed"] else "FAIL"
            jump = f"jump@{r['first_auto_jump_ms']}ms" if r["first_auto_jump_ms"] is not None else "-"
            print(f"  [{status}] {r['id']:20s} | {r['full_decode_ms']:5.1f}ms | {jump:12s} | {r['full_text']!r}")
        return 0 if report["ok"] else 1
    finally:
        if tmp_dir and tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
