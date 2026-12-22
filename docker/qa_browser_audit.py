"""Air-gapped Playwright BrowserEnv QA Auditor (Phase 4).

Runs inside `ai-orchestrator-sandbox-qa:latest` with `--network none`:
1. Starts the generated web app on 127.0.0.1:8000 inside the container.
2. Crawls `/` and all internal `<a href>` links + AI QA `routes_to_audit` & `browser_checks`.
3. Detects HTTP 4xx/5xx, JS console/page errors, broken images, empty/stub interactive pages,
   horizontal overflow, and SVG/IMG overlap against visible text.
4. Captures PNG evidence screenshots into `.qa_evidence/` and emits structured JSON.
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPORT_BEGIN = "QA_BROWSER_REPORT_BEGIN"
REPORT_END = "QA_BROWSER_REPORT_END"

INTERACTIVE_HINTS = ("login", "signin", "register", "signup", "checkout", "admin", "account")


def _slugify(path: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", path.strip("/")) or "home"
    return clean[:48]


def _auto_detect_start_command(cwd: Path) -> str:
    if (cwd / "app" / "main.py").exists():
        return "uvicorn app.main:app --host 127.0.0.1 --port 8000"
    if (cwd / "backend" / "main.py").exists():
        return "uvicorn backend.main:app --host 127.0.0.1 --port 8000"
    if (cwd / "main.py").exists():
        return "uvicorn main:app --host 127.0.0.1 --port 8000"
    if (cwd / "package.json").exists():
        return "PORT=8000 npm start"
    return ""


def _wait_for_server(base_url: str, proc: subprocess.Popen[str], timeout_s: float = 16.0) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            out = ""
            try:
                out = (proc.stdout.read() if proc.stdout else "")[-1500:]
            except Exception:
                pass
            return False, f"Server thoát sớm với exit_code={proc.returncode}: {out}"
        try:
            with urllib.request.urlopen(base_url + "/", timeout=2) as resp:
                if resp.status < 600:
                    return True, ""
        except urllib.error.HTTPError:
            # Even HTTP 4xx/5xx means the HTTP server is listening!
            return True, ""
        except Exception as exc:
            last_err = str(exc)
            time.sleep(0.35)
    return False, f"Server không mở cổng 8000 trong {timeout_s}s: {last_err}"


def _inspect_dom(page: Any, route: str) -> dict[str, Any]:
    return page.evaluate(
        """(route) => {
            const bodyText = (document.body ? document.body.innerText : '').trim();
            const links = Array.from(document.querySelectorAll('a[href]'))
                .map(a => a.getAttribute('href') || '')
                .filter(h => h.startsWith('/') && !h.startsWith('//') && !h.startsWith('/static/') && !h.startsWith('/api/'));

            const brokenImages = [];
            for (const img of document.querySelectorAll('img')) {
                const style = window.getComputedStyle(img);
                if (style.display === 'none' || style.visibility === 'hidden') continue;
                if (!img.complete || img.naturalWidth === 0) {
                    brokenImages.push({src: (img.getAttribute('src') || '').slice(0, 140), alt: img.alt || ''});
                }
            }

            const formsCount = document.querySelectorAll('form').length;
            const inputsCount = document.querySelectorAll('input, textarea, select').length;
            const buttonsCount = document.querySelectorAll('button, input[type="submit"]').length;
            const horizontalOverflow = (document.documentElement.scrollWidth || 0) > (window.innerWidth + 8);

            // Detect large SVG/IMG/Canvas overlapping visible sibling text blocks (e.g. QR overflowing labels)
            const overlaps = [];
            const mediaEls = Array.from(document.querySelectorAll('svg, img, canvas')).filter(el => {
                const r = el.getBoundingClientRect();
                const s = window.getComputedStyle(el);
                return s.display !== 'none' && s.visibility !== 'hidden' && r.width >= 80 && r.height >= 80;
            });
            const textEls = Array.from(document.querySelectorAll('p, li, td, th, label, span, dt, dd, h1, h2, h3, h4, div')).filter(el => {
                if (el.children.length > 2) return false;
                const txt = (el.innerText || '').trim();
                if (txt.length < 4) return false;
                const s = window.getComputedStyle(el);
                if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                // Ignore intentional overlaid badges/tags (position: absolute/fixed short labels over images)
                if ((s.position === 'absolute' || s.position === 'fixed') && txt.length <= 24) return false;
                const r = el.getBoundingClientRect();
                return r.width > 12 && r.height > 8;
            });
            for (const m of mediaEls.slice(0, 16)) {
                const mr = m.getBoundingClientRect();
                for (const t of textEls.slice(0, 120)) {
                    if (m.contains(t) || t.contains(m)) continue;
                    const tr = t.getBoundingClientRect();
                    const ix = Math.max(0, Math.min(mr.right, tr.right) - Math.max(mr.left, tr.left));
                    const iy = Math.max(0, Math.min(mr.bottom, tr.bottom) - Math.max(mr.top, tr.top));
                    const inter = ix * iy;
                    const tArea = tr.width * tr.height;
                    if (tArea > 0 && inter / tArea > 0.25 && ix > 10 && iy > 6) {
                        overlaps.push({
                            media: m.tagName.toLowerCase() + (m.id ? '#' + m.id : ''),
                            text: (t.innerText || '').trim().slice(0, 80),
                            ratio: Math.round((inter / tArea) * 100) / 100
                        });
                        if (overlaps.length >= 5) break;
                    }
                }
                if (overlaps.length >= 5) break;
            }

            // Detect suspicious zero-count category tabs when products are visibly rendered
            const zeroCountTabs = [];
            const cardsCount = document.querySelectorAll('[class*="product"], article, .card').length;
            if (route === '/' && cardsCount > 0) {
                for (const el of document.querySelectorAll('a, button')) {
                    const txt = (el.innerText || '').trim();
                    if (/\\(0\\)/.test(txt) && /(tất cả|all)/i.test(txt)) {
                        zeroCountTabs.push(txt.slice(0, 60));
                    }
                }
            }

            // Visual density & layout balance telemetry (catches blank screens & oversized sparse cards)
            const canvasCount = document.querySelectorAll('canvas, flt-glass-pane, flt-scene-host').length;
            const sparseContainers = [];
            for (const el of document.querySelectorAll('section, article, .card, div')) {
                if (el.children.length > 6) continue;
                const r = el.getBoundingClientRect();
                if (r.height < 220 || r.width < 180 || r.height > window.innerHeight * 0.9) continue;
                if (el.querySelector('canvas, svg, img, video, table, form')) continue;
                const txt = (el.innerText || '').trim();
                if (txt.length > 0 && txt.length <= 24) {
                    const bg = window.getComputedStyle(el).backgroundColor;
                    if (bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent') {
                        sparseContainers.push({height: Math.round(r.height), width: Math.round(r.width), text: txt});
                        if (sparseContainers.length >= 3) break;
                    }
                }
            }
            const isBlankScreen = bodyText.length < 10 && canvasCount === 0 && mediaEls.length === 0;

            return {
                title: document.title || '',
                text_length: bodyText.length,
                text_preview: bodyText.slice(0, 220),
                links: Array.from(new Set(links)).slice(0, 25),
                broken_images: brokenImages.slice(0, 10),
                forms_count: formsCount,
                inputs_count: inputsCount,
                buttons_count: buttonsCount,
                horizontal_overflow: horizontalOverflow,
                overlaps: overlaps,
                zero_count_tabs: zeroCountTabs,
                visual_metrics: {
                    canvas_count: canvasCount,
                    sparse_containers: sparseContainers,
                    is_blank_screen: isBlankScreen,
                },
            };
        }""",
        route,
    )


def run_audit(config: dict[str, Any]) -> dict[str, Any]:
    cwd = Path(os.getcwd())
    evidence_dir = Path(config.get("evidence_dir") or (cwd / ".qa_evidence"))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    # Clean old screenshots from prior runs
    for old in evidence_dir.glob("*.png"):
        try:
            old.unlink()
        except OSError:
            pass

    start_cmd = (config.get("start_command") or "").strip() or _auto_detect_start_command(cwd)
    if not start_cmd:
        return {
            "ok": True,
            "skipped": True,
            "reason": "Không tìm thấy entrypoint web để khởi chạy BrowserEnv Playwright.",
            "issues": [],
            "pages": [],
            "screenshots": [],
        }

    base_url = "http://127.0.0.1:8000"
    env = {
        **os.environ,
        "PORT": "8000",
        "HOST": "127.0.0.1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
    }
    proc = subprocess.Popen(
        ["/bin/sh", "-lc", start_cmd],
        cwd=str(cwd),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )

    issues: list[dict[str, Any]] = []
    pages_report: list[dict[str, Any]] = []
    screenshots: list[dict[str, str]] = []
    console_errors: list[dict[str, str]] = []
    failed_requests: list[dict[str, Any]] = []

    try:
        ready, err = _wait_for_server(base_url, proc, timeout_s=18.0)
        if not ready:
            return {
                "ok": False,
                "skipped": False,
                "start_command": start_cmd,
                "issues": [
                    {
                        "severity": "critical",
                        "kind": "server_boot",
                        "route": "/",
                        "title": "Ứng dụng không khởi động được trong BrowserEnv",
                        "detail": err,
                    }
                ],
                "pages": [],
                "screenshots": [],
                "console_errors": [],
                "failed_requests": [],
            }

        from playwright.sync_api import sync_playwright

        is_mobile = bool(config.get("mobile_viewport"))
        viewport = {"width": 390, "height": 844} if is_mobile else {"width": 1280, "height": 800}
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            context = browser.new_context(viewport=viewport)
            page = context.new_page()

            current_route = "/"

            def _on_console(msg: Any) -> None:
                if msg.type == "error":
                    txt = str(msg.text or "")
                    loc_url = str((getattr(msg, "location", None) or {}).get("url") or "")
                    # Ignore expected external CDN/font disconnects caused purely by air-gapped `--network none` sandbox
                    if "ERR_INTERNET_DISCONNECTED" in txt and (not loc_url or not loc_url.startswith(base_url)):
                        return
                    console_errors.append({"route": current_route, "text": txt[:300]})

            def _on_pageerror(exc: Any) -> None:
                console_errors.append({"route": current_route, "text": f"Uncaught: {str(exc)[:300]}"})

            def _on_response(resp: Any) -> None:
                if resp.status >= 400:
                    failed_requests.append(
                        {
                            "route": current_route,
                            "url": resp.url.replace(base_url, "") or "/",
                            "status": resp.status,
                        }
                    )

            page.on("console", _on_console)
            page.on("pageerror", _on_pageerror)
            page.on("response", _on_response)

            queue: list[str] = ["/"]
            for extra in config.get("routes_to_audit") or []:
                r = str(extra or "").strip()
                if r.startswith("/") and r not in queue:
                    queue.append(r)

            # Auto-Login helper for auth-protected web apps (CRM/LMS/Admin dashboards)
            auto_login_report: dict[str, Any] = {"attempted": False, "ok": False, "succeeded": False, "username": ""}
            raw_creds = list(config.get("login_credentials") or [])
            default_fallbacks = [
                {"username": "admin", "password": "admin123"},
                {"username": "admin@example.com", "password": "admin123"},
                {"username": "demo", "password": "demo123"},
            ]
            for fb in default_fallbacks:
                if not any(str(c.get("username")) == fb["username"] for c in raw_creds if isinstance(c, dict)):
                    raw_creds.append(fb)

            if not is_mobile:
                try:
                    page.goto(base_url + "/", wait_until="networkidle", timeout=12000)
                except Exception:
                    try:
                        page.goto(base_url + "/", wait_until="domcontentloaded", timeout=8000)
                    except Exception:
                        pass
                landed_path = (urllib.parse.urlsplit(page.url).path or "/").lower()
                has_pw_input = page.locator('input[type="password"]').count() > 0
                if has_pw_input and (any(k in landed_path for k in ("login", "signin", "auth")) or page.locator('input[type="text"], input[type="email"], input[name*="user"]').count() > 0):
                    auto_login_report["attempted"] = True
                    try:
                        if evidence_dir:
                            page.screenshot(path=str(evidence_dir / "00_login.png"))
                    except Exception:
                        pass
                    for cred in raw_creds[:5]:
                        if not isinstance(cred, dict):
                            continue
                        u_val = str(cred.get("username") or "").strip()
                        p_val = str(cred.get("password") or "").strip()
                        if not u_val or not p_val:
                            continue
                        try:
                            u_loc = page.locator('input[name="username"], input[name="email"], input[type="email"], input[type="text"], #username').first
                            p_loc = page.locator('input[type="password"], input[name="password"], #password').first
                            sub_loc = page.locator('button[type="submit"], input[type="submit"], button:has-text("Đăng nhập"), button:has-text("Login"), button:has-text("Sign in")').first
                            if u_loc.is_visible() and p_loc.is_visible() and sub_loc.is_visible():
                                u_loc.fill(u_val)
                                p_loc.fill(p_val)
                                sub_loc.click()
                                try:
                                    page.wait_for_url(lambda u: "login" not in u.lower() and "signin" not in u.lower(), timeout=5000)
                                except Exception:
                                    pass
                                try:
                                    page.wait_for_load_state("networkidle", timeout=5000)
                                except Exception:
                                    page.wait_for_timeout(1200)
                                after_path = (urllib.parse.urlsplit(page.url).path or "/").lower()
                                still_pw = page.locator('input[type="password"]').count() > 0 and any(k in after_path for k in ("login", "signin"))
                                if not still_pw:
                                    auto_login_report.update(ok=True, succeeded=True, username=u_val, landed=after_path)
                                    # Clear expected 401/login transition noise recorded before auth succeeded
                                    failed_requests[:] = [r for r in failed_requests if int(r.get("status") or 0) != 401]
                                    break
                        except Exception:
                            continue

            visited: set[str] = set()
            max_pages = 12

            while queue and len(visited) < max_pages:
                route = queue.pop(0)
                clean_route = route.split("#")[0] or "/"
                if clean_route in visited:
                    continue
                visited.add(clean_route)
                current_route = clean_route

                page_console_start = len(console_errors)
                page_req_start = len(failed_requests)
                try:
                    resp = page.goto(base_url + clean_route, wait_until="networkidle", timeout=15000)
                except Exception:
                    try:
                        resp = page.goto(base_url + clean_route, wait_until="domcontentloaded", timeout=10000)
                    except Exception as nav_exc:
                        issues.append(
                            {
                                "severity": "critical",
                                "kind": "navigation_error",
                                "route": clean_route,
                                "title": f"Không tải được trang {clean_route}",
                                "detail": str(nav_exc)[:300],
                            }
                        )
                        continue

                status_code = resp.status if resp else 0
                final_path = urllib.parse.urlsplit(page.url).path or "/"
                if is_mobile:
                    # Give Flutter Web CanvasKit/HTML renderer a moment to paint initial frame
                    page.wait_for_timeout(2500)
                dom = _inspect_dom(page, clean_route)

                # Discover internal links from homepage & primary pages
                if len(visited) <= 4:
                    for lnk in dom["links"]:
                        base_lnk = lnk.split("#")[0]
                        if base_lnk and base_lnk not in visited and base_lnk not in queue and len(queue) < 20:
                            queue.append(base_lnk)

                page_issues: list[str] = []
                if status_code >= 400:
                    msg = f"Trang `{clean_route}` trả về HTTP {status_code} (preview: {dom['text_preview'][:120]})"
                    page_issues.append(msg)
                    issues.append(
                        {
                            "severity": "critical",
                            "kind": "http_error",
                            "route": clean_route,
                            "title": f"Route {clean_route} trả về HTTP {status_code}",
                            "detail": msg,
                        }
                    )
                else:
                    # Detect stub/placeholder interactive pages (e.g. /admin/login with 0 inputs)
                    lower_final = final_path.lower()
                    is_auth_or_checkout = any(h in lower_final for h in ("login", "signin", "register", "signup", "checkout"))
                    is_admin_or_account = any(h in lower_final for h in ("/admin", "/account"))
                    if is_auth_or_checkout and dom["inputs_count"] == 0:
                        msg = (
                            f"Trang tương tác `{final_path}` là trang stub rỗng "
                            f"(0 ô nhập liệu, {dom['text_length']} ký tự: {dom['text_preview'][:100]})"
                        )
                        page_issues.append(msg)
                        issues.append(
                            {
                                "severity": "critical",
                                "kind": "stub_page",
                                "route": final_path,
                                "title": f"Trang {final_path} bị stub/thiếu form nhập liệu",
                                "detail": msg,
                            }
                        )
                    elif is_admin_or_account and dom["text_length"] < 60 and dom["buttons_count"] == 0:
                        msg = f"Trang `{final_path}` gần như trống ({dom['text_length']} ký tự, 0 nút tương tác)"
                        page_issues.append(msg)
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "stub_page",
                                "route": final_path,
                                "title": f"Trang {final_path} thiếu nội dung thực tế",
                                "detail": msg,
                            }
                        )

                    if dom["broken_images"]:
                        msg = f"{len(dom['broken_images'])} ảnh bị vỡ trên `{clean_route}`: {dom['broken_images'][0]}"
                        page_issues.append(msg)
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "broken_image",
                                "route": clean_route,
                                "title": f"Ảnh lỗi trên {clean_route}",
                                "detail": msg,
                            }
                        )

                    if dom["overlaps"]:
                        ov = dom["overlaps"][0]
                        msg = f"Phần tử `{ov['media']}` tràn/đè lên chữ \"{ov['text']}\" (tỷ lệ đè {int(ov['ratio']*100)}%)"
                        page_issues.append(msg)
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "layout_overlap",
                                "route": clean_route,
                                "title": f"Lỗi layout đè chữ trên {clean_route}",
                                "detail": msg,
                            }
                        )

                    if dom["zero_count_tabs"]:
                        msg = f"Tab bộ lọc hiện bộ đếm 0 sai lệch ngay khi có sản phẩm: {', '.join(dom['zero_count_tabs'])}"
                        page_issues.append(msg)
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "ui_state_mismatch",
                                "route": clean_route,
                                "title": f"Bộ đếm danh mục trang {clean_route} hiển thị (0) sai lệch",
                                "detail": msg,
                            }
                        )

                    if dom["horizontal_overflow"]:
                        msg = f"Trang `{clean_route}` bị tràn ngang ở viewport 1280px"
                        page_issues.append(msg)
                        issues.append(
                            {
                                "severity": "medium",
                                "kind": "horizontal_overflow",
                                "route": clean_route,
                                "title": f"Tràn ngang layout trên {clean_route}",
                                "detail": msg,
                            }
                        )

                    if (dom.get("visual_metrics") or {}).get("is_blank_screen"):
                        msg = f"Trang `{clean_route}` render gần như trắng trơn (0 canvas/media, {dom['text_length']} ký tự)"
                        page_issues.append(msg)
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "blank_screen",
                                "route": clean_route,
                                "title": f"Màn hình trắng/rỗng trên {clean_route}",
                                "detail": msg,
                            }
                        )

                new_console = console_errors[page_console_start:]
                if new_console:
                    issues.append(
                        {
                            "severity": "high",
                            "kind": "console_error",
                            "route": clean_route,
                            "title": f"{len(new_console)} lỗi JavaScript Console trên {clean_route}",
                            "detail": "; ".join(c["text"] for c in new_console[:3]),
                        }
                    )

                # Capture evidence screenshots for homepage, error pages, and first 6 key pages
                shot_name = ""
                if clean_route == "/" or page_issues or len(screenshots) < 6:
                    shot_name = f"{len(screenshots)+1:02d}_{_slugify(clean_route)}.png"
                    try:
                        page.screenshot(path=str(evidence_dir / shot_name), full_page=False)
                        screenshots.append({"filename": shot_name, "route": clean_route, "status": str(status_code)})
                    except Exception:
                        shot_name = ""

                pages_report.append(
                    {
                        "route": clean_route,
                        "final_path": final_path,
                        "status": status_code,
                        "title": dom["title"],
                        "text_length": dom["text_length"],
                        "forms": dom["forms_count"],
                        "inputs": dom["inputs_count"],
                        "buttons": dom["buttons_count"],
                        "broken_images": len(dom["broken_images"]),
                        "overlaps": len(dom["overlaps"]),
                        "console_errors": len(new_console),
                        "failed_requests": len(failed_requests) - page_req_start,
                        "screenshot": shot_name,
                        "visual_metrics": dom.get("visual_metrics") or {},
                        "issues": page_issues,
                    }
                )

            # Execute explicit AI QA browser checks
            for chk in config.get("browser_checks") or []:
                cpath = str(chk.get("path") or "/").strip()
                if not cpath.startswith("/"):
                    cpath = "/" + cpath
                cname = str(chk.get("name") or cpath)
                try:
                    resp = page.goto(base_url + cpath, wait_until="networkidle", timeout=12000)
                    sc = resp.status if resp else 0
                    exp_sc = int(chk.get("expect_status") or 200)
                    if sc != exp_sc:
                        issues.append(
                            {
                                "severity": "critical",
                                "kind": "browser_check_failed",
                                "route": cpath,
                                "title": f"Kiểm tra '{cname}' thất bại: HTTP {sc} (kỳ vọng {exp_sc})",
                                "detail": f"GET {cpath} trả {sc} thay vì {exp_sc}",
                            }
                        )
                        continue
                    body_txt = page.inner_text("body")
                    exp_sel = str(chk.get("expect_selector") or "").strip()
                    if exp_sel and page.locator(exp_sel).count() == 0:
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "browser_check_failed",
                                "route": cpath,
                                "title": f"Kiểm tra '{cname}' thiếu selector `{exp_sel}` trên {cpath}",
                                "detail": f"Không tìm thấy phần tử `{exp_sel}` trong DOM.",
                            }
                        )
                    exp_txt = str(chk.get("expect_text") or "").strip()
                    if exp_txt and exp_txt.lower() not in body_txt.lower():
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "browser_check_failed",
                                "route": cpath,
                                "title": f"Kiểm tra '{cname}' thiếu nội dung '{exp_txt}' trên {cpath}",
                                "detail": f"Không tìm thấy văn bản kỳ vọng '{exp_txt}'.",
                            }
                        )
                    forbid_txt = str(chk.get("forbid_text") or "").strip()
                    if forbid_txt and forbid_txt.lower() in body_txt.lower():
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "browser_check_failed",
                                "route": cpath,
                                "title": f"Kiểm tra '{cname}' phát hiện nội dung cấm '{forbid_txt}' trên {cpath}",
                                "detail": f"Trang vẫn chứa '{forbid_txt}'.",
                            }
                        )
                    if chk.get("require_form") and page.locator("form, input").count() == 0:
                        issues.append(
                            {
                                "severity": "critical",
                                "kind": "browser_check_failed",
                                "route": cpath,
                                "title": f"Kiểm tra '{cname}': trang {cpath} thiếu form/input thực tế",
                                "detail": "Trang không có thẻ <form> hoặc <input> nào.",
                            }
                        )
                except Exception as chk_exc:
                    issues.append(
                        {
                            "severity": "high",
                            "kind": "browser_check_error",
                            "route": cpath,
                            "title": f"Lỗi chạy browser_check '{cname}'",
                            "detail": str(chk_exc)[:300],
                        }
                    )

            interactions_report = _run_interactive_flows(
                page=page,
                base_url=base_url,
                evidence_dir=evidence_dir,
                screenshots=screenshots,
                issues=issues,
                console_errors=console_errors,
                failed_requests=failed_requests,
                config=config,
            )

            viewport_matrix_report = _run_resolution_matrix(
                browser=browser,
                base_url=base_url,
                evidence_dir=evidence_dir,
                screenshots=screenshots,
                issues=issues,
                config=config,
                is_mobile_mode=is_mobile,
                pages_report=pages_report,
            )

            browser.close()
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=3)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass

    # Deduplicate issues by (kind, route, title)
    seen: set[tuple[str, str, str]] = set()
    unique_issues: list[dict[str, Any]] = []
    for iss in issues:
        key = (iss.get("kind", ""), iss.get("route", ""), iss.get("title", ""))
        if key not in seen:
            seen.add(key)
            unique_issues.append(iss)

    blocking = [i for i in unique_issues if i.get("severity") in ("critical", "high")]
    return {
        "ok": len(blocking) == 0,
        "skipped": False,
        "start_command": start_cmd,
        "pages_checked": len(pages_report),
        "blocking_issues": len(blocking),
        "issues": unique_issues,
        "pages": pages_report,
        "screenshots": screenshots,
        "auto_login": auto_login_report,
        "interactions": interactions_report,
        "viewport_matrix": viewport_matrix_report,
        "console_errors": console_errors[:20],
        "failed_requests": failed_requests[:20],
    }


_DESTRUCTIVE_RE = re.compile(r"(delete|xóa|remove|destroy|drop|logout|đăng xuất|reset|clear|hủy tài khoản)", re.I)


def _enable_flutter_semantics_if_present(page: Any) -> None:
    """Activate Flutter Web semantics tree when `flt-semantics-placeholder` exists so Playwright can click real widgets."""
    try:
        ph = page.locator("flt-semantics-placeholder")
        if ph.count() > 0:
            ph.first.dispatch_event("click")
            page.wait_for_timeout(350)
    except Exception:
        pass


def _snapshot_ui_state(page: Any) -> dict[str, Any]:
    try:
        return page.evaluate(
            """() => {
                const txt = (document.body ? document.body.innerText : '').trim();
                const dialogs = document.querySelectorAll('[role="dialog"], dialog[open], .modal.show, .modal.open, flt-semantics[role="dialog"]').length;
                const semNodes = document.querySelectorAll('flt-semantics').length;
                return {url: location.pathname + location.search + location.hash, textLen: txt.length, textSample: txt.slice(0, 180), dialogs, semNodes};
            }"""
        )
    except Exception:
        return {"url": "", "textLen": 0, "textSample": "", "dialogs": 0, "semNodes": 0}


def _run_interactive_flows(
    *,
    page: Any,
    base_url: str,
    evidence_dir: Path,
    screenshots: list[dict[str, str]],
    issues: list[dict[str, Any]],
    console_errors: list[dict[str, str]],
    failed_requests: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Execute explicit `qa_scenarios` plus 0-token Smart Multi-Screen Auto-Explorer (clicks safe buttons/tabs/dialogs)."""
    details: list[dict[str, Any]] = []
    flows_run = 0
    flows_passed = 0
    runtime_errors = 0
    inter_shots = 0

    # 1. Explicit multi-step scenarios (if supplied)
    for idx, sc in enumerate(config.get("qa_scenarios") or [], start=1):
        if idx > 5 or not isinstance(sc, dict):
            break
        sc_name = str(sc.get("name") or f"Scenario {idx}")[:80]
        sc_path = str(sc.get("path") or "/").strip()
        if not sc_path.startswith("/"):
            sc_path = "/" + sc_path
        flows_run += 1
        c0 = len(console_errors)
        r0 = len(failed_requests)
        sc_ok = True
        sc_err = ""
        shot_file = ""
        try:
            page.goto(base_url + sc_path, wait_until="networkidle", timeout=12000)
            _enable_flutter_semantics_if_present(page)
            for st in sc.get("steps") or []:
                if not isinstance(st, dict):
                    continue
                act = str(st.get("action") or "").lower()
                sel = str(st.get("selector") or "").strip()
                txt = str(st.get("text") or "").strip()
                if act == "click":
                    loc = page.locator(sel).first if sel else page.get_by_text(txt, exact=False).first
                    loc.click(timeout=5000)
                    page.wait_for_timeout(400)
                elif act == "fill" and sel:
                    page.locator(sel).first.fill(str(st.get("value") or ""), timeout=5000)
                elif act == "press":
                    page.keyboard.press(str(st.get("key") or "Enter"))
                    page.wait_for_timeout(300)
                elif act == "wait":
                    page.wait_for_timeout(min(3000, int(st.get("ms") or 400)))

            exp_txt = str(sc.get("expect_text") or "").strip()
            if exp_txt:
                body_txt = page.inner_text("body")
                if exp_txt.lower() not in body_txt.lower():
                    sc_ok = False
                    sc_err = f"Không thấy văn bản kỳ vọng '{exp_txt}' sau khi tương tác"
            exp_sel = str(sc.get("expect_selector") or "").strip()
            if sc_ok and exp_sel and page.locator(exp_sel).count() == 0:
                sc_ok = False
                sc_err = f"Không thấy phần tử `{exp_sel}` sau khi tương tác"

            new_c = console_errors[c0:]
            new_5xx = [fr for fr in failed_requests[r0:] if int(fr.get("status") or 0) >= 500]
            if new_c or new_5xx:
                sc_ok = False
                runtime_errors += len(new_c) + len(new_5xx)
                sc_err = (sc_err + "; " if sc_err else "") + f"{len(new_c)} lỗi JS console, {len(new_5xx)} HTTP 5xx"
                issues.append(
                    {
                        "severity": "high",
                        "kind": "interaction_runtime_error",
                        "route": sc_path,
                        "title": f"Lỗi runtime khi chạy kịch bản tương tác '{sc_name}'",
                        "detail": sc_err,
                    }
                )
            elif not sc_ok:
                issues.append(
                    {
                        "severity": "high",
                        "kind": "scenario_assertion_failed",
                        "route": sc_path,
                        "title": f"Kịch bản E2E '{sc_name}' thất bại",
                        "detail": sc_err,
                    }
                )
            if inter_shots < 3 and len(screenshots) < 9:
                slug = _slugify(str(sc.get("screenshot_label") or sc_name))
                shot_file = f"{len(screenshots)+1:02d}_flow_{slug}.png"
                page.screenshot(path=str(evidence_dir / shot_file), full_page=False)
                screenshots.append({"filename": shot_file, "route": f"{sc_path} [{sc_name}]", "status": "flow"})
                inter_shots += 1
        except Exception as exc:
            sc_ok = False
            sc_err = str(exc)[:260]
            issues.append(
                {
                    "severity": "high",
                    "kind": "scenario_execution_error",
                    "route": sc_path,
                    "title": f"Không thể thực thi kịch bản '{sc_name}'",
                    "detail": sc_err,
                }
            )
        if sc_ok:
            flows_passed += 1
        details.append({"name": sc_name, "type": "scenario", "ok": sc_ok, "error": sc_err, "screenshot": shot_file})

    # 2. 0-token Smart Multi-Screen Auto-Explorer (enabled by default; safely clicks up to 3 primary interactive controls)
    if config.get("auto_explore_interactions", True) and inter_shots < 3:
        try:
            page.goto(base_url + "/", wait_until="networkidle", timeout=12000)
            page.wait_for_timeout(450)
            _enable_flutter_semantics_if_present(page)
            candidates = page.evaluate(
                """() => {
                    const out = [];
                    const seen = new Set();
                    const sels = 'button, [role="button"], [role="tab"], a.btn, input[type="submit"], flt-semantics[role="button"]';
                    for (const el of document.querySelectorAll(sels)) {
                        const r = el.getBoundingClientRect();
                        const st = window.getComputedStyle(el);
                        if (st.display === 'none' || st.visibility === 'hidden' || el.disabled) continue;
                        if (r.width < 24 || r.height < 18 || r.top < 0 || r.left < 0) continue;
                        const label = (el.getAttribute('aria-label') || el.innerText || el.value || '').trim().replace(/\\s+/g, ' ');
                        if (!label || label.length > 48) continue;
                        const key = label.toLowerCase();
                        if (seen.has(key)) continue;
                        seen.add(key);
                        out.push({label, cx: Math.round(r.left + r.width / 2), cy: Math.round(r.top + r.height / 2)});
                        if (out.length >= 10) break;
                    }
                    return out;
                }"""
            ) or []

            safe_cands = [c for c in candidates if not _DESTRUCTIVE_RE.search(str(c.get("label") or ""))]
            for cand in safe_cands[:3]:
                label = str(cand.get("label") or "").strip()
                flows_run += 1
                c0 = len(console_errors)
                r0 = len(failed_requests)
                before = _snapshot_ui_state(page)
                shot_file = ""
                ok_flow = True
                err_txt = ""
                ui_changed = False
                try:
                    page.mouse.click(float(cand["cx"]), float(cand["cy"]))
                    page.wait_for_timeout(550)
                    after = _snapshot_ui_state(page)
                    ui_changed = (
                        after["url"] != before["url"]
                        or after["dialogs"] != before["dialogs"]
                        or abs(after["textLen"] - before["textLen"]) >= 12
                        or after["textSample"] != before["textSample"]
                        or abs(after["semNodes"] - before["semNodes"]) >= 2
                    )
                    new_c = console_errors[c0:]
                    new_5xx = [fr for fr in failed_requests[r0:] if int(fr.get("status") or 0) >= 500]
                    if new_c or new_5xx:
                        ok_flow = False
                        runtime_errors += len(new_c) + len(new_5xx)
                        err_txt = f"Bấm '{label}' gây {len(new_c)} lỗi JS console, {len(new_5xx)} HTTP 5xx"
                        issues.append(
                            {
                                "severity": "high",
                                "kind": "interaction_runtime_error",
                                "route": after["url"] or "/",
                                "title": f"Lỗi runtime sau khi bấm nút '{label}'",
                                "detail": err_txt + (": " + "; ".join(c["text"] for c in new_c[:2]) if new_c else ""),
                            }
                        )
                    if (ui_changed or inter_shots == 0) and inter_shots < 3 and len(screenshots) < 9:
                        shot_file = f"{len(screenshots)+1:02d}_interact_{_slugify(label)}.png"
                        page.screenshot(path=str(evidence_dir / shot_file), full_page=False)
                        screenshots.append({"filename": shot_file, "route": f"click:{label}", "status": "interact"})
                        inter_shots += 1
                    # Reset cleanly back to `/` between auto-explored clicks
                    if after["dialogs"] > before["dialogs"]:
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(250)
                    if after["url"] != before["url"] or ui_changed:
                        page.goto(base_url + "/", wait_until="networkidle", timeout=10000)
                        page.wait_for_timeout(300)
                        _enable_flutter_semantics_if_present(page)
                except Exception as exc:
                    ok_flow = False
                    err_txt = str(exc)[:220]
                if ok_flow:
                    flows_passed += 1
                details.append(
                    {
                        "name": f"Click '{label}'",
                        "type": "auto_explore",
                        "ok": ok_flow,
                        "ui_changed": ui_changed,
                        "error": err_txt,
                        "screenshot": shot_file,
                    }
                )
        except Exception:
            pass

    return {
        "flows_run": flows_run,
        "flows_passed": flows_passed,
        "runtime_errors": runtime_errors,
        "details": details[:12],
    }


_WEB_VIEWPORT_MATRIX: list[dict[str, Any]] = [
    {"name": "mobile_sm", "label": "360×640", "width": 360, "height": 640, "dpr": 2, "touch": True},
    {"name": "mobile", "label": "390×844", "width": 390, "height": 844, "dpr": 2, "touch": True},
    {"name": "tablet", "label": "768×1024", "width": 768, "height": 1024, "dpr": 2, "touch": False},
    {"name": "desktop", "label": "1440×900", "width": 1440, "height": 900, "dpr": 1, "touch": False},
]


def _inspect_viewport_matrix_dom(page: Any, *, is_touch: bool) -> dict[str, Any]:
    """0-token DOM check for horizontal overflow, clipped text, tiny mobile tap targets, and blurry canvases."""
    return page.evaluate(
        """(isTouch) => {
          const isFlutter = Boolean(
            document.querySelector('flt-glass-pane, flutter-view') ||
            document.querySelector('script[src*="flutter"]')
          );
          if (isFlutter) {
            return { is_flutter: true };
          }
          const dpr = window.devicePixelRatio || 1;
          const vw = window.innerWidth || 0;
          const scrollW = document.documentElement ? document.documentElement.scrollWidth : 0;
          const overflowPx = Math.max(0, Math.round(scrollW - vw));

          const isVisible = (el) => {
            const st = window.getComputedStyle(el);
            if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
          };

          const clippedTexts = [];
          const textSel = 'h1, h2, h3, h4, button, a, label, .btn, .card-title, [role="button"]';
          for (const el of document.querySelectorAll(textSel)) {
            if (!isVisible(el)) continue;
            const txt = (el.innerText || el.textContent || '').trim();
            if (!txt) continue;
            const st = window.getComputedStyle(el);
            const clipX = st.overflowX === 'hidden' || st.overflowX === 'clip';
            const clipY = st.overflowY === 'hidden' || st.overflowY === 'clip';
            if (!clipX && !clipY) continue;
            const intentionalEllipsis = st.textOverflow === 'ellipsis' && st.whiteSpace === 'nowrap';
            if (intentionalEllipsis && !clipY) continue;
            const dx = el.scrollWidth - el.clientWidth;
            const dy = el.scrollHeight - el.clientHeight;
            if ((clipX && dx > 6 && !intentionalEllipsis) || (clipY && dy > 6)) {
              clippedTexts.push({
                tag: el.tagName.toLowerCase(),
                text: txt.slice(0, 50),
                dx: Math.round(dx),
                dy: Math.round(dy),
              });
              if (clippedTexts.length >= 8) break;
            }
          }

          const tinyTapTargets = [];
          if (isTouch) {
            const tapSel = 'button, a[href], input:not([type="hidden"]), select, [role="button"]';
            for (const el of document.querySelectorAll(tapSel)) {
              if (!isVisible(el)) continue;
              if (el.disabled) continue;
              // Skip inline prose links inside paragraphs
              if (el.tagName === 'A' && el.closest('p, li') && window.getComputedStyle(el).display === 'inline') {
                continue;
              }
              const r = el.getBoundingClientRect();
              if (r.width < 32 || r.height < 28) {
                const lbl = (el.getAttribute('aria-label') || el.innerText || el.getAttribute('name') || el.tagName).trim();
                tinyTapTargets.push({
                  tag: el.tagName.toLowerCase(),
                  label: lbl.slice(0, 40),
                  w: Math.round(r.width),
                  h: Math.round(r.height),
                });
                if (tinyTapTargets.length >= 8) break;
              }
            }
          }

          const blurryCanvases = [];
          if (dpr > 1) {
            for (const c of document.querySelectorAll('canvas')) {
              if (!isVisible(c)) continue;
              const r = c.getBoundingClientRect();
              if (r.width < 120 || r.height < 80) continue;
              const ratioW = c.width / (r.width * dpr);
              const ratioH = c.height / (r.height * dpr);
              if (ratioW < 0.72 || ratioH < 0.72) {
                blurryCanvases.push({
                  id: c.id || 'canvas',
                  css_w: Math.round(r.width),
                  css_h: Math.round(r.height),
                  backing_w: c.width,
                  backing_h: c.height,
                  dpr,
                });
                if (blurryCanvases.length >= 5) break;
              }
            }
          }

          return {
            is_flutter: false,
            viewport_w: vw,
            scroll_w: Math.round(scrollW),
            overflow_px: overflowPx,
            clipped_texts: clippedTexts,
            tiny_tap_targets: tinyTapTargets,
            blurry_canvases: blurryCanvases,
          };
        }""",
        is_touch,
    )


def _run_resolution_matrix(
    *,
    browser: Any,
    base_url: str,
    evidence_dir: Path,
    screenshots: list[dict[str, str]],
    issues: list[dict[str, Any]],
    config: dict[str, Any],
    is_mobile_mode: bool,
    pages_report: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run 0-token responsive Resolution Matrix (360/390/768/1440) for Web apps ONLY (strictly skipped for Flutter)."""
    if is_mobile_mode or config.get("skip_viewport_matrix"):
        return {"skipped": True, "reason": "flutter_or_mobile_viewport", "viewports": []}

    # Double-check none of the crawled pages is a Flutter CanvasKit app
    if any(p.get("is_flutter_canvaskit") for p in pages_report):
        return {"skipped": True, "reason": "flutter_canvaskit_detected", "viewports": []}

    route = "/"
    results: list[dict[str, Any]] = []
    total_issues = 0
    captured_names = {s.get("filename") for s in screenshots}

    for vp in _WEB_VIEWPORT_MATRIX:
        vp_label = vp["label"]
        vp_errors: list[str] = []
        ctx = browser.new_context(
            viewport={"width": vp["width"], "height": vp["height"]},
            device_scale_factor=vp["dpr"],
            has_touch=vp["touch"],
        )
        try:
            p = ctx.new_page()
            p.on("console", lambda msg: vp_errors.append(msg.text[:200]) if msg.type == "error" and "ERR_INTERNET_DISCONNECTED" not in msg.text else None)
            p.on("pageerror", lambda exc: vp_errors.append(f"PageError: {exc}"[:200]))
            p.goto(f"{base_url}{route}", wait_until="domcontentloaded", timeout=12000)
            p.wait_for_timeout(450)
            metrics = _inspect_viewport_matrix_dom(p, is_touch=vp["touch"])
            if metrics.get("is_flutter"):
                return {"skipped": True, "reason": "flutter_dom_detected", "viewports": []}

            overflow_px = int(metrics.get("overflow_px") or 0)
            clipped = list(metrics.get("clipped_texts") or [])
            tiny_taps = list(metrics.get("tiny_tap_targets") or [])
            blurry = list(metrics.get("blurry_canvases") or [])

            vp_issue_count = 0
            if overflow_px > 4:
                vp_issue_count += 1
                issues.append(
                    {
                        "severity": "high" if overflow_px > 16 else "medium",
                        "kind": "viewport_overflow",
                        "route": f"{route} [{vp_label}]",
                        "title": f"Tràn ngang +{overflow_px}px ở viewport {vp_label}",
                        "detail": f"scrollWidth={metrics.get('scroll_w')}px > innerWidth={metrics.get('viewport_w')}px tại độ phân giải {vp_label}.",
                    }
                )
            if clipped:
                vp_issue_count += 1
                sample = ", ".join(f"{c['tag']}:'{c['text']}'" for c in clipped[:3])
                issues.append(
                    {
                        "severity": "high" if len(clipped) >= 3 else "medium",
                        "kind": "clipped_text",
                        "route": f"{route} [{vp_label}]",
                        "title": f"Cắt chữ (clipped text) trên {len(clipped)} phần tử ở {vp_label}",
                        "detail": f"Các phần tử bị cắt chữ: {sample}",
                    }
                )
            if tiny_taps:
                vp_issue_count += 1
                sample = ", ".join(f"{t['label']}({t['w']}×{t['h']}px)" for t in tiny_taps[:3])
                issues.append(
                    {
                        "severity": "medium",
                        "kind": "tiny_tap_target",
                        "route": f"{route} [{vp_label}]",
                        "title": f"{len(tiny_taps)} nút bấm quá nhỏ trên mobile ({vp_label})",
                        "detail": f"Cần tối thiểu ~32×28px cho thao tác chạm: {sample}",
                    }
                )
            if blurry:
                vp_issue_count += 1
                sample = ", ".join(f"{b['id']}({b['backing_w']}×{b['backing_h']} @DPR {b['dpr']})" for b in blurry[:2])
                issues.append(
                    {
                        "severity": "medium",
                        "kind": "blurry_canvas",
                        "route": f"{route} [{vp_label}]",
                        "title": f"Canvas bị mờ do thiếu scale DPR ở {vp_label}",
                        "detail": f"Canvas chưa nhân theo devicePixelRatio: {sample}",
                    }
                )
            if vp_errors:
                vp_issue_count += 1
                issues.append(
                    {
                        "severity": "high",
                        "kind": "viewport_console_error",
                        "route": f"{route} [{vp_label}]",
                        "title": f"Lỗi JS console ở viewport {vp_label}",
                        "detail": "; ".join(vp_errors[:3]),
                    }
                )

            shot_file = ""
            if vp["name"] in ("mobile", "tablet") or vp_issue_count > 0:
                fname = f"matrix_{vp['width']}x{vp['height']}.png"
                if fname not in captured_names:
                    try:
                        p.screenshot(path=str(evidence_dir / fname), full_page=False)
                        screenshots.append({"filename": fname, "route": f"{route} [{vp_label}]", "status": "matrix"})
                        captured_names.add(fname)
                        shot_file = fname
                    except Exception:
                        pass

            total_issues += vp_issue_count
            results.append(
                {
                    "name": vp["name"],
                    "label": vp_label,
                    "width": vp["width"],
                    "height": vp["height"],
                    "dpr": vp["dpr"],
                    "ok": vp_issue_count == 0,
                    "overflow_px": overflow_px,
                    "clipped_count": len(clipped),
                    "tiny_tap_count": len(tiny_taps),
                    "blurry_canvas_count": len(blurry),
                    "console_error_count": len(vp_errors),
                    "screenshot": shot_file,
                }
            )
        except Exception as exc:
            results.append({"name": vp["name"], "label": vp_label, "ok": False, "error": str(exc)[:180]})
        finally:
            try:
                ctx.close()
            except Exception:
                pass

    return {
        "skipped": False,
        "route": route,
        "viewports_checked": len(results),
        "viewports_passed": sum(1 for r in results if r.get("ok")),
        "total_issues": total_issues,
        "viewports": results,
    }


def main() -> None:
    cfg_raw = os.environ.get("QA_BROWSER_CONFIG_JSON", "{}")
    try:
        cfg = json.loads(cfg_raw) if cfg_raw.strip() else {}
    except json.JSONDecodeError:
        cfg = {}
    report = run_audit(cfg if isinstance(cfg, dict) else {})
    print(REPORT_BEGIN)
    print(json.dumps(report, ensure_ascii=False))
    print(REPORT_END)
    sys.exit(0 if report.get("ok") else 1)


if __name__ == "__main__":
    main()
