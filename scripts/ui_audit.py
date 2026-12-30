#!/usr/bin/env python3
"""
0-Token Automated Web UI Layout & Mermaid Auditor (Playwright inside Docker `ai-orchestrator-sandbox-qa`).
Checks all 7 tabs, modals, expanded `<details>`, checkboxes, crushed columns, overflow, Mermaid errors & Worker Manager (:8060).
"""
from __future__ import annotations

import json
import os
import sys
from playwright.sync_api import sync_playwright

BASE_URL = os.environ.get("AUDIT_WEB_URL", "http://127.0.0.1:8040")
MANAGER_URL = os.environ.get("AUDIT_MANAGER_URL", "http://127.0.0.1:8060")

DOM_AUDIT_JS = r"""(label) => {
  const issues = [];
  const vw = window.innerWidth;

  // 1. Leaked Mermaid error bombs directly under document.body
  for (const el of document.body.children) {
    const txt = (el.innerText || '').trim();
    if (el.id && /^d?mmd-|^d?mermaid-/.test(el.id)) {
      issues.push({ kind: 'mermaid_body_leak', selector: `#${el.id}`, detail: txt.slice(0, 120) });
    } else if (/Syntax error in text|mermaid version/i.test(txt) && !el.classList.contains('app-shell')) {
      issues.push({ kind: 'mermaid_body_leak', selector: el.tagName, detail: txt.slice(0, 120) });
    }
  }

  // 2. Visible Mermaid inline error blocks
  for (const err of document.querySelectorAll('.mermaid-stage .error-detail, .mermaid-box .error-detail')) {
    const r = err.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) {
      issues.push({ kind: 'mermaid_render_error', selector: '.mermaid-stage .error-detail', detail: (err.innerText || '').trim().slice(0, 160) });
    }
  }

  // 3. Oversized checkboxes / radios (e.g. inherited width: 100%)
  for (const inp of document.querySelectorAll('input[type="checkbox"], input[type="radio"]')) {
    const r = inp.getBoundingClientRect();
    if (r.width > 40 || r.height > 40) {
      issues.push({
        kind: 'oversized_checkbox',
        selector: inp.id ? `#${inp.id}` : `${inp.tagName}[type=${inp.type}]`,
        detail: `width=${Math.round(r.width)}px, height=${Math.round(r.height)}px (expected <= 24px)`,
      });
    }
  }

  // 4. Squished narrow vertical text columns inside flex/grid items
  const scope = document.querySelector('dialog[open]') || document.querySelector('.tab-view:not([hidden])') || document.body;
  for (const el of scope.querySelectorAll('div, p, label, td')) {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    if (r.width < 95 && r.height > 180) {
      const txt = (el.innerText || '').trim();
      if (txt.length > 50 && el.children.length <= 4) {
        issues.push({
          kind: 'squished_text_column',
          selector: el.className ? `.${String(el.className).trim().split(/\s+/)[0]}` : el.tagName,
          detail: `width=${Math.round(r.width)}px, height=${Math.round(r.height)}px, text="${txt.slice(0, 60)}..."`,
        });
      }
    }
  }

  // 5. Horizontal overflow inside open dialogs or document body
  const openDlg = document.querySelector('dialog[open]');
  if (openDlg && openDlg.scrollWidth > openDlg.clientWidth + 4) {
    issues.push({
      kind: 'dialog_horizontal_overflow',
      selector: openDlg.id ? `#${openDlg.id}` : 'dialog[open]',
      detail: `scrollWidth=${openDlg.scrollWidth}px > clientWidth=${openDlg.clientWidth}px`,
    });
  }
  if (document.documentElement.scrollWidth > vw + 4) {
    issues.push({
      kind: 'page_horizontal_overflow',
      selector: 'html',
      detail: `scrollWidth=${document.documentElement.scrollWidth}px > viewport=${vw}px`,
    });
  }

  // 6. Clipped visible buttons in active header
  const hdr = scope.querySelector('.view-header');
  if (hdr) {
    for (const btn of hdr.querySelectorAll('button, a.btn')) {
      const r = btn.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && r.right > vw + 2) {
        issues.push({
          kind: 'clipped_header_btn',
          selector: btn.id ? `#${btn.id}` : btn.innerText.trim().slice(0, 20),
          detail: `right=${Math.round(r.right)}px > viewport=${vw}px`,
        });
      }
    }
  }

  // 7. Automated Dark/Light readability contrast guard (catches white-on-white or dark-on-dark regressions)
  const parseRgba = (c) => {
    const m = String(c || '').match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([0-9.]+))?\)/);
    if (!m) return null;
    return { r: +m[1], g: +m[2], b: +m[3], a: m[4] === undefined ? 1 : +m[4] };
  };
  const relLum = (c) => {
    const f = (v) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  };
  const effectiveBg = (el) => {
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const bg = parseRgba(getComputedStyle(cur).backgroundColor);
      if (bg && bg.a > 0.25) return bg;
      cur = cur.parentElement;
    }
    return document.documentElement.dataset.theme === 'dark' ? { r: 11, g: 13, b: 16, a: 1 } : { r: 255, g: 255, b: 255, a: 1 };
  };
  const contrastTargets = scope.querySelectorAll('.msg-block.user .msg-text, .stage-review-banner, .blueprint-head, .blueprint-zone, .decision-card h3, .card-surface > strong, .role-pool-code, .tour-popover, .reasoning-card > summary, .md-body h3, .md-body h4, .md-body h5');
  for (const el of contrastTargets) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const fg = parseRgba(getComputedStyle(el).color);
    const bg = effectiveBg(el);
    if (!fg || !bg) continue;
    const l1 = Math.max(relLum(fg), relLum(bg));
    const l2 = Math.min(relLum(fg), relLum(bg));
    const ratio = (l1 + 0.05) / (l2 + 0.05);
    if (ratio < 3.0) {
      issues.push({
        kind: 'low_text_contrast',
        selector: el.className ? `.${String(el.className).trim().split(/\s+/)[0]}` : el.tagName,
        detail: `contrast=${ratio.toFixed(2)} (<3.0) fg=rgb(${fg.r},${fg.g},${fg.b}) on bg=rgb(${bg.r},${bg.g},${bg.b})`,
      });
    }
  }

  return { label, issue_count: issues.length, issues };
}"""


def run_audit() -> int:
    report: list[dict] = []
    console_errors: list[str] = []
    http_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for vp_name, vp in [("desktop_1280", {"width": 1280, "height": 800}), ("laptop_1024", {"width": 1024, "height": 700})]:
            ctx = browser.new_context(viewport=vp)
            page = ctx.new_page()
            page.on("console", lambda m: console_errors.append(f"[{vp_name}] {m.text}") if m.type == "error" else None)
            page.on("response", lambda r: http_errors.append(f"[{vp_name}] HTTP {r.status} {r.url}") if r.status >= 400 else None)

            page.goto(f"{BASE_URL}/?tour=0", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_timeout(1800)

            def check(name: str):
                res = page.evaluate(DOM_AUDIT_JS, f"{vp_name}::{name}")
                report.append(res)

            # Tab 1: Workspace (Light + Dark mode verification)
            check("tab_workspace_light")
            dark_btn = page.locator('#themeSegmented [data-theme-set="dark"]')
            if dark_btn.is_visible():
                dark_btn.click()
                page.wait_for_timeout(200)
                theme_val = page.evaluate("() => document.documentElement.dataset.theme")
                if theme_val != "dark":
                    report.append({"label": f"{vp_name}::dark_theme_toggle", "issue_count": 1, "issues": [{"kind": "theme_switch_failed", "selector": "#themeSegmented", "detail": f"expected dark, got {theme_val}"}]})
                check("tab_workspace_dark")
                # Check policy-grid selects are not overly narrow/clipped when expanded
                pol_sum = page.locator('.context-drawer details.drawer-collapse summary')
                if pol_sum.is_visible():
                    pol_sum.click()
                    page.wait_for_timeout(150)
                    pol_narrow = page.evaluate("() => [...document.querySelectorAll('.policy-grid select')].filter(s => s.getBoundingClientRect().width > 0 && s.getBoundingClientRect().width < 180).length")
                    if pol_narrow > 0:
                        report.append({"label": f"{vp_name}::policy_grid_width", "issue_count": 1, "issues": [{"kind": "policy_select_clipped", "selector": ".policy-grid select", "detail": f"{pol_narrow} selects narrower than 180px"}]})
                    pol_sum.click()
                    page.wait_for_timeout(100)
                # Replay Guided Tour check on desktop
                if vp_name == "desktop_1280" and page.locator('#startGuidedTourBtn').is_visible():
                    page.click('#startGuidedTourBtn')
                    page.wait_for_timeout(300)
                    if not page.locator('#orchTourRoot').is_visible():
                        report.append({"label": f"{vp_name}::tour_open", "issue_count": 1, "issues": [{"kind": "tour_not_visible", "selector": "#orchTourRoot", "detail": "Tour did not open"}]})
                    else:
                        check("workspace_guided_tour_dark")
                        page.click('#tourNextBtn')
                        page.wait_for_timeout(220)
                        page.click('#tourSkipBtn')
                        page.wait_for_timeout(150)
                page.locator('#themeSegmented [data-theme-set="light"]').click()
                page.wait_for_timeout(150)

            # Open New Project modal + expand Advanced + select Mobile Flutter
            if page.locator("#newProjectBtn").is_visible():
                page.click("#newProjectBtn")
                page.wait_for_timeout(300)
                if page.locator("#projectDialog details.modal-advanced summary").is_visible():
                    page.click("#projectDialog details.modal-advanced summary")
                    page.wait_for_timeout(250)
                flutter_card = page.locator('#projectPresetGrid [data-preset-stack="flutter-mobile"]')
                if flutter_card.is_visible():
                    flutter_card.click()
                    page.wait_for_timeout(250)
                check("modal_new_project_advanced_open")
                page.click("#cancelProjectBtn")
                page.wait_for_timeout(200)

            # Open Evidence modal
            if page.locator("#addEvidenceBtn").is_visible():
                page.click("#addEvidenceBtn")
                page.wait_for_timeout(200)
                check("modal_evidence")
                page.click("#cancelEvBtn")
                page.wait_for_timeout(150)

            # Tab 2: Artifacts — check EVERY artifact on current project AND on App_ln_v3 if present
            page.click('.nav-item[data-tab="artifacts"]')
            page.wait_for_timeout(800)
            for art_btn in page.locator(".art-item").all():
                if art_btn.is_visible():
                    art_kind = art_btn.get_attribute("data-art") or "unknown"
                    art_btn.click()
                    page.wait_for_timeout(450)
                    check(f"artifact_{art_kind}")
                    if art_kind in ("requirement", "adr") and page.locator('#themeSegmented [data-theme-set="dark"]').is_visible():
                        page.locator('#themeSegmented [data-theme-set="dark"]').click()
                        page.wait_for_timeout(150)
                        check(f"artifact_{art_kind}_dark")
                        page.locator('#themeSegmented [data-theme-set="light"]').click()
                        page.wait_for_timeout(120)

            # Also check App_ln_v3 artifacts on desktop viewport (where real sequence diagrams live!)
            if vp_name == "desktop_1280":
                opts = page.locator("#projectSelect option").all()
                for opt in opts:
                    if "App_ln_v3" in (opt.inner_text() or ""):
                        val = opt.get_attribute("value")
                        if val:
                            page.select_option("#projectSelect", val)
                            page.wait_for_timeout(1200)
                            for art_kind in ("requirement", "adr", "api_contract", "task_contract", "deployment_manifest"):
                                b = page.locator(f'.art-item[data-art="{art_kind}"]')
                                if b.is_visible():
                                    b.click()
                                    page.wait_for_timeout(550)
                                    check(f"App_ln_v3_artifact_{art_kind}")
                        break

            # Tabs 3..7
            for tab_id in ("board", "events", "executive", "ai", "memory"):
                btn = page.locator(f'.nav-item[data-tab="{tab_id}"]')
                if btn.is_visible():
                    btn.click()
                    page.wait_for_timeout(650)
                    check(f"tab_{tab_id}")
                    if tab_id == "ai" and page.locator('#themeSegmented [data-theme-set="dark"]').is_visible():
                        page.locator('#themeSegmented [data-theme-set="dark"]').click()
                        page.wait_for_timeout(180)
                        check("tab_ai_dark")
                        if not page.locator('#autoAssignRolesBtn').is_visible():
                            report.append({"label": f"{vp_name}::tab_ai_auto_assign", "issue_count": 1, "issues": [{"kind": "missing_control", "selector": "#autoAssignRolesBtn", "detail": "Auto-assign button not visible"}]})
                        page.locator('#themeSegmented [data-theme-set="light"]').click()
                        page.wait_for_timeout(120)

            # Worker Manager (:8060) on desktop (both dark & light + SVG picker + guided tour)
            if vp_name == "desktop_1280":
                try:
                    page.goto(f"{MANAGER_URL}/?theme=dark&tour=0", wait_until="domcontentloaded", timeout=10000)
                    page.wait_for_timeout(1200)
                    svg_cnt = page.evaluate("() => document.querySelectorAll('#providerPicker svg').length")
                    if svg_cnt < 3:
                        report.append({"label": "worker_manager_8060_svgs", "issue_count": 1, "issues": [{"kind": "missing_brand_svg", "selector": "#providerPicker svg", "detail": f"expected >=3 SVGs, got {svg_cnt}"}]})
                    check("worker_manager_8060_dark")
                    if page.locator('#mgrTourBtn').is_visible():
                        page.click('#mgrTourBtn')
                        page.wait_for_timeout(300)
                        check("worker_manager_8060_tour")
                        page.click('#mTourSkip')
                        page.wait_for_timeout(150)
                    page.goto(f"{MANAGER_URL}/?theme=light&tour=0", wait_until="domcontentloaded", timeout=10000)
                    page.wait_for_timeout(900)
                    check("worker_manager_8060_light")
                except Exception as exc:
                    report.append({"label": "worker_manager_8060", "issue_count": 1, "issues": [{"kind": "unreachable", "selector": MANAGER_URL, "detail": str(exc)}]})

            ctx.close()
        browser.close()

    total_issues = sum(r["issue_count"] for r in report) + len(console_errors) + len(http_errors)
    summary = {
        "ok": total_issues == 0,
        "views_checked": len(report),
        "total_issues": total_issues,
        "console_errors": console_errors,
        "http_errors": http_errors,
        "failing_views": [r for r in report if r["issue_count"] > 0],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if total_issues == 0 else 1


if __name__ == "__main__":
    sys.exit(run_audit())
