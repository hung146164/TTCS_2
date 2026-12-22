from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
from cryptography.fernet import Fernet


DEFAULT_GITHUB_CI_REPO = "hung146164/ai-mobile-builds"

SKIP_SNAPSHOT_DIRS = {
    ".git",
    ".worktrees",
    ".artifacts",
    ".dart_tool",
    ".gradle",
    ".qa_evidence",
    ".py_deps",
    ".venv",
    "__pycache__",
    "node_modules",
    "build",
}


def normalize_github_repo(raw: str) -> str:
    """Accept `owner/repo` or `https://github.com/owner/repo(.git)` and return `owner/repo`."""
    text = (raw or "").strip()
    if not text:
        return ""
    text = re.sub(r"^https?://(?:www\.)?github\.com/", "", text, flags=re.I)
    text = re.sub(r"^git@github\.com:", "", text, flags=re.I)
    text = re.sub(r"\.git$", "", text, flags=re.I).strip("/")
    parts = [p for p in text.split("/") if p]
    if len(parts) < 2:
        raise ValueError("Repo GitHub phải có dạng `owner/repo` hoặc `https://github.com/owner/repo`.")
    owner, repo = parts[0], parts[1]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+", repo):
        raise ValueError("Tên owner/repo GitHub chứa ký tự không hợp lệ.")
    return f"{owner}/{repo}"


def _token_hint(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return ""
    if len(t) <= 10:
        return "****"
    return f"{t[:6]}…{t[-4:]}"


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class GitHubCIConfigStore:
    """Fernet-encrypted persistent configuration for GitHub Actions APK Build Farm."""

    def __init__(self, config_path: Path, vault: Fernet) -> None:
        self.path = config_path
        self.vault = vault

    def _read_raw(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "repo": DEFAULT_GITHUB_CI_REPO,
                "token_enc": "",
                "token_hint": "",
                "auto_on_deploy": True,
                "build_mode": "release",
                "status": "unconfigured",
                "detail": "Chưa nhập GitHub Personal Access Token (PAT).",
                "checked_at": None,
            }
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {"repo": DEFAULT_GITHUB_CI_REPO, "token_enc": ""}

    def _write_raw(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def get_secret_config(self) -> dict[str, Any]:
        raw = self._read_raw()
        token = ""
        enc = raw.get("token_enc") or ""
        if enc:
            try:
                token = self.vault.decrypt(enc.encode("utf-8")).decode("utf-8")
            except Exception:
                token = ""
        return {
            "repo": raw.get("repo") or DEFAULT_GITHUB_CI_REPO,
            "token": token,
            "auto_on_deploy": bool(raw.get("auto_on_deploy", True)),
            "build_mode": "debug" if raw.get("build_mode") == "debug" else "release",
            "status": raw.get("status") or ("configured" if token else "unconfigured"),
            "detail": raw.get("detail") or "",
            "checked_at": raw.get("checked_at"),
        }

    def get_public_config(self) -> dict[str, Any]:
        raw = self._read_raw()
        has_token = bool(raw.get("token_enc"))
        return {
            "configured": bool(has_token and raw.get("repo")),
            "repo": raw.get("repo") or DEFAULT_GITHUB_CI_REPO,
            "repo_url": f"https://github.com/{raw.get('repo') or DEFAULT_GITHUB_CI_REPO}",
            "has_token": has_token,
            "token_hint": raw.get("token_hint") or "",
            "auto_on_deploy": bool(raw.get("auto_on_deploy", True)),
            "build_mode": "debug" if raw.get("build_mode") == "debug" else "release",
            "status": raw.get("status") or ("configured" if has_token else "unconfigured"),
            "detail": raw.get("detail") or ("Sẵn sàng" if has_token else "Chưa nhập GitHub PAT"),
            "checked_at": raw.get("checked_at"),
        }

    def save(
        self,
        *,
        repo: str | None = None,
        token: str | None = None,
        auto_on_deploy: bool | None = None,
        build_mode: str | None = None,
        status: str | None = None,
        detail: str | None = None,
        checked_at: str | None = None,
    ) -> dict[str, Any]:
        raw = self._read_raw()
        if repo is not None:
            raw["repo"] = normalize_github_repo(repo)
        elif not raw.get("repo"):
            raw["repo"] = DEFAULT_GITHUB_CI_REPO
        if token is not None and token.strip():
            clean_tok = token.strip()
            raw["token_enc"] = self.vault.encrypt(clean_tok.encode("utf-8")).decode("utf-8")
            raw["token_hint"] = _token_hint(clean_tok)
        if auto_on_deploy is not None:
            raw["auto_on_deploy"] = bool(auto_on_deploy)
        if build_mode is not None:
            raw["build_mode"] = "debug" if build_mode == "debug" else "release"
        if status is not None:
            raw["status"] = status
        if detail is not None:
            raw["detail"] = detail
        if checked_at is not None:
            raw["checked_at"] = checked_at
        self._write_raw(raw)
        return self.get_public_config()

    def clear_token(self) -> dict[str, Any]:
        raw = self._read_raw()
        raw["token_enc"] = ""
        raw["token_hint"] = ""
        raw["status"] = "unconfigured"
        raw["detail"] = "Đã xóa GitHub PAT."
        raw["checked_at"] = _utc_iso()
        self._write_raw(raw)
        return self.get_public_config()


def _gh_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ai-orchestrator-ci",
    }


def test_github_ci_connection(repo: str, token: str) -> dict[str, Any]:
    """Verify PAT access & push permission against target GitHub repository."""
    norm_repo = normalize_github_repo(repo)
    clean_tok = (token or "").strip()
    if not clean_tok:
        return {"ok": False, "status": "error", "detail": "Chưa nhập GitHub Personal Access Token (PAT)."}
    try:
        with httpx.Client(timeout=15) as client:
            r = client.get(f"https://api.github.com/repos/{norm_repo}", headers=_gh_headers(clean_tok))
            if r.status_code == 401:
                return {"ok": False, "status": "error", "detail": "GitHub PAT không hợp lệ hoặc đã hết hạn (401)."}
            if r.status_code == 404:
                return {
                    "ok": False,
                    "status": "error",
                    "detail": f"Không thấy repo `{norm_repo}` (404) — kiểm tra tên repo hoặc cấp quyền repo cho PAT.",
                }
            if r.status_code >= 300:
                return {"ok": False, "status": "error", "detail": f"GitHub API lỗi HTTP {r.status_code}: {r.text[:220]}"}
            info = r.json()
            perms = info.get("permissions") or {}
            can_push = bool(perms.get("push", False))
            priv = "Private" if info.get("private") else "Public"
            if not can_push:
                return {
                    "ok": False,
                    "status": "error",
                    "detail": f"Repo `{norm_repo}` ({priv}) chỉ có quyền đọc — cần cấp Contents + Workflows + Actions (Read & Write).",
                }
            # Also verify Actions endpoint is reachable
            ar = client.get(
                f"https://api.github.com/repos/{norm_repo}/actions/runs?per_page=1",
                headers=_gh_headers(clean_tok),
            )
            if ar.status_code == 403:
                return {
                    "ok": False,
                    "status": "error",
                    "detail": f"Kết nối được `{norm_repo}` nhưng PAT thiếu quyền `Actions: Read & Write` (403).",
                }
            return {
                "ok": True,
                "status": "ok",
                "repo": norm_repo,
                "private": bool(info.get("private")),
                "detail": f"Kết nối thành công `{norm_repo}` ({priv}) · Đủ quyền Push & Actions!",
            }
    except httpx.HTTPError as exc:
        return {"ok": False, "status": "error", "detail": f"Lỗi mạng khi gọi GitHub API: {type(exc).__name__}: {exc}"}


def build_flutter_ci_workflow_yaml(
    *,
    build_mode: str = "release",
    artifact_basename: str = "app",
    build_seq: int = 0,
) -> str:
    """Generate a fast cached GitHub Actions workflow that compiles an arm64 Flutter APK."""
    mode = "debug" if build_mode == "debug" else "release"
    safe_base = re.sub(r"[^a-zA-Z0-9_-]+", "-", artifact_basename or "app").strip("-").lower() or "app"
    apk_src = (
        "build/app/outputs/flutter-apk/app-debug.apk"
        if mode == "debug"
        else "build/app/outputs/flutter-apk/app-release.apk"
    )
    ver_tag = f"-v{build_seq}" if build_seq > 0 else ""
    out_name = f"{safe_base}{ver_tag}-{mode}.apk"
    version_flags = f" --build-number={build_seq} --build-name=1.0.{build_seq}" if build_seq > 0 else ""
    return f"""name: AI Orchestrator Flutter APK

on:
  push:
    branches:
      - 'build/**'

concurrency:
  group: apk-${{{{ github.ref }}}}
  cancel-in-progress: true

jobs:
  build-apk:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - name: Checkout project snapshot
        uses: actions/checkout@v4

      - name: Setup Java 21
        uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: '21'

      - name: Setup Flutter (cached)
        uses: subosito/flutter-action@v2
        with:
          channel: stable
          cache: true

      - name: Setup Gradle cache
        uses: gradle/actions/setup-gradle@v4

      - name: Cache Android NDK 28 & CMake (saves ~5 min per build)
        uses: actions/cache@v4
        with:
          path: |
            /usr/local/lib/android/sdk/ndk/28.*
            /usr/local/lib/android/sdk/cmake/3.22.1
          key: android-ndk28-cmake-v2-${{{{ hashFiles('android/app/build.gradle*', 'android/build.gradle*') }}}}
          restore-keys: |
            android-ndk28-cmake-v2-

      - name: Cache Flutter Pub packages
        uses: actions/cache@v4
        with:
          path: ~/.pub-cache
          key: pub-cache-${{{{ runner.os }}}}-${{{{ hashFiles('pubspec.lock', 'pubspec.yaml') }}}}
          restore-keys: |
            pub-cache-${{{{ runner.os }}}}-

      - name: Fetch on-device AI models (optional)
        run: |
          if [ -f tool/fetch_models.sh ]; then
            echo "Running tool/fetch_models.sh to bundle on-device models..."
            chmod +x tool/fetch_models.sh
            bash tool/fetch_models.sh
          fi

      - name: Install pub dependencies
        run: flutter pub get

      - name: Build Android APK ({mode} · arm64)
        env:
          ADMOB_ANDROID_BANNER_ID: ${{{{ secrets.ADMOB_ANDROID_BANNER_ID }}}}
          ADMOB_ANDROID_INTERSTITIAL_ID: ${{{{ secrets.ADMOB_ANDROID_INTERSTITIAL_ID }}}}
          ADMOB_ANDROID_REWARDED_ID: ${{{{ secrets.ADMOB_ANDROID_REWARDED_ID }}}}
          ADMOB_ANDROID_APP_OPEN_ID: ${{{{ secrets.ADMOB_ANDROID_APP_OPEN_ID }}}}
          REVENUECAT_ANDROID_API_KEY: ${{{{ secrets.REVENUECAT_ANDROID_API_KEY }}}}
        run: |
          DART_DEFINES=""
          for K in ADMOB_ANDROID_BANNER_ID ADMOB_ANDROID_INTERSTITIAL_ID ADMOB_ANDROID_REWARDED_ID ADMOB_ANDROID_APP_OPEN_ID REVENUECAT_ANDROID_API_KEY; do
            V="${{!K}}"
            if [ -n "$V" ]; then
              DART_DEFINES="$DART_DEFINES --dart-define=$K=$V"
            fi
          done
          flutter build apk --{mode} --target-platform android-arm64{version_flags} $DART_DEFINES
          mkdir -p dist
          cp -f {apk_src} dist/{out_name}
          ls -lh dist/{out_name}

      - name: Upload APK artifact
        uses: actions/upload-artifact@v4
        with:
          name: android-apk
          path: dist/{out_name}
          retention-days: 7
"""


_HEAVY_MODEL_EXTS = (".onnx", ".bin", ".tflite", ".gguf", ".pt", ".pth", ".tar.bz2", ".tar.gz", ".zip")


def _copy_workspace_snapshot(src_dir: Path, dst_dir: Path) -> int:
    """Copy clean workspace files (excluding build/git/worktree caches and heavy downloadable model weights)."""
    has_fetch_script = (src_dir / "tool" / "fetch_models.sh").is_file()
    copied = 0
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_SNAPSHOT_DIRS]
        rel_root = Path(root).relative_to(src_dir)
        target_root = dst_dir / rel_root
        target_root.mkdir(parents=True, exist_ok=True)
        for fname in files:
            s_path = Path(root) / fname
            if s_path.is_symlink():
                continue
            # If repo provides tool/fetch_models.sh, skip heavy (>10MB) binary weights from git push (GitHub 100MB limit);
            # GitHub Actions CI downloads them fresh during APK build!
            if has_fetch_script and fname.lower().endswith(_HEAVY_MODEL_EXTS):
                try:
                    if s_path.stat().st_size > 10 * 1024 * 1024:
                        continue
                except OSError:
                    pass
            shutil.copy2(s_path, target_root / fname)
            copied += 1
    return copied


def _apply_android_build_suffix(
    stage_dir: Path,
    build_seq: int,
    *,
    project_name: str = "",
) -> dict[str, str]:
    """Append incrementing `.v<N>` to Android applicationId & `(v<N>)` to launcher label in CI staging snapshot.

    Keeps `namespace` untouched so Kotlin package / MainActivity / MethodChannels stay intact,
    while allowing multiple APK builds to install side-by-side on the same Android device.
    When `android:label` references `@string/<name>`, updates `res/values/strings.xml` instead of
    corrupting the `@string/` resource identifier (which would break AAPT linking).
    """
    info: dict[str, str] = {"application_id": "", "app_label": ""}
    if build_seq <= 0:
        return info

    suffix = f".v{build_seq}"
    for gradle_rel in ("android/app/build.gradle.kts", "android/app/build.gradle"):
        gpath = stage_dir / gradle_rel
        if not gpath.is_file():
            continue
        raw = gpath.read_text(encoding="utf-8", errors="ignore")

        def _repl_app_id(m: re.Match[str]) -> str:
            prefix, quote, cur_id = m.group(1), m.group(2), m.group(3)
            base_id = re.sub(r"\.v\d+$", "", cur_id)
            new_id = f"{base_id}{suffix}"
            info["application_id"] = new_id
            return f"{prefix}{quote}{new_id}{quote}"

        updated, count = re.subn(
            r'(\bapplicationId\s*(?:=\s*|\s+))(["\'])([^"\']+)\2',
            _repl_app_id,
            raw,
            count=1,
        )
        if count > 0:
            gpath.write_text(updated, encoding="utf-8")
        break

    manifest_path = stage_dir / "android/app/src/main/AndroidManifest.xml"
    if manifest_path.is_file():
        mraw = manifest_path.read_text(encoding="utf-8", errors="ignore")
        strings_path = stage_dir / "android/app/src/main/res/values/strings.xml"

        def _repl_label(m: re.Match[str]) -> str:
            prefix, quote, cur_lbl = m.group(1), m.group(2), m.group(3)
            cur_clean = cur_lbl.strip()
            if cur_clean.startswith("@string/"):
                res_key = cur_clean[len("@string/"):].strip()
                if res_key and strings_path.is_file():
                    sraw = strings_path.read_text(encoding="utf-8", errors="ignore")

                    def _repl_str_res(sm: re.Match[str]) -> str:
                        base_val = re.sub(r"\s*\(v\d+\)\s*$", "", sm.group(2).strip()).strip()
                        new_val = f"{base_val} (v{build_seq})" if base_val else f"{project_name or 'App'} (v{build_seq})"
                        info["app_label"] = new_val
                        return f"{sm.group(1)}{new_val}{sm.group(3)}"

                    supdated, scount = re.subn(
                        rf'(<string\s+name=["\']{re.escape(res_key)}["\'][^>]*>)([^<]*)(</string>)',
                        _repl_str_res,
                        sraw,
                        count=1,
                    )
                    if scount > 0:
                        strings_path.write_text(supdated, encoding="utf-8")
                        return m.group(0)
                fallback_base = re.sub(r"\s*\(v\d+\)\s*$", "", (project_name or "App").strip()).strip() or "App"
                new_lbl = f"{fallback_base} (v{build_seq})"
                info["app_label"] = new_lbl
                return f"{prefix}{quote}{new_lbl}{quote}"

            base_lbl = re.sub(r"\s*\(v\d+\)\s*$", "", cur_clean).strip()
            new_lbl = f"{base_lbl} (v{build_seq})" if base_lbl else f"{project_name or 'App'} (v{build_seq})"
            info["app_label"] = new_lbl
            return f"{prefix}{quote}{new_lbl}{quote}"

        mupdated, mcount = re.subn(
            r'(android:label=)(["\'])([^"\']+)\2',
            _repl_label,
            mraw,
            count=1,
        )
        if mcount > 0:
            manifest_path.write_text(mupdated, encoding="utf-8")

    return info


_DEFAULT_PROGUARD_RULES = """# Auto-generated by AI Orchestrator CI Release Safety Guard
-keep class io.flutter.app.** { *; }
-keep class io.flutter.plugin.** { *; }
-keep class io.flutter.plugins.** { *; }
-keep class io.flutter.util.** { *; }
-keep class io.flutter.view.** { *; }
-keep class io.flutter.** { *; }
-keep class com.google.android.gms.ads.** { *; }
-keep class com.google.android.ump.** { *; }
-keep class com.android.billingclient.** { *; }
-keep class androidx.datastore.** { *; }
-keepclasseswithmembernames class * {
    native <methods>;
}
-dontwarn com.google.android.gms.ads.**
-dontwarn com.android.billingclient.**
"""


def _ensure_android_release_safe(stage_dir: Path) -> dict[str, Any]:
    """
    Prevent silent R8 minification & mismatched ABI launch crashes on Android Release APKs:
    1. Always ensure `android/app/proguard-rules.pro` exists with Flutter/AdMob/Billing/namespace keep rules.
    2. If `buildTypes { release { ... } }` omits `isMinifyEnabled` (which defaults to R8 full-mode in Flutter/AGP 8+),
       explicitly disable R8 shrinking (`isMinifyEnabled = false`, `isShrinkResources = false`) and wire `proguard-rules.pro`.
    3. Ensure `abiFilters` includes only `arm64-v8a` for `--target-platform android-arm64` CI builds so native plugins
       (e.g. `jni` / `datastore`) never leave orphan `armeabi-v7a` / `x86_64` `.so` dirs without `libflutter.so`.
    """
    patched: dict[str, Any] = {"proguard_created": False, "gradle_patched": False}
    gradle_kts = stage_dir / "android/app/build.gradle.kts"
    if not gradle_kts.is_file():
        return patched

    raw = gradle_kts.read_text(encoding="utf-8", errors="ignore")
    ns_m = re.search(r'\bnamespace\s*=\s*["\']([^"\']+)["\']', raw)
    namespace = ns_m.group(1).strip() if ns_m else ""

    pg_path = stage_dir / "android/app/proguard-rules.pro"
    if not pg_path.is_file():
        rules = _DEFAULT_PROGUARD_RULES
        if namespace:
            rules += f"-keep class {namespace}.** {{ *; }}\n"
        pg_path.write_text(rules, encoding="utf-8")
        patched["proguard_created"] = True

    injections: list[str] = []
    if "isMinifyEnabled" not in raw:
        injections.append("            isMinifyEnabled = false")
    if "isShrinkResources" not in raw:
        injections.append("            isShrinkResources = false")
    if "proguard-rules.pro" not in raw:
        injections.append(
            '            proguardFiles(\n'
            '                getDefaultProguardFile("proguard-android-optimize.txt"),\n'
            '                "proguard-rules.pro",\n'
            '            )'
        )
    if "abiFilters" not in raw:
        injections.append(
            '            ndk {\n'
            '                abiFilters += listOf("arm64-v8a")\n'
            '            }'
        )

    if injections:
        block_re = re.compile(r'(buildTypes\s*\{[\s\S]*?\brelease\s*\{)', re.MULTILINE)
        updated, count = block_re.subn(
            lambda m: m.group(1) + "\n" + "\n".join(injections),
            raw,
            count=1,
        )
        if count > 0:
            gradle_kts.write_text(updated, encoding="utf-8")
            patched["gradle_patched"] = True

    return patched


def _git_push_snapshot(
    *,
    workspace_dir: Path,
    repo: str,
    token: str,
    branch: str,
    project_name: str,
    build_mode: str,
    build_seq: int = 0,
) -> dict[str, Any]:
    """Create an isolated 1-commit snapshot with the CI workflow and push via ephemeral HTTP header (no token stored on disk)."""
    norm_repo = normalize_github_repo(repo)
    auth_b64 = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")
    remote_url = f"https://github.com/{norm_repo}.git"

    with tempfile.TemporaryDirectory(prefix="ai_gh_ci_") as tmp:
        stage = Path(tmp) / "snapshot"
        stage.mkdir(parents=True, exist_ok=True)
        file_count = _copy_workspace_snapshot(workspace_dir, stage)
        if not (stage / "pubspec.yaml").exists():
            raise RuntimeError("Workspace không có `pubspec.yaml` — chưa phải dự án Flutter hoàn chỉnh.")
        if not (stage / "android").exists():
            raise RuntimeError("Workspace chưa có thư mục `android/` — hãy đảm bảo Flutter template đã được scaffold.")

        suffix_info = _apply_android_build_suffix(stage, build_seq, project_name=project_name)
        _ensure_android_release_safe(stage)

        wf_dir = stage / ".github" / "workflows"
        wf_dir.mkdir(parents=True, exist_ok=True)
        (wf_dir / "build-apk.yml").write_text(
            build_flutter_ci_workflow_yaml(
                build_mode=build_mode,
                artifact_basename=project_name or "app",
                build_seq=build_seq,
            ),
            encoding="utf-8",
        )

        env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "AI Orchestrator CI",
            "GIT_AUTHOR_EMAIL": "ci@ai-orchestrator.local",
            "GIT_COMMITTER_NAME": "AI Orchestrator CI",
            "GIT_COMMITTER_EMAIL": "ci@ai-orchestrator.local",
        }

        def _run(args: list[str], *, redact: bool = False) -> str:
            res = subprocess.run(args, cwd=str(stage), env=env, capture_output=True, text=True, timeout=120)
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "").strip()
                if redact:
                    err = err.replace(token, "***").replace(auth_b64, "***")
                raise RuntimeError(f"Git CI thất bại (exit {res.returncode}): {err[-600:]}")
            return (res.stdout or "").strip()

        _run(["git", "init", "-b", "main"])
        _run(["git", "add", "-A"])
        _run(["git", "commit", "-m", f"ci: build {build_mode} APK for {project_name or branch}"])
        commit_sha = _run(["git", "rev-parse", "HEAD"])
        push_cmd = [
            "git",
            "-c",
            f"http.extraHeader=Authorization: Basic {auth_b64}",
            "push",
            "--force",
            remote_url,
            f"HEAD:refs/heads/{branch}",
        ]
        transient_markers = (
            "could not resolve host",
            "failed to connect",
            "connection reset",
            "timed out",
            "gnutls",
            "ssl",
            "502",
            "503",
            "504",
        )
        last_push_err: Exception | None = None
        for attempt in range(1, 4):
            try:
                _run(push_cmd, redact=True)
                last_push_err = None
                break
            except RuntimeError as exc:
                last_push_err = exc
                msg_low = str(exc).lower()
                if attempt < 3 and any(m in msg_low for m in transient_markers):
                    time.sleep(4 * attempt)
                    continue
                raise
        if last_push_err is not None:
            raise last_push_err
        return {
            "commit_sha": commit_sha,
            "branch": branch,
            "files_pushed": file_count,
            "repo": norm_repo,
            "build_seq": build_seq,
            "application_id": suffix_info.get("application_id", ""),
            "app_label": suffix_info.get("app_label", ""),
        }


def run_github_ci_apk_build(
    *,
    workspace_dir: Path,
    project_id: str,
    project_name: str,
    repo: str,
    token: str,
    build_mode: str = "release",
    build_seq: int = 0,
    timeout_seconds: int = 720,
    on_progress: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Push Flutter project snapshot to GitHub Actions, poll until done, and download the built APK into `.artifacts/`."""
    started = time.monotonic()
    norm_repo = normalize_github_repo(repo)
    mode = "debug" if build_mode == "debug" else "release"
    pid_short = re.sub(r"[^a-zA-Z0-9]", "", project_id)[:8] or "proj"
    branch = f"build/p-{pid_short}"

    def _emit(msg: str, extra: dict[str, Any] | None = None) -> None:
        if on_progress:
            try:
                on_progress(msg, extra or {})
            except Exception:
                pass

    _emit(f"1/4 Đang đẩy mã nguồn dự án lên nhánh `{branch}` trên GitHub (`{norm_repo}`)…")
    pushed = _git_push_snapshot(
        workspace_dir=workspace_dir,
        repo=norm_repo,
        token=token,
        branch=branch,
        project_name=project_name,
        build_mode=mode,
        build_seq=build_seq,
    )
    commit_sha = pushed["commit_sha"]
    app_id = pushed.get("application_id") or ""
    app_label = pushed.get("app_label") or ""
    suffix_note = f" · `{app_id}`" if app_id else ""
    _emit(
        f"2/4 Đã đẩy {pushed['files_pushed']} tệp (commit `{commit_sha[:8]}`{suffix_note}) — đang chờ GitHub Actions khởi chạy…",
        {"commit_sha": commit_sha, "branch": branch, "application_id": app_id, "build_seq": build_seq},
    )

    headers = _gh_headers(token)
    run_id: int | None = None
    run_url = f"https://github.com/{norm_repo}/actions"
    last_step_reported = ""
    deadline = time.monotonic() + timeout_seconds

    with httpx.Client(
        transport=httpx.HTTPTransport(local_address="0.0.0.0"),
        timeout=httpx.Timeout(connect=30.0, read=60.0, write=30.0, pool=30.0),
        follow_redirects=True,
    ) as client:
        # Poll for the workflow run matching our exact pushed commit_sha
        consecutive_net_errors = 0
        outage_started_at: float | None = None
        max_outage_seconds = 2700.0  # Survive up to 45 minutes of local internet drop while GitHub builds in cloud!
        while time.monotonic() < deadline:
            try:
                r = client.get(
                    f"https://api.github.com/repos/{norm_repo}/actions/runs",
                    params={"branch": branch, "event": "push", "per_page": 5},
                    headers=headers,
                )
                if outage_started_at is not None:
                    outage_dur = round(time.monotonic() - outage_started_at)
                    _emit(
                        f"3/4 Mạng đã phục hồi sau {outage_dur}s — tiếp tục theo dõi GitHub Actions build!",
                        {"run_id": run_id, "run_url": run_url, "outage_seconds": outage_dur},
                    )
                    outage_started_at = None
                consecutive_net_errors = 0
            except (httpx.RequestError, OSError) as exc:
                now_m = time.monotonic()
                consecutive_net_errors += 1
                if outage_started_at is None:
                    outage_started_at = now_m
                    _emit(
                        f"3/4 Mất kết nối tới GitHub Actions — tạm chờ mạng hồi (build trên GitHub vẫn chạy độc lập)...",
                        {"run_id": run_id, "run_url": run_url, "error": str(exc)[:200]},
                    )
                outage_elapsed = now_m - outage_started_at
                if outage_elapsed >= max_outage_seconds:
                    raise RuntimeError(
                        f"[NETWORK_ERROR] Mất kết nối tới GitHub Actions kéo dài quá {int(max_outage_seconds // 60)} phút ({consecutive_net_errors} lần thử): {exc}"
                    ) from exc
                wait_s = min(10 * consecutive_net_errors, 30)
                deadline += wait_s  # Pause local build deadline while local WiFi is down
                time.sleep(wait_s)
                continue
            if r.status_code >= 300:
                if r.status_code in (502, 503, 504):
                    time.sleep(8)
                    continue
                raise RuntimeError(f"GitHub Actions API lỗi ({r.status_code}): {r.text[:300]}")
            runs = (r.json() or {}).get("workflow_runs") or []
            matched = next((x for x in runs if x.get("head_sha") == commit_sha), None)
            if not matched:
                time.sleep(5)
                continue

            run_id = int(matched["id"])
            run_url = matched.get("html_url") or run_url
            status = str(matched.get("status") or "")
            conclusion = str(matched.get("conclusion") or "")

            # Fetch current active step name for crisp live progress
            step_label = status
            try:
                jr = client.get(
                    f"https://api.github.com/repos/{norm_repo}/actions/runs/{run_id}/jobs",
                    headers=headers,
                )
                if jr.status_code == 200:
                    jobs = (jr.json() or {}).get("jobs") or []
                    if jobs:
                        steps = jobs[0].get("steps") or []
                        active = next((s for s in steps if s.get("status") == "in_progress"), None)
                        if active:
                            step_label = f"{status}: {active.get('name')}"
            except Exception:
                pass

            if step_label != last_step_reported:
                last_step_reported = step_label
                _emit(
                    f"3/4 GitHub Actions đang chạy (`{step_label}`) — {round(time.monotonic() - started)}s",
                    {"run_id": run_id, "run_url": run_url, "status": status},
                )

            if status == "completed":
                if conclusion != "success":
                    failed_step = ""
                    try:
                        jr = client.get(
                            f"https://api.github.com/repos/{norm_repo}/actions/runs/{run_id}/jobs",
                            headers=headers,
                        )
                        if jr.status_code == 200:
                            for jb in (jr.json() or {}).get("jobs") or []:
                                for st in jb.get("steps") or []:
                                    if st.get("conclusion") == "failure":
                                        failed_step = st.get("name") or ""
                                        break
                    except Exception:
                        pass
                    detail_msg = f"GitHub Actions build APK thất bại (`{conclusion}`" + (
                        f" ở bước `{failed_step}`" if failed_step else ""
                    ) + f"). Xem log chi tiết tại: {run_url}"
                    return {
                        "ok": False,
                        "source": "github_ci",
                        "repo": norm_repo,
                        "branch": branch,
                        "commit_sha": commit_sha,
                        "run_id": run_id,
                        "run_url": run_url,
                        "conclusion": conclusion,
                        "duration_s": round(time.monotonic() - started, 1),
                        "logs": detail_msg,
                    }
                break

            time.sleep(7)
        else:
            return {
                "ok": False,
                "source": "github_ci",
                "repo": norm_repo,
                "branch": branch,
                "commit_sha": commit_sha,
                "run_id": run_id,
                "run_url": run_url,
                "duration_s": round(time.monotonic() - started, 1),
                "logs": f"Quá thời gian chờ GitHub Actions ({timeout_seconds}s). Kiểm tra tại: {run_url}",
            }

        # Step 4: Download & extract `android-apk` artifact into workspace/.artifacts/
        # Retry transient DNS / Azure Blob stream interruptions up to 3 times so a brief network hiccup
        # never wastes a completed 8-minute GitHub Actions build.
        _emit("4/4 GitHub build xong! Đang tải file Android `.apk` về máy cục bộ…", {"run_id": run_id, "run_url": run_url})
        dl_bytes = b""
        last_dl_err: Exception | None = None
        for dl_attempt in range(1, 4):
            try:
                ar = client.get(
                    f"https://api.github.com/repos/{norm_repo}/actions/runs/{run_id}/artifacts",
                    headers=headers,
                )
                if ar.status_code >= 300:
                    raise RuntimeError(f"Không lấy được danh sách artifact từ GitHub ({ar.status_code}): {ar.text[:250]}")
                artifacts = (ar.json() or {}).get("artifacts") or []
                apk_art = next((a for a in artifacts if a.get("name") == "android-apk"), None) or (artifacts[0] if artifacts else None)
                if not apk_art:
                    raise RuntimeError(f"GitHub Actions run #{run_id} thành công nhưng không thấy artifact `android-apk`.")

                dl_url = apk_art["archive_download_url"]
                dl_buf = io.BytesIO()
                with client.stream(
                    "GET",
                    dl_url,
                    headers=headers,
                    timeout=httpx.Timeout(connect=30.0, read=120.0, write=30.0, pool=30.0),
                ) as dl_resp:
                    if dl_resp.status_code >= 300:
                        raise RuntimeError(f"Tải artifact APK từ GitHub thất bại ({dl_resp.status_code}).")
                    for chunk in dl_resp.iter_bytes(chunk_size=131072):
                        if chunk:
                            dl_buf.write(chunk)
                dl_bytes = dl_buf.getvalue()
                last_dl_err = None
                break
            except (httpx.HTTPError, OSError, RuntimeError) as exc:
                last_dl_err = exc
                if dl_attempt < 3:
                    _emit(
                        f"4/4 Tải `.apk` bị gián đoạn mạng (lần {dl_attempt}/3: {exc}). Tự thử lại sau {dl_attempt * 5}s…",
                        {"run_id": run_id, "run_url": run_url},
                    )
                    time.sleep(dl_attempt * 5)
        if last_dl_err is not None or not dl_bytes:
            raise last_dl_err or RuntimeError("Không tải được artifact APK từ GitHub.")

        artifacts_dir = workspace_dir / ".artifacts"
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        out_filename = "app-release.apk" if mode == "release" else "app-debug.apk"
        out_path = artifacts_dir / out_filename

        extracted_name = ""
        with zipfile.ZipFile(io.BytesIO(dl_bytes)) as zf:
            apk_members = [n for n in zf.namelist() if n.lower().endswith(".apk")]
            if not apk_members:
                raise RuntimeError("File zip artifact từ GitHub không chứa tệp `.apk` nào.")
            extracted_name = Path(apk_members[0]).name
            out_path.write_bytes(zf.read(apk_members[0]))

        size_bytes = out_path.stat().st_size
        size_mb = round(size_bytes / (1024 * 1024), 2)
        meta = {
            "source": "github_ci",
            "build_mode": mode,
            "build_seq": build_seq,
            "application_id": app_id,
            "app_label": app_label,
            "filename": out_filename,
            "original_filename": extracted_name,
            "size_bytes": size_bytes,
            "size_mb": size_mb,
            "repo": norm_repo,
            "branch": branch,
            "commit_sha": commit_sha,
            "run_id": run_id,
            "run_url": run_url,
            "built_at": _utc_iso(),
        }
        (artifacts_dir / "apk_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

        return {
            "ok": True,
            "source": "github_ci",
            "build_mode": mode,
            "build_seq": build_seq,
            "application_id": app_id,
            "app_label": app_label,
            "repo": norm_repo,
            "branch": branch,
            "commit_sha": commit_sha,
            "run_id": run_id,
            "run_url": run_url,
            "apk_filename": out_filename,
            "size_bytes": size_bytes,
            "size_mb": size_mb,
            "duration_s": round(time.monotonic() - started, 1),
            "logs": f"✓ GitHub Actions ({norm_repo}) build xong {out_filename} ({size_mb} MB{f' · {app_id}' if app_id else ''}) trong {round(time.monotonic() - started, 1)}s.\nRun: {run_url}",
        }
