"""Real Android Device & Docker Emulator ADB QA Runner.

Installs built Flutter `.apk` files onto either the built-in KVM Docker Android Emulator
(`android-emulator:5556`) or a real Android phone over ADB Wi-Fi/USB, launches the app,
dumps UI hierarchy, taps safe interactive screens, captures real Android PNG screenshots,
and analyzes `adb logcat` for native/Java/Flutter crashes.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any


DEFAULT_ADB_TARGET = "android-emulator:5556"
_TARGET_RE = re.compile(r"^[a-zA-Z0-9._-]+(?::\d{2,5})?$")
_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")

_SKIP_TAP_KEYWORDS = (
    "xóa",
    "delete",
    "remove",
    "thoát",
    "exit",
    "đăng xuất",
    "logout",
    "cài đặt ứng dụng",
    "open settings",
    "reset",
    "đặt lại",
)
_PREFERRED_TAP_KEYWORDS = (
    "kiểm tra micro",
    "test mic",
    "chơi ngay",
    "bắt đầu",
    "start",
    "tập thử",
    "thống kê",
    "luyện",
    "xem",
    "tiếp",
)


def resolve_adb_target(target: str | None = None) -> str:
    raw = (target or os.environ.get("ANDROID_ADB_TARGET") or DEFAULT_ADB_TARGET).strip()
    if not raw or not _TARGET_RE.match(raw):
        raise ValueError(f"Địa chỉ ADB target không hợp lệ: {raw!r} (ví dụ: android-emulator:5556 hoặc 192.168.1.50:5555)")
    return raw


def _adb_env() -> dict[str, str]:
    env = dict(os.environ)
    key_path = env.get("ADB_VENDOR_KEYS") or "/adb-keys/adbkey"
    if Path(key_path).is_file():
        env["ADB_VENDOR_KEYS"] = key_path
    return env


def _run_adb(args: list[str], *, timeout: int = 30, text: bool = True) -> subprocess.CompletedProcess[Any]:
    adb_bin = shutil.which("adb")
    if not adb_bin:
        raise FileNotFoundError("Không tìm thấy lệnh `adb` trong container/hệ thống.")
    return subprocess.run(
        [adb_bin, *args],
        capture_output=True,
        text=text,
        timeout=timeout,
        env=_adb_env(),
    )


def inspect_apk_metadata(apk_path: Path, apk_meta_path: Path | None = None) -> dict[str, Any]:
    """Extract package_name, native ABIs, and embedded AI model assets from APK + optional apk_meta.json."""
    pkg = ""
    app_label = ""
    if apk_meta_path and apk_meta_path.is_file():
        try:
            meta = json.loads(apk_meta_path.read_text(encoding="utf-8"))
            pkg = str(meta.get("application_id") or "").strip()
            app_label = str(meta.get("app_label") or "").strip()
        except Exception:
            pass

    abis: set[str] = set()
    embedded_models: list[str] = []
    manifest_raw = b""
    with zipfile.ZipFile(apk_path, "r") as zf:
        for name in zf.namelist():
            if name.startswith("lib/") and name.endswith(".so"):
                parts = name.split("/")
                if len(parts) >= 3:
                    abis.add(parts[1])
            low = name.lower()
            base_low = Path(name).name.lower()
            if (
                low.endswith((".onnx", ".tflite"))
                or low.endswith("tokens.txt")
                or (low.endswith(".bin") and base_low not in ("assetmanifest.bin", "debugprobeskt.bin", "kernel_blob.bin", "isolate_snapshot_data", "vm_snapshot_data"))
            ):
                embedded_models.append(Path(name).name)
        if "AndroidManifest.xml" in zf.namelist():
            manifest_raw = zf.read("AndroidManifest.xml")

    if not pkg and manifest_raw:
        # Binary AndroidManifest stores strings as UTF-16LE or UTF-8.
        for decoded in (
            manifest_raw.decode("utf-16le", errors="ignore"),
            manifest_raw.decode("utf-8", errors="ignore"),
        ):
            m = re.search(r"\b(com\.aiorchestrator\.[a-zA-Z0-9_]+(?:\.v\d+)?)\b", decoded)
            if m:
                pkg = m.group(1)
                break
        if not pkg:
            for decoded in (
                manifest_raw.decode("utf-16le", errors="ignore"),
                manifest_raw.decode("utf-8", errors="ignore"),
            ):
                m = re.search(r"\b([a-z][a-z0-9_]*\.[a-z][a-z0-9_]*\.[a-z][a-z0-9_.]*)\b", decoded)
                if m and not m.group(1).startswith(("android.", "androidx.", "com.google.android.")):
                    pkg = m.group(1)
                    break

    return {
        "package_name": pkg,
        "app_label": app_label,
        "apk_abis": sorted(abis),
        "embedded_models": sorted(set(embedded_models)),
        "apk_size_mb": round(apk_path.stat().st_size / (1024 * 1024), 2),
    }


def select_compatible_apk(
    artifacts_dir: Path,
    device_abis: list[str],
    preferred_apk: Path | None = None,
) -> tuple[Path | None, Path | None]:
    """Pick the best APK in `.artifacts/` matching `device_abis` (e.g. `app-release.apk` for arm64, `app-qa-x64.apk` for x86_64 emulator)."""
    candidates: list[Path] = []
    if preferred_apk and preferred_apk.is_file():
        candidates.append(preferred_apk)
    if artifacts_dir.is_dir():
        for p in sorted(artifacts_dir.glob("*.apk")):
            if p not in candidates:
                candidates.append(p)
    if not candidates:
        return None, None

    meta_path = artifacts_dir / "apk_meta.json"
    meta_filename = ""
    if meta_path.is_file():
        try:
            meta_filename = str(json.loads(meta_path.read_text(encoding="utf-8")).get("filename") or "")
        except Exception:
            meta_filename = ""

    dev_set = set(device_abis or [])
    for cand in candidates:
        cand_meta = meta_path if (meta_path.is_file() and cand.name == meta_filename) else None
        info = inspect_apk_metadata(cand, cand_meta)
        apk_abis = set(info.get("apk_abis") or [])
        if not dev_set or not apk_abis or (apk_abis & dev_set):
            return cand, cand_meta

    first = candidates[0]
    first_meta = meta_path if (meta_path.is_file() and first.name == meta_filename) else None
    return first, first_meta


def check_android_device_status(target: str | None = None) -> dict[str, Any]:
    """Check whether the Docker Android Emulator or remote ADB device is reachable & booted."""
    try:
        eff_target = resolve_adb_target(target)
    except ValueError as exc:
        return {"available": False, "booted": False, "target": str(target or ""), "detail": str(exc)}

    if not shutil.which("adb"):
        return {
            "available": False,
            "booted": False,
            "target": eff_target,
            "detail": "Chưa cài `adb` trong container web.",
        }

    try:
        if ":" in eff_target:
            conn = _run_adb(["connect", eff_target], timeout=12)
            conn_out = ((conn.stdout or "") + " " + (conn.stderr or "")).strip()
        else:
            conn_out = "usb/serial"

        state_proc = _run_adb(["-s", eff_target, "get-state"], timeout=8)
        state = (state_proc.stdout or "").strip()
        if state_proc.returncode != 0 or state != "device":
            return {
                "available": False,
                "booted": False,
                "target": eff_target,
                "state": state or "offline",
                "detail": f"Chưa kết nối được thiết bị Android `{eff_target}` ({conn_out or state_proc.stderr.strip()}). Hãy khởi động `docker compose --profile android-qa up -d android-emulator` hoặc bật ADB Wi-Fi trên điện thoại.",
            }

        boot = _run_adb(["-s", eff_target, "shell", "getprop", "sys.boot_completed"], timeout=8).stdout.strip()
        rel = _run_adb(["-s", eff_target, "shell", "getprop", "ro.build.version.release"], timeout=8).stdout.strip()
        model = _run_adb(["-s", eff_target, "shell", "getprop", "ro.product.model"], timeout=8).stdout.strip()
        abi_raw = _run_adb(["-s", eff_target, "shell", "getprop", "ro.product.cpu.abilist"], timeout=8).stdout.strip()
        abis = [x.strip() for x in abi_raw.split(",") if x.strip()]
        booted = boot == "1"
        return {
            "available": True,
            "booted": booted,
            "target": eff_target,
            "state": "device",
            "android_version": rel or "unknown",
            "model": model or "Android Device",
            "abis": abis,
            "supports_arm64": "arm64-v8a" in abis,
            "detail": (
                f"Sẵn sàng: {model or eff_target} (Android {rel}, ABIs: {', '.join(abis)})"
                if booted
                else f"Thiết bị {eff_target} đang khởi động (sys.boot_completed={boot or '0'})…"
            ),
        }
    except subprocess.TimeoutExpired:
        return {
            "available": False,
            "booted": False,
            "target": eff_target,
            "detail": f"Hết thời gian kết nối ADB tới `{eff_target}`.",
        }
    except Exception as exc:
        return {
            "available": False,
            "booted": False,
            "target": eff_target,
            "detail": f"Lỗi kiểm tra ADB: {exc}",
        }


def parse_uiautomator_nodes(xml_text: str) -> list[dict[str, Any]]:
    """Parse Android `uiautomator dump` XML into structured UI nodes with tap coordinates."""
    if not xml_text or "<hierarchy" not in xml_text:
        return []
    start = xml_text.find("<hierarchy")
    if start > 0:
        xml_text = xml_text[start:]
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    nodes: list[dict[str, Any]] = []
    for elem in root.iter("node"):
        text = (elem.attrib.get("text") or "").strip()
        desc = (elem.attrib.get("content-desc") or "").strip()
        label = desc or text
        bounds = elem.attrib.get("bounds") or ""
        m = _BOUNDS_RE.match(bounds)
        if not m:
            continue
        x1, y1, x2, y2 = (int(m.group(i)) for i in range(1, 5))
        w, h = x2 - x1, y2 - y1
        if w <= 10 or h <= 10:
            continue
        nodes.append(
            {
                "label": label,
                "text": text,
                "content_desc": desc,
                "class": elem.attrib.get("class") or "",
                "clickable": elem.attrib.get("clickable") == "true",
                "enabled": elem.attrib.get("enabled", "true") == "true",
                "bounds": [x1, y1, x2, y2],
                "center": [(x1 + x2) // 2, (y1 + y2) // 2],
            }
        )
    return nodes


def pick_safe_tap_targets(nodes: list[dict[str, Any]], *, max_taps: int = 2) -> list[dict[str, Any]]:
    """Choose safe, high-signal interactive buttons from UI hierarchy for smoke testing."""
    candidates: list[tuple[int, dict[str, Any]]] = []
    seen_labels: set[str] = set()
    for n in nodes:
        label = (n.get("label") or "").strip()
        if not label or not n.get("enabled", True):
            continue
        low = label.lower()
        if any(bad in low for bad in _SKIP_TAP_KEYWORDS):
            continue
        # Ignore giant root containers covering almost the whole screen
        x1, y1, x2, y2 = n["bounds"]
        if (x2 - x1) > 950 and (y2 - y1) > 1600:
            continue
        if low in seen_labels:
            continue
        score = 0
        if n.get("clickable"):
            score += 3
        if any(good in low for good in _PREFERRED_TAP_KEYWORDS):
            score += 5
        if score <= 0:
            continue
        seen_labels.add(low)
        candidates.append((score, n))

    candidates.sort(key=lambda item: (-item[0], item[1]["bounds"][1]))
    return [c[1] for c in candidates[: max(0, max_taps)]]


def parse_logcat_crashes(logcat_text: str, package_name: str = "") -> list[dict[str, str]]:
    """Detect fatal Java/Kotlin, native `.so`, ANR, and Flutter runtime errors from `adb logcat`."""
    if not logcat_text:
        return []
    lines = logcat_text.splitlines()
    crashes: list[dict[str, str]] = []
    seen_keys: set[str] = set()

    patterns: list[tuple[str, re.Pattern[str]]] = [
        ("fatal_exception", re.compile(r"FATAL EXCEPTION:")),
        ("native_link_error", re.compile(r"(UnsatisfiedLinkError|dlopen failed|cannot locate symbol)")),
        ("native_signal", re.compile(r"Fatal signal \d+ \((SIGSEGV|SIGABRT|SIGBUS|SIGILL)\)")),
        ("anr", re.compile(r"ANR in ")),
        ("flutter_error", re.compile(r"(EXCEPTION CAUGHT BY|Unhandled Exception:|FlutterError|Null check operator used on a null value)")),
    ]

    for idx, line in enumerate(lines):
        for kind, pat in patterns:
            if not pat.search(line):
                continue
            snippet_lines = lines[idx : min(len(lines), idx + 10)]
            snippet = "\n".join(snippet_lines)
            # If package_name is known, ignore unrelated system-process crashes that don't mention our package/flutter/onnx
            if package_name and kind in ("fatal_exception", "anr", "native_signal"):
                low_snip = snippet.lower()
                if (
                    package_name.lower() not in low_snip
                    and "flutter" not in low_snip
                    and "sherpa" not in low_snip
                    and "onnx" not in low_snip
                ):
                    continue
            key = f"{kind}:{line[:90]}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            crashes.append(
                {
                    "kind": kind,
                    "summary": line.strip()[:220],
                    "snippet": snippet[:1200],
                }
            )
            if len(crashes) >= 8:
                return crashes
    return crashes


def _capture_screenshot(target: str, out_path: Path) -> bool:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    proc = _run_adb(["-s", target, "exec-out", "screencap", "-p"], timeout=20, text=False)
    if proc.returncode != 0 or not proc.stdout or not proc.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    out_path.write_bytes(proc.stdout)
    return out_path.stat().st_size > 4096


def _is_process_alive(target: str, package_name: str) -> tuple[bool, str]:
    proc = _run_adb(["-s", target, "shell", "pidof", package_name], timeout=8)
    pid = (proc.stdout or "").strip()
    return (bool(pid and pid.split()[0].isdigit()), pid)


def _dump_ui_xml(target: str) -> str:
    _run_adb(["-s", target, "shell", "uiautomator", "dump", "/sdcard/qa_window_dump.xml"], timeout=18)
    cat = _run_adb(["-s", target, "shell", "cat", "/sdcard/qa_window_dump.xml"], timeout=10)
    return cat.stdout or ""


def run_android_device_qa(
    apk_path: Path,
    evidence_dir: Path,
    *,
    apk_meta_path: Path | None = None,
    target: str | None = None,
    package_name: str = "",
    grant_permissions: bool = True,
    max_taps: int = 2,
    launch_wait_s: float = 4.5,
) -> dict[str, Any]:
    """Install APK on Android Emulator / Device via ADB, test launch + UI taps, capture screenshots & logcat."""
    started = time.monotonic()
    if not apk_path.is_file():
        return {
            "ok": False,
            "passed": False,
            "summary": f"Không tìm thấy file APK tại `{apk_path}`.",
            "crashes": [],
            "screenshots": [],
        }

    status = check_android_device_status(target)
    if not status.get("available") or not status.get("booted"):
        return {
            "ok": False,
            "passed": False,
            "skipped": False,
            "target": status.get("target", ""),
            "device_status": status,
            "summary": status.get("detail") or "Android Emulator/Device chưa sẵn sàng.",
            "crashes": [],
            "screenshots": [],
        }

    eff_target = str(status["target"])
    apk_info = inspect_apk_metadata(apk_path, apk_meta_path)
    pkg = (package_name or apk_info.get("package_name") or "").strip()
    if not pkg:
        return {
            "ok": False,
            "passed": False,
            "target": eff_target,
            "summary": "Không xác định được `package_name` (applicationId) từ file APK.",
            "crashes": [],
            "screenshots": [],
        }

    device_abis: list[str] = list(status.get("abis") or [])
    apk_abis: list[str] = list(apk_info.get("apk_abis") or [])
    if apk_abis and device_abis and not (set(apk_abis) & set(device_abis)):
        return {
            "ok": False,
            "passed": False,
            "target": eff_target,
            "package_name": pkg,
            "apk_abis": apk_abis,
            "device_abis": device_abis,
            "summary": f"Không tương thích kiến trúc CPU: APK chỉ có {apk_abis}, thiết bị chỉ hỗ trợ {device_abis}.",
            "crashes": [],
            "screenshots": [],
        }

    evidence_dir.mkdir(parents=True, exist_ok=True)
    screenshots: list[str] = []
    tapped_actions: list[dict[str, Any]] = []

    # 1. Clear logcat & wake screen
    _run_adb(["-s", eff_target, "logcat", "-c"], timeout=10)
    _run_adb(["-s", eff_target, "shell", "input", "keyevent", "KEYCODE_WAKEUP"], timeout=8)
    _run_adb(["-s", eff_target, "shell", "wm", "dismiss-keyguard"], timeout=8)

    # 2. Install APK (-r replace, -g auto-grant runtime permissions like RECORD_AUDIO)
    install_cmd = ["-s", eff_target, "install", "-r"]
    if grant_permissions:
        install_cmd.append("-g")
    install_cmd.append(str(apk_path))
    inst = _run_adb(install_cmd, timeout=210)
    inst_out = ((inst.stdout or "") + "\n" + (inst.stderr or "")).strip()
    install_ok = inst.returncode == 0 and "Success" in inst_out
    if not install_ok:
        return {
            "ok": False,
            "passed": False,
            "target": eff_target,
            "device_model": status.get("model", ""),
            "android_version": status.get("android_version", ""),
            "device_abis": device_abis,
            "package_name": pkg,
            "apk_size_mb": apk_info["apk_size_mb"],
            "apk_abis": apk_abis,
            "embedded_models": apk_info["embedded_models"],
            "install_ok": False,
            "launch_ok": False,
            "summary": f"Cài đặt APK thất bại (`adb install`): {inst_out[-500:]}",
            "crashes": [{"kind": "install_failed", "summary": inst_out[-300:], "snippet": inst_out[-1000:]}],
            "screenshots": [],
            "duration_s": round(time.monotonic() - started, 1),
        }

    # 3. Clean launch app via launcher intent and wait until real UI renders (skip splash screen)
    _run_adb(["-s", eff_target, "shell", "am", "force-stop", pkg], timeout=10)
    launch = _run_adb(
        ["-s", eff_target, "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"],
        timeout=20,
    )
    time.sleep(max(3.0, launch_wait_s))
    nodes: list[dict[str, Any]] = []
    for _ in range(5):
        ui_xml = _dump_ui_xml(eff_target)
        nodes = parse_uiautomator_nodes(ui_xml)
        if pick_safe_tap_targets(nodes, max_taps=1):
            break
        time.sleep(2.0)

    alive_launch, pid_launch = _is_process_alive(eff_target, pkg)
    launch_ok = launch.returncode == 0 and alive_launch

    # 4. Capture Home screen screenshot (after first real UI frame is ready)
    home_shot = evidence_dir / "android_01_home.png"
    if _capture_screenshot(eff_target, home_shot):
        screenshots.append(f".qa_evidence/{home_shot.name}")

    # 5. Safely tap interactive controls from UI hierarchy
    tap_targets = pick_safe_tap_targets(nodes, max_taps=max_taps)

    for idx, node in enumerate(tap_targets, start=1):
        cx, cy = node["center"]
        _run_adb(["-s", eff_target, "shell", "input", "tap", str(cx), str(cy)], timeout=10)
        time.sleep(2.5)
        alive_now, pid_now = _is_process_alive(eff_target, pkg)
        shot_name = f"android_{idx + 1:02d}_tap.png"
        shot_path = evidence_dir / shot_name
        shot_ok = _capture_screenshot(eff_target, shot_path)
        if shot_ok:
            screenshots.append(f".qa_evidence/{shot_name}")
        tapped_actions.append(
            {
                "label": node["label"][:80],
                "x": cx,
                "y": cy,
                "alive_after": alive_now,
                "pid": pid_now,
                "screenshot": f".qa_evidence/{shot_name}" if shot_ok else "",
            }
        )
        if not alive_now:
            break

    alive_final, pid_final = _is_process_alive(eff_target, pkg)

    # 6. Collect logcat & detect fatal/native/Flutter crashes
    log_proc = _run_adb(["-s", eff_target, "logcat", "-d", "-v", "time"], timeout=20)
    logcat_raw = log_proc.stdout or ""
    crashes = parse_logcat_crashes(logcat_raw, package_name=pkg)

    # Keep relevant logcat lines (app/flutter/sherpa/onnx/errors) for operator diagnostics
    filtered_log_lines = [
        ln
        for ln in logcat_raw.splitlines()
        if any(k in ln.lower() for k in ("flutter", "sherpa", "onnx", pkg.lower(), "fatal", "androidruntime", "exception"))
    ]
    logcat_tail = "\n".join(filtered_log_lines[-80:])

    passed = bool(install_ok and launch_ok and alive_final and len(crashes) == 0 and len(screenshots) >= 1)
    elapsed = round(time.monotonic() - started, 1)

    if passed:
        summary = (
            f"PASS trên Android thật/Emulator ({status.get('model')} · Android {status.get('android_version')}): "
            f"cài sạch `{pkg}` ({apk_info['apk_size_mb']} MB), mở app sống ổn định (PID {pid_final}), "
            f"chụp {len(screenshots)} ảnh màn hình thật, tương tác {len(tapped_actions)} nút, 0 crash trong logcat ({elapsed}s)."
        )
    else:
        reasons = []
        if not launch_ok:
            reasons.append("app không mở được hoặc tự thoát ngay sau khi launch")
        if not alive_final:
            reasons.append("app bị tắt đột ngột sau khi tương tác UI")
        if crashes:
            reasons.append(f"phát hiện {len(crashes)} lỗi crash trong logcat ({crashes[0]['kind']})")
        if not screenshots:
            reasons.append("không chụp được ảnh màn hình Android")
        summary = f"FAIL Android Device QA ({status.get('model')}): " + "; ".join(reasons) + f" ({elapsed}s)."

    return {
        "ok": passed,
        "passed": passed,
        "target": eff_target,
        "device_model": status.get("model", ""),
        "android_version": status.get("android_version", ""),
        "device_abis": device_abis,
        "package_name": pkg,
        "app_label": apk_info.get("app_label", ""),
        "apk_size_mb": apk_info["apk_size_mb"],
        "apk_abis": apk_abis,
        "embedded_models": apk_info["embedded_models"],
        "install_ok": install_ok,
        "launch_ok": launch_ok,
        "alive_after_interact": alive_final,
        "pid": pid_final or pid_launch,
        "ui_nodes_count": len(nodes),
        "tapped_actions": tapped_actions,
        "screenshots": screenshots,
        "crashes": crashes,
        "logcat_tail": logcat_tail[-4000:],
        "duration_s": elapsed,
        "summary": summary,
    }
