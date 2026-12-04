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
    renderImportReview();
  } catch (e) {
    status.innerHTML = `<span class="error-text">❌ ${impEsc(e.message || e)}</span>`;
  }
  input.disabled = false;
}

function renderImportReview() {
  const noQty = importRows.filter(r => r.quantity === null).length;
  const noRate = importRows.filter(r => r.rate === null).length;
  const hasRates = noRate < importRows.length;
  let note = `Found ${importRows.length} item${importRows.length === 1 ? '' : 's'}. Check them before adding.`;
  if (noQty) note += ` ${noQty} had no quantity (set to 1).`;
  if (noRate) note += ` ${noRate} had no rate (left blank).`;
  document.getElementById('import-status').textContent = note;

  let supplierHtml = '';
  if (importOpts.suppliers && hasRates) {
    supplierHtml = `
      <div class="form-group" style="margin-bottom:10px">
        <label>Whose rates are these? <span class="opt">(supplier / make — leave empty to skip the rates)</span></label>
        <input type="text" id="import-supplier" class="input" list="import-supplier-list" autocomplete="off"/>
        <datalist id="import-supplier-list">${importOpts.suppliers.map(s => `<option value="${impEsc(s.name)}"></option>`).join('')}</datalist>
      </div>`;
  }

  document.getElementById('import-review').innerHTML = supplierHtml + `
    <div class="import-scroll">
      <table class="data-table import-table">
        <thead><tr>
          <th style="width:28px"><input type="checkbox" checked onchange="toggleImportAll(this.checked)" aria-label="Select all"/></th>
          <th>Description</th><th style="width:80px">Unit</th><th style="width:80px">Qty</th><th style="width:100px">Rate ₹</th>
        </tr></thead>
        <tbody>${importRows.map((r, i) => `
          <tr>
            <td class="import-pick"><input type="checkbox" class="import-check" ${r.selected ? 'checked' : ''} onchange="importRows[${i}].selected=this.checked;updateImportButton()"/></td>
            <td class="import-desc"><input class="input-inline wide" value="${impEsc(r.description)}" onchange="importRows[${i}].description=this.value"/></td>
            <td data-label="Unit"><input class="input-inline narrow" value="${impEsc(r.unit)}" onchange="importRows[${i}].unit=this.value"/></td>
            <td data-label="Qty"><input class="input-inline narrow right" type="number" min="0" step="any" value="${r.quantity ?? 1}" onchange="importRows[${i}].quantity=parseFloat(this.value)||0"/></td>
            <td data-label="Rate ₹"><input class="input-inline narrow right" type="number" min="0" step="any" value="${r.rate ?? ''}" onchange="importRows[${i}].rate=parseFloat(this.value)||null"/></td>
          </tr>`).join('')}
        </tbody>
      </table>
    </div>`;
  updateImportButton();
}

function toggleImportAll(checked) {
  importRows.forEach(r => r.selected = checked);
  document.querySelectorAll('.import-check').forEach(c => c.checked = checked);
  updateImportButton();
}

function updateImportButton() {
  const n = importRows.filter(r => r.selected).length;
  const btn = document.getElementById('import-add');
  btn.disabled = !n;
  btn.textContent = n ? `Add ${n} item${n === 1 ? '' : 's'}` : 'Add items';
}

async function confirmImport() {
  const items = importRows
    .filter(r => r.selected && r.description.trim())
    .map(r => ({...r, quantity: r.quantity ?? 1}));
  const supplier = document.getElementById('import-supplier')?.value.trim() || '';
  document.getElementById('import-add').disabled = true;
  const ok = await importOpts.onAdd(items, supplier);
  if (ok === false) { updateImportButton(); return; }
  closeModal('modal-import');
  showToast(`Added ${items.length} item${items.length === 1 ? '' : 's'} — remember to save`);
}
