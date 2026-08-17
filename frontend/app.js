// ── Config ────────────────────────────────────────────────────────────────────
const API_BASE = (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
  ? 'http://localhost:8000'
  : '/api';  // Vercel rewrite proxies /api/* to Railway

// ── Session ───────────────────────────────────────────────────────────────────
let sessionId = localStorage.getItem('pdfMergerSession') || crypto.randomUUID();
localStorage.setItem('pdfMergerSession', sessionId);

// ── State ─────────────────────────────────────────────────────────────────────
let fileOrder = [];        // file IDs in current order
let fileRegistry = {};     // id → { id, filename, type, thumbnail_url, pending?, size? }
let uiState = 'empty';     // empty | uploading | staged | merging | done
let lastResult = null;     // last successful /merge response
const sizeByName = {};     // filename → bytes, from the browser File objects

// ── DOM refs ──────────────────────────────────────────────────────────────────
const app           = document.getElementById('app');
const titleEl       = document.getElementById('pm-title');
const subEl         = document.getElementById('pm-sub');
const dropBig       = document.getElementById('drop-big');
const dropPill      = document.getElementById('drop-pill');
const dropBigTitle  = document.getElementById('drop-big-title');
const dropBigNote   = document.getElementById('drop-big-note');
const dropBigIcon   = document.getElementById('drop-big-icon');
const fileInput     = document.getElementById('file-input');
const cardsCont     = document.getElementById('cards');
const fileList      = document.getElementById('file-list');
const actions       = document.getElementById('actions');
const foot          = document.getElementById('foot');
const fileCountEl   = document.getElementById('file-count');
const mergeBtn      = document.getElementById('merge-btn');
const mergeLabel    = document.getElementById('merge-label');
const mergeIcon     = document.getElementById('merge-icon');
const mergeSpinner  = document.getElementById('merge-spinner');
const warningBanner = document.getElementById('warning-banner');
const warningSizeEl = document.getElementById('warning-size');
const mergingBanner = document.getElementById('merging-banner');
const errorCallout  = document.getElementById('error-callout');
const errorRetry    = document.getElementById('error-retry');
const errorTitle    = document.getElementById('error-title');
const errorBody     = document.getElementById('error-body');

const CLIP_ICON = '<svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.75" stroke-linecap="round" stroke-linejoin="round"><path d="M13.234 20.252 21 12.3a3.5 3.5 0 0 0-4.95-4.95l-8.486 8.486a5.5 5.5 0 0 0 7.778 7.778l1.06-1.06"></path></svg>';
const CLOUD_ICON = '<svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.75" stroke-linecap="round" stroke-linejoin="round"><path d="M12 13v8"></path><path d="m8 17 4 4 4-4"></path><path d="M20 16.7A5 5 0 0 0 18 7h-1.26A8 8 0 1 0 4 14.9"></path></svg>';

const CARD_ICONS = {
  pdf: ['M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z', 'M14 2v5h5', 'M16 13H8', 'M16 17H8', 'M10 9H8'],
  doc: ['M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z', 'M14 2v5h5', 'M16 13H8', 'M16 17H8'],
  img: ['M3 3h18v18H3z', 'm21 15-5-5L5 21'],
  clip: ['M13.234 20.252 21 12.3a3.5 3.5 0 0 0-4.95-4.95l-8.486 8.486a5.5 5.5 0 0 0 7.778 7.778l1.06-1.06'],
};

const IMAGE_TYPES = ['jpg', 'jpeg', 'png', 'gif', 'webp', 'tif', 'tiff'];

function cardIcon(type) {
  const t = (type || '').toLowerCase();
  let kind = 'clip';
  if (t === 'pdf') kind = 'pdf';
  else if (t === 'doc' || t === 'docx' || t === 'rtf') kind = 'doc';
  else if (IMAGE_TYPES.includes(t)) kind = 'img';

  const paths = CARD_ICONS[kind].map(d => `<path d="${d}"></path>`).join('');
  const extra = kind === 'img' ? '<circle cx="9" cy="9" r="2"></circle>' : '';
  return `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.75" stroke-linecap="round" stroke-linejoin="round">${paths}${extra}</svg>`;
}

function fmtBytes(bytes) {
  if (!bytes) return '';
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function escHtml(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// ── Errors (inline callout, not alert()) ──────────────────────────────────────
const pickFiles = () => fileInput.click();

// What "Try again" does depends on what failed: re-picking files is right for a
// failed upload, but a failed merge needs the merge retried.
let retryAction = pickFiles;

function showError(title, body, onRetry = pickFiles) {
  errorTitle.textContent = title;
  errorBody.textContent = body;
  retryAction = onRetry;
  errorRetry.textContent = onRetry === pickFiles ? 'Pick files' : 'Try again';
  errorCallout.classList.remove('hidden');
}

function clearError() {
  errorCallout.classList.add('hidden');
}

document.getElementById('error-dismiss').addEventListener('click', clearError);
errorRetry.addEventListener('click', () => {
  const action = retryAction;
  clearError();
  action();
});

// ── Upload ────────────────────────────────────────────────────────────────────
async function uploadFiles(files) {
  if (!files.length) return;
  clearError();

  files.forEach(f => { sizeByName[f.name] = f.size; });

  const formData = new FormData();
  files.forEach(f => formData.append('files', f));

  const placeholderIds = files.map(f => {
    const pid = 'pending-' + crypto.randomUUID();
    fileRegistry[pid] = { id: pid, filename: f.name, pending: true };
    fileOrder.push(pid);
    return pid;
  });

  setState('uploading');

  let uploaded;
  try {
    const res = await fetch(`${API_BASE}/upload`, {
      method: 'POST',
      headers: { 'X-Session-ID': sessionId },
      body: formData,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'Upload failed' }));
      throw new Error(err.detail || 'Upload failed');
    }
    uploaded = await res.json();
  } catch (err) {
    dropPlaceholders(placeholderIds);
    showError("That upload didn't work", err.message);
    setState(fileOrder.length ? 'staged' : 'empty');
    return;
  }

  dropPlaceholders(placeholderIds);

  uploaded.forEach(f => {
    fileRegistry[f.id] = { ...f, size: sizeByName[f.filename] };
    fileOrder.push(f.id);
  });

  setState(fileOrder.length ? 'staged' : 'empty');
}

function dropPlaceholders(ids) {
  ids.forEach(pid => {
    fileOrder = fileOrder.filter(id => id !== pid);
    delete fileRegistry[pid];
  });
}

// ── Drop zone + window-wide drop ──────────────────────────────────────────────
[dropBig, dropPill].forEach(zone => {
  zone.addEventListener('click', () => fileInput.click());
});

fileInput.addEventListener('change', () => {
  uploadFiles(Array.from(fileInput.files));
  fileInput.value = '';
});

let dragDepth = 0;

function activeZone() {
  return uiState === 'empty' ? dropBig : dropPill;
}

function isFileDrag(e) {
  return Array.from(e.dataTransfer?.types || []).includes('Files');
}

window.addEventListener('dragenter', e => {
  if (!isFileDrag(e)) return;
  e.preventDefault();
  dragDepth++;
  const n = e.dataTransfer.items ? e.dataTransfer.items.length : 0;
  activeZone().classList.add('dragover');
  if (uiState === 'empty') {
    dropBigIcon.innerHTML = CLOUD_ICON;
    dropBigTitle.textContent = "Let go — we've got them";
    dropBigNote.innerHTML = n ? `${n} file${n !== 1 ? 's' : ''} ready to upload` : 'Ready to upload';
  }
});

window.addEventListener('dragover', e => {
  if (isFileDrag(e)) e.preventDefault();
});

window.addEventListener('dragleave', e => {
  if (!isFileDrag(e)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) resetDropZone();
});

window.addEventListener('drop', e => {
  if (!isFileDrag(e)) return;
  e.preventDefault();
  dragDepth = 0;
  resetDropZone();
  uploadFiles(Array.from(e.dataTransfer.files));
});

function resetDropZone() {
  dropBig.classList.remove('dragover');
  dropPill.classList.remove('dragover');
  dropBigIcon.innerHTML = CLIP_ICON;
  dropBigTitle.textContent = 'Drop your files in here';
  dropBigNote.innerHTML = 'or <u>pick them from your computer</u>';
}

// ── Render ────────────────────────────────────────────────────────────────────
function setState(next) {
  uiState = next;
  render();
}

function readyCount() {
  return fileOrder.filter(id => !fileRegistry[id]?.pending).length;
}

function render() {
  app.dataset.state = uiState;
  renderCards();
  renderChrome();
}

function renderCards() {
  cardsCont.innerHTML = '';

  fileOrder.forEach((id, idx) => {
    const f = fileRegistry[id];
    if (!f) return;

    const card = document.createElement('div');
    card.className = 'pm-card' + (f.pending ? ' pending' : '');
    card.dataset.id = id;

    if (f.pending) {
      card.innerHTML = `
        <div class="pm-thumb"><span class="pm-spinner-sm"></span></div>
        <div class="pm-card-info">
          <div class="pm-card-name">${escHtml(f.filename)}</div>
          <div class="pm-card-meta"><span class="pm-tag pm-tag-muted">reading</span></div>
        </div>`;
    } else {
      const thumbSrc = f.thumbnail_url ? `${API_BASE}${f.thumbnail_url}` : null;
      const thumb = thumbSrc
        ? `<img class="pm-thumb" src="${escHtml(thumbSrc)}" alt="${escHtml(f.filename)}" loading="lazy" />`
        : `<div class="pm-thumb"><div class="pm-thumb-icon">${cardIcon(f.type)}</div></div>`;
      const size = fmtBytes(f.size);

      card.innerHTML = `
        ${thumb}
        <div class="pm-order">${idx + 1}</div>
        <button class="pm-x" data-remove="${escHtml(id)}" title="Remove ${escHtml(f.filename)}" aria-label="Remove ${escHtml(f.filename)}">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.75" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"></path><path d="m6 6 12 12"></path></svg>
        </button>
        <div class="pm-card-info">
          <div class="pm-card-name" title="${escHtml(f.filename)}">${escHtml(f.filename)}</div>
          <div class="pm-card-meta">
            <span class="pm-tag">${escHtml((f.type || '').toLowerCase())}</span>
            ${size ? `<span class="pm-card-size">${size}</span>` : ''}
          </div>
        </div>`;

      if (uiState !== 'merging') attachDragEvents(card, id);
    }

    cardsCont.appendChild(card);
  });
}

function renderChrome() {
  const n = readyCount();
  const hasCards = fileOrder.length > 0;

  fileCountEl.textContent = uiState === 'uploading'
    ? `Uploading ${fileOrder.filter(id => fileRegistry[id]?.pending).length} files`
    : `${n} file${n !== 1 ? 's' : ''}`;

  fileList.classList.toggle('hidden', !hasCards);
  actions.classList.toggle('hidden', !hasCards);
  foot.classList.toggle('hidden', uiState !== 'staged');

  mergingBanner.classList.toggle('hidden', uiState !== 'merging');
  const overTarget = uiState === 'done' && lastResult && !lastResult.compressed_to_target;
  warningBanner.classList.toggle('hidden', !overTarget);
  if (overTarget) warningSizeEl.textContent = `${lastResult.size_mb} MB`;

  const merging = uiState === 'merging';
  mergeBtn.disabled = merging || n === 0;
  mergeSpinner.classList.toggle('hidden', !merging);
  mergeIcon.classList.toggle('hidden', merging);
  mergeLabel.textContent = merging
    ? 'Merging…'
    : (uiState === 'done' ? 'Download again' : 'Merge & download');

  if (uiState === 'done') {
    titleEl.textContent = 'Merged';
    subEl.textContent = `${lastResult.pages} page${lastResult.pages !== 1 ? 's' : ''} · ${lastResult.size_mb} MB · downloading now`;
  } else {
    titleEl.textContent = 'PDF Merger';
    if (uiState === 'merging') {
      subEl.textContent = `Stitching ${n} file${n !== 1 ? 's' : ''} together and compressing.`;
    } else if (uiState === 'staged' && n > 0) {
      subEl.textContent = `${n} file${n !== 1 ? 's' : ''}, in this order. Drag a card to move it.`;
    } else {
      subEl.textContent = 'Drop in PDFs, photos and Word docs. They come back out as one tidy, compressed PDF.';
    }
  }

  dropPill.querySelector('#drop-pill-title').textContent =
    errorCallout.classList.contains('hidden') ? 'Add more files' : 'Pick different files';
}

// ── Remove / clear ────────────────────────────────────────────────────────────
cardsCont.addEventListener('click', e => {
  const btn = e.target.closest('[data-remove]');
  if (!btn) return;
  e.stopPropagation();
  const id = btn.dataset.remove;
  fileOrder = fileOrder.filter(fid => fid !== id);
  delete fileRegistry[id];
  lastResult = null;
  setState(fileOrder.length ? 'staged' : 'empty');
});

document.getElementById('clear-btn').addEventListener('click', () => {
  fileOrder = [];
  fileRegistry = {};
  lastResult = null;
  clearError();
  setState('empty');
});

// ── Drag-and-drop reorder ─────────────────────────────────────────────────────
let dragSrcId = null;

function attachDragEvents(card, id) {
  card.draggable = true;

  card.addEventListener('dragstart', e => {
    dragSrcId = id;
    card.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
    // Marks the payload as a reorder so the window-level file-drop handler ignores it.
    e.dataTransfer.setData('text/plain', id);
  });

  card.addEventListener('dragend', () => {
    dragSrcId = null;
    card.classList.remove('dragging');
    document.querySelectorAll('.pm-card.drag-over').forEach(c => c.classList.remove('drag-over'));
  });

  card.addEventListener('dragover', e => {
    if (!dragSrcId) return;
    e.preventDefault();
    e.stopPropagation();
    e.dataTransfer.dropEffect = 'move';
    if (dragSrcId !== id) {
      document.querySelectorAll('.pm-card.drag-over').forEach(c => c.classList.remove('drag-over'));
      card.classList.add('drag-over');
    }
  });

  card.addEventListener('dragleave', () => card.classList.remove('drag-over'));

  card.addEventListener('drop', e => {
    if (!dragSrcId) return;
    e.preventDefault();
    e.stopPropagation();
    card.classList.remove('drag-over');
    if (dragSrcId === id) return;

    const srcIdx = fileOrder.indexOf(dragSrcId);
    const dstIdx = fileOrder.indexOf(id);
    if (srcIdx === -1 || dstIdx === -1) return;

    fileOrder.splice(srcIdx, 1);
    fileOrder.splice(dstIdx, 0, dragSrcId);
    render();
  });
}

// ── Name dialog ───────────────────────────────────────────────────────────────
const nameDialog = document.getElementById('name-dialog');
const nameInput  = document.getElementById('name-input');

function defaultName() {
  const p = n => String(n).padStart(2, '0');
  const d = new Date();
  return `DP REFERRAL ${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_`
       + `${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

// Resolves to the chosen name, or null if the user cancelled.
function askName() {
  nameInput.value = defaultName();
  nameDialog.showModal();
  nameInput.select();
  return new Promise(resolve => {
    nameDialog.addEventListener('close', () => {
      resolve(nameDialog.returnValue === 'ok' ? nameInput.value.trim() : null);
    }, { once: true });
  });
}

function downloadUrl(result) {
  return `${API_BASE}/download/${sessionId}/${result.job_id}?name=${encodeURIComponent(result.name)}`;
}

// ── Merge ─────────────────────────────────────────────────────────────────────
mergeBtn.addEventListener('click', async () => {
  if (uiState === 'done' && lastResult) {
    window.location.href = downloadUrl(lastResult);
    return;
  }

  const validOrder = fileOrder.filter(id => !fileRegistry[id]?.pending);
  if (validOrder.length === 0) {
    showError('Nothing to merge', 'Add at least one file first.');
    return;
  }

  const chosenName = await askName();
  if (chosenName === null) return;

  clearError();
  setState('merging');

  try {
    const res = await fetch(`${API_BASE}/merge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, order: validOrder }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: 'Merge failed' }));
      throw new Error(err.detail || 'Merge failed');
    }

    lastResult = { ...await res.json(), name: chosenName };
    setState('done');
    window.location.href = downloadUrl(lastResult);
  } catch (err) {
    showError("That merge didn't work", err.message, () => mergeBtn.click());
    setState('staged');
  }
});

render();
