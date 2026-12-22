#!/usr/bin/env python3
"""
0-Token Docs Screenshot Generator (Playwright inside Docker `ai-orchestrator-sandbox-qa`).
Refreshes all 6 screenshots in `web/docs_assets/` from the live UI so `/docs` never drifts out of date.
"""
from __future__ import annotations

import os
from pathlib import Path
from playwright.sync_api import sync_playwright

WEB_URL = os.environ.get("DOCS_WEB_URL", "http://127.0.0.1:8040")
MGR_URL = os.environ.get("DOCS_MANAGER_URL", "http://127.0.0.1:8060")
OUT_DIR = Path(os.environ.get("DOCS_ASSETS_DIR", "/out"))
OUT_DIR.mkdir(parents=True, exist_ok=True)


def main() -> None:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 800})

        # Load Orchestrator in clean Light Mode (high legibility for docs & print)
        page.goto(f"{WEB_URL}/?theme=light", wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(1600)

        # Prefer App_ln_v3 (rich real project) if present, otherwise keep active project
        for opt in page.locator("#projectSelect option").all():
            if "App_ln_v3" in (opt.inner_text() or ""):
                page.select_option("#projectSelect", opt.get_attribute("value"))
                page.wait_for_timeout(1400)
                break

        # 1. Main Workspace (2-tier sidebar + Flight Tracker + Top Bar CTAs + collapsed Gate #3 + clean EV-01)
        page.screenshot(path=str(OUT_DIR / "01-workspace.png"))

        # 2. Artifacts -> Source Code (clickable Commit · Diff + clean summaries + file chips)
        page.click('.nav-item[data-tab="artifacts"]')
        page.wait_for_timeout(700)
        sc_btn = page.locator('.art-item[data-art="source_code"]')
        if sc_btn.is_visible():
            sc_btn.click()
            page.wait_for_timeout(700)
        page.screenshot(path=str(OUT_DIR / "02-artifacts.png"))

        # 3. Kanban Board
        page.click('.nav-item[data-tab="board"]')
        page.wait_for_timeout(700)
        page.screenshot(path=str(OUT_DIR / "03-kanban.png"))

        # 4. AI Team & Roles
        page.click('.nav-item[data-tab="ai"]')
        page.wait_for_timeout(800)
        page.screenshot(path=str(OUT_DIR / "04-team-seats.png"))

        # 5. Worker Manager (:8060) - CLI Workers
        page.goto(f"{MGR_URL}/?theme=light", wait_until="domcontentloaded", timeout=15000)
        page.wait_for_timeout(1200)
        page.screenshot(path=str(OUT_DIR / "05-worker-manager.png"))

        # 6. Worker Manager (:8060) - GitHub CI tab (PAT input is blank/masked)
        gh_btn = page.locator("#tabGithubCiBtn")
        if gh_btn.is_visible():
            gh_btn.click()
            page.wait_for_timeout(700)
        page.screenshot(path=str(OUT_DIR / "06-github-ci.png"))

        browser.close()
    print(f"Refreshed 6 screenshots in {OUT_DIR}")


if __name__ == "__main__":
    main()
