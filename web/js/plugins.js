/**
 * Flow: User Git HTTPS URL / Project toggle -> /api/plugins/* -> Installed Capability Plugins UI & New Project Picker
 * Public: installedPlugins, refreshPlugins, renderNewProjectPluginsPicker
 * Depends: state.js (api, $, $$, esc, toast, snapshot, activeProjectId)
 * LoadedBy: web/index.html
 */

let installedPlugins = [];

function renderNewProjectPluginsPicker() {
  const wrap = $('#newProjPluginsWrap');
  const field = $('#newProjPluginsField');
  if (!wrap || !field) return;
  if (!installedPlugins.length) {
    field.hidden = true;
    wrap.innerHTML = '';
    return;
  }
  field.hidden = false;
  const selStack = ($('#newProjRuntimeStack')?.value || 'python-fastapi').toLowerCase();
  wrap.innerHTML = installedPlugins.map((p) => {
    const match = p.stack === selStack || p.stack === 'general';
    return `
      <label style="display:flex;align-items:flex-start;gap:10px;padding:9px 11px;border:1px solid var(--border);border-radius:8px;background:${match ? 'var(--surface-subtle)' : 'var(--canvas)'};opacity:${match ? '1' : '0.68'};cursor:pointer;font-size:12px;width:100%;box-sizing:border-box">
        <input type="checkbox" data-new-proj-plugin="${esc(p.id)}" style="margin-top:2px;width:16px;height:16px;flex:0 0 auto" />
        <div style="flex:1;min-width:0">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
            <strong>${esc(p.name)}</strong>
            <span class="tag ${match ? 'ok' : ''}" style="font-size:10.5px">${esc(p.stack)}</span>
            <code style="font-size:10.5px">${esc(p.commit_short || '')}</code>
          </div>
          <div class="muted" style="font-size:11px;margin-top:2px">${esc(p.description || '')}</div>
        </div>
      </label>`;
  }).join('');
}

function renderPluginsRegistry() {
  const listEl = $('#pluginsList');
  const countEl = $('#pluginCount');
  if (countEl) countEl.textContent = String(installedPlugins.length);
  if (!listEl) return;

  const activeProj = snapshot?.project || null;
  const activeEnabled = new Set((activeProj?.policy_json?.enabled_plugins) || []);

  if (!installedPlugins.length) {
    listEl.innerHTML = '<div class="muted" style="padding:10px 0;font-size:12.5px">Chưa cài plugin nào. Hãy dán link Git HTTPS (VD: <code>https://github.com/hung146164/flutter_monetization_kit</code>) vào ô bên trên rồi bấm <b>Cài &amp; Pre-warm</b>.</div>';
    return;
  }

  listEl.innerHTML = installedPlugins.map((p) => {
    const pw = p.prewarm || {};
    const pwCls = pw.status === 'ok' ? 'ok' : (pw.status === 'warn' ? 'warn' : '');
    const pwLabel = pw.status === 'ok' ? 'Cache OK' : (pw.status === 'warn' ? 'Cache Warn' : 'Ready');
    const isOnCurProj = activeProj && activeEnabled.has(p.id);
    return `
      <div class="conn-row" style="align-items:flex-start">
        <div class="conn-copy" style="flex:1">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
            <strong>🧩 ${esc(p.name)}</strong>
            <span class="tag" style="font-size:11px">${esc(p.stack)}</span>
            <span class="tag ${pwCls}" style="font-size:11px" title="${esc(pw.detail || '')}">${esc(pwLabel)}</span>
            <code style="font-size:11px">${esc(p.branch || 'main')}@${esc(p.commit_short || '')}</code>
          </div>
          <small style="display:block;margin-top:3px">${esc(p.description || '')}</small>
          <small style="display:block;margin-top:2px;font-family:var(--font-mono);font-size:11px">
            Vendor: <code>${esc(p.vendor_subdir || `packages/${p.id}`)}</code>
            ${p.setup_command ? ` · CLI: <code>${esc(p.setup_command)}</code>` : ''}
          </small>
          ${p.guide_markdown ? `
            <details style="margin-top:6px">
              <summary style="cursor:pointer;font-size:11.5px;color:var(--accent)">📖 Xem hướng dẫn tích hợp (${esc(p.guide_file || 'guide')})</summary>
              <pre class="code-view" style="max-height:220px;margin-top:6px;font-size:11px">${esc(p.guide_markdown)}</pre>
            </details>` : ''}
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">
          ${activeProj ? `
            <button class="btn sm ${isOnCurProj ? 'primary' : ''}" type="button" data-toggle-proj-plugin="${esc(p.id)}">
              ${isOnCurProj ? '✓ Đang bật ở dự án này' : '＋ Bật cho dự án đang mở'}
            </button>` : ''}
          <button class="btn sm" type="button" data-update-plugin="${esc(p.id)}">↻ Cập nhật</button>
          <button class="btn sm ghost-danger" type="button" data-remove-plugin="${esc(p.id)}">Gỡ</button>
        </div>
      </div>`;
  }).join('');

  $$('[data-update-plugin]').forEach((b) => {
    b.onclick = async () => {
      const pid = b.dataset.updatePlugin;
      b.disabled = true;
      b.textContent = 'Đang cập nhật…';
      try {
        const res = await api(`plugins/${encodeURIComponent(pid)}/update`, { method: 'POST' });
        await refreshPlugins();
        toast(`Đã cập nhật ${pid} lên ${res.plugin?.commit_short || 'HEAD'}`);
      } catch (err) {
        toast(err.message);
      } finally {
        b.disabled = false;
      }
    };
  });

  $$('[data-remove-plugin]').forEach((b) => {
    b.onclick = async () => {
      const pid = b.dataset.removePlugin;
      if (!window.confirm(`Gỡ plugin "${pid}" khỏi Kho Plugin Công ty?`)) return;
      try {
        await api(`plugins/${encodeURIComponent(pid)}`, { method: 'DELETE' });
        await refreshPlugins();
        toast(`Đã gỡ plugin ${pid}`);
      } catch (err) { toast(err.message); }
    };
  });

  $$('[data-toggle-proj-plugin]').forEach((b) => {
    b.onclick = async () => {
      if (!snapshot?.project) return;
      const pid = b.dataset.toggleProjPlugin;
      const cur = new Set((snapshot.project.policy_json?.enabled_plugins) || []);
      if (cur.has(pid)) cur.delete(pid);
      else cur.add(pid);
      b.disabled = true;
      try {
        await api(`projects/${snapshot.project.id}/plugins`, {
          method: 'POST',
          body: JSON.stringify({ plugin_ids: [...cur] }),
        });
        await loadProjectSnapshot(snapshot.project.id, false);
        renderPluginsRegistry();
        toast(cur.has(pid) ? `Đã bật & vendor "${pid}" vào dự án ${snapshot.project.name}!` : `Đã tắt plugin "${pid}" trên dự án ${snapshot.project.name}`);
      } catch (err) {
        toast(err.message);
      } finally {
        b.disabled = false;
      }
    };
  });
}

async function refreshPlugins() {
  try {
    const res = await api('plugins');
    installedPlugins = Array.isArray(res.plugins) ? res.plugins : [];
  } catch {
    installedPlugins = [];
  }
  renderPluginsRegistry();
  renderNewProjectPluginsPicker();
}

$('#pluginInstallForm')?.addEventListener('submit', async (e) => {
  e.preventDefault();
  const urlInput = $('#pluginGitUrl');
  const brInput = $('#pluginGitBranch');
  const errEl = $('#pluginInstallError');
  const btn = $('#pluginInstallBtn');
  if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
  if (btn) { btn.disabled = true; btn.textContent = 'Đang clone & pre-warm…'; }
  try {
    const res = await api('plugins/install', {
      method: 'POST',
      body: JSON.stringify({
        repo_url: (urlInput?.value || '').trim(),
        branch: (brInput?.value || '').trim(),
      }),
    });
    if (urlInput) urlInput.value = '';
    if (brInput) brInput.value = '';
    await refreshPlugins();
    toast(`🧩 Đã cài plugin "${res.plugin?.name}" (${res.plugin?.commit_short}) thành công!`);
  } catch (err) {
    if (errEl) { errEl.textContent = err.message; errEl.style.display = 'block'; }
    else toast(err.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '＋ Cài & Pre-warm'; }
  }
});

$('#newProjRuntimeStack')?.addEventListener('change', () => renderNewProjectPluginsPicker());
refreshPlugins();
