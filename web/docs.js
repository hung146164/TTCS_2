/**
 * Domain: Interactive K8s / Claude-Docs Style Documentation Portal Engine.
 * Features: Functional Module Tabs, Left Sidebar Navigation, Sticky Scroll-Spy TOC,
 *           Instant Ctrl+K Search Palette, Deep Cross-Section Hyperlinks, Copy Code, Image Lightbox & Theme Toggle.
 */
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  const modules = $$('.doc-module');
  const modMeta = modules.map((el) => ({
    id: el.dataset.module,
    title: el.dataset.title || el.dataset.module,
    icon: el.dataset.icon || '📄',
    sections: $$('.doc-section', el).map((sec) => ({
      id: sec.id,
      title: ($('h2', sec)?.textContent || sec.id).replace(/#\s*$/, '').trim(),
      keywords: (sec.dataset.keywords || '') + ' ' + sec.textContent.replace(/\s+/g, ' ').slice(0, 1200),
      snippet: ($('p', sec)?.textContent || '').trim().slice(0, 160),
    })),
  }));

  let activeModuleId = modMeta[0]?.id || 'getting-started';
  let searchSelectedIdx = 0;

  /* ---------- Build Top Module Tabs & Left Sidebar ---------- */
  function buildNav() {
    const tabBar = $('#moduleTabs');
    if (tabBar) {
      tabBar.innerHTML = modMeta
        .map(
          (m) =>
            `<button type="button" class="mod-tab" data-mod="${m.id}"><span>${m.icon}</span><span>${m.title}</span></button>`
        )
        .join('');
      $$('.mod-tab', tabBar).forEach((btn) => {
        btn.addEventListener('click', () => navigateTo(btn.dataset.mod));
      });
    }

    const side = $('#docsSidebar');
    if (side) {
      side.innerHTML = modMeta
        .map(
          (m) => `
          <div class="side-group" data-group="${m.id}">
            <div class="side-group-title" data-jump-mod="${m.id}">
              <span>${m.icon} ${m.title}</span>
              <span>${m.sections.length}</span>
            </div>
            <ul class="side-links">
              ${m.sections
                .map(
                  (s) =>
                    `<li><a class="side-link" href="#${m.id}/${s.id}" data-mod="${m.id}" data-sec="${s.id}">${s.title}</a></li>`
                )
                .join('')}
            </ul>
          </div>`
        )
        .join('');

      $$('[data-jump-mod]', side).forEach((el) => {
        el.addEventListener('click', () => navigateTo(el.dataset.jumpMod));
      });
      $$('.side-link', side).forEach((a) => {
        a.addEventListener('click', (e) => {
          e.preventDefault();
          navigateTo(a.dataset.mod, a.dataset.sec);
        });
      });
    }
  }

  /* ---------- Navigate to Module (+ Optional Section Anchor) ---------- */
  function navigateTo(modId, sectionId = '', pushHash = true) {
    const targetMod = modMeta.find((m) => m.id === modId) || modMeta[0];
    if (!targetMod) return;
    activeModuleId = targetMod.id;

    modules.forEach((el) => {
      el.hidden = el.dataset.module !== activeModuleId;
    });

    $$('.mod-tab').forEach((b) => b.classList.toggle('active', b.dataset.mod === activeModuleId));
    $$('.side-group').forEach((g) => g.classList.toggle('active-group', g.dataset.group === activeModuleId));

    buildTOC(targetMod);
    buildPager(targetMod);

    const hash = sectionId ? `#${activeModuleId}/${sectionId}` : `#${activeModuleId}`;
    if (pushHash && location.hash !== hash) {
      history.replaceState(null, '', hash);
    }

    if (sectionId) {
      const targetEl = document.getElementById(sectionId);
      if (targetEl) {
        setTimeout(() => {
          targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
          targetEl.classList.remove('flash-highlight');
          void targetEl.offsetWidth;
          targetEl.classList.add('flash-highlight');
          highlightActiveSection(sectionId);
        }, 30);
        return;
      }
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
    highlightActiveSection(targetMod.sections[0]?.id || '');
  }

  function buildTOC(mod) {
    const toc = $('#tocList');
    if (!toc) return;
    toc.innerHTML = mod.sections
      .map((s) => `<li><a href="#${mod.id}/${s.id}" data-toc="${s.id}">${s.title}</a></li>`)
      .join('');
    $$('[data-toc]', toc).forEach((a) => {
      a.addEventListener('click', (e) => {
        e.preventDefault();
        navigateTo(mod.id, a.dataset.toc);
      });
    });
  }

  function buildPager(mod) {
    const idx = modMeta.findIndex((m) => m.id === mod.id);
    const prev = modMeta[idx - 1];
    const next = modMeta[idx + 1];
    const pager = $('#docPager');
    if (!pager) return;
    pager.innerHTML = `
      <div>${prev ? `<a class="pager-btn prev" href="#${prev.id}" data-pager="${prev.id}"><small>← Module trước</small><strong>${prev.icon} ${prev.title}</strong></a>` : ''}</div>
      <div>${next ? `<a class="pager-btn next" href="#${next.id}" data-pager="${next.id}"><small>Module tiếp theo →</small><strong>${next.icon} ${next.title}</strong></a>` : ''}</div>
    `;
    $$('[data-pager]', pager).forEach((a) => {
      a.addEventListener('click', (e) => {
        e.preventDefault();
        navigateTo(a.dataset.pager);
      });
    });
  }

  function highlightActiveSection(secId) {
    $$('.side-link').forEach((a) => {
      a.classList.toggle('active', a.dataset.mod === activeModuleId && a.dataset.sec === secId);
    });
    $$('#tocList a').forEach((a) => {
      a.classList.toggle('active', a.dataset.toc === secId);
    });
  }

  /* ---------- Cross-Section In-Doc Hyperlinks ---------- */
  document.addEventListener('click', (e) => {
    const link = e.target.closest('a[href^="#"]');
    if (!link) return;
    const raw = (link.getAttribute('href') || '').slice(1);
    if (!raw) return;
    const [m, s] = raw.split('/');
    if (modMeta.some((x) => x.id === m)) {
      e.preventDefault();
      navigateTo(m, s || '');
    } else {
      // Check if it's a bare section id inside any module
      const owner = modMeta.find((x) => x.sections.some((sec) => sec.id === raw));
      if (owner) {
        e.preventDefault();
        navigateTo(owner.id, raw);
      }
    }
  });

  /* ---------- Scroll-Spy for Sticky TOC ---------- */
  window.addEventListener(
    'scroll',
    () => {
      const activeModEl = modules.find((el) => !el.hidden);
      if (!activeModEl) return;
      const secs = $$('.doc-section', activeModEl);
      let current = secs[0]?.id || '';
      for (const sec of secs) {
        const rect = sec.getBoundingClientRect();
        if (rect.top <= 165) current = sec.id;
      }
      if (current) highlightActiveSection(current);
    },
    { passive: true }
  );

  /* ---------- Instant Command-Palette Search (Ctrl+K / /) ---------- */
  const searchModal = $('#searchModal');
  const searchInput = $('#searchInput');
  const searchResults = $('#searchResults');

  const searchIndex = [];
  modMeta.forEach((m) => {
    m.sections.forEach((s) => {
      searchIndex.push({
        modId: m.id,
        modTitle: `${m.icon} ${m.title}`,
        secId: s.id,
        title: s.title,
        snippet: s.snippet,
        haystack: `${m.title} ${s.title} ${s.keywords}`.toLowerCase(),
      });
    });
  });

  function openSearch() {
    searchModal.hidden = false;
    searchInput.value = '';
    renderSearch('');
    setTimeout(() => searchInput.focus(), 20);
  }
  function closeSearch() {
    searchModal.hidden = true;
  }

  function renderSearch(query) {
    const q = (query || '').trim().toLowerCase();
    const terms = q.split(/\s+/).filter(Boolean);
    const hits = terms.length
      ? searchIndex.filter((item) => terms.every((t) => item.haystack.includes(t)))
      : searchIndex.slice(0, 10);
    searchSelectedIdx = 0;
    if (!hits.length) {
      searchResults.innerHTML = `<div class="search-empty">Không tìm thấy mục nào khớp với "<b>${q.replace(/</g, '&lt;')}</b>". Thử từ khóa khác như <code>APK</code>, <code>Worktree</code>, <code>Coding:lead</code>, <code>GitHub PAT</code>…</div>`;
      return;
    }
    searchResults.innerHTML = hits
      .slice(0, 14)
      .map(
        (h, i) => `
        <button type="button" class="search-item ${i === 0 ? 'selected' : ''}" data-hit-mod="${h.modId}" data-hit-sec="${h.secId}">
          <div class="si-mod">${h.modTitle}</div>
          <div class="si-title">${h.title}</div>
          <div class="si-snip">${h.snippet}</div>
        </button>`
      )
      .join('');
    $$('.search-item', searchResults).forEach((btn) => {
      btn.addEventListener('click', () => {
        closeSearch();
        navigateTo(btn.dataset.hitMod, btn.dataset.hitSec);
      });
    });
  }

  $('#openSearchBtn')?.addEventListener('click', openSearch);
  searchModal?.addEventListener('click', (e) => {
    if (e.target === searchModal) closeSearch();
  });
  searchInput?.addEventListener('input', (e) => renderSearch(e.target.value));
  searchInput?.addEventListener('keydown', (e) => {
    const items = $$('.search-item', searchResults);
    if (!items.length) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      searchSelectedIdx = (searchSelectedIdx + 1) % items.length;
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      searchSelectedIdx = (searchSelectedIdx - 1 + items.length) % items.length;
    } else if (e.key === 'Enter') {
      e.preventDefault();
      items[searchSelectedIdx]?.click();
      return;
    }
    items.forEach((it, idx) => it.classList.toggle('selected', idx === searchSelectedIdx));
    items[searchSelectedIdx]?.scrollIntoView({ block: 'nearest' });
  });

  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openSearch();
    } else if (e.key === '/' && document.activeElement?.tagName !== 'INPUT' && document.activeElement?.tagName !== 'TEXTAREA') {
      e.preventDefault();
      openSearch();
    } else if (e.key === 'Escape') {
      closeSearch();
      if ($('#lightbox')) $('#lightbox').hidden = true;
    }
  });

  /* ---------- Copy-to-Clipboard Code Buttons ---------- */
  $$('.copy-btn').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const code = btn.closest('.code-wrap')?.querySelector('pre code')?.textContent || '';
      try {
        await navigator.clipboard.writeText(code);
        const orig = btn.textContent;
        btn.textContent = '✓ Đã copy';
        setTimeout(() => (btn.textContent = orig), 1500);
      } catch {
        btn.textContent = 'Copy thủ công';
      }
    });
  });

  /* ---------- Click-to-Zoom Screenshot Lightbox ---------- */
  const lightbox = $('#lightbox');
  const lbImg = $('#lightboxImg');
  const lbCap = $('#lightboxCap');
  $$('.doc-figure img').forEach((img) => {
    img.addEventListener('click', () => {
      if (!lightbox || !lbImg) return;
      lbImg.src = img.src;
      lbImg.alt = img.alt;
      if (lbCap) lbCap.textContent = img.closest('.doc-figure')?.querySelector('figcaption')?.textContent || img.alt;
      lightbox.hidden = false;
    });
  });
  lightbox?.addEventListener('click', () => (lightbox.hidden = true));

  /* ---------- Dark / Light Theme Toggle (Synced with AI Orchestrator & Worker Manager) ---------- */
  const themeBtn = $('#themeToggle');
  function resolveTheme(pref) {
    if (pref === 'dark' || pref === 'light') return pref;
    return (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
  }
  function applyTheme(pref) {
    const clean = ['system', 'light', 'dark'].includes(pref) ? pref : 'system';
    const resolved = resolveTheme(clean);
    document.documentElement.dataset.themePref = clean;
    document.documentElement.dataset.theme = resolved;
    try { localStorage.setItem('ai_orch_theme', clean); } catch (_) {}
    if (themeBtn) themeBtn.textContent = resolved === 'dark' ? '☀️ Sáng' : '🌙 Tối';
    const mgr = $('a[href*="127.0.0.1:8060"]');
    if (mgr) {
      try { const u = new URL(mgr.href); u.searchParams.set('theme', clean); mgr.href = u.toString(); } catch (_) {}
    }
  }
  let qsTheme = '';
  try { qsTheme = new URLSearchParams(window.location.search).get('theme') || ''; } catch (_) {}
  applyTheme(['system', 'light', 'dark'].includes(qsTheme) ? qsTheme : (localStorage.getItem('ai_orch_theme') || 'system'));
  themeBtn?.addEventListener('click', () => {
    applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  });

  /* ---------- Initial Boot from Hash ---------- */
  buildNav();
  function bootFromHash() {
    const raw = (location.hash || '').replace(/^#/, '');
    if (raw) {
      const [m, s] = raw.split('/');
      if (modMeta.some((x) => x.id === m)) {
        navigateTo(m, s || '', false);
        return;
      }
    }
    navigateTo(modMeta[0]?.id || 'getting-started', '', false);
  }
  window.addEventListener('hashchange', bootFromHash);
  bootFromHash();
})();
