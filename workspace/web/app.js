const state = {
  workorders: [],
  inventory: [],
  serverSeq: 0,
  hubFilter: "",
  statusFilter: "",
};

const NEXT_STATUS = {
  open: "assigned",
  assigned: "in_progress",
  in_progress: "completed",
  completed: "open",
};

const els = {
  hubFilter: document.getElementById("hub-filter"),
  statusFilter: document.getElementById("status-filter"),
  statOrders: document.getElementById("stat-orders"),
  statSkus: document.getElementById("stat-skus"),
  statSeq: document.getElementById("stat-seq"),
  woTbody: document.getElementById("wo-tbody"),
  invPanel: document.getElementById("inventory-panel"),
  invTbody: document.getElementById("inventory-tbody"),
  banner: document.getElementById("status-banner"),
  createModal: document.getElementById("create-modal"),
  createForm: document.getElementById("create-wo-form"),
  skuSelect: document.getElementById("input-sku"),
  detailModal: document.getElementById("detail-modal"),
  detailBody: document.getElementById("detail-body"),
};

function showBanner(msg) {
  els.banner.textContent = msg;
  els.banner.classList.remove("hidden");
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function fetchWorkOrders() {
  const params = new URLSearchParams();
  if (state.hubFilter) params.set("hub", state.hubFilter);
  if (state.statusFilter) params.set("status", state.statusFilter);
  const query = params.toString() ? `?${params.toString()}` : "";
  const resp = await fetch(`/api/v1/workorders${query}`);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const data = await resp.json();
  state.workorders = data.items || [];
  state.serverSeq = data.server_seq || 0;
  renderWorkOrders();
}

async function fetchInventory() {
  const resp = await fetch("/api/v1/inventory");
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const data = await resp.json();
  state.inventory = data.items || [];
  renderInventory();
}

function renderWorkOrders() {
  els.statOrders.textContent = String(state.workorders.length);
  els.statSeq.textContent = String(state.serverSeq);

  els.woTbody.innerHTML = state.workorders
    .map((wo) => {
      const partsCount = Array.isArray(wo.parts_list) ? wo.parts_list.length : (wo.parts_count || 0);
      const nextSt = NEXT_STATUS[wo.status] || "assigned";
      return `
        <tr data-wo-id="${escapeHtml(wo.id)}">
          <td><strong>${escapeHtml(wo.code)}</strong></td>
          <td>${escapeHtml(wo.title)}</td>
          <td>${escapeHtml(wo.hub)}</td>
          <td class="prio-${escapeHtml(wo.priority)}">${escapeHtml(wo.priority)}</td>
          <td><span class="badge badge-${escapeHtml(wo.status)}">${escapeHtml(wo.status)}</span></td>
          <td>${escapeHtml(wo.assignee)}</td>
          <td>${partsCount}</td>
          <td>v${wo.version} / #${wo.seq}</td>
          <td>
            <div class="row-actions">
              <button type="button" class="btn btn-small" data-action="advance" data-id="${escapeHtml(wo.id)}" data-next="${nextSt}" data-ver="${wo.version}">
                Advance Status
              </button>
              <button type="button" class="btn btn-small" data-action="detail" data-id="${escapeHtml(wo.id)}">
                Details
              </button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function renderInventory() {
  els.statSkus.textContent = String(state.inventory.length);
  els.invTbody.innerHTML = state.inventory
    .map(
      (it) => `
      <tr>
        <td><strong>${escapeHtml(it.sku)}</strong></td>
        <td>${escapeHtml(it.name)}</td>
        <td>${escapeHtml(it.hub)}</td>
        <td>${escapeHtml(it.category)}</td>
        <td>${it.available_qty}</td>
        <td>${it.reserved_qty}</td>
      </tr>
    `
    )
    .join("");

  const currentVal = els.skuSelect.value;
  els.skuSelect.innerHTML =
    '<option value="">None</option>' +
    state.inventory
      .map(
        (it) =>
          `<option value="${escapeHtml(it.sku)}">${escapeHtml(it.sku)} - ${escapeHtml(it.name)} (avail: ${it.available_qty})</option>`
      )
      .join("");
  els.skuSelect.value = currentVal;
}

async function advanceStatus(id, nextStatus, version) {
  const resp = await fetch(`/api/v1/workorders/${encodeURIComponent(id)}/status`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      status: nextStatus,
      expected_version: Number(version),
    }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    showBanner(`Update failed: ${err.message || resp.status}`);
    return;
  }
  showBanner(`Updated ${id} to ${nextStatus}`);
  await fetchWorkOrders();
}

async function openDetail(id) {
  const resp = await fetch(`/api/v1/workorders/${encodeURIComponent(id)}`);
  if (!resp.ok) return;
  const wo = await resp.json();
  const auditHtml = (wo.audit_trail || [])
    .map((a) => `<li><code>${escapeHtml(a.timestamp)}</code> [${escapeHtml(a.actor)}] ${escapeHtml(a.detail)}</li>`)
    .join("");
  els.detailBody.innerHTML = `
    <p><strong>${escapeHtml(wo.code)}</strong> — ${escapeHtml(wo.title)}</p>
    <p>Hub: ${escapeHtml(wo.hub)} | Priority: ${escapeHtml(wo.priority)} | Status: ${escapeHtml(wo.status)} | Version: v${wo.version}</p>
    <p>${escapeHtml(wo.description)}</p>
    <h4>Audit Trail</h4>
    <ul>${auditHtml}</ul>
  `;
  els.detailModal.classList.remove("hidden");
}

els.hubFilter.addEventListener("change", () => {
  state.hubFilter = els.hubFilter.value;
  fetchWorkOrders();
});

els.statusFilter.addEventListener("change", () => {
  state.statusFilter = els.statusFilter.value;
  fetchWorkOrders();
});

document.getElementById("btn-toggle-inventory").addEventListener("click", () => {
  els.invPanel.classList.toggle("hidden");
});
document.getElementById("btn-close-inventory").addEventListener("click", () => {
  els.invPanel.classList.add("hidden");
});

document.getElementById("btn-open-create").addEventListener("click", () => {
  els.createModal.classList.remove("hidden");
});
document.getElementById("btn-close-create").addEventListener("click", () => {
  els.createModal.classList.add("hidden");
});
document.getElementById("btn-cancel-create").addEventListener("click", () => {
  els.createModal.classList.add("hidden");
});
document.getElementById("btn-close-detail").addEventListener("click", () => {
  els.detailModal.classList.add("hidden");
});

els.woTbody.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  const id = btn.dataset.id;
  if (action === "advance") {
    advanceStatus(id, btn.dataset.next, btn.dataset.ver);
  } else if (action === "detail") {
    openDetail(id);
  }
});

els.createForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(els.createForm);
  const payload = {
    title: String(fd.get("title") || "").trim(),
    hub: String(fd.get("hub") || "north-grid"),
    priority: String(fd.get("priority") || "medium"),
    assignee: String(fd.get("assignee") || "Tech-Alex-01").trim(),
    description: String(fd.get("description") || "").trim(),
    parts_list: [],
  };
  const sku = String(fd.get("sku") || "").trim();
  const qty = Number(fd.get("qty") || 1);
  if (sku) {
    payload.parts_list.push({ sku, qty });
  }
  const resp = await fetch("/api/v1/workorders", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    showBanner(`Create failed: ${err.message || resp.status}`);
    return;
  }
  const created = await resp.json();
  els.createForm.reset();
  els.createModal.classList.add("hidden");
  showBanner(`Created work order ${created.code}`);
  await Promise.all([fetchWorkOrders(), fetchInventory()]);
});

Promise.all([fetchWorkOrders(), fetchInventory()]).catch((err) => {
  showBanner(`Failed to load dashboard data: ${err.message}`);
});
