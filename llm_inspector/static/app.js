'use strict';

// app.js — Entry point. Owns all top-level state and wires the modules together.
//
// Load order in index.html (all plain globals, no ES module syntax):
//   api.js → json-tree.js → diff.js → replay.js → trace-list.js → app.js

// ── State ───────────────────────────────────────────────────────────────────
let _traces = [];
let _filteredTraces = [];
let _selectedId = null;
let _selectedTrace = null;
let _lastReplayedTrace = null;
let _activeTab = 'REQUEST';

let _availableProviders = new Map();  // provider → count
let _availableModels = new Map();     // model → count
let _availableTags = new Map();       // tag → count (FEATURE 6)

let _childrenMap = new Map();         // parent_id → child traces[] (FEATURE A)
let _availableEnvProviders = [];      // from /api/providers/available

let _currentNavTab = 'Traces';        // 'Traces' | 'Library'
let _currentSort = 'time';            // 'time' | 'latency' | 'status'
let _viewMode = 'flat';               // 'flat' | 'tree'
const _markedFilters = { pinned: false, tagged: false, hasVersions: false };
let _selectedPromptName = null;
let _selectedVersionText = null;
let _selectedDatasetName = null;
let _activeBaselineRunId = null;
let _costPeriod = 'week';

const _filters = {
  status: { ok: true, fail: true },
  failureTypes: new Set(),  // FEATURE 3
  providers: new Set(),
  models: new Set(),
  tags: new Set(),           // FEATURE 6
  pinnedOnly: false,         // FEATURE 5
  timeRange: 'All-time',
  customDate: '',            // FEATURE 4
  search: '',
  rating: null
};

// ── DOM Refs ─────────────────────────────────────────────────────────────────
const els = {
  btnToggleSidebar: document.getElementById('btn-toggle-sidebar'),
  btnViewToggle: document.getElementById('btn-view-toggle'),
  filterSidebar: document.getElementById('filter-sidebar'),
  searchInput: document.getElementById('search-input'),
  resetFilters: document.getElementById('reset-filters'),
  tracesFilters: document.getElementById('traces-filters'),
  markedFilters: document.getElementById('marked-filters'),

  filterStatus: document.getElementById('filter-status'),
  filterProvider: document.getElementById('filter-provider'),
  filterModel: document.getElementById('filter-model'),
  filterTime: document.getElementById('filter-time'),
  filterTags: document.getElementById('filter-tags'),
  filterPinnedOnly: document.getElementById('filter-pinned-only'),
  filterCustomDate: document.getElementById('filter-custom-date'),
  filterAnnotationRating: document.getElementById('filter-annotation-rating'),

  markedFilterPinned: document.getElementById('marked-filter-pinned'),
  markedFilterTagged: document.getElementById('marked-filter-tagged'),
  markedFilterVersions: document.getElementById('marked-filter-versions'),

  listCount: document.getElementById('list-count'),
  listContainer: document.getElementById('list-container'),

  detailEmpty: document.getElementById('detail-empty'),
  detailWrap: document.getElementById('detail-content-wrap'),
  detailBadge: document.getElementById('detail-badge'),
  detailModel: document.getElementById('detail-model'),
  detailProvider: document.getElementById('detail-provider'),
  detailStats: document.getElementById('detail-stats'),
  errorStrip: document.getElementById('detail-error-strip'),
  errorMsg: document.getElementById('detail-error-msg'),

  detailTabs: document.getElementById('detail-tabs'),
  tabContent: document.getElementById('detail-tab-content'),

  btnCopyCurl: document.getElementById('btn-copy-curl'),
  btnCopyJson: document.getElementById('btn-copy-json'),
  btnActionReplay: document.getElementById('btn-action-replay'),
  btnExportTrace: document.getElementById('btn-export-trace'),
  btnPinTrace: document.getElementById('btn-pin-trace'),
  addTagInput: document.getElementById('add-tag-input'),
  detailTagsList: document.getElementById('detail-tags-list'),
};

// ── Initialization ────────────────────────────────────────────────────────────
async function init() {
  initSidebarToggle();   // trace-list.js
  attachStaticListeners();
  initPromptsTabEvents();
  initDatasetsTabEvents();
  const providers = await apiFetchAvailableProviders();  // api.js
  _availableEnvProviders = providers;
  await fetchData();
  fetchCostStats();
  refreshAlertsBell();
}

async function fetchCostStats() {
  try {
    const stats = await apiFetchCostStats();  // api.js
    document.getElementById('nav-cost-today').textContent = '$' + stats.today.toFixed(4);
    document.getElementById('nav-cost-today').title = `Week: $${stats.week.toFixed(4)} | All-Time: $${stats.all.toFixed(4)}`;
  } catch (err) { console.error('Cost stats error:', err); }
}

// ── Event Wiring ─────────────────────────────────────────────────────────────
function attachStaticListeners() {
  els.searchInput.addEventListener('input', debounce(async (e) => {
    _filters.search = e.target.value.trim();
    await fetchData();
  }, 300));

  els.resetFilters.addEventListener('click', () => {
    _filters.status.ok = true;
    _filters.status.fail = true;
    _filters.failureTypes.clear();
    _filters.providers = new Set(_availableProviders.keys());
    _filters.models = new Set(_availableModels.keys());
    _filters.tags.clear();
    _filters.pinnedOnly = false;
    els.filterPinnedOnly.checked = false;
    _filters.timeRange = 'All-time';
    _filters.customDate = '';
    if (els.filterCustomDate) els.filterCustomDate.value = '';
    _filters.rating = null;
    if (els.filterAnnotationRating) els.filterAnnotationRating.value = 'all';
    els.searchInput.value = '';
    _filters.search = '';
    renderSidebar();   // trace-list.js
    applyFilters();
  });

  if (els.filterAnnotationRating) {
    els.filterAnnotationRating.addEventListener('change', async (e) => {
      const val = e.target.value;
      if (val === 'thumbs_up') {
        _filters.rating = 1;
      } else if (val === 'thumbs_down') {
        _filters.rating = -1;
      } else {
        _filters.rating = null;
      }
      await fetchData();
    });
  }

  els.filterPinnedOnly.addEventListener('change', (e) => {
    _filters.pinnedOnly = e.target.checked;
    applyFilters();
  });

  els.filterTime.addEventListener('click', (e) => {
    const btn = e.target.closest('.time-pill');
    if (!btn) return;
    _filters.timeRange = btn.dataset.val;
    _filters.customDate = '';
    if (els.filterCustomDate) els.filterCustomDate.value = '';
    renderSidebar();
    applyFilters();
  });

  if (els.filterCustomDate) {
    els.filterCustomDate.addEventListener('change', (e) => {
      _filters.customDate = e.target.value;
      if (_filters.customDate) {
        _filters.timeRange = '';
        renderSidebar();
      }
      applyFilters();
    });
  }

  els.detailTabs.addEventListener('click', (e) => {
    const btn = e.target.closest('.detail-tab');
    if (!btn) return;
    _activeTab = btn.dataset.tab;
    Array.from(els.detailTabs.children).forEach(c => c.classList.remove('active'));
    btn.classList.add('active');
    renderTabContent();
  });

  document.getElementById('nav-links').addEventListener('click', (e) => {
    const btn = e.target.closest('.nav-link');
    if (!btn) return;
    const tabName = btn.dataset.tab;
    // We handle Traces, Library, Settings, Prompts, Datasets
    if (tabName !== 'Traces' && tabName !== 'Library' && tabName !== 'Settings' && tabName !== 'Prompts' && tabName !== 'Datasets') return;

    Array.from(document.getElementById('nav-links').children).forEach(c => c.classList.remove('active'));
    btn.classList.add('active');
    _currentNavTab = tabName;

    const sidebar = document.getElementById('filter-sidebar');
    const traceList = document.getElementById('trace-list');
    const detailPanel = document.getElementById('detail-panel');
    const settingsPanel = document.getElementById('settings-panel');
    const promptsPanel = document.getElementById('prompts-panel');
    const datasetsPanel = document.getElementById('datasets-panel');

    if (tabName === 'Settings') {
      sidebar.style.display = 'none';
      traceList.style.display = 'none';
      detailPanel.style.display = 'none';
      settingsPanel.style.display = 'flex';
      promptsPanel.style.display = 'none';
      datasetsPanel.style.display = 'none';
      
      const activeSubtab = document.querySelector('.settings-tab.active');
      const activeName = activeSubtab ? activeSubtab.dataset.tab : 'Pricing';
      if (activeName === 'Pricing') renderSettingsTab();
      else if (activeName === 'Budgets') renderBudgetsTab();
      else if (activeName === 'Cost') renderCostTab();
      else if (activeName === 'Retention') renderRetentionTab();
      return;
    } else if (tabName === 'Prompts') {
      sidebar.style.display = 'none';
      traceList.style.display = 'none';
      detailPanel.style.display = 'none';
      settingsPanel.style.display = 'none';
      promptsPanel.style.display = 'flex';
      datasetsPanel.style.display = 'none';
      renderPromptsTab();
      return;
    } else if (tabName === 'Datasets') {
      sidebar.style.display = 'none';
      traceList.style.display = 'none';
      detailPanel.style.display = 'none';
      settingsPanel.style.display = 'none';
      promptsPanel.style.display = 'none';
      datasetsPanel.style.display = 'flex';
      renderDatasetsTab();
      return;
    } else {
      sidebar.style.display = 'flex';
      traceList.style.display = 'flex';
      detailPanel.style.display = 'flex';
      settingsPanel.style.display = 'none';
      promptsPanel.style.display = 'none';
      datasetsPanel.style.display = 'none';
    }

    if (tabName === 'Library') {
      els.tracesFilters.style.display = 'none';
      els.markedFilters.style.display = 'block';
    } else {
      els.tracesFilters.style.display = 'block';
      els.markedFilters.style.display = 'none';
    }
    applyFilters();
  });

  // FEATURE B: Library Filters
  els.markedFilterPinned.addEventListener('change', e => { _markedFilters.pinned = e.target.checked; applyFilters(); });
  els.markedFilterTagged.addEventListener('change', e => { _markedFilters.tagged = e.target.checked; applyFilters(); });
  els.markedFilterVersions.addEventListener('change', e => { _markedFilters.hasVersions = e.target.checked; applyFilters(); });

  // STALE BANNER DISMISS
  document.getElementById('btn-stale-dismiss').addEventListener('click', () => {
    document.getElementById('stale-pricing-banner').style.display = 'none';
  });
  document.getElementById('btn-stale-review').addEventListener('click', () => {
    const settingsBtn = Array.from(document.getElementById('nav-links').children).find(c => c.dataset.tab === 'Settings');
    if (settingsBtn) {
      settingsBtn.click();
      setTimeout(() => {
        const pricingTab = document.querySelector('.settings-tab[data-tab="Pricing"]');
        if (pricingTab) pricingTab.click();
      }, 50);
    }
  });

  // BUDGET WARNING BANNER DISMISS
  document.getElementById('btn-budget-dismiss').addEventListener('click', () => {
    document.getElementById('budget-warning-banner').style.display = 'none';
  });
  document.getElementById('btn-budget-review').addEventListener('click', () => {
    const settingsBtn = Array.from(document.getElementById('nav-links').children).find(c => c.dataset.tab === 'Settings');
    if (settingsBtn) {
      settingsBtn.click();
      setTimeout(() => {
        const budgetsTab = document.querySelector('.settings-tab[data-tab="Budgets"]');
        if (budgetsTab) budgetsTab.click();
      }, 50);
    }
  });

  // Alerts Bell Dropdown Toggle Event Listeners
  const bellBtn = document.getElementById('btn-alerts-bell');
  const bellDropdown = document.getElementById('alerts-bell-dropdown');
  
  if (bellBtn && bellDropdown) {
    bellBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      const open = bellDropdown.style.display === 'flex';
      bellDropdown.style.display = open ? 'none' : 'flex';
      if (!open) {
        refreshAlertsBell();
      }
    });
    
    document.addEventListener('click', (e) => {
      if (!e.target.closest('#alerts-center-wrapper')) {
        bellDropdown.style.display = 'none';
      }
    });
  }

  // Settings Sub-tab Event Listeners
  const settingsTabs = document.querySelectorAll('.settings-tab');
  settingsTabs.forEach(tab => {
    tab.addEventListener('click', () => {
      settingsTabs.forEach(t => {
        t.classList.remove('active');
        t.style.color = 'var(--text-light)';
        t.style.fontWeight = '500';
      });
      tab.classList.add('active');
      tab.style.color = 'var(--text-main)';
      tab.style.fontWeight = '600';

      const subTab = tab.dataset.tab;
      if (subTab === 'Pricing') {
        renderSettingsTab();
      } else if (subTab === 'Budgets') {
        renderBudgetsTab();
      } else if (subTab === 'Cost') {
        renderCostTab();
      } else if (subTab === 'Retention') {
        renderRetentionTab();
      }
    });
  });

  els.btnActionReplay.addEventListener('click', () => {
    const tabBtn = Array.from(els.detailTabs.children).find(b => b.dataset.tab === 'REPLAY');
    if (tabBtn) tabBtn.click();
  });

  els.btnCopyCurl.addEventListener('click', handleCopyCurl);
  els.btnCopyJson.addEventListener('click', handleCopyJson);

  // FEATURE 4: Export trace
  els.btnExportTrace.addEventListener('click', () => {
    if (!_selectedTrace) return;
    const blob = new Blob([JSON.stringify(_selectedTrace, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `trace_${_selectedTrace.id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  });

  // FEATURE 5: Pin trace
  els.btnPinTrace.addEventListener('click', async () => {
    if (!_selectedTrace) return;
    const t = _selectedTrace;
    const isPinnedNow = t.pinned === 1;
    t.pinned = isPinnedNow ? 0 : 1;

    const listRow = document.querySelector(`.trace-row[data-id="${t.id}"] .pin-icon-list`);
    if (listRow) listRow.style.fill = t.pinned ? 'currentColor' : 'none';
    const hdrIcon = document.getElementById('pin-icon-header');
    if (hdrIcon) hdrIcon.style.fill = t.pinned ? 'currentColor' : 'none';

    const cached = _traces.find(x => x.id === t.id);
    if (cached) cached.pinned = t.pinned;

    try {
      await apiPinTrace(t.id);  // api.js
    } catch (e) {
      console.error(e);
      t.pinned = isPinnedNow ? 1 : 0;
    }
  });

  // FEATURE 6: Add Tag
  els.addTagInput.addEventListener('keydown', async (e) => {
    if (e.key === 'Enter' && e.target.value.trim()) {
      if (!_selectedTrace) return;
      const newTag = e.target.value.trim();
      const currentTagsStr = _selectedTrace.tags || "";
      let tagsArr = currentTagsStr ? currentTagsStr.split(',').map(x => x.trim()) : [];
      if (!tagsArr.includes(newTag)) {
        tagsArr.push(newTag);
        const newTagsStr = tagsArr.join(',');
        _selectedTrace.tags = newTagsStr;
        const cached = _traces.find(x => x.id === _selectedTrace.id);
        if (cached) cached.tags = newTagsStr;
        e.target.value = '';
        renderTags();
        try {
          await apiSaveTags(_selectedTrace.id, newTagsStr);  // api.js
          fetchData();
        } catch (err) { console.error(err); }
      }
    }
  });

  const btnSort = document.querySelector('.list-sort');
  if (btnSort) {
    btnSort.addEventListener('click', () => {
      if (_currentSort === 'time') _currentSort = 'latency';
      else if (_currentSort === 'latency') _currentSort = 'status';
      else _currentSort = 'time';
      
      const lbl = _currentSort.charAt(0).toUpperCase() + _currentSort.slice(1);
      btnSort.querySelector('span').textContent = `Sort: ${lbl}`;
      applyFilters();
    });
  }

  const btnAnnoUp = document.getElementById('btn-anno-up');
  const btnAnnoDown = document.getElementById('btn-anno-down');
  const btnSaveAnnoNote = document.getElementById('btn-save-anno-note');
  const inputAnnoNote = document.getElementById('input-anno-note');

  if (btnAnnoUp && btnAnnoDown && btnSaveAnnoNote && inputAnnoNote) {
    btnAnnoUp.addEventListener('click', async () => {
      if (!_selectedTrace) return;
      const t = _selectedTrace;
      const alreadyUp = t.annotation && t.annotation.rating === 1;

      try {
        if (alreadyUp) {
          // Delete
          const res = await fetch(`/api/traces/${encodeURIComponent(t.id)}/annotation`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' }
          });
          if (!res.ok) throw new Error(await res.text());
          t.annotation = null;
        } else {
          // Annotate
          const currentNote = inputAnnoNote.value || null;
          const res = await fetch(`/api/traces/${encodeURIComponent(t.id)}/annotate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ rating: 1, note: currentNote })
          });
          if (!res.ok) throw new Error(await res.text());
          const data = await res.json();
          t.annotation = { rating: 1, note: data.note };
        }
        renderAnnotationState();
        if (_filters.rating !== null) {
          await fetchData();
        }
      } catch (err) {
        alert('Error annotating trace: ' + err.message);
      }
    });

    btnAnnoDown.addEventListener('click', async () => {
      if (!_selectedTrace) return;
      const t = _selectedTrace;
      const alreadyDown = t.annotation && t.annotation.rating === -1;

      try {
        if (alreadyDown) {
          // Delete
          const res = await fetch(`/api/traces/${encodeURIComponent(t.id)}/annotation`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' }
          });
          if (!res.ok) throw new Error(await res.text());
          t.annotation = null;
        } else {
          // Annotate
          const currentNote = inputAnnoNote.value || null;
          const res = await fetch(`/api/traces/${encodeURIComponent(t.id)}/annotate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ rating: -1, note: currentNote })
          });
          if (!res.ok) throw new Error(await res.text());
          const data = await res.json();
          t.annotation = { rating: -1, note: data.note };
        }
        renderAnnotationState();
        if (_filters.rating !== null) {
          await fetchData();
        }
      } catch (err) {
        alert('Error annotating trace: ' + err.message);
      }
    });

    btnSaveAnnoNote.addEventListener('click', async () => {
      if (!_selectedTrace || !_selectedTrace.annotation) return;
      const t = _selectedTrace;
      const currentRating = t.annotation.rating;
      const newNote = inputAnnoNote.value;

      try {
        const res = await fetch(`/api/traces/${encodeURIComponent(t.id)}/annotate`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ rating: currentRating, note: newNote })
        });
        if (!res.ok) throw new Error(await res.text());
        const data = await res.json();
        t.annotation.note = data.note;
        
        btnSaveAnnoNote.textContent = 'Saved!';
        setTimeout(() => { btnSaveAnnoNote.textContent = 'Save Note'; }, 1000);
      } catch (err) {
        alert('Error saving note: ' + err.message);
      }
    });
  }
}

async function checkStalePricing() {
  try {
    const res = await fetch('/api/pricing/stale');
    if (res.ok) {
      const staleModels = await res.json();
      if (staleModels.length > 0) {
        document.getElementById('stale-pricing-text').textContent = `Pricing for ${staleModels.length} model(s) hasn't been verified in over a week.`;
        document.getElementById('stale-pricing-banner').style.display = 'flex';
      } else {
        document.getElementById('stale-pricing-banner').style.display = 'none';
      }
    }
  } catch (e) {
    console.error("Failed to check stale pricing:", e);
  }
}

async function renderSettingsTab() {
  const container = document.getElementById('settings-content');
  container.innerHTML = '<div style="color:var(--text-light); font-size:13px;">Loading pricing data...</div>';
  
  try {
    const res = await fetch('/api/pricing');
    const data = await res.json();
    
    let html = `
      <table style="width: 100%; border-collapse: collapse; text-align: left; font-size: 13px;">
        <thead>
          <tr style="border-bottom: 1px solid var(--border-color); color: var(--text-medium);">
            <th style="padding: 12px 8px;">Model</th>
            <th style="padding: 12px 8px;">Provider</th>
            <th style="padding: 12px 8px;">Prompt $/1k</th>
            <th style="padding: 12px 8px;">Completion $/1k</th>
            <th style="padding: 12px 8px;">Last Verified</th>
            <th style="padding: 12px 8px; width: 120px;">Action</th>
          </tr>
        </thead>
        <tbody>
    `;
    
    data.forEach(row => {
      const promptId = `price-prompt-${row.model.replace(/[^a-zA-Z0-9_-]/g, '')}`;
      const compId = `price-comp-${row.model.replace(/[^a-zA-Z0-9_-]/g, '')}`;
      const btnId = `btn-edit-${row.model.replace(/[^a-zA-Z0-9_-]/g, '')}`;
      const staleColor = row.days_since_verified > 7 ? 'color: var(--accent-orange); font-weight:600;' : 'color: var(--text-light);';
      
      html += `
        <tr style="border-bottom: 1px solid var(--border-color); color: var(--text-main);">
          <td style="padding: 12px 8px; font-weight: 600;">${esc(row.model)}</td>
          <td style="padding: 12px 8px;">${esc(row.provider)}</td>
          <td style="padding: 12px 8px;" id="${promptId}-cell">
            <span class="price-val">${row.prompt_price_per_1k}</span>
            <input type="number" step="0.000001" class="price-input" style="display:none; width:80px; padding:4px; border:1px solid var(--border-color); border-radius:4px; background:var(--bg-tertiary); color:var(--text-main);" value="${row.prompt_price_per_1k}">
          </td>
          <td style="padding: 12px 8px;" id="${compId}-cell">
            <span class="price-val">${row.completion_price_per_1k}</span>
            <input type="number" step="0.000001" class="price-input" style="display:none; width:80px; padding:4px; border:1px solid var(--border-color); border-radius:4px; background:var(--bg-tertiary); color:var(--text-main);" value="${row.completion_price_per_1k}">
          </td>
          <td style="padding: 12px 8px;">
            <div>${row.last_verified ? new Date(row.last_verified).toLocaleDateString() : 'Never'}</div>
            <div style="font-size:11px; ${staleColor}">${row.days_since_verified} days ago</div>
          </td>
          <td style="padding: 12px 8px;">
            <button class="btn-secondary" id="${btnId}" data-model="${esc(row.model)}" style="padding:4px 12px; height:auto; min-height:28px;">Edit</button>
          </td>
        </tr>
      `;
    });
    
    html += `</tbody></table>`;
    container.innerHTML = html;
    
    // Attach event listeners for Edit buttons
    data.forEach(row => {
      const safeModel = row.model.replace(/[^a-zA-Z0-9_-]/g, '');
      const btn = document.getElementById(`btn-edit-${safeModel}`);
      const promptCell = document.getElementById(`price-prompt-${safeModel}-cell`);
      const compCell = document.getElementById(`price-comp-${safeModel}-cell`);
      
      if (!btn) return;
      
      let isEditing = false;
      btn.addEventListener('click', async () => {
        if (!isEditing) {
          // Switch to edit mode
          isEditing = true;
          promptCell.querySelector('.price-val').style.display = 'none';
          promptCell.querySelector('.price-input').style.display = 'block';
          compCell.querySelector('.price-val').style.display = 'none';
          compCell.querySelector('.price-input').style.display = 'block';
          btn.textContent = 'Save';
          btn.classList.remove('btn-secondary');
          btn.classList.add('btn-primary');
        } else {
          // Save
          btn.disabled = true;
          btn.textContent = 'Saving...';
          const newPrompt = parseFloat(promptCell.querySelector('.price-input').value);
          const newComp = parseFloat(compCell.querySelector('.price-input').value);
          
          try {
            const req = await fetch(`/api/pricing/${row.model}`, {
              method: 'POST',
              headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({
                prompt_price_per_1k: newPrompt,
                completion_price_per_1k: newComp
              })
            });
            if (req.ok) {
              await renderSettingsTab();
              await checkStalePricing(); // re-check banner
            } else {
              alert('Failed to update pricing');
              btn.disabled = false;
              btn.textContent = 'Save';
            }
          } catch (e) {
            console.error(e);
            alert('Error updating pricing');
            btn.disabled = false;
            btn.textContent = 'Save';
          }
        }
      });
    });
    
  } catch (err) {
    container.innerHTML = `<div style="color:var(--accent-red); font-size:13px;">Error loading pricing: ${esc(err.message)}</div>`;
  }
}

// ── Tags ─────────────────────────────────────────────────────────────────────
function renderTags() {
  if (!_selectedTrace) return;
  els.detailTagsList.innerHTML = '';
  const tagsStr = _selectedTrace.tags;
  if (!tagsStr) return;
  tagsStr.split(',').map(x => x.trim()).filter(x => x).forEach(t => {
    const chip = document.createElement('span');
    chip.textContent = t;
    chip.style.cssText = 'background:var(--bg-tertiary); color:var(--text-medium); font-size:10px; padding:2px 6px; border-radius:4px; border:1px solid var(--border-color);';
    els.detailTagsList.appendChild(chip);
  });
}

// ── Data Fetching & Filtering ─────────────────────────────────────────────────
async function fetchData() {
  if (document.getElementById('stale-pricing-banner').style.display === 'none' && !document.getElementById('stale-pricing-banner').dataset.checked) {
    document.getElementById('stale-pricing-banner').dataset.checked = "true";
    checkStalePricing();
  }
  
  if (document.getElementById('budget-warning-banner').style.display === 'none' && !document.getElementById('budget-warning-banner').dataset.checked) {
    document.getElementById('budget-warning-banner').dataset.checked = "true";
    checkBudgetWarnings();
  }
  
  els.listContainer.innerHTML = '<div style="padding:16px; color:var(--text-light); text-align:center; font-size:13px;">Loading traces...</div>';

  try {
    _traces = await apiFetchTraces(_filters.search, _filters.rating);  // api.js

    const provs = new Map();
    const mods = new Map();
    const tagsMap = new Map();
    const failuresMap = new Map();

    _childrenMap.clear();

    _traces.forEach(t => {
      provs.set(t.provider, (provs.get(t.provider) || 0) + 1);
      mods.set(t.model, (mods.get(t.model) || 0) + 1);
      if (t.tags) {
        t.tags.split(',').forEach(tag => {
          const tr = tag.trim();
          if (tr) tagsMap.set(tr, (tagsMap.get(tr) || 0) + 1);
        });
      }
      if (t.status === 'error' && t.failure_type) {
        failuresMap.set(t.failure_type, (failuresMap.get(t.failure_type) || 0) + 1);
      }
      // FEATURE A: Populate _childrenMap
      if (t.parent_trace_id) {
        if (!_childrenMap.has(t.parent_trace_id)) _childrenMap.set(t.parent_trace_id, []);
        _childrenMap.get(t.parent_trace_id).push(t);
      }
    });

    if (_availableProviders.size === 0) {
      _filters.providers = new Set(provs.keys());
      _filters.models = new Set(mods.keys());
    }

    _availableProviders = provs;
    _availableModels = mods;
    _availableTags = tagsMap;
    window._currentFailuresMap = failuresMap;

    renderSidebar();  // trace-list.js
    applyFilters();
    refreshAlertsBell();
  } catch (err) {
    els.listContainer.innerHTML = `<div class="empty-msg" style="padding:20px; color:var(--accent-red)">Error loading traces: ${esc(err.message)}</div>`;
  }
}

function applyFilters() {
  const now = Date.now();
  let maxAgeMs = Infinity;
  if (_filters.timeRange === 'Last 15m') maxAgeMs = 15 * 60 * 1000;
  if (_filters.timeRange === 'Last 1h') maxAgeMs = 60 * 60 * 1000;
  if (_filters.timeRange === 'Last 6h') maxAgeMs = 6 * 60 * 60 * 1000;
  if (_filters.timeRange === '1 day') maxAgeMs = 24 * 60 * 60 * 1000;

  const customDateStr = _filters.customDate;
  let customStart = 0, customEnd = Infinity;
  if (customDateStr) {
    const d = new Date(customDateStr + 'T00:00:00');
    customStart = d.getTime();
    customEnd = customStart + 24 * 60 * 60 * 1000;
  }

  _filteredTraces = _traces.filter(t => {
    if (_currentNavTab === 'Library') {
      let passPinned = _markedFilters.pinned ? (t.pinned === 1) : false;
      let passTagged = _markedFilters.tagged ? (!!t.tags) : false;
      let passVersions = _markedFilters.hasVersions ? (!!t.parent_trace_id || _childrenMap.has(t.id)) : false;

      if (!_markedFilters.pinned && !_markedFilters.tagged && !_markedFilters.hasVersions) {
        return (t.pinned === 1) || (!!t.tags) || (!!t.parent_trace_id || _childrenMap.has(t.id));
      }
      if (_markedFilters.pinned && !passPinned) return false;
      if (_markedFilters.tagged && !passTagged) return false;
      if (_markedFilters.hasVersions && !passVersions) return false;
      return true;
    } else {
      // Traces tab: only root traces (or orphans) in flat mode; include children in tree mode
      if (_viewMode !== 'tree') {
        const isRootOrOrphan = !t.parent_trace_id || !_traces.find(x => x.id === t.parent_trace_id);
        if (!isRootOrOrphan) return false;
      }

      const isOk = t.status === 'succeeded' || t.status === 'ok';
      if (isOk && !_filters.status.ok) return false;
      if (!isOk) {
        if (!_filters.status.fail) return false;
        if (_filters.failureTypes.size > 0 && t.failure_type && !_filters.failureTypes.has(t.failure_type)) return false;
      }

      if (!_filters.providers.has(t.provider)) return false;
      if (!_filters.models.has(t.model)) return false;
      if (_filters.pinnedOnly && t.pinned !== 1) return false;

      if (_filters.tags.size > 0) {
        if (!t.tags) return false;
        const tArr = t.tags.split(',').map(x => x.trim());
        if (!tArr.some(tag => _filters.tags.has(tag))) return false;
      }

      if (t.timestamp) {
        const traceTime = new Date(t.timestamp).getTime();
        if (customDateStr) {
          if (traceTime < customStart || traceTime >= customEnd) return false;
        } else if (now - traceTime > maxAgeMs) {
          return false;
        }
      }
      return true;
    }
  });

  renderList();  // trace-list.js
}

// Global toggle callbacks (invoked by sidebar checkbox listeners in trace-list.js)
window.toggleAllStatus = (checked) => { _filters.status.ok = checked; _filters.status.fail = checked; _filters.failureTypes.clear(); applyFilters(); renderSidebar(); };
window.toggleStatus = (type, checked) => { _filters.status[type] = checked; applyFilters(); renderSidebar(); };
window.toggleFailureType = (ftype, checked) => { checked ? _filters.failureTypes.add(ftype) : _filters.failureTypes.delete(ftype); applyFilters(); };
window.toggleProvider = (p, checked) => { checked ? _filters.providers.add(p) : _filters.providers.delete(p); applyFilters(); };
window.toggleModel = (m, checked) => { checked ? _filters.models.add(m) : _filters.models.delete(m); applyFilters(); };
window.toggleTag = (t, checked) => { checked ? _filters.tags.add(t) : _filters.tags.delete(t); applyFilters(); };

// ── Trace Selection & Detail Rendering ───────────────────────────────────────
async function selectTrace(id) {
  _selectedId = id;
  _lastReplayedTrace = null;
  Array.from(els.listContainer.querySelectorAll('.trace-row')).forEach(c => c.classList.remove('active'));

  const addSelectionBtn = document.getElementById('btn-dataset-add-selection');
  if (addSelectionBtn) {
    if (id) {
      addSelectionBtn.style.display = 'inline-flex';
      addSelectionBtn.disabled = false;
    } else {
      addSelectionBtn.style.display = 'none';
    }
  }

  const node = Array.from(els.listContainer.querySelectorAll('.trace-row')).find(c => c.dataset.id === id);
  if (node) node.classList.add('active');

  _selectedTrace = _traces.find(t => t.id === id);
  els.detailEmpty.style.display = 'none';
  els.detailWrap.style.display = 'flex';
  els.tabContent.innerHTML = '<div style="color:var(--text-light);">Loading trace details...</div>';

  try {
    _selectedTrace = await apiFetchTrace(id);  // api.js
    try {
      const history = await apiFetchTraceHistory(id);  // api.js
      _selectedTrace._history = history;
    } catch (e) {}

    renderDetail();
  } catch (err) {
    els.tabContent.innerHTML = `<div class="empty-msg" style="color:var(--accent-red)">${esc(err.message)}</div>`;
  }
}

function renderDetail() {
  if (!_selectedTrace) return;
  const t = _selectedTrace;
  const isOk = t.status === 'succeeded' || t.status === 'ok';

  els.detailBadge.className = `detail-badge ${isOk ? 'ok' : 'error'}`;
  els.detailBadge.textContent = isOk ? 'Succeeded' : (t.failure_type ? `Failed: ${t.failure_type}` : 'Failed');

  let redactedBadge = document.getElementById('detail-redacted-badge');
  if (t.redacted === 1) {
    if (!redactedBadge) {
      redactedBadge = document.createElement('span');
      redactedBadge.id = 'detail-redacted-badge';
      redactedBadge.style.background = 'var(--bg-tertiary)';
      redactedBadge.style.color = 'var(--text-light)';
      redactedBadge.style.border = '1px solid var(--border-color)';
      redactedBadge.style.padding = '2px 6px';
      redactedBadge.style.borderRadius = '4px';
      redactedBadge.style.fontSize = '10px';
      redactedBadge.style.fontWeight = '600';
      redactedBadge.style.marginRight = '8px';
      redactedBadge.style.display = 'inline-block';
      redactedBadge.textContent = '🔒 Redacted';
      els.detailBadge.after(redactedBadge);
    }
    redactedBadge.style.display = 'inline-block';
  } else {
    if (redactedBadge) {
      redactedBadge.style.display = 'none';
    }
  }

  els.detailModel.textContent = t.model;
  els.detailProvider.textContent = t.provider;

  let userSpan = document.getElementById('detail-user');
  if (!userSpan) {
    userSpan = document.createElement('span');
    userSpan.id = 'detail-user';
    userSpan.className = 'detail-user';
    userSpan.style.fontSize = '11px';
    userSpan.style.marginRight = '12px';
    userSpan.style.color = 'var(--text-light)';
    els.detailProvider.after(userSpan);
  }
  if (t.user_id) {
    userSpan.textContent = `User: ${t.user_id}`;
    userSpan.style.display = 'inline-block';
  } else {
    userSpan.style.display = 'none';
  }

  const hdrIcon = document.getElementById('pin-icon-header');
  if (hdrIcon) hdrIcon.style.fill = t.pinned === 1 ? 'currentColor' : 'none';

  renderTags();

  const latStr = t.latency_ms ? (t.latency_ms >= 1000 ? (t.latency_ms / 1000).toFixed(1) + 's' : t.latency_ms + 'ms') : '—';
  const timeStr = t.timestamp ? new Date(t.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—';
  const costStr = t.cost != null ? '$' + t.cost.toFixed(4) : '—';

  els.detailStats.innerHTML = `
    <div class="stat-chip"><div class="stat-content"><span class="stat-val">${latStr}</span><span class="stat-lbl">Latency</span></div></div>
    <div class="stat-divider"></div>
    <div class="stat-chip"><div class="stat-content"><span class="stat-val">${t.prompt_tokens ?? 0}</span><span class="stat-lbl">Prompt tok.</span></div></div>
    <div class="stat-divider"></div>
    <div class="stat-chip"><div class="stat-content"><span class="stat-val">${t.completion_tokens ?? 0}</span><span class="stat-lbl">Completion tok.</span></div></div>
    <div class="stat-divider"></div>
    <div class="stat-chip"><div class="stat-content"><span class="stat-val" style="color:var(--accent-green);">${costStr}</span><span class="stat-lbl">Cost</span></div></div>
    <div class="stat-divider"></div>
    <div class="stat-chip"><div class="stat-content"><span class="stat-val">${timeStr}</span><span class="stat-lbl">Time</span></div></div>
  `;

  if (!isOk && t.error_message) {
    els.errorStrip.style.display = 'flex';
    els.errorMsg.textContent = t.error_message;
  } else {
    els.errorStrip.style.display = 'none';
  }

  const tabTimeline = document.getElementById('tab-timeline');
  if (tabTimeline) {
    if (t.root_trace_id || t.parent_trace_id || _traces.some(o => o.parent_trace_id === t.id || o.root_trace_id === t.id)) {
      tabTimeline.style.display = 'inline-block';
    } else {
      tabTimeline.style.display = 'none';
      if (_activeTab === 'TIMELINE') {
        _activeTab = 'REQUEST';
        Array.from(els.detailTabs.children).forEach(c => {
          c.classList.toggle('active', c.dataset.tab === 'REQUEST');
        });
      }
    }
  }

  renderAnnotationState();
  renderTabContent();
}

function renderAnnotationState() {
  const t = _selectedTrace;
  const btnUp = document.getElementById('btn-anno-up');
  const btnDown = document.getElementById('btn-anno-down');
  const noteContainer = document.getElementById('anno-note-container');
  const noteInput = document.getElementById('input-anno-note');
  
  if (!btnUp || !btnDown || !noteContainer || !noteInput) return;
  
  // Reset buttons
  btnUp.style.border = '1px solid var(--border-color)';
  btnUp.style.background = 'none';
  btnUp.style.color = 'var(--text-light)';
  
  btnDown.style.border = '1px solid var(--border-color)';
  btnDown.style.background = 'none';
  btnDown.style.color = 'var(--text-light)';
  
  if (t && t.annotation) {
    const rate = t.annotation.rating;
    if (rate === 1) {
      btnUp.style.border = '1px solid var(--accent-green)';
      btnUp.style.background = 'rgba(16, 185, 129, 0.15)';
      btnUp.style.color = 'var(--accent-green)';
    } else if (rate === -1) {
      btnDown.style.border = '1px solid var(--accent-red)';
      btnDown.style.background = 'rgba(239, 68, 68, 0.15)';
      btnDown.style.color = 'var(--accent-red)';
    }
    noteContainer.style.display = 'flex';
    noteInput.value = t.annotation.note || '';
  } else {
    noteContainer.style.display = 'none';
    noteInput.value = '';
  }
}

function renderTabContent() {
  els.tabContent.innerHTML = '';
  const t = _selectedTrace;
  if (!t) return;

  // FEATURE 2: Version history strip at top of every tab
  if (t._history && t._history.length > 1) {
    els.tabContent.innerHTML += `
      <div style="background:var(--bg-secondary); border:1px solid var(--border-color); border-radius:6px; padding:12px; margin-bottom:16px;">
        <div style="font-size:10px; font-weight:700; color:var(--text-light); text-transform:uppercase; letter-spacing:0.1em; margin-bottom:8px;">Version History</div>
        <div style="display:flex; gap:8px; overflow-x:auto; padding-bottom:4px;">
          ${t._history.map((h, i) => {
            const isCurr = h.id === t.id;
            const lbl = i === 0 ? 'v1 (original)' : `v${i + 1}`;
            const timeStr = new Date(h.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
            return `
              <div class="version-history-chip" data-trace-id="${esc(h.id)}" style="cursor:pointer; flex-shrink:0; border:1px solid ${isCurr ? 'var(--accent-blue)' : 'var(--border-color)'}; background:${isCurr ? 'var(--bg-primary)' : 'transparent'}; padding:6px 12px; border-radius:4px; display:flex; flex-direction:column; gap:2px;">
                <span style="font-size:12px; font-weight:${isCurr ? '600' : '500'}; color:${isCurr ? 'var(--accent-blue)' : 'var(--text-dark)'};">${lbl}</span>
                <span style="font-size:10px; color:var(--text-light);">${esc(h.model)} • ${timeStr}</span>
              </div>
            `;
          }).join('')}
        </div>
      </div>
    `;
    Array.from(els.tabContent.querySelectorAll('.version-history-chip')).forEach(chip => {
      chip.addEventListener('click', () => selectTrace(chip.dataset.traceId));
    });
  }

  if (_activeTab === 'REQUEST') {
    if (!t.request_json) { els.tabContent.innerHTML += '<div class="empty-msg">(no request captured)</div>'; return; }
    els.tabContent.appendChild(createJsonTree(t.request_json));  // json-tree.js
  } else if (_activeTab === 'RESPONSE / ERROR') {
    if (!isTraceOk(t) && t.error_message) {
      els.tabContent.appendChild(createJsonTree({ error: t.error_message }));
    } else if (t.response_json) {
      els.tabContent.appendChild(createJsonTree(t.response_json));
    } else {
      els.tabContent.innerHTML += '<div class="empty-msg">(no response captured)</div>';
    }
  } else if (_activeTab === 'REPLAY') {
    renderReplayTab(t);  // replay.js
  } else if (_activeTab === 'COMPARE') {
    renderCompareTab();  // replay.js
  } else if (_activeTab === 'DIFF') {
    els.tabContent.innerHTML = `
      <div style="padding:16px;">
        <div id="diff-controls"><div style="color:var(--text-light); font-size:13px; margin-bottom:12px;">Loading version history...</div></div>
        <div id="diff-results" style="margin-top:16px; border-top:1px solid var(--border-color); padding-top:16px;"></div>
      </div>
    `;
    loadDiffHistory(t);  // diff.js
  } else if (_activeTab === 'TIMELINE') {
    renderTimelineTab(t);
  }
}

// ── Helpers ───────────────────────────────────────────────────────────────────
function esc(str) {
  if (str == null) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function debounce(func, wait) {
  let timeout;
  return function (...args) {
    clearTimeout(timeout);
    timeout = setTimeout(() => func.apply(this, args), wait);
  };
}

function isTraceOk(t) { return t && (t.status === 'succeeded' || t.status === 'ok'); }

function extractLastUserMessage(t) {
  if (!t || !t.request_json) return "";
  if (Array.isArray(t.request_json.messages)) {
    const msgs = t.request_json.messages;
    for (let i = msgs.length - 1; i >= 0; i--) {
      if (msgs[i].role === 'user') return msgs[i].content;
    }
  } else if (Array.isArray(t.request_json.contents)) {
    const contents = t.request_json.contents;
    for (let i = contents.length - 1; i >= 0; i--) {
      if (contents[i].role === 'user' && Array.isArray(contents[i].parts)) return contents[i].parts[0].text;
      else if (typeof contents[i] === 'string') return contents[i];
    }
  }
  return "";
}

function extractTextFromResponse(t) {
  if (!t || !t.response_json) return null;
  const r = t.response_json;
  if (typeof r.content === 'string') return r.content;
  if (Array.isArray(r.content)) { for (const b of r.content) { if (b.type === 'text' && b.text) return b.text; } }
  if (typeof r.text === 'string') return r.text;
  if (r.choices && r.choices[0] && r.choices[0].message) return r.choices[0].message.content;
  return null;
}

// ── Clipboard ─────────────────────────────────────────────────────────────────
function handleCopyJson() {
  if (!_selectedTrace || !_selectedTrace.request_json) return;
  navigator.clipboard.writeText(JSON.stringify(_selectedTrace.request_json, null, 2))
    .then(() => alert('Copied JSON to clipboard!'));
}

function handleCopyCurl() {
  if (!_selectedTrace || !_selectedTrace.request_json) return;
  const t = _selectedTrace;
  const req = t.request_json;
  let curl = '';
  if (t.provider === 'openai') {
    curl = `curl https://api.openai.com/v1/chat/completions \\\n  -H "Content-Type: application/json" \\\n  -H "Authorization: Bearer $OPENAI_API_KEY" \\\n  -d '${JSON.stringify(req)}'`;
  } else if (t.provider === 'anthropic') {
    curl = `curl https://api.anthropic.com/v1/messages \\\n  -H "x-api-key: $ANTHROPIC_API_KEY" \\\n  -H "anthropic-version: 2023-06-01" \\\n  -H "content-type: application/json" \\\n  -d '${JSON.stringify(req)}'`;
  } else if (t.provider === 'gemini') {
    curl = `curl "https://generativelanguage.googleapis.com/v1beta/models/${t.model}:generateContent?key=$GEMINI_API_KEY" \\\n  -H 'Content-Type: application/json' \\\n  -d '${JSON.stringify(req)}'`;
  } else {
    curl = `# curl generation not supported for provider ${t.provider}`;
  }
  navigator.clipboard.writeText(curl).then(() => alert('Copied cURL to clipboard!'));
}

async function renderTimelineTab(t) {
  const rootId = t.root_trace_id || t.id;
  els.tabContent.innerHTML = '<div style="padding:16px; color:var(--text-light);">Loading waterfall timeline...</div>';
  
  try {
    let list = await apiFetchTracesByRoot(rootId);
    
    if (t.id === rootId && !list.some(x => x.id === t.id)) {
      list.push(t);
    }
    if (!list.some(x => x.id === rootId)) {
      try {
        const rootTrace = await apiFetchTrace(rootId);
        list.push(rootTrace);
      } catch (e) {
        console.error("Could not fetch root trace", e);
      }
    }
    
    const nodesMap = new Map(list.map(x => [x.id, x]));
    const childMap = new Map();
    list.forEach(x => {
      if (x.parent_trace_id) {
        if (!childMap.has(x.parent_trace_id)) {
          childMap.set(x.parent_trace_id, []);
        }
        childMap.get(x.parent_trace_id).push(x);
      }
    });
    
    const rootNode = list.find(x => x.id === rootId) || list.find(x => !x.parent_trace_id || !nodesMap.has(x.parent_trace_id));
    if (!rootNode) {
      els.tabContent.innerHTML = '<div class="empty-msg">No timeline data available.</div>';
      return;
    }
    
    const orderedList = [];
    const traverse = (node) => {
      if (!node || orderedList.some(x => x.id === node.id)) return;
      orderedList.push(node);
      const children = childMap.get(node.id) || [];
      children.sort((a, b) => {
        if (a.timestamp === b.timestamp) return a.id.localeCompare(b.id);
        return new Date(a.timestamp) - new Date(b.timestamp);
      });
      children.forEach(traverse);
    };
    traverse(rootNode);
    
    list.forEach(x => {
      if (!orderedList.some(y => y.id === x.id)) {
        orderedList.push(x);
      }
    });

    const times = orderedList.map(x => new Date(x.timestamp).getTime());
    const minTime = Math.min(...times);
    
    const traceData = orderedList.map((x, i) => {
      const startMs = times[i] - minTime;
      const durationMs = x.latency_ms || 0;
      const endMs = startMs + durationMs;
      return { trace: x, startMs, durationMs, endMs };
    });
    
    const maxEndMs = Math.max(...traceData.map(d => d.endMs), 1);
    
    let chartHtml = `
      <div class="timeline-container">
        <div class="timeline-header-row">
          <div class="timeline-header-label">Trace / Span</div>
          <div class="timeline-header-chart">Timeline (Total: ${(maxEndMs >= 1000 ? (maxEndMs / 1000).toFixed(1) + 's' : maxEndMs + 'ms')})</div>
        </div>
      `;
    
    traceData.forEach(d => {
      const x = d.trace;
      const leftPct = (d.startMs / maxEndMs) * 100;
      const widthPct = Math.max((d.durationMs / maxEndMs) * 100, 1.5);
      
      const badgeClass = x.span_type ? `bar-${x.span_type}` : 'bar-custom';
      const label = x.model || 'Span';
      const isSelected = x.id === t.id;
      
      let tickHtml = '';
      if (x.ttft_ms != null && x.ttft_ms > 0 && x.ttft_ms < d.durationMs) {
        const tickLeftPct = (x.ttft_ms / d.durationMs) * 100;
        tickHtml = `
          <div class="timeline-tick" style="left: ${tickLeftPct}%;" title="TTFT: ${x.ttft_ms}ms">
            <div class="timeline-tick-label">TTFT</div>
          </div>
        `;
      }
      
      const latValStr = x.latency_ms ? (x.latency_ms >= 1000 ? (x.latency_ms / 1000).toFixed(1) + 's' : x.latency_ms + 'ms') : '—';
      
      chartHtml += `
        <div class="timeline-row ${isSelected ? 'active' : ''}">
          <div class="timeline-row-label" title="${esc(label)}" data-trace-id="${esc(x.id)}">
            ${esc(label)}
          </div>
          <div class="timeline-chart-area">
            <div class="timeline-bar ${badgeClass}" style="left: ${leftPct}%; width: ${widthPct}%;" title="${esc(label)} (${latValStr})">
              ${tickHtml}
              <div class="timeline-latency-label">${latValStr}</div>
            </div>
          </div>
        </div>
      `;
    });
    
    chartHtml += `</div>`;
    els.tabContent.innerHTML = chartHtml;
    Array.from(els.tabContent.querySelectorAll('.timeline-row-label')).forEach(lbl => {
      lbl.addEventListener('click', () => selectTrace(lbl.dataset.traceId));
    });
    
  } catch (err) {
    els.tabContent.innerHTML = `<div class="empty-msg" style="color:var(--accent-red)">Error loading timeline: ${esc(err.message)}</div>`;
  }
}

// ── Prompts Tab Logic ────────────────────────────────────────────────────────
async function renderPromptsTab() {
  const container = document.getElementById('prompts-list-container');
  if (!container) return;
  container.innerHTML = '<div style="color: var(--text-light); font-size: 13px; padding: 12px 0;">Loading prompts...</div>';
  
  try {
    const res = await fetch('/api/prompts');
    if (!res.ok) throw new Error(await res.text());
    const prompts = await res.json();
    
    if (prompts.length === 0) {
      container.innerHTML = '<div style="color: var(--text-light); font-size: 13px; padding: 12px 0;">No prompts registered.</div>';
      return;
    }
    
    container.innerHTML = prompts.map(p => {
      const isSelected = p.name === _selectedPromptName;
      const dateStr = new Date(p.created_at + 'Z').toLocaleDateString();
      return `
        <div class="prompt-item ${isSelected ? 'active' : ''}" 
             data-name="${esc(p.name)}"
             style="cursor: pointer; padding: 10px 12px; border-radius: 6px; border: 1px solid ${isSelected ? 'var(--accent-blue)' : 'var(--border-color)'}; background: ${isSelected ? 'rgba(59, 130, 246, 0.1)' : 'var(--bg-tertiary)'}; transition: all 0.2s;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
            <strong style="color: var(--text-main); font-size: 13px;">${esc(p.name)}</strong>
            <span style="font-size: 11px; background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 4px; padding: 2px 6px; color: var(--text-light);">v${p.version_count}</span>
          </div>
          <div style="font-size: 11px; color: var(--text-light); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 250px; margin-bottom: 4px;">
            ${esc(p.latest_version)}
          </div>
          <div style="font-size: 10px; color: var(--text-light); text-align: right;">
            Created: ${dateStr}
          </div>
        </div>
      `;
    }).join('');
    
    Array.from(container.children).forEach(child => {
      child.addEventListener('click', () => {
        const name = child.dataset.name;
        selectPrompt(name);
      });
    });
  } catch (err) {
    container.innerHTML = `<div style="color: var(--accent-red); font-size: 13px;">Error: ${esc(err.message)}</div>`;
  }
}

async function selectPrompt(name) {
  _selectedPromptName = name;
  
  const container = document.getElementById('prompts-list-container');
  if (container) {
    Array.from(container.children).forEach(child => {
      const isSelected = child.dataset.name === name;
      child.style.border = `1px solid ${isSelected ? 'var(--accent-blue)' : 'var(--border-color)'}`;
      child.style.background = isSelected ? 'rgba(59, 130, 246, 0.1)' : 'var(--bg-tertiary)';
    });
  }
  
  const emptyEl = document.getElementById('prompt-details-empty');
  const contentEl = document.getElementById('prompt-details-content');
  if (emptyEl && contentEl) {
    emptyEl.style.display = 'none';
    contentEl.style.display = 'flex';
  }
  
  document.getElementById('prompt-details-name').textContent = name;
  
  try {
    const res = await fetch(`/api/prompts/${encodeURIComponent(name)}/versions`);
    if (!res.ok) throw new Error(await res.text());
    const versions = await res.json();
    
    if (versions.length === 0) return;
    
    const infoRes = await fetch(`/api/prompts/${encodeURIComponent(name)}`);
    if (infoRes.ok) {
      const info = await infoRes.json();
      document.getElementById('prompt-details-id').textContent = `ID: ${info.prompt_id}`;
    }
    
    const versionsList = document.getElementById('prompt-versions-list');
    versionsList.innerHTML = versions.reverse().map(v => {
      return `
        <button class="btn-secondary prompt-version-btn" 
                data-version="${v.version}"
                style="text-align: left; width: 100%; justify-content: space-between; padding: 8px 12px; font-size: 12px;">
          <span>Version ${v.version}</span>
          <span style="font-size: 10px; color: var(--text-light);">${new Date(v.created_at + 'Z').toLocaleDateString()}</span>
        </button>
      `;
    }).join('');
    
    Array.from(versionsList.children).forEach(btn => {
      btn.addEventListener('click', () => {
        const ver = parseInt(btn.dataset.version, 10);
        const verData = versions.find(v => v.version === ver);
        if (verData) {
          selectPromptVersion(verData);
        }
      });
    });
    
    selectPromptVersion(versions[0]);
    
  } catch (err) {
    console.error('Error fetching versions:', err);
  }
}

function selectPromptVersion(verData) {
  _selectedVersionText = verData.text;
  document.getElementById('prompt-version-title').textContent = `Version ${verData.version}`;
  document.getElementById('prompt-version-text').textContent = verData.text;
  
  const versionsList = document.getElementById('prompt-versions-list');
  if (versionsList) {
    Array.from(versionsList.children).forEach(btn => {
      const isSelected = parseInt(btn.dataset.version, 10) === verData.version;
      if (isSelected) {
        btn.classList.add('btn-primary');
        btn.classList.remove('btn-secondary');
      } else {
        btn.classList.remove('btn-primary');
        btn.classList.add('btn-secondary');
      }
    });
  }
}

// Attach Prompts Tab event handlers
function initPromptsTabEvents() {
  const formCreatePrompt = document.getElementById('form-create-prompt');
  if (formCreatePrompt) {
    formCreatePrompt.addEventListener('submit', async (e) => {
      e.preventDefault();
      const nameInput = document.getElementById('input-prompt-name');
      const textInput = document.getElementById('textarea-prompt-text');
      if (!nameInput || !textInput) return;
      
      try {
        const res = await fetch('/api/prompts', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: nameInput.value.trim(),
            text: textInput.value
          })
        });
        if (!res.ok) throw new Error(await res.text());
        const data = await res.json();
        
        await renderPromptsTab();
        await selectPrompt(data.name);
        
        textInput.value = '';
      } catch (err) {
        alert('Error saving prompt: ' + err.message);
      }
    });
  }

  const btnPromptNewVersion = document.getElementById('btn-prompt-new-version');
  if (btnPromptNewVersion) {
    btnPromptNewVersion.addEventListener('click', () => {
      if (!_selectedPromptName) return;
      const nameInput = document.getElementById('input-prompt-name');
      const textInput = document.getElementById('textarea-prompt-text');
      if (nameInput && textInput) {
        nameInput.value = _selectedPromptName;
        textInput.value = _selectedVersionText || '';
        textInput.focus();
      }
    });
  }

  const btnUseInReplay = document.getElementById('btn-use-in-replay');
  if (btnUseInReplay) {
    btnUseInReplay.addEventListener('click', () => {
      if (!_selectedTrace) {
        alert('Please select a trace first from the Traces/Library tab to replay against.');
        return;
      }
      
      const tracesBtn = Array.from(document.getElementById('nav-links').children).find(c => c.dataset.tab === 'Traces');
      if (tracesBtn) tracesBtn.click();
      
      const tabBtn = Array.from(els.detailTabs.children).find(b => b.dataset.tab === 'REPLAY');
      if (tabBtn) {
        tabBtn.click();
        
        setTimeout(() => {
          const msgInput = document.getElementById('replay-msg-input');
          if (msgInput) {
            msgInput.value = _selectedVersionText || '';
          }
        }, 100);
      }
    });
  }
}

// ── Datasets Tab Logic ──────────────────────────────────────────────────────
async function renderDatasetsTab() {
  const container = document.getElementById('datasets-list-container');
  if (!container) return;
  container.innerHTML = '<div style="color: var(--text-light); font-size: 13px; padding: 12px 0;">Loading datasets...</div>';
  
  try {
    const res = await fetch('/api/datasets');
    if (!res.ok) throw new Error(await res.text());
    const datasets = await res.json();
    
    if (datasets.length === 0) {
      container.innerHTML = '<div style="color: var(--text-light); font-size: 13px; padding: 12px 0;">No datasets registered.</div>';
      return;
    }
    
    container.innerHTML = datasets.map(d => {
      const isSelected = d.name === _selectedDatasetName;
      const dateStr = new Date(d.created_at + 'Z').toLocaleDateString();
      return `
        <div class="dataset-item ${isSelected ? 'active' : ''}" 
             data-name="${esc(d.name)}"
             style="cursor: pointer; padding: 10px 12px; border-radius: 6px; border: 1px solid ${isSelected ? 'var(--accent-blue)' : 'var(--border-color)'}; background: ${isSelected ? 'rgba(59, 130, 246, 0.1)' : 'var(--bg-tertiary)'}; transition: all 0.2s;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
            <strong style="color: var(--text-main); font-size: 13px;">${esc(d.name)}</strong>
            <span style="font-size: 11px; background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 4px; padding: 2px 6px; color: var(--text-light);">${d.item_count} items</span>
          </div>
          ${d.description ? `<div style="font-size: 11px; color: var(--text-light); margin-bottom: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 250px;">${esc(d.description)}</div>` : ''}
          <div style="font-size: 10px; color: var(--text-light); text-align: right;">
            Created: ${dateStr}
          </div>
        </div>
      `;
    }).join('');
    
    Array.from(container.children).forEach(child => {
      child.addEventListener('click', () => {
        const name = child.dataset.name;
        selectDataset(name);
      });
    });
    
    if (_selectedDatasetName) {
      selectDataset(_selectedDatasetName);
    }
  } catch (err) {
    container.innerHTML = `<div style="color: var(--accent-red); font-size: 13px;">Error: ${esc(err.message)}</div>`;
  }
}

async function selectDataset(name) {
  _selectedDatasetName = name;
  _activeBaselineRunId = null;
  
  const container = document.getElementById('datasets-list-container');
  if (container) {
    Array.from(container.children).forEach(child => {
      const isSelected = child.dataset.name === name;
      child.style.border = `1px solid ${isSelected ? 'var(--accent-blue)' : 'var(--border-color)'}`;
      child.style.background = isSelected ? 'rgba(59, 130, 246, 0.1)' : 'var(--bg-tertiary)';
    });
  }
  
  const emptyEl = document.getElementById('dataset-details-empty');
  const contentEl = document.getElementById('dataset-details-content');
  if (emptyEl && contentEl) {
    emptyEl.style.display = 'none';
    contentEl.style.display = 'flex';
  }
  
  document.getElementById('dataset-details-name').textContent = name;
  
  // Toggle "Add Selection" button based on trace selection state (_selectedId)
  const addSelectionBtn = document.getElementById('btn-dataset-add-selection');
  if (addSelectionBtn) {
    if (_selectedId) {
      addSelectionBtn.style.display = 'inline-flex';
      addSelectionBtn.disabled = false;
      addSelectionBtn.title = `Add selected trace ${_selectedId} to dataset`;
    } else {
      addSelectionBtn.style.display = 'none';
    }
  }

  // Pre-populate provider select options
  const providerSelect = document.getElementById('select-eval-provider');
  if (providerSelect && _availableEnvProviders) {
    providerSelect.innerHTML = _availableEnvProviders.map(p => 
      `<option value="${esc(p.provider)}" ${p.available ? '' : 'disabled'}>${esc(p.provider)} ${p.available ? '' : '(API key missing)'}</option>`
    ).join('');
  }

  // Pre-fill model override with selected trace model if any, otherwise deepseek-chat
  const modelOverrideInput = document.getElementById('input-eval-model');
  if (modelOverrideInput) {
    modelOverrideInput.value = _selectedTrace ? _selectedTrace.model : 'deepseek-chat';
  }

  // Reset subtabs to active items
  const subtabs = document.querySelectorAll('.dataset-sub-tab');
  subtabs.forEach(tab => {
    tab.classList.remove('active');
    tab.style.color = 'var(--text-light)';
    tab.style.fontWeight = '500';
  });
  const firstTab = Array.from(subtabs).find(t => t.dataset.subtab === 'items');
  if (firstTab) {
    firstTab.classList.add('active');
    firstTab.style.color = 'var(--text-main)';
    firstTab.style.fontWeight = '600';
  }

  document.getElementById('dataset-items-list').style.display = 'flex';
  document.getElementById('dataset-eval-history').style.display = 'none';
  document.getElementById('dataset-eval-results-view').style.display = 'none';
  document.getElementById('tab-last-results').style.display = 'none';
  document.getElementById('dataset-eval-form').style.display = 'none';
  document.getElementById('div-eval-rubric').style.display = 'none';
  const baselineInfo = document.getElementById('eval-form-baseline-info');
  if (baselineInfo) {
    baselineInfo.style.display = 'none';
    baselineInfo.textContent = '';
  }
  
  try {
    const res = await fetch(`/api/datasets/${encodeURIComponent(name)}`);
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    
    document.getElementById('dataset-details-desc').textContent = data.description || 'No description';
    
    const itemsList = document.getElementById('dataset-items-list');
    if (data.items.length === 0) {
      itemsList.innerHTML = '<div style="color: var(--text-light); font-size: 13px; padding: 20px 0; text-align: center;">No items in this dataset. Go to the Traces view, select a trace, and click "Add Selection" here to populate.</div>';
      return;
    }
    
    itemsList.innerHTML = '';
    
    data.items.forEach(item => {
      const itemEl = document.createElement('div');
      itemEl.style.cssText = 'background: var(--bg-tertiary); border: 1px solid var(--border-color); border-radius: 6px; padding: 12px; display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px;';
      
      const headerEl = document.createElement('div');
      headerEl.style.cssText = 'display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-color); padding-bottom: 6px;';
      headerEl.innerHTML = `
        <span style="font-size: 11px; font-family: var(--font-mono); color: var(--text-light);">Item ID: ${esc(item.item_id)}</span>
        ${item.trace_id ? `<span class="btn-view-original-trace" data-trace-id="${esc(item.trace_id)}" style="font-size: 11px; color: var(--accent-blue); cursor: pointer;">Original Trace</span>` : '<span style="font-size: 11px; color: var(--text-light);">Original Trace Deleted</span>'}
      `;
      const origLink = headerEl.querySelector('.btn-view-original-trace');
      if (origLink) {
        origLink.addEventListener('click', () => {
          selectTrace(origLink.dataset.traceId);
          const tracesTabBtn = document.querySelector('[data-tab="Traces"]');
          if (tracesTabBtn) tracesTabBtn.click();
        });
      }
      itemEl.appendChild(headerEl);
      
      const bodyEl = document.createElement('div');
      bodyEl.style.cssText = 'display: grid; grid-template-columns: 1fr 1fr; gap: 12px;';
      
      // Left side: Frozen input JSON tree
      const leftCol = document.createElement('div');
      leftCol.appendChild(createJsonTree(item.input_json));
      bodyEl.appendChild(leftCol);
      
      // Right side: Expected output editor
      const rightCol = document.createElement('div');
      rightCol.style.cssText = 'display: flex; flex-direction: column; gap: 6px;';
      rightCol.innerHTML = `
        <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light);">Expected Output</label>
        <textarea class="expected-output-textarea" data-item-id="${esc(item.item_id)}" rows="4" style="width: 100%; box-sizing: border-box; background: var(--bg-primary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px 10px; font-size: 12px; resize: vertical;" placeholder="Expected output text...">${esc(item.expected_output)}</textarea>
        <button class="btn-primary btn-save-expected" data-item-id="${esc(item.item_id)}" style="align-self: flex-end; font-size: 11px; padding: 4px 8px;">Save Expected</button>
      `;
      bodyEl.appendChild(rightCol);
      
      itemEl.appendChild(bodyEl);
      itemsList.appendChild(itemEl);
      
      // Wire save button
      rightCol.querySelector('.btn-save-expected').addEventListener('click', async (e) => {
        const textarea = rightCol.querySelector('.expected-output-textarea');
        const expectedVal = textarea.value;
        const itemId = e.currentTarget.dataset.itemId;
        
        try {
          const saveRes = await fetch(`/api/datasets/${encodeURIComponent(name)}/items/${itemId}/expected`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ expected_output: expectedVal })
          });
          if (!saveRes.ok) throw new Error(await saveRes.text());
          alert('Expected output saved successfully!');
        } catch (err) {
          alert('Error saving expected output: ' + err.message);
        }
      });
    });
    
  } catch (err) {
    console.error('Error fetching dataset details:', err);
  }
}

function initDatasetsTabEvents() {
  const formCreateDataset = document.getElementById('form-create-dataset');
  if (formCreateDataset) {
    formCreateDataset.addEventListener('submit', async (e) => {
      e.preventDefault();
      const nameInput = document.getElementById('input-dataset-name');
      const descInput = document.getElementById('textarea-dataset-desc');
      if (!nameInput) return;
      
      try {
        const res = await fetch('/api/datasets', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: nameInput.value.trim(),
            description: descInput ? descInput.value.trim() : ''
          })
        });
        if (!res.ok) throw new Error(await res.text());
        const data = await res.json();
        
        nameInput.value = '';
        if (descInput) descInput.value = '';
        
        _selectedDatasetName = data.name;
        await renderDatasetsTab();
      } catch (err) {
        alert('Error creating dataset: ' + err.message);
      }
    });
  }

  const btnDatasetDelete = document.getElementById('btn-dataset-delete');
  if (btnDatasetDelete) {
    btnDatasetDelete.addEventListener('click', async () => {
      if (!_selectedDatasetName) return;
      const conf = confirm(`Are you sure you want to delete dataset "${_selectedDatasetName}"? This will delete the dataset snapshot, but will NOT delete the original traces.`);
      if (!conf) return;
      
      try {
        const res = await fetch(`/api/datasets/${encodeURIComponent(_selectedDatasetName)}`, {
          method: 'DELETE',
          headers: { 'Content-Type': 'application/json' }
        });
        if (!res.ok) throw new Error(await res.text());
        
        _selectedDatasetName = null;
        const emptyEl = document.getElementById('dataset-details-empty');
        const contentEl = document.getElementById('dataset-details-content');
        if (emptyEl && contentEl) {
          emptyEl.style.display = 'flex';
          contentEl.style.display = 'none';
        }
        
        await renderDatasetsTab();
      } catch (err) {
        alert('Error deleting dataset: ' + err.message);
      }
    });
  }

  const btnDatasetAddSelection = document.getElementById('btn-dataset-add-selection');
  if (btnDatasetAddSelection) {
    btnDatasetAddSelection.addEventListener('click', async () => {
      if (!_selectedDatasetName) {
        alert('Please open or select a dataset first.');
        return;
      }
      if (!_selectedId) {
        alert('No trace selected in Traces view.');
        return;
      }
      
      try {
        const res = await fetch(`/api/datasets/${encodeURIComponent(_selectedDatasetName)}/items`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            trace_ids: [_selectedId]
          })
        });
        if (!res.ok) throw new Error(await res.text());
        const data = await res.json();
        
        alert(`Successfully added trace to dataset! (Added: ${data.added}, Skipped/Duplicates: ${data.skipped})`);
        await selectDataset(_selectedDatasetName);
      } catch (err) {
        alert('Error adding trace to dataset: ' + err.message);
      }
    });
  }

  // ── Eval form toggle events ──
  const btnRunEval = document.getElementById('btn-dataset-run-eval');
  const evalForm = document.getElementById('dataset-eval-form');
  if (btnRunEval && evalForm) {
    btnRunEval.addEventListener('click', () => {
      const isHidden = evalForm.style.display === 'none';
      evalForm.style.display = isHidden ? 'flex' : 'none';
    });
  }

  const btnEvalCancel = document.getElementById('btn-eval-cancel');
  if (btnEvalCancel && evalForm) {
    btnEvalCancel.addEventListener('click', () => {
      evalForm.style.display = 'none';
    });
  }

  const selectScorer = document.getElementById('select-eval-scorer');
  const divRubric = document.getElementById('div-eval-rubric');
  if (selectScorer && divRubric) {
    selectScorer.addEventListener('change', () => {
      divRubric.style.display = selectScorer.value === 'llm_judge' ? 'block' : 'none';
    });
  }

  // ── Subtabs switching ──
  const subtabs = document.querySelectorAll('.dataset-sub-tab');
  subtabs.forEach(tab => {
    tab.addEventListener('click', () => {
      subtabs.forEach(t => {
        t.classList.remove('active');
        t.style.color = 'var(--text-light)';
        t.style.fontWeight = '500';
      });
      tab.classList.add('active');
      tab.style.color = 'var(--text-main)';
      tab.style.fontWeight = '600';

      const target = tab.dataset.subtab;
      document.getElementById('dataset-items-list').style.display = target === 'items' ? 'flex' : 'none';
      document.getElementById('dataset-eval-history').style.display = target === 'history' ? 'flex' : 'none';
      document.getElementById('dataset-eval-results-view').style.display = target === 'results' ? 'flex' : 'none';

      if (target === 'history' && _selectedDatasetName) {
        loadEvalHistory(_selectedDatasetName);
      }
    });
  });

  // ── Submit Eval ──
  const btnEvalSubmit = document.getElementById('btn-eval-submit');
  if (btnEvalSubmit) {
    btnEvalSubmit.addEventListener('click', async () => {
      if (!_selectedDatasetName) return;
      const scorer = document.getElementById('select-eval-scorer').value;
      const model = document.getElementById('input-eval-model').value.trim();
      const provider = document.getElementById('select-eval-provider').value;
      const runName = document.getElementById('input-eval-run-name').value.trim();
      const rubric = document.getElementById('textarea-eval-rubric').value.trim();

      const originalBtnText = btnEvalSubmit.textContent;
      btnEvalSubmit.disabled = true;
      btnEvalSubmit.textContent = 'Running Evaluation...';

      try {
        const isRegression = _activeBaselineRunId !== null;
        const endpoint = isRegression ? '/api/evals/regression' : '/api/evals/run';
        const bodyObj = {
          dataset_name: _selectedDatasetName,
          scorer: scorer,
          model: model || null,
          provider: provider || null,
          run_name: runName || null,
          rubric: rubric || null
        };
        if (isRegression) {
          bodyObj.baseline_run_id = _activeBaselineRunId;
        }

        const res = await fetch(endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(bodyObj)
        });
        if (!res.ok) throw new Error(await res.text());
        const data = await res.json();

        evalForm.style.display = 'none';

        // Show results tab
        const resultsTab = document.getElementById('tab-last-results');
        if (resultsTab) {
          resultsTab.style.display = 'block';
          resultsTab.click();
        }

        const runId = isRegression ? data.new_run_id : data.eval_run_id;
        renderEvalRunResults(runId);
        await renderDatasetsTab();
      } catch (err) {
        alert('Error running evaluation: ' + err.message);
      } finally {
        btnEvalSubmit.disabled = false;
        btnEvalSubmit.textContent = originalBtnText;
      }
    });
  }
}

// ── Eval History & Results Helpers ──
async function loadEvalHistory(datasetName) {
  const container = document.getElementById('dataset-eval-history');
  if (!container) return;
  container.innerHTML = '<div style="color: var(--text-light); font-size: 13px; padding: 12px 0;">Loading evaluation history...</div>';

  try {
    const res = await fetch('/api/evals');
    if (!res.ok) throw new Error(await res.text());
    const runs = await res.json();

    const filtered = runs.filter(r => r.dataset_name === datasetName);
    if (filtered.length === 0) {
      container.innerHTML = '<div style="color: var(--text-light); font-size: 13px; padding: 12px 0; text-align: center;">No evaluation history found for this dataset.</div>';
      return;
    }

    container.innerHTML = filtered.map(r => {
      const dateStr = new Date(r.started_at + 'Z').toLocaleString();
      const rate = r.total_items > 0 ? ((r.passed_items / r.total_items) * 100).toFixed(0) + '%' : '0%';
      const badgeColor = r.passed_items === r.total_items ? 'var(--accent-green)' : 'var(--accent-red)';
      
      return `
        <div class="eval-run-row" data-id="${esc(r.id)}" style="cursor: pointer; padding: 12px; border: 1px solid var(--border-color); border-radius: 6px; background: var(--bg-tertiary); display: flex; justify-content: space-between; align-items: center; transition: all 0.2s;">
          <div style="display: flex; flex-direction: column; gap: 4px;">
            <strong style="color: var(--text-main); font-size: 13px;">${esc(r.name)}</strong>
            <span style="font-size: 11px; color: var(--text-light);">
              Scorer: <span style="font-family: var(--font-mono);">${esc(r.scorer_type || '—')}</span> • Model: ${esc(r.model)} (${esc(r.provider)})
            </span>
            <span style="font-size: 10px; color: var(--text-light);">${dateStr}</span>
          </div>
          <div style="text-align: right; display: flex; flex-direction: column; gap: 4px; align-items: flex-end;">
            <span style="font-size: 14px; font-weight: 700; color: ${badgeColor};">${r.passed_items}/${r.total_items} Passed</span>
            <div style="display: flex; gap: 6px; align-items: center;">
              <span style="font-size: 11px; background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 4px; padding: 2px 6px; color: var(--text-light);">${rate} rate</span>
              <button class="btn-primary btn-run-regression" data-id="${esc(r.id)}" data-name="${esc(r.name)}" style="font-size: 10px; padding: 2px 6px; background: var(--accent-blue); border-color: var(--accent-blue);">Regression</button>
            </div>
          </div>
        </div>
      `;
    }).join('');

    Array.from(container.children).forEach(row => {
      row.addEventListener('click', () => {
        const runId = row.dataset.id;
        const resultsTab = document.getElementById('tab-last-results');
        if (resultsTab) {
          resultsTab.style.display = 'block';
          resultsTab.click();
        }
        renderEvalRunResults(runId);
      });
      
      const regBtn = row.querySelector('.btn-run-regression');
      if (regBtn) {
        regBtn.addEventListener('click', (e) => {
          e.stopPropagation();
          const runId = regBtn.dataset.id;
          const runName = regBtn.dataset.name;
          
          _activeBaselineRunId = runId;
          const evalForm = document.getElementById('dataset-eval-form');
          if (evalForm) {
            evalForm.style.display = 'flex';
            
            // Pre-fill run name to make it clear
            document.getElementById('input-eval-run-name').value = `Regression vs ${runName}`;
            
            // Display baseline banner
            const baselineInfo = document.getElementById('eval-form-baseline-info');
            if (baselineInfo) {
              baselineInfo.style.display = 'block';
              baselineInfo.textContent = `Running regression evaluation using run "${runName}" as baseline.`;
            }
          }
        });
      }
    });

  } catch (err) {
    container.innerHTML = `<div style="color: var(--accent-red); font-size: 13px;">Error: ${esc(err.message)}</div>`;
  }
}

async function renderEvalRunResults(runId) {
  const summaryEl = document.getElementById('eval-results-summary');
  const detailsEl = document.getElementById('eval-results-details-table');
  if (!summaryEl || !detailsEl) return;

  summaryEl.innerHTML = '<div style="color: var(--text-light); font-size: 13px;">Loading evaluation results...</div>';
  detailsEl.innerHTML = '';

  try {
    const res = await fetch(`/api/evals/${runId}`);
    if (!res.ok) throw new Error(await res.text());
    const run = await res.json();

    const rate = run.total_items > 0 ? ((run.passed_items / run.total_items) * 100).toFixed(0) + '%' : '0%';
    const dateStr = new Date(run.started_at + 'Z').toLocaleString();
    const rateColor = run.passed_items === run.total_items ? 'var(--accent-green)' : 'var(--accent-red)';
    const errorBannerHtml = run.errors > 0 ? `
      <div style="background: rgba(239, 68, 68, 0.12); border: 1px solid var(--accent-red); border-radius: 6px; padding: 10px 12px; margin-bottom: 12px; color: var(--accent-red); font-size: 12px;">
        <strong>${run.errors} item(s) failed with LLM errors.</strong>${run.first_error ? ` First error: ${esc(run.first_error)}` : ''}
      </div>
    ` : '';

    let comp = null;
    if (run.baseline_run_id) {
      try {
        const compRes = await fetch(`/api/evals/${runId}/compare/${run.baseline_run_id}`);
        if (compRes.ok) {
          comp = await compRes.json();
        }
      } catch (e) {
        console.error('Error fetching comparison:', e);
      }
    }

    if (comp) {
      const baseRatePct = (comp.baseline_pass_rate * 100).toFixed(0) + '%';
      const newRatePct = (comp.new_pass_rate * 100).toFixed(0) + '%';
      const deltaPct = (comp.delta >= 0 ? '+' : '') + (comp.delta * 100).toFixed(0) + '%';
      const bannerColor = comp.regressed ? 'var(--accent-red)' : 'var(--accent-green)';
      const bannerText = comp.regressed ? 'REGRESSION DETECTED' : 'PASS (NO REGRESSION)';

      summaryEl.innerHTML = `
        ${errorBannerHtml}
        <div style="background: ${comp.regressed ? 'rgba(239, 68, 68, 0.1)' : 'rgba(16, 185, 129, 0.1)'}; border: 1px solid ${bannerColor}; border-radius: 6px; padding: 12px; margin-bottom: 16px; font-weight: 700; text-align: center; color: ${bannerColor}; font-size: 16px; letter-spacing: 0.05em;">
          ${bannerText}
        </div>
        <div style="display: flex; justify-content: space-between; align-items: center;">
          <div>
            <h4 style="margin: 0 0 4px 0; color: var(--text-main); font-size: 15px;">${esc(run.name)}</h4>
            <span style="font-size: 11px; color: var(--text-light);">
              Model: ${esc(run.model)} (${esc(run.provider)}) • Baseline Run ID: ${esc(run.baseline_run_id)}
            </span>
          </div>
          <div style="text-align: right;">
            <div style="font-size: 20px; font-weight: 800; color: ${rateColor};">${newRatePct} Pass Rate</div>
            <div style="font-size: 12px; color: var(--text-light); font-weight: 600;">
              Baseline: ${baseRatePct} → New: ${newRatePct} (<span style="color: ${comp.regressed ? 'var(--accent-red)' : 'var(--accent-green)'};">${deltaPct}</span>)
            </div>
          </div>
        </div>
      `;

      // Map comparison items by item_id
      const compItemsMap = {};
      comp.items.forEach(ci => {
        compItemsMap[ci.item_id] = ci;
      });

      detailsEl.innerHTML = run.results.map((item, idx) => {
        const actualText = extractResponseText(item.response_json) || "(no response text captured)";
        const ci = compItemsMap[item.item_id] || { status: "unknown" };
        
        let statusBadgeBg = 'var(--bg-primary)';
        let statusBadgeText = 'UNKNOWN';
        let statusBadgeColor = 'var(--text-light)';
        let borderStyle = '1px solid var(--border-color)';
        
        if (ci.status === 'same_pass') {
          statusBadgeBg = 'rgba(16, 185, 129, 0.1)';
          statusBadgeText = 'SAME PASS';
          statusBadgeColor = 'var(--accent-green)';
        } else if (ci.status === 'same_fail') {
          statusBadgeBg = 'rgba(107, 114, 128, 0.1)';
          statusBadgeText = 'SAME FAIL';
          statusBadgeColor = 'var(--text-light)';
        } else if (ci.status === 'regression') {
          statusBadgeBg = 'rgba(239, 68, 68, 0.15)';
          statusBadgeText = 'REGRESSION';
          statusBadgeColor = 'var(--accent-red)';
          borderStyle = '2px solid var(--accent-red)';
        } else if (ci.status === 'improvement') {
          statusBadgeBg = 'rgba(59, 130, 246, 0.15)';
          statusBadgeText = 'IMPROVEMENT';
          statusBadgeColor = 'var(--accent-blue)';
          borderStyle = '1px solid var(--accent-blue)';
        }

        return `
          <div style="background: var(--bg-tertiary); border: ${borderStyle}; border-radius: 6px; padding: 16px; display: flex; flex-direction: column; gap: 12px; position: relative;">
            ${ci.status === 'regression' ? `
              <div style="position: absolute; top: -1px; left: -1px; right: -1px; background: var(--accent-red); color: white; font-size: 10px; font-weight: 700; text-align: center; border-top-left-radius: 5px; border-top-right-radius: 5px; padding: 2px 0;">
                REGRESSION DETECTED
              </div>
              <div style="height: 6px;"></div>
            ` : ''}
            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-color); padding-bottom: 8px;">
              <strong style="color: var(--text-main); font-size: 13px;">Item #${idx + 1}</strong>
              <div style="display: flex; gap: 8px; align-items: center;">
                ${item.trace_id ? `<span class="btn-view-eval-trace" data-trace-id="${esc(item.trace_id)}" style="font-size: 11px; color: var(--accent-blue); cursor: pointer;">View Trace</span>` : ''}
                <span style="font-size: 10px; font-weight: 700; background: ${statusBadgeBg}; border: 1px solid ${statusBadgeColor}; color: ${statusBadgeColor}; padding: 2px 8px; border-radius: 12px;">${statusBadgeText}</span>
              </div>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 16px;">
              <div>
                <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Prompt Input</label>
                <div class="json-tree-container" data-eval-item-idx="${idx}"></div>
              </div>
              <div style="display: flex; flex-direction: column; gap: 8px;">
                <div>
                  <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Expected Reference Output</label>
                  <div style="background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 4px; padding: 8px; font-size: 12px; color: var(--text-main); min-height: 36px; white-space: pre-wrap;">${esc(item.expected_output || '(None)')}</div>
                </div>
                <div>
                  <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Actual LLM Completion Output</label>
                  <div style="background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 4px; padding: 8px; font-size: 12px; color: var(--text-main); min-height: 36px; white-space: pre-wrap;">${esc(actualText)}</div>
                </div>
              </div>
            </div>
            ${item.rationale ? `
              <div style="background: var(--bg-primary); border-left: 3px solid ${statusBadgeColor}; border-radius: 2px; padding: 8px 12px; font-size: 12px; color: var(--text-medium);">
                <strong>Rationale:</strong> ${esc(item.rationale)}
              </div>
            ` : ''}
          </div>
        `;
      }).join('');

    } else {
      summaryEl.innerHTML = `
        ${errorBannerHtml}
        <div style="display: flex; justify-content: space-between; align-items: center;">
          <div>
            <h4 style="margin: 0 0 4px 0; color: var(--text-main); font-size: 15px;">${esc(run.name)}</h4>
            <span style="font-size: 11px; color: var(--text-light);">
              Model: ${esc(run.model)} (${esc(run.provider)}) • Started: ${dateStr}
            </span>
          </div>
          <div style="text-align: right;">
            <div style="font-size: 24px; font-weight: 800; color: ${rateColor};">${run.passed_items}/${run.total_items} Passed</div>
            <div style="font-size: 12px; color: var(--text-light); font-weight: 600;">Pass Rate: ${rate}</div>
          </div>
        </div>
      `;

      detailsEl.innerHTML = run.results.map((item, idx) => {
        const actualText = extractResponseText(item.response_json) || "(no response text captured)";
        const isPassed = item.passed;
        const badgeText = isPassed ? 'PASSED' : 'FAILED';
        const badgeBg = isPassed ? 'rgba(16, 185, 129, 0.15)' : 'rgba(239, 68, 68, 0.15)';
        const badgeBorder = isPassed ? 'rgba(16, 185, 129, 0.3)' : 'rgba(239, 68, 68, 0.3)';
        const badgeTextCol = isPassed ? 'var(--accent-green)' : 'var(--accent-red)';
        
        return `
          <div style="background: var(--bg-tertiary); border: 1px solid var(--border-color); border-radius: 6px; padding: 16px; display: flex; flex-direction: column; gap: 12px;">
            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid var(--border-color); padding-bottom: 8px;">
              <strong style="color: var(--text-main); font-size: 13px;">Item #${idx + 1}</strong>
              <div style="display: flex; gap: 8px; align-items: center;">
                ${item.trace_id ? `<span class="btn-view-eval-trace" data-trace-id="${esc(item.trace_id)}" style="font-size: 11px; color: var(--accent-blue); cursor: pointer;">View Trace</span>` : ''}
                <span style="font-size: 10px; font-weight: 700; background: ${badgeBg}; border: 1px solid ${badgeBorder}; color: ${badgeTextCol}; padding: 2px 8px; border-radius: 12px;">${badgeText}</span>
              </div>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 16px;">
              <div>
                <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Prompt Input</label>
                <div class="json-tree-container" data-eval-item-idx="${idx}"></div>
              </div>
              <div style="display: flex; flex-direction: column; gap: 8px;">
                <div>
                  <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Expected Reference Output</label>
                  <div style="background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 4px; padding: 8px; font-size: 12px; color: var(--text-main); min-height: 36px; white-space: pre-wrap;">${esc(item.expected_output || '(None)')}</div>
                </div>
                <div>
                  <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Actual LLM Completion Output</label>
                  <div style="background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 4px; padding: 8px; font-size: 12px; color: var(--text-main); min-height: 36px; white-space: pre-wrap;">${esc(actualText)}</div>
                </div>
              </div>
            </div>
            ${item.rationale ? `
              <div style="background: var(--bg-primary); border-left: 3px solid ${badgeTextCol}; border-radius: 2px; padding: 8px 12px; font-size: 12px; color: var(--text-medium);">
                <strong>Rationale:</strong> ${esc(item.rationale)}
              </div>
            ` : ''}
          </div>
        `;
      }).join('');
    }

    // Dynamically insert JSON trees and wire View Trace links without inline onclick
    run.results.forEach((item, idx) => {
      const container = detailsEl.querySelector(`.json-tree-container[data-eval-item-idx="${idx}"]`);
      if (container) {
        container.appendChild(createJsonTree(item.input_json));
      }
    });
    Array.from(detailsEl.querySelectorAll('.btn-view-eval-trace')).forEach(el => {
      el.addEventListener('click', () => {
        selectTrace(el.dataset.traceId);
        const tracesTabBtn = document.querySelector('[data-tab="Traces"]');
        if (tracesTabBtn) tracesTabBtn.click();
      });
    });

  } catch (err) {
    summaryEl.innerHTML = `<div style="color: var(--accent-red); font-size: 13px;">Error loading results: ${esc(err.message)}</div>`;
  }
}

function extractResponseText(resJson) {
  if (!resJson) return "(no response)";
  if (resJson.choices && resJson.choices[0] && resJson.choices[0].message) {
    return resJson.choices[0].message.content || "";
  }
  if (resJson.content && Array.isArray(resJson.content) && resJson.content[0] && resJson.content[0].text) {
    return resJson.content[0].text;
  }
  if (resJson.candidates && resJson.candidates[0] && resJson.candidates[0].content && resJson.candidates[0].content.parts && resJson.candidates[0].content.parts[0]) {
    return resJson.candidates[0].content.parts[0].text || "";
  }
  if (resJson.content) return resJson.content;
  return JSON.stringify(resJson);
}

async function checkBudgetWarnings() {
  try {
    const res = await fetch('/api/budgets');
    if (!res.ok) return;
    const budgets = await res.json();
    
    const criticalBudgets = budgets.filter(b => b.utilization >= 0.8);
    const banner = document.getElementById('budget-warning-banner');
    const text = document.getElementById('budget-warning-text');
    
    if (criticalBudgets.length > 0 && banner && text) {
      text.textContent = `${criticalBudgets.length} budget(s) near or over limit`;
      banner.style.display = 'flex';
    } else if (banner) {
      banner.style.display = 'none';
    }
  } catch (e) {
    console.error('Error checking budget warnings:', e);
  }
}

async function renderBudgetsTab() {
  const container = document.getElementById('settings-content');
  container.innerHTML = '<div style="color:var(--text-light); font-size:13px;">Loading budgets data...</div>';

  try {
    const budgetsRes = await fetch('/api/budgets');
    const budgets = await budgetsRes.json();

    const alertsRes = await fetch('/api/budgets/alerts');
    const alerts = await alertsRes.json();

    let budgetsHtml = '';
    if (budgets.length === 0) {
      budgetsHtml = '<div style="color: var(--text-light); font-size: 13px; text-align: center; padding: 12px 0;">No budgets configured.</div>';
    } else {
      budgetsHtml = budgets.map(b => {
        const utilPct = (b.utilization * 100).toFixed(0);
        let progressBg = 'var(--accent-green)';
        if (b.utilization >= 1.0) {
          progressBg = 'var(--accent-red)';
        } else if (b.utilization >= 0.8) {
          progressBg = 'var(--accent-orange)';
        }

        const scopeValStr = b.scope_value ? ` (${esc(b.scope_value)})` : '';
        const limitStr = `$${b.threshold.toFixed(2)}`;
        const spendStr = `$${b.current_spend.toFixed(4)}`;

        return `
          <div style="background: var(--bg-tertiary); border: 1px solid var(--border-color); border-radius: 6px; padding: 16px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 10px;">
            <div style="display: flex; justify-content: space-between; align-items: center;">
              <div>
                <strong style="color: var(--text-main); font-size: 14px; text-transform: capitalize;">${esc(b.scope_type)}${scopeValStr}</strong>
                <div style="font-size: 11px; color: var(--text-light); margin-top: 2px;">Period: <span style="font-family: var(--font-mono);">${esc(b.period)}</span></div>
              </div>
              <div style="display: flex; gap: 12px; align-items: center;">
                <span style="font-size: 13px; font-weight: 700; color: var(--text-main);">${spendStr} / ${limitStr}</span>
                <button class="btn-secondary btn-delete-budget" data-id="${esc(b.budget_id)}" style="padding: 4px 8px; font-size: 11px; color: var(--accent-red); border-color: var(--accent-red);">Delete</button>
              </div>
            </div>
            <div style="width: 100%; background: var(--bg-primary); border-radius: 4px; height: 8px; overflow: hidden; border: 1px solid var(--border-color);">
              <div style="width: ${Math.min(utilPct, 100)}%; background: ${progressBg}; height: 100%; transition: width 0.3s;"></div>
            </div>
            <div style="display: flex; justify-content: space-between; font-size: 11px; color: var(--text-light);">
              <span>${utilPct}% Utilized</span>
              ${b.notify_webhook || b.notify_slack ? `
                <span>Notifications: ${b.notify_slack ? 'Slack ' : ''}${b.notify_webhook ? 'Webhook' : ''}</span>
              ` : '<span>No notifications configured</span>'}
            </div>
          </div>
        `;
      }).join('');
    }

    let alertsHtml = '';
    const pendingAlerts = alerts.filter(a => !a.acknowledged);
    if (pendingAlerts.length === 0) {
      alertsHtml = '<div style="color: var(--text-light); font-size: 13px; text-align: center; padding: 12px 0;">No active alerts.</div>';
    } else {
      alertsHtml = pendingAlerts.map(a => {
        const dateStr = new Date(a.triggered_at + 'Z').toLocaleString();
        return `
          <div style="background: var(--bg-tertiary); border: 1px solid var(--border-color); border-radius: 6px; padding: 12px; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; border-left: 4px solid var(--accent-red);">
            <div>
              <p style="margin: 0 0 4px 0; color: var(--text-main); font-size: 13px; font-weight: 500;">${esc(a.message)}</p>
              <span style="font-size: 11px; color: var(--text-light);">${dateStr}</span>
            </div>
            <button class="btn-primary btn-ack-alert" data-id="${esc(a.alert_id)}" style="padding: 4px 8px; font-size: 11px;">Acknowledge</button>
          </div>
        `;
      }).join('');
    }

    container.innerHTML = `
      <div style="display: grid; grid-template-columns: 1fr 340px; gap: 24px;">
        <div style="display: flex; flex-direction: column; gap: 24px;">
          <div>
            <h3 style="margin: 0 0 16px 0; font-size: 16px; color: var(--text-main);">Configured Budgets</h3>
            <div id="budgets-list-container">
              ${budgetsHtml}
            </div>
          </div>
          <div>
            <h3 style="margin: 0 0 16px 0; font-size: 16px; color: var(--text-main);">Active Alerts</h3>
            <div id="alerts-list-container">
              ${alertsHtml}
            </div>
          </div>
        </div>

        <div style="background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 8px; padding: 20px; align-self: start; display: flex; flex-direction: column; gap: 16px;">
          <h3 style="margin: 0; font-size: 15px; color: var(--text-main);">Add Budget Threshold</h3>
          <form id="form-create-budget" style="display: flex; flex-direction: column; gap: 12px;">
            <div>
              <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Scope Type</label>
              <select id="select-budget-scope" style="width: 100%; background: var(--bg-tertiary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px; font-size: 13px;">
                <option value="global">Global (All Spend)</option>
                <option value="provider">Provider</option>
                <option value="tag">Tag</option>
                <option value="user">User ID</option>
              </select>
            </div>
            <div id="div-budget-value" style="display: none;">
              <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Scope Value</label>
              <input type="text" id="input-budget-value" placeholder="e.g. openai or production" style="width: 100%; box-sizing: border-box; background: var(--bg-tertiary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px 10px; font-size: 13px;">
            </div>
            <div>
              <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Threshold Limit (USD)</label>
              <input type="number" step="0.0001" id="input-budget-threshold" placeholder="e.g. 50.00" required style="width: 100%; box-sizing: border-box; background: var(--bg-tertiary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px 10px; font-size: 13px;">
            </div>
            <div>
              <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Period</label>
              <select id="select-budget-period" style="width: 100%; background: var(--bg-tertiary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px; font-size: 13px;">
                <option value="day">Daily</option>
                <option value="week">Weekly</option>
                <option value="month">Monthly</option>
                <option value="all_time">All-Time</option>
              </select>
            </div>
            <div>
              <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">Slack Webhook URL (Optional)</label>
              <input type="url" id="input-budget-slack" placeholder="https://hooks.slack.com/..." style="width: 100%; box-sizing: border-box; background: var(--bg-tertiary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px 10px; font-size: 13px;">
            </div>
            <div>
              <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 4px;">General Webhook URL (Optional)</label>
              <input type="url" id="input-budget-webhook" placeholder="https://api.example.com/..." style="width: 100%; box-sizing: border-box; background: var(--bg-tertiary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px 10px; font-size: 13px;">
            </div>
            <button type="submit" class="btn-primary" style="width: 100%; justify-content: center; padding: 8px;">Set Budget Limit</button>
          </form>
        </div>

        <div style="background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 8px; padding: 20px; align-self: start; display: flex; flex-direction: column; gap: 16px; margin-top:16px; width: 100%; box-sizing: border-box;">
          <h3 style="margin: 0; font-size: 15px; color: var(--text-main); display:flex; align-items:center; gap:6px;">
            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
            Anomaly Detection
          </h3>
          <div style="font-size:12px; color:var(--text-medium); display:flex; flex-direction:column; gap:8px;">
            <div style="display:flex; justify-content:space-between; border-bottom: 1px dashed var(--border-color); padding-bottom:6px;">
              <span>Latency Spike</span>
              <strong style="color:var(--text-main);">2.0x (24h window)</strong>
            </div>
            <div style="display:flex; justify-content:space-between; border-bottom: 1px dashed var(--border-color); padding-bottom:6px;">
              <span>Error Rate</span>
              <strong style="color:var(--text-main);">&gt;25% (1h window)</strong>
            </div>
            <div style="display:flex; justify-content:space-between; border-bottom: 1px dashed var(--border-color); padding-bottom:6px;">
              <span>Cost Anomaly</span>
              <strong style="color:var(--text-main);">3.0x (24h window)</strong>
            </div>
          </div>
          <button id="btn-check-anomalies-now" class="btn-secondary" style="width: 100%; justify-content: center; padding: 6px; font-size:12px;">Check Now</button>
          <div id="check-anomalies-result" style="display:none; font-size:11px; padding:8px; border-radius:4px; background:var(--bg-tertiary); border:1px solid var(--border-color); color:var(--text-medium); max-height: 120px; overflow-y: auto;"></div>
        </div>
      </div>
    `;

    // Wire Check Now button
    const checkBtn = document.getElementById('btn-check-anomalies-now');
    const checkResult = document.getElementById('check-anomalies-result');
    if (checkBtn && checkResult) {
      checkBtn.addEventListener('click', async () => {
        checkBtn.disabled = true;
        checkBtn.textContent = 'Checking...';
        checkResult.style.display = 'none';
        checkResult.innerHTML = '';
        try {
          const res = await fetch('/api/anomalies/check');
          if (!res.ok) throw new Error(await res.text());
          const anomalies = await res.json();
          checkResult.style.display = 'block';
          if (anomalies.length === 0) {
            checkResult.innerHTML = '<span style="color:var(--accent-green); font-weight:600;">No anomalies detected.</span>';
          } else {
            checkResult.innerHTML = anomalies.map(a => `
              <div style="margin-bottom:6px; border-bottom:1px solid var(--border-color); padding-bottom:4px; color:var(--accent-red);">
                <strong>${esc(String(a.type || '').toUpperCase())}:</strong> ${esc(a.message)}
              </div>
            `).join('');
          }
          await refreshAlertsBell();
        } catch (err) {
          checkResult.style.display = 'block';
          checkResult.innerHTML = `<span style="color:var(--accent-red);">Error: ${esc(err.message)}</span>`;
        } finally {
          checkBtn.disabled = false;
          checkBtn.textContent = 'Check Now';
        }
      });
    }

    const scopeSelect = document.getElementById('select-budget-scope');
    const scopeValueDiv = document.getElementById('div-budget-value');
    if (scopeSelect && scopeValueDiv) {
      scopeSelect.addEventListener('change', () => {
        scopeValueDiv.style.display = scopeSelect.value === 'global' ? 'none' : 'block';
      });
    }

    const form = document.getElementById('form-create-budget');
    if (form) {
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const scope_type = scopeSelect.value;
        const scope_value = scope_type === 'global' ? null : document.getElementById('input-budget-value').value.trim();
        const threshold = parseFloat(document.getElementById('input-budget-threshold').value);
        const period = document.getElementById('select-budget-period').value;
        const notify_slack = document.getElementById('input-budget-slack').value.trim() || null;
        const notify_webhook = document.getElementById('input-budget-webhook').value.trim() || null;

        try {
          const res = await fetch('/api/budgets', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              scope_type,
              threshold,
              period,
              scope_value: scope_value || null,
              notify_slack,
              notify_webhook
            })
          });
          if (!res.ok) throw new Error(await res.text());
          
          await renderBudgetsTab();
          await checkBudgetWarnings();
        } catch (err) {
          alert('Error setting budget: ' + err.message);
        }
      });
    }

    Array.from(container.querySelectorAll('.btn-delete-budget')).forEach(btn => {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.id;
        if (!confirm('Are you sure you want to delete this budget limit?')) return;
        try {
          const res = await fetch(`/api/budgets/${id}`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' }
          });
          if (!res.ok) throw new Error(await res.text());
          await renderBudgetsTab();
          await checkBudgetWarnings();
        } catch (err) {
          alert('Error deleting budget: ' + err.message);
        }
      });
    });

    Array.from(container.querySelectorAll('.btn-ack-alert')).forEach(btn => {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.id;
        try {
          const res = await fetch(`/api/budgets/alerts/${id}/acknowledge`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' }
          });
          if (!res.ok) throw new Error(await res.text());
          await renderBudgetsTab();
        } catch (err) {
          alert('Error acknowledging alert: ' + err.message);
        }
      });
    });

  } catch (err) {
    container.innerHTML = `<div style="color: var(--accent-red); font-size: 13px;">Error: ${esc(err.message)}</div>`;
  }
}

function generateCostChartSvg(timeline) {
  if (!timeline || timeline.length === 0) {
    return `<div style="color: var(--text-light); text-align: center; padding: 24px;">No timeline data.</div>`;
  }
  
  const maxCost = Math.max(...timeline.map(t => t.total_cost), 0.0001);
  const chartHeight = 160;
  const paddingBottom = 40;
  const paddingTop = 20;
  const svgHeight = chartHeight + paddingBottom + paddingTop;
  const svgWidth = 720;
  const barWidth = Math.max(12, Math.min(32, Math.floor((svgWidth - 60) / timeline.length) - 8));
  const spacing = Math.floor((svgWidth - 60) / timeline.length);
  
  let svgContent = `<svg viewBox="0 0 ${svgWidth} ${svgHeight}" style="width: 100%; height: 100%; font-family: var(--font-sans);">`;
  
  for (let i = 0; i <= 4; i++) {
    const yVal = paddingTop + (chartHeight * i / 4);
    const costVal = (maxCost * (4 - i) / 4);
    svgContent += `
      <line x1="50" y1="${yVal}" x2="${svgWidth - 10}" y2="${yVal}" stroke="var(--border-color)" stroke-dasharray="3,3" stroke-width="1" />
      <text x="40" y="${yVal + 4}" fill="var(--text-light)" font-size="9" text-anchor="end">$${costVal.toFixed(4)}</text>
    `;
  }
  
  timeline.forEach((item, index) => {
    const x = 60 + index * spacing;
    const barHeight = (item.total_cost / maxCost) * chartHeight;
    const y = paddingTop + chartHeight - barHeight;
    
    svgContent += `
      <rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}" fill="var(--accent-blue)" rx="2" style="transition: all 0.3s; opacity: 0.85;">
        <title>${esc(item.bucket)}: $${item.total_cost.toFixed(6)} (${item.trace_count} trace(s))</title>
      </rect>
    `;
    
    let label = String(item.bucket || '');
    if (label.length > 10) {
      label = label.substring(11);
    } else if (label.length === 10) {
      label = label.substring(5);
    }
    
    svgContent += `
      <text x="${x + barWidth/2}" y="${paddingTop + chartHeight + 16}" fill="var(--text-light)" font-size="9" text-anchor="middle" transform="rotate(-30, ${x + barWidth/2}, ${paddingTop + chartHeight + 16})">${esc(label)}</text>
    `;
    
    if (item.total_cost > 0) {
      svgContent += `
        <text x="${x + barWidth/2}" y="${y - 4}" fill="var(--text-main)" font-size="8" font-weight="600" text-anchor="middle">$${item.total_cost.toFixed(4)}</text>
      `;
    }
  });
  
  svgContent += `</svg>`;
  return svgContent;
}

async function renderCostTab() {
  const container = document.getElementById('settings-content');
  container.innerHTML = '<div style="color:var(--text-light); font-size:13px;">Loading cost attribution data...</div>';

  try {
    const [users, tags, providers, timeline] = await Promise.all([
      fetch(`/api/attribution/users?period=${_costPeriod}`).then(r => r.json()),
      fetch(`/api/attribution/tags?period=${_costPeriod}`).then(r => r.json()),
      fetch(`/api/attribution/providers?period=${_costPeriod}`).then(r => r.json()),
      fetch(`/api/attribution/timeline?period=${_costPeriod}&granularity=${_costPeriod === 'day' ? 'hour' : 'day'}`).then(r => r.json())
    ]);

    const periods = [
      { val: 'day', lbl: 'Day' },
      { val: 'week', lbl: 'Week' },
      { val: 'month', lbl: 'Month' },
      { val: 'all_time', lbl: 'All Time' }
    ];
    const selectorHtml = `
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:20px; border-bottom: 1px solid var(--border-color); padding-bottom:12px;">
        <h3 style="margin:0; font-size:16px; color:var(--text-main);">Cost Attribution</h3>
        <div style="display:flex; gap:6px; background:var(--bg-tertiary); padding:2px; border-radius:6px; border:1px solid var(--border-color);">
          ${periods.map(p => {
            const active = _costPeriod === p.val;
            const bg = active ? 'var(--bg-primary)' : 'none';
            const col = active ? 'var(--text-main)' : 'var(--text-light)';
            const weight = active ? '600' : '400';
            const shadow = active ? 'box-shadow: 0 1px 3px rgba(0,0,0,0.1);' : '';
            return `<button class="cost-period-pill" data-val="${p.val}" style="background:${bg}; border:none; border-radius:4px; color:${col}; font-weight:${weight}; font-size:12px; padding:4px 12px; cursor:pointer; transition:all 0.2s; ${shadow}">${p.lbl}</button>`;
          }).join('')}
        </div>
      </div>
    `;

    const chartHtml = `
      <div style="background:var(--bg-secondary); border:1px solid var(--border-color); border-radius:8px; padding:20px; margin-bottom:24px;">
        <h4 style="margin:0 0 12px 0; font-size:14px; color:var(--text-medium);">Spend Timeline</h4>
        <div style="height:220px; display:flex; align-items:center; justify-content:center;">
          ${generateCostChartSvg(timeline)}
        </div>
      </div>
    `;

    let providerHtml = `
      <div style="flex:1; background:var(--bg-secondary); border:1px solid var(--border-color); border-radius:8px; padding:16px;">
        <h4 style="margin:0 0 12px 0; font-size:14px; color:var(--text-main);">By Provider</h4>
        <table style="width:100%; border-collapse:collapse; font-size:13px; text-align:left;">
          <thead>
            <tr style="border-bottom:1px solid var(--border-color); color:var(--text-light);">
              <th style="padding:8px 4px;">Provider</th>
              <th style="padding:8px 4px; text-align:right;">Traces</th>
              <th style="padding:8px 4px; text-align:right;">Total Cost</th>
            </tr>
          </thead>
          <tbody>
            ${providers.length === 0 ? `
              <tr><td colspan="3" style="text-align:center; padding:12px; color:var(--text-light);">No data</td></tr>
            ` : providers.map(p => `
              <tr style="border-bottom:1px solid var(--border-color); color:var(--text-main);">
                <td style="padding:8px 4px; font-weight:600; text-transform:capitalize;">${esc(p.provider)}</td>
                <td style="padding:8px 4px; text-align:right; font-family:var(--font-mono);">${p.trace_count}</td>
                <td style="padding:8px 4px; text-align:right; font-family:var(--font-mono); color:var(--accent-green); font-weight:600;">$${p.total_cost.toFixed(4)}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    `;

    let tagHtml = `
      <div style="flex:1; background:var(--bg-secondary); border:1px solid var(--border-color); border-radius:8px; padding:16px;">
        <h4 style="margin:0 0 12px 0; font-size:14px; color:var(--text-main);">By Tag</h4>
        <table style="width:100%; border-collapse:collapse; font-size:13px; text-align:left;">
          <thead>
            <tr style="border-bottom:1px solid var(--border-color); color:var(--text-light);">
              <th style="padding:8px 4px;">Tag</th>
              <th style="padding:8px 4px; text-align:right;">Traces</th>
              <th style="padding:8px 4px; text-align:right;">Total Cost</th>
            </tr>
          </thead>
          <tbody>
            ${tags.length === 0 ? `
              <tr><td colspan="3" style="text-align:center; padding:12px; color:var(--text-light);">No data</td></tr>
            ` : tags.map(t => `
              <tr style="border-bottom:1px solid var(--border-color); color:var(--text-main);">
                <td style="padding:8px 4px;"><span style="background:var(--bg-tertiary); color:var(--text-medium); font-size:11px; padding:2px 6px; border-radius:4px; border:1px solid var(--border-color); font-weight:500;">${esc(t.tag)}</span></td>
                <td style="padding:8px 4px; text-align:right; font-family:var(--font-mono);">${t.trace_count}</td>
                <td style="padding:8px 4px; text-align:right; font-family:var(--font-mono); color:var(--accent-green); font-weight:600;">$${t.total_cost.toFixed(4)}</td>
              </tr>
            `).join('')}
          </tbody>
        </table>
      </div>
    `;

    let userHtml = '';
    if (users && users.length > 0) {
      userHtml = `
        <div style="background:var(--bg-secondary); border:1px solid var(--border-color); border-radius:8px; padding:16px; margin-top:24px;">
          <h4 style="margin:0 0 12px 0; font-size:14px; color:var(--text-main);">By User</h4>
          <table style="width:100%; border-collapse:collapse; font-size:13px; text-align:left;">
            <thead>
              <tr style="border-bottom:1px solid var(--border-color); color:var(--text-light);">
                <th style="padding:8px 4px;">User ID</th>
                <th style="padding:8px 4px; text-align:right;">Traces</th>
                <th style="padding:8px 4px; text-align:right;">Total Cost</th>
              </tr>
            </thead>
            <tbody>
              ${users.map(u => `
                <tr style="border-bottom:1px solid var(--border-color); color:var(--text-main);">
                  <td style="padding:8px 4px; font-weight:600; font-family:var(--font-mono);">${esc(u.user_id)}</td>
                  <td style="padding:8px 4px; text-align:right; font-family:var(--font-mono);">${u.trace_count}</td>
                  <td style="padding:8px 4px; text-align:right; font-family:var(--font-mono); color:var(--accent-green); font-weight:600;">$${u.total_cost.toFixed(4)}</td>
                </tr>
              `).join('')}
            </tbody>
          </table>
        </div>
      `;
    }

    container.innerHTML = `
      ${selectorHtml}
      ${chartHtml}
      <div style="display:flex; gap:24px; flex-wrap:wrap;">
        ${providerHtml}
        ${tagHtml}
      </div>
      ${userHtml}
    `;

    Array.from(container.querySelectorAll('.cost-period-pill')).forEach(btn => {
      btn.addEventListener('click', () => {
        _costPeriod = btn.dataset.val;
        renderCostTab();
      });
    });

  } catch (err) {
    container.innerHTML = `<div style="color:var(--accent-red); font-size:13px;">Error: ${esc(err.message)}</div>`;
  }
}

async function refreshAlertsBell() {
  try {
    const res = await fetch('/api/alerts?acknowledged=0');
    if (!res.ok) return;
    const alerts = await res.json();
    
    const badge = document.getElementById('alerts-badge-count');
    if (badge) {
      if (alerts.length > 0) {
        badge.textContent = alerts.length;
        badge.style.display = 'flex';
      } else {
        badge.style.display = 'none';
      }
    }
    
    const listContainer = document.getElementById('alerts-bell-list');
    if (listContainer) {
      if (alerts.length === 0) {
        listContainer.innerHTML = '<div style="padding:16px; color:var(--text-light); text-align:center; font-size:12px;">No unacknowledged alerts</div>';
      } else {
        listContainer.innerHTML = alerts.map(a => {
          const timeStr = new Date(a.triggered_at + 'Z').toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'});
          const isAnomaly = a.alert_type === 'anomaly';
          const badgeBg = isAnomaly ? 'rgba(239, 68, 68, 0.15)' : 'rgba(245, 158, 11, 0.15)';
          const badgeColor = isAnomaly ? 'var(--accent-red)' : 'var(--accent-orange)';
          const typeLbl = isAnomaly ? 'Anomaly' : 'Budget';
          
          return `
            <div style="padding:10px 16px; border-bottom:1px solid var(--border-color); display:flex; justify-content:space-between; align-items:start; gap:12px;">
              <div style="flex:1;">
                <div style="display:flex; gap:6px; align-items:center; margin-bottom:4px;">
                  <span style="background:${badgeBg}; color:${badgeColor}; font-size:9px; font-weight:700; padding:1px 4px; border-radius:4px; text-transform:uppercase;">${typeLbl}</span>
                  <span style="font-size:10px; color:var(--text-light);">${timeStr}</span>
                </div>
                <p style="margin:0; font-size:12px; color:var(--text-main); font-weight:500; line-height:1.4;">${esc(a.message)}</p>
              </div>
              <button class="btn-primary btn-bell-ack-alert" data-id="${esc(a.alert_id)}" style="padding:3px 6px; font-size:10px; flex-shrink:0;">Ack</button>
            </div>
          `;
        }).join('');
        
        Array.from(listContainer.querySelectorAll('.btn-bell-ack-alert')).forEach(btn => {
          btn.addEventListener('click', async (e) => {
            e.stopPropagation();
            const id = btn.dataset.id;
            try {
              const res = await fetch(`/api/budgets/alerts/${id}/acknowledge`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' }
          });
              if (!res.ok) throw new Error(await res.text());
              await refreshAlertsBell();
              const activeSubtab = document.querySelector('.settings-tab.active');
              if (activeSubtab && activeSubtab.dataset.tab === 'Budgets') {
                renderBudgetsTab();
              }
            } catch (err) {
              alert('Error acknowledging alert: ' + err.message);
            }
          });
        });
      }
    }
  } catch (e) {
    console.error('Error refreshing alerts bell:', e);
  }
}

async function renderRetentionTab() {
  const container = document.getElementById('settings-content');
  container.innerHTML = '<div style="color:var(--text-light); font-size:13px;">Loading retention settings...</div>';

  try {
    const res = await fetch('/api/settings/retention');
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    const days = data.retention_days;

    const statusText = days === 0 
      ? 'Retention disabled (traces kept forever)' 
      : `Traces older than <strong style="color:var(--accent-orange);">${days} days</strong> are automatically purged once per hour.`;

    container.innerHTML = `
      <div style="display: flex; flex-direction: column; gap: 24px; max-width:600px;">
        <div style="background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 8px; padding: 20px; display:flex; flex-direction:column; gap:16px;">
          <h3 style="margin: 0; font-size: 15px; color: var(--text-main); display:flex; align-items:center; gap:6px;">
            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22c5.523 0 10-4.477 10-10S17.523 2 12 2 2 6.477 2 12s4.477 10 10 10z"/><path d="M12 6v6l4 2"/></svg>
            Trace Retention Policy
          </h3>
          <p style="margin:0; font-size:13px; color:var(--text-medium);">${statusText}</p>
          
          <form id="form-save-retention" style="display:flex; flex-direction:column; gap:12px; margin-top:8px;">
            <div>
              <label style="font-size: 11px; font-weight: 700; text-transform: uppercase; color: var(--text-light); display: block; margin-bottom: 6px;">Retention Period (Days)</label>
              <div style="display:flex; gap:10px;">
                <input type="number" id="input-retention-days" min="0" value="${days}" required style="width: 120px; background: var(--bg-tertiary); color: var(--text-main); border: 1px solid var(--border-color); border-radius: 4px; padding: 6px 10px; font-size: 13px;">
                <button type="submit" class="btn-primary" style="padding: 6px 16px;">Save Settings</button>
              </div>
              <span style="font-size:11px; color:var(--text-light); display:block; margin-top:4px;">Set to 0 to retain all traces indefinitely.</span>
            </div>
          </form>
        </div>

        <div style="background: var(--bg-secondary); border: 1px solid var(--border-color); border-radius: 8px; padding: 20px; display:flex; flex-direction:column; gap:16px;">
          <h3 style="margin: 0; font-size: 15px; color: var(--text-main); display:flex; align-items:center; gap:6px;">
            <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/></svg>
            Manual Database Purge
          </h3>
          <p style="margin:0; font-size:13px; color:var(--text-medium);">Trigger an immediate cleanup of traces older than your configured retention window.</p>
          
          <div style="display:flex; gap:12px; margin-top:8px;">
            <button id="btn-retention-preview" class="btn-secondary" style="padding: 6px 16px;">Preview Purge</button>
            <button id="btn-retention-purge-now" class="btn-secondary" style="padding: 6px 16px; color:var(--accent-red); border-color:var(--accent-red);">Purge Now</button>
          </div>
          
          <div id="retention-action-result" style="display:none; font-size:12px; padding:12px; border-radius:6px; background:var(--bg-tertiary); border:1px solid var(--border-color); color:var(--text-medium);"></div>
        </div>
      </div>
    `;

    document.getElementById('form-save-retention').addEventListener('submit', async (e) => {
      e.preventDefault();
      const val = parseInt(document.getElementById('input-retention-days').value, 10);
      try {
        const saveRes = await fetch('/api/settings/retention', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ retention_days: val })
        });
        if (!saveRes.ok) throw new Error(await saveRes.text());
        alert('Retention settings saved successfully.');
        renderRetentionTab();
      } catch (err) {
        alert('Error saving settings: ' + err.message);
      }
    });

    document.getElementById('btn-retention-preview').addEventListener('click', async () => {
      const resultDiv = document.getElementById('retention-action-result');
      resultDiv.style.display = 'none';
      resultDiv.innerHTML = 'Calculating...';
      try {
        const previewRes = await fetch('/api/retention/purge', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ dry_run: true })
        });
        if (!previewRes.ok) throw new Error(await previewRes.text());
        const info = await previewRes.json();
        resultDiv.style.display = 'block';
        if (info.retention_days === 0) {
          resultDiv.innerHTML = `<span style="color:var(--text-light); font-weight:600;">No purge possible: Keep forever is enabled.</span>`;
        } else {
          resultDiv.innerHTML = `
            <div style="font-weight:600; color:var(--text-main); margin-bottom:6px;">Preview Results:</div>
            <div>This would delete <strong style="color:var(--accent-red);">${info.deleted}</strong> trace(s) older than ${info.retention_days} days.</div>
            <div style="font-size:11px; color:var(--text-light); margin-top:4px;">Affected dependent records: ${info.cascaded.annotations} annotations, ${info.cascaded.eval_results} evaluation results.</div>
          `;
        }
      } catch (err) {
        resultDiv.style.display = 'block';
        resultDiv.innerHTML = `<span style="color:var(--accent-red);">Error: ${esc(err.message)}</span>`;
      }
    });

    document.getElementById('btn-retention-purge-now').addEventListener('click', async () => {
      const resultDiv = document.getElementById('retention-action-result');
      resultDiv.style.display = 'none';
      
      if (!confirm('Are you sure you want to permanently delete all traces older than the retention window? This action is destructive.')) {
        return;
      }
      
      resultDiv.style.display = 'block';
      resultDiv.innerHTML = 'Executing purge...';
      try {
        const purgeRes = await fetch('/api/retention/purge', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ dry_run: false })
        });
        if (!purgeRes.ok) throw new Error(await purgeRes.text());
        const info = await purgeRes.json();
        if (info.retention_days === 0) {
          resultDiv.innerHTML = `<span style="color:var(--text-light); font-weight:600;">No purge executed: Keep forever is enabled.</span>`;
        } else {
          resultDiv.innerHTML = `
            <div style="font-weight:600; color:var(--accent-green); margin-bottom:6px;">Purge Complete!</div>
            <div>Successfully deleted <strong style="color:var(--accent-red);">${info.deleted}</strong> trace(s) older than ${info.retention_days} days.</div>
            <div style="font-size:11px; color:var(--text-light); margin-top:4px;">Cascade purged: ${info.cascaded.annotations} annotations, ${info.cascaded.eval_results} evaluation results.</div>
          `;
          await fetchData();
        }
      } catch (err) {
        resultDiv.innerHTML = `<span style="color:var(--accent-red);">Error: ${esc(err.message)}</span>`;
      }
    });

  } catch (err) {
    container.innerHTML = `<div style="color:var(--accent-red); font-size:13px;">Error loading retention settings: ${esc(err.message)}</div>`;
  }
}

// Kickoff
init();
