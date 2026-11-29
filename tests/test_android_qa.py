import json
import zipfile
from pathlib import Path

import pytest

from core.android_qa import (
    inspect_apk_metadata,
    parse_logcat_crashes,
    parse_uiautomator_nodes,
    pick_safe_tap_targets,
    resolve_adb_target,
)


def test_resolve_adb_target_validates_host_port():
    assert resolve_adb_target("android-emulator:5556") == "android-emulator:5556"
    assert resolve_adb_target("192.168.1.50:5555") == "192.168.1.50:5555"
    with pytest.raises(ValueError):
        resolve_adb_target("192.168.1.50:5555; rm -rf /")


def test_inspect_apk_metadata_reads_meta_abis_and_models(tmp_path: Path):
    apk = tmp_path / "app-release.apk"
    with zipfile.ZipFile(apk, "w") as zf:
        zf.writestr("lib/arm64-v8a/libflutter.so", b"elf")
        zf.writestr("lib/arm64-v8a/libsherpa-onnx-c-api.so", b"elf")
        zf.writestr("assets/flutter_assets/assets/models/zipformer_vi/encoder.int8.onnx", b"onnx")
        zf.writestr("assets/flutter_assets/assets/models/zipformer_vi/tokens.txt", b"tok")
    meta = tmp_path / "apk_meta.json"
    meta.write_text(
        json.dumps({"application_id": "com.aiorchestrator.app_template.v5", "app_label": "Dino (v5)"}),
        encoding="utf-8",
    )

    info = inspect_apk_metadata(apk, meta)
    assert info["package_name"] == "com.aiorchestrator.app_template.v5"
    assert info["app_label"] == "Dino (v5)"
    assert info["apk_abis"] == ["arm64-v8a"]
    assert "encoder.int8.onnx" in info["embedded_models"]
    assert "tokens.txt" in info["embedded_models"]


def test_parse_uiautomator_nodes_and_pick_safe_targets():
    xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
    <hierarchy rotation="0">
      <node text="" content-desc="root" bounds="[0,0][1080,2400]" clickable="false" enabled="true">
        <node text="Xóa dữ liệu" content-desc="" bounds="[50,100][400,200]" clickable="true" enabled="true" />
        <node text="" content-desc="Kiểm tra Micro" bounds="[50,300][500,420]" clickable="true" enabled="true" />
        <node text="Chơi ngay" content-desc="" bounds="[50,500][500,620]" clickable="true" enabled="true" />
      </node>
    </hierarchy>"""
    nodes = parse_uiautomator_nodes(xml)
    assert len(nodes) == 4
    picked = pick_safe_tap_targets(nodes, max_taps=2)
    labels = [p["label"] for p in picked]
    assert "Kiểm tra Micro" in labels
    assert "Chơi ngay" in labels
    assert "Xóa dữ liệu" not in labels


def test_parse_logcat_crashes_detects_fatal_and_native_errors():
    logcat = """
11-29 10:00:01.000 I/flutter ( 1234): Model warmed up
11-29 10:00:02.000 E/AndroidRuntime( 1234): FATAL EXCEPTION: main
11-29 10:00:02.001 E/AndroidRuntime( 1234): Process: com.aiorchestrator.app_template.v5, PID: 1234
11-29 10:00:02.002 E/AndroidRuntime( 1234): java.lang.UnsatisfiedLinkError: dlopen failed: library "libsherpa-onnx.so" not found
"""
    crashes = parse_logcat_crashes(logcat, package_name="com.aiorchestrator.app_template.v5")
    kinds = {c["kind"] for c in crashes}
    assert "fatal_exception" in kinds
    assert "native_link_error" in kinds
