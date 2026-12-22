"""Unit & API tests for Capability Plugin Registry (Git URL validation, auto-detect, vendoring & prompt injection)."""
from __future__ import annotations

import pathlib
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.db import CoreStore, build_engine
from core.engine.dispatcher import OrchestrationEngine
from core.llm_runner import RoleLLMRunner
from core.plugin_registry import PluginRegistryStore, detect_plugin_metadata, validate_plugin_repo_url
from routers.plugins_routes import build_plugins_router


def test_validate_plugin_repo_url_enforces_https_and_safety() -> None:
    url, br = validate_plugin_repo_url("https://github.com/hung146164/flutter_monetization_kit", "main")
    assert url == "https://github.com/hung146164/flutter_monetization_kit"
    assert br == "main"

    for bad in [
        "",
        "http://github.com/owner/repo",
        "file:///etc/passwd",
        "/data/Projects/local",
        "https://github.com/owner/repo;rm -rf /",
        "https://github.com/onlyowner",
    ]:
        with pytest.raises(ValueError):
            validate_plugin_repo_url(bad)

    with pytest.raises(ValueError):
        validate_plugin_repo_url("https://github.com/owner/repo", "bad;branch")


def test_detect_plugin_metadata_auto_detects_flutter_package_and_guide(tmp_path: pathlib.Path) -> None:
    repo = tmp_path / "kit"
    repo.mkdir()
    (repo / "pubspec.yaml").write_text(
        "name: flutter_monetization_kit\n"
        "description: Plug-and-play Ads + IAP\n"
        "version: 1.0.0\n"
        "executables:\n"
        "  setup_monetization: setup_monetization\n",
        encoding="utf-8",
    )
    (repo / "AGENTS_INTEGRATION_GUIDE.md").write_text("# Guide\nCall MonetizationKit.init()\n", encoding="utf-8")

    meta = detect_plugin_metadata(repo, repo_url="https://github.com/hung146164/flutter_monetization_kit")
    assert meta["id"] == "flutter_monetization_kit"
    assert meta["stack"] == "flutter-mobile"
    assert meta["vendor_subdir"] == "packages/flutter_monetization_kit"
    assert meta["setup_command"] == "dart run flutter_monetization_kit:setup_monetization --app-dir ."
    assert "MonetizationKit.init()" in meta["guide_markdown"]


def test_vendor_plugins_excludes_git_and_example_and_formats_prompt(tmp_path: pathlib.Path) -> None:
    reg = PluginRegistryStore(tmp_path / "plugins")
    repo_dir = reg.plugin_repo_dir("flutter_monetization_kit")
    (repo_dir / "lib").mkdir(parents=True)
    (repo_dir / ".git").mkdir()
    (repo_dir / "example").mkdir()
    (repo_dir / "pubspec.yaml").write_text("name: flutter_monetization_kit\n", encoding="utf-8")
    (repo_dir / "lib" / "flutter_monetization_kit.dart").write_text("library kit;\n", encoding="utf-8")
    (repo_dir / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (repo_dir / "example" / "demo.dart").write_text("void main() {}\n", encoding="utf-8")

    reg._save_index(
        {
            "flutter_monetization_kit": {
                "id": "flutter_monetization_kit",
                "name": "flutter_monetization_kit",
                "package_name": "flutter_monetization_kit",
                "stack": "flutter-mobile",
                "commit_sha": "1234567890abcdef",
                "commit_short": "12345678",
                "vendor_subdir": "packages/flutter_monetization_kit",
                "setup_command": "dart run flutter_monetization_kit:setup_monetization --app-dir .",
                "guide_file": "AGENTS_INTEGRATION_GUIDE.md",
                "guide_markdown": "Use SmartAdBanner()",
                "repo_url": "https://github.com/hung146164/flutter_monetization_kit",
            }
        }
    )

    app_dir = tmp_path / "my_app"
    app_dir.mkdir()
    vendored = reg.vendor_plugins_into_project(app_dir, ["flutter_monetization_kit"])
    assert len(vendored) == 1
    assert (app_dir / "packages" / "flutter_monetization_kit" / "lib" / "flutter_monetization_kit.dart").is_file()
    assert not (app_dir / "packages" / "flutter_monetization_kit" / ".git").exists()
    assert not (app_dir / "packages" / "flutter_monetization_kit" / "example").exists()

    prompt_blk = reg.format_plugins_prompt_block(["flutter_monetization_kit"])
    assert "path: packages/flutter_monetization_kit" in prompt_blk
    assert "Use SmartAdBanner()" in prompt_blk
    assert "setup_monetization" in prompt_blk


def test_plugins_api_router_list_project_toggle_and_remove(tmp_path: pathlib.Path) -> None:
    store = CoreStore(build_engine(tmp_path / "core.db"))
    reg = PluginRegistryStore(tmp_path / "plugins")
    # Seed a local plugin repo
    rdir = reg.plugin_repo_dir("demo_kit")
    (rdir / "lib").mkdir(parents=True)
    (rdir / "pubspec.yaml").write_text("name: demo_kit\n", encoding="utf-8")
    (rdir / "lib" / "demo_kit.dart").write_text("const demo = 1;\n", encoding="utf-8")
    reg._save_index(
        {
            "demo_kit": {
                "id": "demo_kit",
                "name": "Demo Kit",
                "package_name": "demo_kit",
                "stack": "flutter-mobile",
                "commit_sha": "abcdef12",
                "commit_short": "abcdef12",
                "vendor_subdir": "packages/demo_kit",
                "setup_command": "",
                "guide_file": "",
                "guide_markdown": "",
                "repo_url": "https://github.com/owner/demo_kit",
            }
        }
    )
    from core.workspace_git import ProjectWorkspaceManager

    ws_mgr = ProjectWorkspaceManager(tmp_path / "workspaces")
    eng = OrchestrationEngine(store, RoleLLMRunner(lambda _: None), workspace_mgr=ws_mgr, plugin_registry=reg)
    proj = store.create_project(
        name="PluginApp",
        product_type="Mobile App",
        description="App with plugin",
        workspace_path=str(tmp_path / "workspaces" / "p"),
        verify_command="flutter test",
    )

    api_app = FastAPI()
    api_app.include_router(build_plugins_router(registry=reg, store=store, engine=eng))
    client = TestClient(api_app)

    assert len(client.get("/api/plugins").json()["plugins"]) == 1
    res = client.post(f"/api/projects/{proj['id']}/plugins", json={"plugin_ids": ["demo_kit"]})
    assert res.status_code == 200
    assert res.json()["enabled_plugins"] == ["demo_kit"]
    assert (ws_mgr.project_dir(proj["id"]) / "packages" / "demo_kit" / "lib" / "demo_kit.dart").is_file()

    # Delete plugin cleanly
    assert client.delete("/api/plugins/demo_kit").status_code == 200
    assert client.get("/api/plugins").json()["plugins"] == []
