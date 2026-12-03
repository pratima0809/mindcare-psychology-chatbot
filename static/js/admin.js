const alertEl = document.getElementById("global-alert");
const modalEl = document.getElementById("session-modal");
const modalBodyEl = document.getElementById("modal-body");
const modalTitleEl = document.getElementById("modal-title");

const actionModalEl = document.getElementById("action-modal");
const actionModalTitleEl = document.getElementById("action-modal-title");
const actionModalMsgEl = document.getElementById("action-modal-message");
const actionModalInputEl = document.getElementById("action-modal-input");
const actionModalFormEl = document.getElementById("action-modal-form");
const actionModalConfirmBtn = document.getElementById("action-modal-confirm");

let cachedCategories = [];

function showAlert(message, type = "success") {
  alertEl.textContent = message;
  alertEl.className = `alert show ${type === "error" ? "alert-error" : "alert-success"}`;
  setTimeout(() => {
    alertEl.classList.remove("show");
  }, 5000);
}

function openActionDialog({
  title,
  message,
  confirmLabel = "Confirm",
  danger = false,
  inputValue = null,
}) {
  return new Promise((resolve) => {
    actionModalTitleEl.textContent = title;
    actionModalMsgEl.textContent = message;
    actionModalConfirmBtn.textContent = confirmLabel;
    actionModalConfirmBtn.className = `btn btn-sm ${danger ? "btn-danger" : "btn-primary"}`;

    if (inputValue !== null) {
      actionModalInputEl.style.display = "block";
      actionModalInputEl.value = inputValue;
      actionModalInputEl.required = true;
    } else {
      actionModalInputEl.style.display = "none";
      actionModalInputEl.value = "";
      actionModalInputEl.required = false;
    }

    actionModalEl.classList.add("open");
    if (inputValue !== null) {
      setTimeout(() => actionModalInputEl.focus(), 30);
    }

    const cleanup = (result) => {
      actionModalEl.classList.remove("open");
      actionModalFormEl.removeEventListener("submit", onSubmit);
      document.getElementById("action-modal-cancel").removeEventListener("click", onCancel);
      document.getElementById("action-modal-cancel-x").removeEventListener("click", onCancel);
      resolve(result);
    };

    const onSubmit = (e) => {
      e.preventDefault();
      cleanup(inputValue !== null ? actionModalInputEl.value.trim() : true);
    };
    const onCancel = () => cleanup(null);

    actionModalFormEl.addEventListener("submit", onSubmit);
    document.getElementById("action-modal-cancel").addEventListener("click", onCancel);
    document.getElementById("action-modal-cancel-x").addEventListener("click", onCancel);
  });
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, options);
  if (res.status === 401) {
    window.location.href = "/admin/login";
    throw new Error("Unauthorized");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  return div.innerHTML;
}

// Navigation tabs
document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    const tab = btn.getAttribute("data-tab");
    document.getElementById(`tab-${tab}`).classList.add("active");
  });
});

document.getElementById("logout-btn").addEventListener("click", async () => {
  await fetch("/api/admin/logout", { method: "POST" });
  window.location.href = "/admin/login";
});

// ---------------------------------------------------------------------------
// Stats
// ---------------------------------------------------------------------------
async function loadStats() {
  const stats = await apiFetch("/api/admin/stats");
  const cardsEl = document.getElementById("stats-cards");
  cardsEl.innerHTML = `
    <div class="stat-card">
      <div class="stat-label">Total Chats</div>
      <div class="stat-value">${stats.total_chats}</div>
      <div class="stat-sub">${stats.total_chunks} indexed chunk(s)</div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Document Answered</div>
      <div class="stat-value">${stats.document_pct}%</div>
      <div class="stat-sub">${stats.document_chats} exchange(s)</div>
      <div class="bar-track"><div class="bar-fill" style="width:${stats.document_pct}%"></div></div>
    </div>
    <div class="stat-card">
      <div class="stat-label">General Fallback</div>
      <div class="stat-value">${stats.fallback_pct}%</div>
      <div class="stat-sub">${stats.fallback_chats} exchange(s)</div>
      <div class="bar-track"><div class="bar-fill warn" style="width:${stats.fallback_pct}%"></div></div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Crisis Flagged</div>
      <div class="stat-value">${stats.crisis_chats}</div>
      <div class="stat-sub">${stats.crisis_pct}% of chats</div>
      <div class="bar-track"><div class="bar-fill danger" style="width:${stats.crisis_pct}%"></div></div>
    </div>
    <div class="stat-card">
      <div class="stat-label">Knowledge Base</div>
      <div class="stat-value">${stats.total_documents}</div>
      <div class="stat-sub">docs across ${stats.total_categories} categories</div>
    </div>
  `;

  const catBody = document.getElementById("category-stats-body");
  const entries = Object.entries(stats.chats_per_category || {});
  const totalCatChats = entries.reduce((sum, [, count]) => sum + count, 0);

  if (entries.length === 0) {
    catBody.innerHTML = `<tr><td colspan="3" style="color: var(--muted);">No matched category chats yet.</td></tr>`;
  } else {
    catBody.innerHTML = entries
      .map(([cat, count]) => {
        const pct = totalCatChats ? Math.round((count / totalCatChats) * 100) : 0;
        return `
          <tr>
            <td>${escapeHtml(cat)}</td>
            <td>${count}</td>
            <td>
              <div class="bar-track" style="margin-top: 0;">
                <div class="bar-fill" style="width: ${pct}%"></div>
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }
}

document.getElementById("refresh-stats-btn").addEventListener("click", () => {
  loadStats().catch((e) => showAlert(e.message, "error"));
});

// ---------------------------------------------------------------------------
// Categories (clean DOM event delegation, no inline JS string escaping)
// ---------------------------------------------------------------------------
async function loadCategories() {
  cachedCategories = await apiFetch("/api/admin/categories");

  const body = document.getElementById("categories-body");
  body.innerHTML = "";
  for (const c of cachedCategories) {
    const tr = document.createElement("tr");

    const nameTd = document.createElement("td");
    nameTd.textContent = c.name;

    const countTd = document.createElement("td");
    countTd.textContent = String(c.document_count);

    const actionsTd = document.createElement("td");
    actionsTd.style.display = "flex";
    actionsTd.style.gap = "6px";

    const renameBtn = document.createElement("button");
    renameBtn.type = "button";
    renameBtn.className = "btn btn-secondary btn-sm";
    renameBtn.textContent = "Rename";
    renameBtn.addEventListener("click", () => handleRenameCategory(c.id, c.name));

    const deleteBtn = document.createElement("button");
    deleteBtn.type = "button";
    deleteBtn.className = "btn btn-danger btn-sm";
    deleteBtn.textContent = "Delete";
    deleteBtn.addEventListener("click", () => handleDeleteCategory(c.id));

    actionsTd.appendChild(renameBtn);
    actionsTd.appendChild(deleteBtn);

    tr.appendChild(nameTd);
    tr.appendChild(countTd);
    tr.appendChild(actionsTd);
    body.appendChild(tr);
  }

  const docCatSelect = document.getElementById("doc-category");
  docCatSelect.innerHTML = cachedCategories
    .map((c) => `<option value="${c.id}">${escapeHtml(c.name)}</option>`)
    .join("");

  const filterCatSelect = document.getElementById("filter-category");
  const prevVal = filterCatSelect.value;
  filterCatSelect.innerHTML =
    `<option value="">All Categories</option>` +
    cachedCategories
      .map((c) => `<option value="${escapeHtml(c.name)}">${escapeHtml(c.name)}</option>`)
      .join("");
  filterCatSelect.value = prevVal;
}

async function handleRenameCategory(id, currentName) {
  const newName = await openActionDialog({
    title: "Rename Category",
    message: "Enter the updated category name:",
    confirmLabel: "Save Name",
    inputValue: currentName,
  });
  if (!newName || newName === currentName) return;

  try {
    await apiFetch(`/api/admin/categories/${id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: newName }),
    });
    showAlert("Category renamed and vector metadata updated.");
    await Promise.all([loadCategories(), loadDocuments(), loadStats()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
}

async function handleDeleteCategory(id) {
  const ok = await openActionDialog({
    title: "Delete Category",
    message: "Delete this category? Categories with assigned documents cannot be deleted.",
    confirmLabel: "Delete",
    danger: true,
  });
  if (!ok) return;

  try {
    await apiFetch(`/api/admin/categories/${id}`, { method: "DELETE" });
    showAlert("Category deleted.");
    await Promise.all([loadCategories(), loadStats()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
}

document.getElementById("create-category-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("new-category-name");
  try {
    await apiFetch("/api/admin/categories", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: input.value.trim() }),
    });
    input.value = "";
    showAlert("Category created.");
    await Promise.all([loadCategories(), loadStats()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
});

// ---------------------------------------------------------------------------
// Documents
// ---------------------------------------------------------------------------
async function loadDocuments() {
  const docs = await apiFetch("/api/admin/documents");
  const body = document.getElementById("documents-body");
  body.innerHTML = "";
  if (docs.length === 0) {
    body.innerHTML = `<tr><td colspan="5" style="color: var(--muted);">No documents uploaded yet.</td></tr>`;
    return;
  }

  for (const d of docs) {
    const tr = document.createElement("tr");

    const nameTd = document.createElement("td");
    nameTd.textContent = d.original_name;

    const catTd = document.createElement("td");
    catTd.textContent = d.category;

    const chunksTd = document.createElement("td");
    chunksTd.textContent = String(d.chunk_count);

    const dateTd = document.createElement("td");
    dateTd.textContent = new Date(d.uploaded_at).toLocaleString();

    const actTd = document.createElement("td");
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger btn-sm";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => handleDeleteDocument(d.id));
    actTd.appendChild(delBtn);

    tr.appendChild(nameTd);
    tr.appendChild(catTd);
    tr.appendChild(chunksTd);
    tr.appendChild(dateTd);
    tr.appendChild(actTd);
    body.appendChild(tr);
  }
}

async function handleDeleteDocument(id) {
  const ok = await openActionDialog({
    title: "Delete Document",
    message: "Remove this document and all its indexed vector chunks?",
    confirmLabel: "Delete Document",
    danger: true,
  });
  if (!ok) return;

  try {
    await apiFetch(`/api/admin/documents/${id}`, { method: "DELETE" });
    showAlert("Document removed from library and vector index.");
    await Promise.all([loadDocuments(), loadCategories(), loadStats()]);
  } catch (err) {
    showAlert(err.message, "error");
  }
}

document.getElementById("upload-doc-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fileInput = document.getElementById("doc-file");
  const catSelect = document.getElementById("doc-category");
  const submitBtn = document.getElementById("upload-submit-btn");
  if (!fileInput.files.length) return;

  const formData = new FormData();
  formData.append("category_id", catSelect.value);
  formData.append("file", fileInput.files[0]);

  submitBtn.disabled = true;
  submitBtn.textContent = "Indexing...";
  try {
    const res = await apiFetch("/api/admin/documents/upload", {
      method: "POST",
      body: formData,
    });
    fileInput.value = "";
    showAlert(`Uploaded '${res.original_name}' (${res.chunk_count} chunks indexed).`);
    await Promise.all([loadDocuments(), loadCategories(), loadStats()]);
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Upload & Index";
  }
});

document.getElementById("reindex-btn").addEventListener("click", async (e) => {
  const ok = await openActionDialog({
    title: "Re-index All Documents",
    message: "Rebuild all embeddings in ChromaDB from stored documents?",
    confirmLabel: "Re-index Now",
  });
  if (!ok) return;

  const btn = e.currentTarget;
  btn.disabled = true;
  btn.textContent = "Re-indexing...";
  try {
    const res = await apiFetch("/api/admin/documents/reindex", { method: "POST" });
    showAlert(`Re-indexed ${res.reindexed_documents} document(s) into ${res.total_chunks} chunks.`);
    await Promise.all([loadDocuments(), loadStats()]);
  } catch (err) {
    showAlert(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Re-index All Documents";
  }
});

// ---------------------------------------------------------------------------
// Chat Logs
// ---------------------------------------------------------------------------
async function loadLogs() {
  const params = new URLSearchParams();
  const fallback = document.getElementById("filter-fallback").value;
  const crisis = document.getElementById("filter-crisis").value;
  const category = document.getElementById("filter-category").value;
  const query = document.getElementById("filter-query").value.trim();

  if (fallback !== "") params.set("fallback_used", fallback);
  if (crisis !== "") params.set("crisis_triggered", crisis);
  if (category !== "") params.set("category", category);
  if (query !== "") params.set("q", query);

  const logs = await apiFetch(`/api/admin/logs?${params.toString()}`);
  const body = document.getElementById("logs-body");
  body.innerHTML = "";
  if (logs.length === 0) {
    body.innerHTML = `<tr><td colspan="5" style="color: var(--muted);">No matching chat logs found.</td></tr>`;
    return;
  }

  for (const log of logs) {
    const tr = document.createElement("tr");
    tr.className = "clickable-row";
    tr.addEventListener("click", () => openSession(log.session_id));

    const tsTd = document.createElement("td");
    tsTd.textContent = new Date(log.timestamp).toLocaleString();

    const msgTd = document.createElement("td");
    msgTd.textContent =
      log.user_message.length > 80
        ? log.user_message.slice(0, 80) + "..."
        : log.user_message;

    const pathTd = document.createElement("td");
    const pill = document.createElement("span");
    if (log.crisis_triggered) {
      pill.className = "pill pill-danger";
      pill.textContent = "Crisis";
    } else if (log.fallback_used) {
      pill.className = "pill pill-warn";
      pill.textContent = "Fallback";
    } else if (log.matched_category) {
      pill.className = "pill pill-ok";
      pill.textContent = "Document";
    } else {
      pill.className = "pill";
      pill.textContent = "Declined";
    }
    pathTd.appendChild(pill);

    const catTd = document.createElement("td");
    catTd.textContent = log.matched_category || "—";

    const scoreTd = document.createElement("td");
    scoreTd.textContent = typeof log.score === "number" ? log.score.toFixed(3) : "—";

    tr.appendChild(tsTd);
    tr.appendChild(msgTd);
    tr.appendChild(pathTd);
    tr.appendChild(catTd);
    tr.appendChild(scoreTd);
    body.appendChild(tr);
  }
}

async function openSession(sessionId) {
  try {
    const data = await apiFetch(`/api/admin/logs/session/${encodeURIComponent(sessionId)}`);
    modalTitleEl.textContent = `Conversation Session: ${sessionId}`;
    modalBodyEl.innerHTML = "";

    for (const ex of data.exchanges) {
      const card = document.createElement("div");
      card.className = "exchange-card";

      const flags = [];
      if (ex.crisis_triggered) flags.push("CRISIS");
      if (ex.fallback_used) flags.push("FALLBACK");
      if (ex.matched_category) flags.push(`DOC: ${ex.matched_category}`);
      if (typeof ex.score === "number") flags.push(`score=${ex.score.toFixed(3)}`);

      const meta = document.createElement("div");
      meta.style.fontSize = "0.78rem";
      meta.style.color = "var(--muted)";
      meta.textContent = `${new Date(ex.timestamp).toLocaleString()} • ${flags.join(" | ") || "DECLINED"}`;

      const uP = document.createElement("p");
      const uStrong = document.createElement("strong");
      uStrong.textContent = "User: ";
      uP.appendChild(uStrong);
      uP.appendChild(document.createTextNode(ex.user_message));

      const aP = document.createElement("p");
      const aStrong = document.createElement("strong");
      aStrong.textContent = "Assistant: ";
      aP.appendChild(aStrong);
      aP.appendChild(document.createTextNode(ex.answer));

      card.appendChild(meta);
      card.appendChild(uP);
      card.appendChild(aP);
      modalBodyEl.appendChild(card);
    }
    modalEl.classList.add("open");
  } catch (err) {
    showAlert(err.message, "error");
  }
}

document.getElementById("close-modal-btn").addEventListener("click", () => {
  modalEl.classList.remove("open");
});

modalEl.addEventListener("click", (e) => {
  if (e.target === modalEl) modalEl.classList.remove("open");
});

document.getElementById("logs-filter-form").addEventListener("submit", (e) => {
  e.preventDefault();
  loadLogs().catch((err) => showAlert(err.message, "error"));
});

document.getElementById("reset-filters-btn").addEventListener("click", () => {
  document.getElementById("filter-fallback").value = "";
  document.getElementById("filter-crisis").value = "";
  document.getElementById("filter-category").value = "";
  document.getElementById("filter-query").value = "";
  loadLogs().catch((err) => showAlert(err.message, "error"));
});

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------
const thresholdNumEl = document.getElementById("setting-threshold");
const thresholdRangeEl = document.getElementById("setting-threshold-range");

thresholdRangeEl.addEventListener("input", () => {
  thresholdNumEl.value = thresholdRangeEl.value;
});
thresholdNumEl.addEventListener("input", () => {
  thresholdRangeEl.value = thresholdNumEl.value;
});

async function loadSettings() {
  const s = await apiFetch("/api/admin/settings");
  thresholdNumEl.value = s.similarity_threshold;
  thresholdRangeEl.value = s.similarity_threshold;
  document.getElementById("setting-fallback").checked = s.fallback_enabled;
  document.getElementById("setting-system-prompt").value = s.system_prompt;
  document.getElementById("setting-helpline").value = s.helpline_text;
}

document.getElementById("settings-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await apiFetch("/api/admin/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        similarity_threshold: parseFloat(thresholdNumEl.value),
        fallback_enabled: document.getElementById("setting-fallback").checked,
        system_prompt: document.getElementById("setting-system-prompt").value,
        helpline_text: document.getElementById("setting-helpline").value,
      }),
    });
    showAlert("Settings saved.");
  } catch (err) {
    showAlert(err.message, "error");
  }
});

// Theme sync with Chat UI
const ADMIN_THEME_KEY = "mindcare_theme";
const adminThemeBtn = document.getElementById("admin-theme-btn");

function applyAdminTheme(theme) {
  const active = theme === "dark" ? "dark" : "light";
  document.documentElement.setAttribute("data-theme", active);
  localStorage.setItem(ADMIN_THEME_KEY, active);
  if (adminThemeBtn) {
    adminThemeBtn.textContent = active === "dark" ? "Switch to Light Theme" : "Switch to Dark Theme";
  }
}

if (adminThemeBtn) {
  adminThemeBtn.addEventListener("click", () => {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    applyAdminTheme(current === "dark" ? "light" : "dark");
  });
}

applyAdminTheme(localStorage.getItem(ADMIN_THEME_KEY) || "light");

// Initial load
async function initAdmin() {
  const me = await apiFetch("/api/admin/me");
  document.getElementById("admin-user-label").textContent = `Signed in as ${me.username}`;
  await Promise.all([loadStats(), loadCategories(), loadDocuments(), loadLogs(), loadSettings()]);
}

initAdmin().catch((err) => {
  if (err.message !== "Unauthorized") {
    showAlert(err.message, "error");
  }
});
