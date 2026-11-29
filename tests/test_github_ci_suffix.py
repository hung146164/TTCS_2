from pathlib import Path

from core.github_ci import _apply_android_build_suffix, build_flutter_ci_workflow_yaml


def test_apply_android_build_suffix_kts_and_manifest(tmp_path: Path):
    gradle = tmp_path / "android/app/build.gradle.kts"
    gradle.parent.mkdir(parents=True, exist_ok=True)
    gradle.write_text(
        'android {\n'
        '    namespace = "com.aiorchestrator.app_template"\n'
        '    defaultConfig {\n'
        '        applicationId = "com.aiorchestrator.app_template"\n'
        '    }\n'
        '}\n',
        encoding="utf-8",
    )
    manifest = tmp_path / "android/app/src/main/AndroidManifest.xml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        '<manifest><application android:label="Dino N/L"></application></manifest>',
        encoding="utf-8",
    )

    info1 = _apply_android_build_suffix(tmp_path, 4)
    assert info1["application_id"] == "com.aiorchestrator.app_template.v4"
    assert info1["app_label"] == "Dino N/L (v4)"
    gtext = gradle.read_text(encoding="utf-8")
    assert 'namespace = "com.aiorchestrator.app_template"' in gtext
    assert 'applicationId = "com.aiorchestrator.app_template.v4"' in gtext
    assert 'android:label="Dino N/L (v4)"' in manifest.read_text(encoding="utf-8")

    # Applying build_seq=5 replaces .v4 -> .v5 cleanly (no .v4.v5 stacking!)
    info2 = _apply_android_build_suffix(tmp_path, 5)
    assert info2["application_id"] == "com.aiorchestrator.app_template.v5"
    assert info2["app_label"] == "Dino N/L (v5)"
    assert 'applicationId = "com.aiorchestrator.app_template.v5"' in gradle.read_text(encoding="utf-8")
    assert 'android:label="Dino N/L (v5)"' in manifest.read_text(encoding="utf-8")


def test_workflow_yaml_includes_version_flags():
    yml = build_flutter_ci_workflow_yaml(build_mode="release", artifact_basename="app_ln", build_seq=6)
    assert "--build-number=6 --build-name=1.0.6" in yml
    assert "app_ln-v6-release.apk" in yml
