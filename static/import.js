// Shared "Import from file" flow: pick a PDF / Excel / CSV, review the rows the
// server read, then hand the ticked ones to the page. Used by quotations and
// project sheets.
//
// openImport({ onAdd(items, supplierName), suppliers: [{name}] | null })
// Passing `suppliers` asks which make the file's rates belong to.

// Vercel rejects request bodies around 4.5MB
const IMPORT_MAX_BYTES = 4 * 1024 * 1024;
let importOpts = null;
let importRows = [];
let importSheets = [];
let importSheetOn = [];

function impEsc(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
}

function openImport(opts) {
  importOpts = opts;
  importRows = [];
  document.getElementById('modal-import')?.remove();
  document.body.insertAdjacentHTML('beforeend', `
    <div id="modal-import" class="modal">
      <div class="modal-box modal-wide">
        <div class="modal-header">
          <h3>Import items from a file</h3>
          <button class="btn-icon" onclick="closeModal('modal-import')">✕</button>
        </div>
        <input type="file" id="import-file" class="input" accept=".pdf,.xlsx,.xlsm,.xls,.csv" onchange="readImportFile()"/>
        <div id="import-status" class="upload-status">PDF, Excel or CSV. Nothing is added until you check the rows.</div>
        <div id="import-review"></div>
        <div class="modal-actions">
          <button class="btn btn-outline" onclick="closeModal('modal-import')">Cancel</button>
          <button class="btn btn-primary" id="import-add" onclick="confirmImport()" disabled>Add items</button>
        </div>
      </div>
    </div>`);
}

async function readImportFile() {
  const input = document.getElementById('import-file');
  const file = input.files[0];
  if (!file) return;
  const status = document.getElementById('import-status');
  const review = document.getElementById('import-review');
  review.innerHTML = '';
  importRows = [];
  updateImportButton();
  if (file.size > IMPORT_MAX_BYTES) {
    status.innerHTML = '<span class="error-text">❌ File is over 4 MB. Split it into smaller files.</span>';
    return;
  }
  status.innerHTML = '<span class="uploading">⏳ Reading file… PDFs can take a minute</span>';
  input.disabled = true;
  try {
    const fd = new FormData();
    fd.append('file', file);
    const r = await fetch('/api/import/items', {method: 'POST', body: fd});
    const text = await r.text();
    let data;
    try { data = JSON.parse(text); }
    catch (e) { throw new Error(`unexpected server response (HTTP ${r.status})`); }
    if (data.error) throw new Error(data.error);
    importRows = data.items.map(i => ({...i, selected: true}));
    importSheets = data.sheets;
    // Only the first sheet with items starts ticked, so old or reference
    // sheets aren't added without anyone noticing.
    const first = importSheets.findIndex(s => s.count);
    importSheetOn = importSheets.map((s, i) => i === first);
    renderImportReview();
  } catch (e) {
    status.innerHTML = `<span class="error-text">❌ ${impEsc(e.message || e)}</span>`;
  }
  input.disabled = false;
}

// Rows from ticked sheets: these are what the Add button takes
function chosenImportRows() {
  return importRows.filter(r => r.selected && importSheetOn[r.sheet]);
}

function renderImportSheets() {
  if (importSheets.length < 2) return '';
  const options = importSheets.map((s, i) => {
    const info = s.count ? `${s.count} item${s.count === 1 ? '' : 's'}` : (s.readable ? 'no items' : "couldn't read");
    return `<label class="import-sheet${s.count ? '' : ' is-empty'}">
      <input type="checkbox" ${importSheetOn[i] ? 'checked' : ''} ${s.count ? '' : 'disabled'} onchange="importSheetOn[${i}]=this.checked;refreshImportReview()"/>
      ${impEsc(s.name)} <span class="opt">(${info})</span></label>`;
  }).join('');
  return `
    <div class="form-group" style="margin:10px 0">
      <label>Which sheets?</label>
      <div class="import-sheets">${options}</div>
    </div>
    <input type="search" id="import-search" class="input" placeholder="Search rows…" oninput="refreshImportReview()" style="margin-bottom:8px"/>`;
}

function renderImportReview() {
  const hasRates = importRows.some(r => r.rate !== null);
  let supplierHtml = '';
  if (importOpts.suppliers && hasRates) {
    supplierHtml = `
      <div class="form-group" style="margin-bottom:10px">
        <label>Whose rates are these? <span class="opt">(supplier / make — leave empty to skip the rates)</span></label>
        <input type="text" id="import-supplier" class="input" list="import-supplier-list" autocomplete="off"/>
        <datalist id="import-supplier-list">${importOpts.suppliers.map(s => `<option value="${impEsc(s.name)}"></option>`).join('')}</datalist>
      </div>`;
  }

  document.getElementById('import-review').innerHTML = supplierHtml + renderImportSheets() + `
    <div class="import-scroll">
      <table class="data-table import-table">
        <thead><tr>
          <th style="width:28px"><input type="checkbox" id="import-all" onchange="toggleImportAll(this.checked)" aria-label="Select all shown"/></th>
          <th>Description</th><th style="width:80px">Unit</th><th style="width:80px">Qty</th><th style="width:100px">Rate ₹</th>
        </tr></thead>
        <tbody>${importRows.map((r, i) => `
          <tr data-row="${i}">
            <td class="import-pick"><input type="checkbox" class="import-check" ${r.selected ? 'checked' : ''} onchange="importRows[${i}].selected=this.checked;refreshImportReview()"/></td>
            <td class="import-desc"><input class="input-inline wide" value="${impEsc(r.description)}" onchange="importRows[${i}].description=this.value"/></td>
            <td data-label="Unit"><input class="input-inline narrow" value="${impEsc(r.unit)}" onchange="importRows[${i}].unit=this.value"/></td>
            <td data-label="Qty"><input class="input-inline narrow right" type="number" min="0" step="any" value="${r.quantity ?? 1}" onchange="importRows[${i}].quantity=parseFloat(this.value)||0"/></td>
            <td data-label="Rate ₹"><input class="input-inline narrow right" type="number" min="0" step="any" value="${r.rate ?? ''}" onchange="importRows[${i}].rate=parseFloat(this.value)||null"/></td>
          </tr>`).join('')}
        </tbody>
      </table>
    </div>`;
  refreshImportReview();
}

function isImportRowShown(r) {
  const q = (document.getElementById('import-search')?.value || '').trim().toLowerCase();
  return importSheetOn[r.sheet] && (!q || `${r.description} ${r.code}`.toLowerCase().includes(q));
}

// Shows/hides rows in place (so typed edits survive) and updates the summary
function refreshImportReview() {
  document.querySelectorAll('.import-table tbody tr').forEach(tr => {
    const r = importRows[tr.dataset.row];
    tr.classList.toggle('hidden', !isImportRowShown(r));
    tr.querySelector('.import-check').checked = r.selected;
  });
  const shown = importRows.filter(isImportRowShown);
  const all = document.getElementById('import-all');
  all.checked = shown.length > 0 && shown.every(r => r.selected);
  all.indeterminate = !all.checked && shown.some(r => r.selected);

  const rows = importRows.filter(r => importSheetOn[r.sheet]);
  const noQty = rows.filter(r => r.quantity === null).length;
  const noRate = rows.filter(r => r.rate === null).length;
  let note = `Found ${rows.length} item${rows.length === 1 ? '' : 's'}. Check them before adding.`;
  if (noQty) note += ` ${noQty} had no quantity (set to 1).`;
  if (noRate) note += ` ${noRate} had no rate (left blank).`;
  if (importSheets.some((s, i) => s.truncated && importSheetOn[i])) {
    note += ' ⚠ Only the first 1,000 items of a sheet are read — split larger lists.';
  }
  document.getElementById('import-status').textContent = note;
  updateImportButton();
}

function toggleImportAll(checked) {
  importRows.filter(isImportRowShown).forEach(r => r.selected = checked);
  refreshImportReview();
}

function updateImportButton() {
  const n = chosenImportRows().length;
  const btn = document.getElementById('import-add');
  btn.disabled = !n;
  btn.textContent = n ? `Add ${n} item${n === 1 ? '' : 's'}` : 'Add items';
}

async function confirmImport() {
  const items = chosenImportRows()
    .filter(r => r.description.trim())
    .map(r => ({...r, quantity: r.quantity ?? 1}));
  const supplier = document.getElementById('import-supplier')?.value.trim() || '';
  document.getElementById('import-add').disabled = true;
  const ok = await importOpts.onAdd(items, supplier);
  if (ok === false) { updateImportButton(); return; }
  closeModal('modal-import');
  showToast(`Added ${items.length} item${items.length === 1 ? '' : 's'} — remember to save`);
}
