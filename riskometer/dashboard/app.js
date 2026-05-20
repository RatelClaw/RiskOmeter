/**
 * RiskOmeter Dashboard — Leaflet map + live data polling
 */

const API = '';  // Same origin
let map, markerLayer = {};
let allRegions = [];
let allEvents = [];
let meaFilter = false;
let feedFilter = 'all';
let selectedRegionId = null;
let selectedRegionName = null;
let _mapRefreshing = false;  // suppresses feed re-filter when updateMap reopens a popup

// ── Color helpers ─────────────────────────────────────────────────────────
const RISK_COLORS = {
  R0: '#22c55e', R1: '#84cc16', R2: '#eab308',
  R3: '#f97316', R4: '#f87171', R5: '#991b1b'
};
const RISK_RADIUS = { R0: 10, R1: 12, R2: 14, R3: 16, R4: 20, R5: 24 };

function riskColor(level) { return RISK_COLORS[level] || '#6b7280'; }
function sevClass(s) {
  const n = Math.round(s);
  return `sev-${Math.min(5, Math.max(1, n))}`;
}
function badgeClass(level) { return `badge-${(level || 'r0').toLowerCase()}`; }

// ── Map initialisation ────────────────────────────────────────────────────
function initMap() {
  map = L.map('map', {
    center: [25, 45],   // Middle East centered
    zoom: 4,
    zoomControl: true,
    preferCanvas: true,
  });

  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '© OpenStreetMap',
    maxZoom: 10,
  }).addTo(map);
}

// ── Region markers ────────────────────────────────────────────────────────
function updateMap(regions) {
  // Track which popup was open so we can reopen it after rebuilding markers
  const openRegionId = Object.entries(markerLayer).find(([, m]) => m.isPopupOpen())?.[0];

  // Remove old markers
  Object.values(markerLayer).forEach(m => map.removeLayer(m));
  markerLayer = {};

  regions.forEach(feature => {
    const props = feature.properties;
    const [lon, lat] = feature.geometry.coordinates;
    if (!lat || !lon) return;

    const color = riskColor(props.risk_level);
    const radius = RISK_RADIUS[props.risk_level] || 12;
    const isR5 = props.risk_level === 'R5';
    const isMEA = props.is_mea;

    const circle = L.circleMarker([lat, lon], {
      radius,
      fillColor: color,
      color: isMEA ? '#f59e0b' : color,
      weight: isMEA ? 2 : 1,
      opacity: 0.9,
      fillOpacity: isR5 ? 0.85 : 0.65,
    });

    // Add pulsing effect for R4/R5 via CSS class (workaround with SVG element)
    if (props.risk_level === 'R4' || isR5) {
      circle.on('add', () => {
        const el = circle.getElement();
        if (el) el.style.filter = `drop-shadow(0 0 ${isR5 ? '8' : '5'}px ${color})`;
      });
    }

    circle.bindPopup(buildPopup(props), { maxWidth: 340 });
    circle.on('popupopen', () => {
      loadTopEvents(props.region_id);
      // Skip feed re-filter when updateMap silently reopens a popup during map refresh
      if (!_mapRefreshing) {
        filterFeedByRegion(props.region_id, props.name);
      }
    });
    // No popupclose handler — filter only clears via the × badge
    circle.addTo(map);
    markerLayer[props.region_id] = circle;
  });

  // Silently reopen popup that was open before the map rebuilt
  if (openRegionId && markerLayer[openRegionId]) {
    _mapRefreshing = true;
    markerLayer[openRegionId].openPopup();
    _mapRefreshing = false;
  }
}

function buildPopup(p) {
  const cloud = (p.cloud_regions || []).slice(0, 3).join(', ');
  const trend = p.trend === 'escalating' ? '↑ Escalating' :
                p.trend === 'de-escalating' ? '↓ De-escalating' : '→ Stable';
  const mea = p.is_mea ? '<span style="color:#f59e0b;font-size:0.7rem;font-weight:700;">● MEA PRIORITY</span>' : '';

  // AI assessment block
  let aiBlock = '';
  if (p.ai_assessment) {
    const conf = p.ai_confidence != null ? p.ai_confidence : 0.5;
    const confPct = Math.round(conf * 100);
    const confColor = conf >= 0.7 ? '#22c55e' : conf >= 0.4 ? '#eab308' : '#f87171';
    const baselineTag = p.is_baseline_only
      ? '<span style="color:#f87171;font-size:0.65rem;font-weight:700;margin-left:0.4rem">⚠ FLOOR ONLY</span>'
      : '';
    aiBlock = `
      <div class="ai-assess-block">
        <div class="ai-assess-header">
          <span class="ai-assess-label">AI Assessment</span>
          ${baselineTag}
          <span class="ai-conf-pill" style="background:${confColor}22;color:${confColor}">${confPct}% confidence</span>
        </div>
        <div class="ai-assess-text">${escHtml(p.ai_assessment)}</div>
      </div>`;
  }

  return `
    <div class="popup-content">
      <h3>${p.name} ${mea}</h3>
      <div class="popup-grid">
        <span class="pk">Risk Level</span>
        <span class="pv" style="color:${riskColor(p.risk_level)}">${p.risk_level} — ${p.risk_score.toFixed(2)}</span>
        <span class="pk">Events (24h)</span>
        <span class="pv">${p.event_count_24h}</span>
        <span class="pk">Main Event</span>
        <span class="pv">${p.dominant_event_type || '—'}</span>
        <span class="pk">Trend</span>
        <span class="pv">${trend}</span>
        <span class="pk">Cloud</span>
        <span class="pv" style="font-size:0.72rem">${cloud || '—'}</span>
        <span class="pk">Updated</span>
        <span class="pv">${p.last_updated ? timeSince(p.last_updated) : '—'}</span>
      </div>
      ${aiBlock}
      <div id="drivers-${p.region_id}" class="popup-drivers">
        <span style="color:var(--text-muted);font-size:0.7rem">Loading drivers…</span>
      </div>
    </div>`;
}

async function loadTopEvents(regionId) {
  const container = document.getElementById(`drivers-${regionId}`);
  if (!container) return;
  try {
    const res = await fetch(`${API}/api/regions/${regionId}/top-events?limit=5`);
    if (!res.ok) { container.innerHTML = ''; return; }
    const data = await res.json();
    const items = data.events || [];
    if (!items.length) { container.innerHTML = ''; return; }
    container.innerHTML = `<div class="drivers-label">Top Risk Drivers</div>` +
      items.map(ev => `
        <div class="driver-item">
          <span class="driver-type">${ev.event_type.replace(/_/g,' ')}</span>
          <span class="driver-meta">sev ${ev.severity.toFixed(1)} · ${ev.source.replace('rss_','')}</span>
        </div>`).join('');
  } catch(e) { container.innerHTML = ''; }
}

// ── Risk Table ────────────────────────────────────────────────────────────
function updateTable(regions) {
  const tbody = document.getElementById('risk-table-body');
  const count = document.getElementById('region-count');
  const filtered = meaFilter ? regions.filter(r => r.properties.is_mea) : regions;
  count.textContent = `${filtered.length} regions`;

  if (!filtered.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="loading-cell">No data yet — triggering ingest…</td></tr>';
    return;
  }

  tbody.innerHTML = filtered.map(f => {
    const p = f.properties;
    const tClass = p.trend === 'escalating' ? 'trend-up' : p.trend === 'de-escalating' ? 'trend-down' : 'trend-stable';
    const tIcon = p.trend === 'escalating' ? '↑' : p.trend === 'de-escalating' ? '↓' : '→';
    const cloud = (p.cloud_regions || []).slice(0, 2).map(c =>
      `<span class="cloud-pill">${c.replace('aws:', '').replace('gcp:', '').replace('azure:', '')}</span>`
    ).join('');
    const mea = p.is_mea ? '<span class="mea-tag">MEA</span>' : '';
    return `
      <tr onclick="focusRegion('${p.region_id}', ${f.geometry.coordinates[1]}, ${f.geometry.coordinates[0]})">
        <td><span class="region-name">${p.name}</span>${mea}</td>
        <td><span class="risk-badge ${badgeClass(p.risk_level)}">${p.risk_level}</span></td>
        <td><span class="risk-score">${p.risk_score.toFixed(2)}</span></td>
        <td>${p.event_count_24h}</td>
        <td class="${tClass}">${tIcon}</td>
        <td><div class="cloud-pills">${cloud || '<span style="color:var(--text-muted)">—</span>'}</div></td>
      </tr>`;
  }).join('');
}

function focusRegion(regionId, lat, lon, regionName) {
  map.setView([lat, lon], 6, { animate: true });
  const marker = markerLayer[regionId];
  if (marker) marker.openPopup();
  // popupopen handler will call filterFeedByRegion
}

// ── Event Feed ────────────────────────────────────────────────────────────
function renderEventFeed(events) {
  const feed = document.getElementById('event-feed');
  let filtered = events;
  if (feedFilter === 'mea') filtered = events.filter(e => e.is_mea);
  if (feedFilter === 'high') filtered = events.filter(e => e.severity >= 4);

  if (!filtered.length) {
    feed.innerHTML = '<div class="loading-cell">No events matching filter</div>';
    return;
  }

  feed.innerHTML = filtered.slice(0, 40).map(ev => {
    const sev = Math.round(ev.severity);
    const meaCls = ev.is_mea ? 'is-mea' : (sev >= 4 ? 'sev-high' : '');
    const src = ev.source.replace('rss_', '').toUpperCase();
    return `
      <div class="event-item ${meaCls}" ${ev.url ? `onclick="window.open('${ev.url}','_blank')"` : ''}>
        <div class="event-sev ${sevClass(ev.severity)}">${sev}</div>
        <div class="event-body">
          <div class="event-title" title="${escHtml(ev.title)}">${escHtml(ev.title)}</div>
          <div class="event-meta">
            <span class="event-source">${src}</span>
            <span>${ev.event_type}</span>
            <span>${ev.region_id || '—'}</span>
            <span>${ev.ingested_at ? timeSince(ev.ingested_at) : ''}</span>
          </div>
        </div>
      </div>`;
  }).join('');
}

function filterFeed(type, btn) {
  feedFilter = type;
  document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  renderEventFeed(allEvents);
}

async function filterFeedByRegion(regionId, regionName) {
  selectedRegionId = regionId;
  selectedRegionName = regionName;
  _showRegionBadge(regionName);
  try {
    const res = await fetch(`${API}/api/events?region_id=${encodeURIComponent(regionId)}&limit=100&hours=24`);
    const data = await res.json();
    allEvents = data.events || [];
    renderEventFeed(allEvents);
  } catch (e) { console.error(e); }
}

function clearRegionFilter() {
  selectedRegionId = null;
  selectedRegionName = null;
  _showRegionBadge(null);
  // Reload all events
  fetch(`${API}/api/events?limit=100&hours=24`)
    .then(r => r.json())
    .then(d => { allEvents = d.events || []; renderEventFeed(allEvents); })
    .catch(e => console.error(e));
}

function _showRegionBadge(name) {
  let badge = document.getElementById('region-filter-badge');
  if (!badge) return;
  if (name) {
    badge.textContent = name;
    badge.style.display = 'inline-flex';
  } else {
    badge.style.display = 'none';
  }
}

function filterMEA(checked) {
  meaFilter = checked;
  updateTable(allRegions);
  if (checked) {
    // Pan to Middle East
    map.setView([28, 45], 5, { animate: true });
  }
}

// ── Alert Banner ──────────────────────────────────────────────────────────
async function checkAlerts() {
  try {
    const res = await fetch(`${API}/api/alerts?limit=5`);
    const data = await res.json();
    const banner = document.getElementById('alert-banner');
    const recent = (data.alerts || []).filter(a => {
      const ago = (Date.now() - new Date(a.triggered_at).getTime()) / 1000 / 60;
      return ago < 30; // Last 30 minutes
    });
    if (recent.length) {
      banner.style.display = 'block';
      banner.innerHTML = '🚨 ' + recent.map(a =>
        `<strong>${a.risk_level}</strong> ALERT — ${a.region_name}: ${a.message}`
      ).join(' &nbsp;|&nbsp; ');
    } else {
      banner.style.display = 'none';
    }
  } catch (e) {}
}

// ── Cloud Impact Panel ────────────────────────────────────────────────────
function updateCloudPanel(regions) {
  const grid = document.getElementById('cloud-grid');
  // Aggregate all cloud regions with their max risk level
  const cloudMap = {};
  regions.forEach(f => {
    const p = f.properties;
    (p.cloud_regions || []).forEach(cr => {
      if (!cloudMap[cr] || scoreOf(p.risk_level) > scoreOf(cloudMap[cr].risk_level)) {
        cloudMap[cr] = { risk_level: p.risk_level, region_name: p.name };
      }
    });
  });

  const entries = Object.entries(cloudMap)
    .sort((a, b) => scoreOf(b[1].risk_level) - scoreOf(a[1].risk_level));

  if (!entries.length) {
    grid.innerHTML = '<div class="loading-cell">No cloud regions computed yet</div>';
    return;
  }

  grid.innerHTML = entries.map(([cr, meta]) => {
    const [provider, regionId] = cr.split(':');
    const elevated = scoreOf(meta.risk_level) >= 3;
    const color = riskColor(meta.risk_level);
    return `
      <div class="cloud-card ${elevated ? 'elevated' : ''}">
        <div class="cloud-provider" style="color:${elevated ? color : ''}">${(provider || '').toUpperCase()}</div>
        <div class="cloud-region-id">${regionId || cr}</div>
        <div class="cloud-risk-label">
          <span class="risk-badge ${badgeClass(meta.risk_level)}" style="font-size:0.65rem;padding:0.1rem 0.4rem">${meta.risk_level}</span>
          <span style="color:var(--text-muted);font-size:0.65rem;margin-left:0.4rem">${meta.region_name}</span>
        </div>
      </div>`;
  }).join('');
}

function scoreOf(level) {
  return { R0: 0, R1: 1, R2: 2, R3: 3, R4: 4, R5: 5 }[level] || 0;
}

// ── Health Stats ──────────────────────────────────────────────────────────
async function updateHealth() {
  try {
    const res = await fetch(`${API}/api/health`);
    const data = await res.json();
    document.getElementById('val-events').textContent = data.stats?.total_events_in_db ?? '—';
    const top = data.stats?.highest_risk_region;
    if (top && top.id) {
      document.getElementById('val-high-risk').textContent = `${top.risk_level} ${top.name}`;
    }
  } catch (e) {}
  document.getElementById('val-last-update').textContent = new Date().toLocaleTimeString();
}

// ── Manual Ingest ─────────────────────────────────────────────────────────
async function triggerIngest() {
  const btn = document.getElementById('btn-refresh');
  btn.classList.add('spinning');
  btn.disabled = true;
  try {
    await fetch(`${API}/api/ingest/now`, { method: 'POST' });
    await new Promise(r => setTimeout(r, 3000)); // Wait for ingest
    await refreshAll();
  } catch (e) {
    console.error(e);
  } finally {
    btn.classList.remove('spinning');
    btn.disabled = false;
  }
}

// ── Manual Override ───────────────────────────────────────────────────────
let selectedRiskLevel = null;

function showOverrideModal(preselectId = null) {
  const modal = document.getElementById('override-modal');
  const select = document.getElementById('override-region-select');
  
  // Populate dropdown
  select.innerHTML = '<option value="">— Select a Region —</option>' + 
    allRegions
      .sort((a, b) => a.properties.name.localeCompare(b.properties.name))
      .map(f => `<option value="${f.properties.region_id}" ${preselectId === f.properties.region_id ? 'selected' : ''}>
        ${f.properties.name} (${f.properties.region_id})
      </option>`).join('');

  modal.classList.add('active');
  selectedRiskLevel = null;
  document.querySelectorAll('.risk-opt').forEach(b => b.classList.remove('active'));
  document.getElementById('override-note').value = '';
}

function closeOverrideModal() {
  document.getElementById('override-modal').classList.remove('active');
}

function selectRisk(level, btn) {
  selectedRiskLevel = level;
  document.querySelectorAll('.risk-opt').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
}

async function submitOverride() {
  const regionId = document.getElementById('override-region-select').value;
  const note = document.getElementById('override-note').value;
  const btn = document.getElementById('btn-submit-override');

  if (!regionId || !selectedRiskLevel) {
    alert('Please select both a region and a risk level.');
    return;
  }

  btn.disabled = true;
  btn.textContent = 'Applying...';

  try {
    const res = await fetch(`${API}/api/override/risk`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        region_id: regionId,
        risk_level: selectedRiskLevel,
        note: note || 'Manual override via UI'
      })
    });

    if (res.ok) {
      closeOverrideModal();
      await refreshAll();
    } else {
      const err = await res.json();
      alert(`Error: ${err.detail || 'Failed to apply override'}`);
    }
  } catch (e) {
    alert('Network error. Check console.');
  } finally {
    btn.disabled = false;
    btn.textContent = 'Apply Override';
  }
}

// ── Main Data Refresh ─────────────────────────────────────────────────────
async function refreshAll() {
  try {
    // If a region is selected, keep the feed filtered to that region
    const eventsUrl = selectedRegionId
      ? `${API}/api/events?region_id=${encodeURIComponent(selectedRegionId)}&limit=100&hours=24`
      : `${API}/api/events?limit=100&hours=24`;

    const [regRes, evRes] = await Promise.all([
      fetch(`${API}/api/regions`),
      fetch(eventsUrl),
    ]);
    const regData = await regRes.json();
    const evData = await evRes.json();

    allRegions = regData.features || [];
    allEvents = evData.events || [];

    updateMap(allRegions);
    updateTable(allRegions);
    renderEventFeed(allEvents);
    updateCloudPanel(allRegions);
    await updateHealth();
    await checkAlerts();
  } catch (e) {
    console.error('Refresh error:', e);
  }
}

// ── Utility ───────────────────────────────────────────────────────────────
function timeSince(isoStr) {
  const d = new Date(isoStr);
  const diff = Math.floor((Date.now() - d.getTime()) / 1000);
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

function escHtml(s) {
  return (s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

// ── Bootstrap ─────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  initMap();
  refreshAll();
  // Poll every 60 seconds
  setInterval(refreshAll, 60_000);
  // Check alerts more frequently
  setInterval(checkAlerts, 30_000);

  // Close modal on outside click
  window.onclick = (e) => {
    const modal = document.getElementById('override-modal');
    if (e.target === modal) closeOverrideModal();
  };
});
