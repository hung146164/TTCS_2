import importlib.util
from pathlib import Path

_AUDIT_PATH = Path(__file__).resolve().parents[1] / "docker" / "qa_browser_audit.py"
_SPEC = importlib.util.spec_from_file_location("qa_browser_audit_mod", _AUDIT_PATH)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)

_WEB_VIEWPORT_MATRIX = _MOD._WEB_VIEWPORT_MATRIX
_run_resolution_matrix = _MOD._run_resolution_matrix


def test_resolution_matrix_skips_flutter_and_mobile_viewport(tmp_path: Path):
    issues: list[dict] = []
    shots: list[dict] = []

    res_mobile = _run_resolution_matrix(
        browser=None,
        base_url="http://127.0.0.1:8000",
        evidence_dir=tmp_path,
        screenshots=shots,
        issues=issues,
        config={},
        is_mobile_mode=True,
        pages_report=[],
    )
    assert res_mobile["skipped"] is True
    assert res_mobile["reason"] == "flutter_or_mobile_viewport"
    assert issues == []

    res_flutter = _run_resolution_matrix(
        browser=None,
        base_url="http://127.0.0.1:8000",
        evidence_dir=tmp_path,
        screenshots=shots,
        issues=issues,
        config={},
        is_mobile_mode=False,
        pages_report=[{"route": "/", "is_flutter_canvaskit": True}],
    )
    assert res_flutter["skipped"] is True
    assert res_flutter["reason"] == "flutter_canvaskit_detected"
    assert issues == []


def test_web_viewport_matrix_covers_four_responsive_sizes():
    labels = [v["label"] for v in _WEB_VIEWPORT_MATRIX]
    assert labels == ["360×640", "390×844", "768×1024", "1440×900"]
    touch_labels = [v["label"] for v in _WEB_VIEWPORT_MATRIX if v["touch"]]
    assert touch_labels == ["360×640", "390×844"]
