/* Rome II pack editor UI */

const state = {
  prefix: "",
  current: null,
  dirty: false,
};

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || res.statusText);
  }
  return data;
}

function toast(message, isError = false) {
  const el = document.createElement("div");
  el.className = "toast";
  el.style.borderColor = isError ? "#e35d6a" : "#3cb371";
  el.textContent = message;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

function setDirty(flag) {
  state.dirty = flag;
  $("btnSave").disabled = !flag;
}

async function refreshStats() {
  const stats = await api("/api/stats");
  if (!stats.open) {
    $("status").textContent = "No pack open. POST /api/open with a pack path.";
    return stats;
  }
  $("status").textContent =
    `${stats.base_pack} · ${stats.base_files.toLocaleString()} files` +
    (stats.override_exists ? ` · override ${stats.override_files}` : "") +
    (stats.unsaved_edits ? ` · unsaved ${stats.unsaved_edits}` : "");
  setDirty(Boolean(stats.dirty || stats.unsaved_edits));
  return stats;
}

function renderCrumbs() {
  const el = $("crumbs");
  const parts = state.prefix ? state.prefix.split("\\").filter(Boolean) : [];
  const bits = [`<button data-prefix="">root</button>`];
  let acc = "";
  for (const part of parts) {
    acc = acc ? `${acc}\\${part}` : part;
    bits.push(` / <button data-prefix="${escapeAttr(acc)}">${escapeHtml(part)}</button>`);
  }
  el.innerHTML = bits.join("");
  el.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.prefix = btn.dataset.prefix || "";
      loadTree();
    });
  });
}

async function loadTree() {
  renderCrumbs();
  const data = await api(`/api/tree?prefix=${encodeURIComponent(state.prefix)}`);
  const tree = $("tree");
  const items = [];
  for (const folder of data.folders) {
    const next = state.prefix ? `${state.prefix}\\${folder}` : folder;
    items.push(
      `<button class="tree-item" data-folder="${escapeAttr(next)}">📁 ${escapeHtml(folder)}</button>`
    );
  }
  for (const file of data.files) {
    items.push(
      `<button class="tree-item" data-file="${escapeAttr(file.path)}">` +
        `<span>${escapeHtml(file.name)}</span>` +
        `<span class="badge ${file.source}">${file.source}</span>` +
        `<span class="badge">${file.kind}</span>` +
        `</button>`
    );
  }
  tree.innerHTML = items.join("") || `<p class="muted">Empty folder</p>`;
  tree.querySelectorAll("[data-folder]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.prefix = btn.dataset.folder;
      loadTree();
    });
  });
  tree.querySelectorAll("[data-file]").forEach((btn) => {
    btn.addEventListener("click", () => openFile(btn.dataset.file));
  });
}

async function runSearch(q) {
  const resultsEl = $("searchResults");
  const tree = $("tree");
  if (!q.trim()) {
    resultsEl.classList.add("hidden");
    tree.classList.remove("hidden");
    return;
  }
  const data = await api(`/api/search?q=${encodeURIComponent(q)}`);
  tree.classList.add("hidden");
  resultsEl.classList.remove("hidden");
  resultsEl.innerHTML = data.results
    .map(
      (r) =>
        `<button class="result-item" data-file="${escapeAttr(r.path)}">` +
        `<span>${escapeHtml(r.path)}</span>` +
        `<span class="badge ${r.source}">${r.source}</span>` +
        `</button>`
    )
    .join("") || `<p class="muted">No matches</p>`;
  resultsEl.querySelectorAll("[data-file]").forEach((btn) => {
    btn.addEventListener("click", () => openFile(btn.dataset.file));
  });
}

async function openFile(path) {
  const data = await api(`/api/file?path=${encodeURIComponent(path)}`);
  state.current = data;
  $("empty").classList.add("hidden");
  const panel = $("panel");
  panel.classList.remove("hidden");

  if (data.kind === "db") {
    panel.innerHTML = renderDb(data);
    wireDb(data);
  } else if (data.kind === "loc") {
    panel.innerHTML = renderLoc(data);
    wireLoc(data);
  } else if (data.kind === "text") {
    panel.innerHTML = renderText(data);
    wireText(data);
  } else if (data.kind === "esf") {
    panel.innerHTML = renderEsf(data);
    wireEsf(data);
  } else {
    panel.innerHTML = renderBinary(data);
    wireExtract(data.path);
  }
}

function renderDb(data) {
  const t = data.table;
  const head = t.columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
  const rows = t.rows
    .map((row, ri) => {
      const cells = row
        .map((val, ci) => {
          const col = t.columns[ci];
          const shown = formatCell(val);
          return `<td contenteditable="${data.editable ? "true" : "false"}" data-row="${ri}" data-col="${escapeAttr(col)}">${escapeHtml(shown)}</td>`;
        })
        .join("");
      return `<tr><td class="rownum">${ri}</td>${cells}</tr>`;
    })
    .join("");
  return `
    <h2>${escapeHtml(data.path)}</h2>
    <div class="meta">
      <span>DB · ${escapeHtml(t.table_name)}</span>
      <span>version ${t.version}</span>
      <span>${t.rows.length} rows</span>
      ${t.guid ? `<span>guid ${escapeHtml(t.guid)}</span>` : ""}
    </div>
    ${data.editable ? "" : `<div class="warn">${escapeHtml(data.error || "Not editable")}</div>`}
    ${extractRow(data.path)}
    <div class="table-wrap">
      <table>
        <thead><tr><th>#</th>${head}</tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  `;
}

function wireDb(data) {
  wireExtract(data.path);
  if (!data.editable) return;
  $("panel").querySelectorAll("td[contenteditable='true']").forEach((td) => {
    td.addEventListener("blur", async () => {
      const row = Number(td.dataset.row);
      const column = td.dataset.col;
      const value = td.textContent;
      try {
        await api("/api/edit/db", {
          method: "POST",
          body: JSON.stringify({ path: data.path, row, column, value }),
        });
        setDirty(true);
        await refreshStats();
      } catch (err) {
        toast(String(err.message || err), true);
        openFile(data.path);
      }
    });
  });
}

function renderLoc(data) {
  const rows = data.loc.entries
    .map(
      (e, i) => `
      <tr>
        <td class="rownum">${i}</td>
        <td contenteditable="${data.editable}" data-field="key" data-row="${i}">${escapeHtml(e.key)}</td>
        <td contenteditable="${data.editable}" data-field="text" data-row="${i}">${escapeHtml(e.text)}</td>
        <td>
          <input type="checkbox" data-field="tooltip" data-row="${i}" ${e.tooltip ? "checked" : ""} ${data.editable ? "" : "disabled"} />
        </td>
      </tr>`
    )
    .join("");
  return `
    <h2>${escapeHtml(data.path)}</h2>
    <div class="meta"><span>LOC · ${data.loc.entries.length} entries</span></div>
    ${data.editable ? "" : `<div class="warn">${escapeHtml(data.error || "Not editable")}</div>`}
    <div class="toolbar">
      <button id="btnApplyLoc" ${data.editable ? "" : "disabled"}>Apply loc edits</button>
    </div>
    ${extractRow(data.path)}
    <div class="table-wrap">
      <table>
        <thead><tr><th>#</th><th>key</th><th>text</th><th>tooltip</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  `;
}

function wireLoc(data) {
  wireExtract(data.path);
  const btn = $("btnApplyLoc");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    const entries = [];
    $("panel").querySelectorAll("tbody tr").forEach((tr) => {
      const key = tr.querySelector('[data-field="key"]').textContent;
      const text = tr.querySelector('[data-field="text"]').textContent;
      const tooltip = tr.querySelector('[data-field="tooltip"]').checked;
      entries.push({ key, text, tooltip });
    });
    try {
      await api("/api/edit/loc", {
        method: "POST",
        body: JSON.stringify({ path: data.path, entries }),
      });
      setDirty(true);
      toast("Loc edits applied");
      await refreshStats();
      openFile(data.path);
    } catch (err) {
      toast(String(err.message || err), true);
    }
  });
}

function renderText(data) {
  return `
    <h2>${escapeHtml(data.path)}</h2>
    <div class="meta"><span>Text</span></div>
    <div class="toolbar">
      <button id="btnApplyText">Apply text</button>
    </div>
    ${extractRow(data.path)}
    <textarea class="text-editor" id="textEditor">${escapeHtml(data.text || "")}</textarea>
  `;
}

function wireText(data) {
  wireExtract(data.path);
  $("btnApplyText").addEventListener("click", async () => {
    try {
      await api("/api/edit/text", {
        method: "POST",
        body: JSON.stringify({ path: data.path, text: $("textEditor").value }),
      });
      setDirty(true);
      toast("Text saved to session");
      await refreshStats();
    } catch (err) {
      toast(String(err.message || err), true);
    }
  });
}

const esfState = { path: null, trail: [], editableRange: null };

function renderEsf(data) {
  const info = data.esf;
  return `
    <h2>${escapeHtml(data.path)}</h2>
    <div class="meta">
      <span>ESF</span>
      <span>${(info.size / 1024 / 1024).toFixed(1)} MB${info.compressed ? " decompressed" : ""}</span>
    </div>
    ${info.compressed
      ? `<div class="note">This startpos is LZMA-compressed. Numbers, booleans and coordinates inside <code>CAMPAIGN_ENV</code> are editable; strings and arrays are read-only. Changes are recompressed when you save.</div>`
      : `<div class="note">Numbers, booleans and coordinates are editable. Strings and arrays are read-only for now.</div>`}
    ${extractRow(data.path)}

    <section class="esf-section">
      <h3>Faction treasuries</h3>
      <p class="muted">First value of each faction's <code>FACTION_ECONOMICS</code> record, which ESF editors treat as the treasury.</p>
      <div id="esfFactions" class="table-wrap"><p class="muted">Loading…</p></div>
    </section>

    <section class="esf-section">
      <h3>Find record</h3>
      <div class="extract-row">
        <input id="esfFindName" type="text" value="FACTION_ECONOMICS" />
        <button id="btnEsfFind">Find</button>
      </div>
      <div id="esfFindResults" class="esf-results"></div>
    </section>

    <section class="esf-section">
      <h3>Browse</h3>
      <div id="esfTrail" class="crumbs"></div>
      <div id="esfNodes" class="table-wrap"></div>
    </section>
  `;
}

function wireEsf(data) {
  wireExtract(data.path);
  esfState.path = data.path;
  esfState.trail = [{ offset: data.esf.root_offset, name: "root" }];
  esfState.editableRange = data.esf.editable_range;
  $("btnEsfFind").addEventListener("click", esfFind);
  $("esfFindName").addEventListener("keydown", (e) => {
    if (e.key === "Enter") esfFind();
  });
  loadEsfFactions();
  loadEsfNodes();
}

function esfEditable(offset) {
  const r = esfState.editableRange;
  return !r || (offset >= r[0] && offset < r[1]);
}

async function loadEsfFactions() {
  const el = $("esfFactions");
  try {
    const data = await api(`/api/esf/factions?path=${encodeURIComponent(esfState.path)}`);
    if (!data.factions.length) {
      el.innerHTML = `<p class="muted">No FACTION_ARRAY in this file.</p>`;
      return;
    }
    const rows = data.factions
      .map((f) => {
        const input = f.treasury_offset == null
          ? "—"
          : `<input class="esf-value" data-offset="${f.treasury_offset}" data-type="${escapeAttr(f.treasury_type)}" value="${escapeAttr(f.treasury)}" />`;
        return `<tr>
          <td>${escapeHtml(f.faction)}</td>
          <td>${input}</td>
          <td><button class="link" data-open="${f.economics_offset}" data-name="FACTION_ECONOMICS" data-label="${escapeAttr(f.faction)}">open economics</button></td>
        </tr>`;
      })
      .join("");
    el.innerHTML = `<table><thead><tr><th>faction</th><th>treasury</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
    wireEsfInputs(el, loadEsfFactions);
    el.querySelectorAll("[data-open]").forEach((btn) => {
      btn.addEventListener("click", () => {
        esfState.trail = [
          esfState.trail[0],
          { offset: Number(btn.dataset.open), name: btn.dataset.name, label: btn.dataset.label },
        ];
        loadEsfNodes();
      });
    });
  } catch (err) {
    el.innerHTML = `<div class="warn">${escapeHtml(err.message || err)}</div>`;
  }
}

async function esfFind() {
  const name = $("esfFindName").value.trim();
  const el = $("esfFindResults");
  if (!name) return;
  el.innerHTML = `<p class="muted">Searching…</p>`;
  try {
    const data = await api(`/api/esf/find?path=${encodeURIComponent(esfState.path)}&name=${encodeURIComponent(name)}`);
    el.innerHTML = data.results.length
      ? data.results
          .map(
            (r) => `<button class="result-item" data-offset="${r.offset}" data-name="${escapeAttr(r.name)}">
              <span>${escapeHtml(r.path)}</span><span class="badge">@${r.offset}</span></button>`
          )
          .join("")
      : `<p class="muted">No records named like that.</p>`;
    el.querySelectorAll("[data-offset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        esfState.trail = [esfState.trail[0], { offset: Number(btn.dataset.offset), name: btn.dataset.name }];
        loadEsfNodes();
      });
    });
  } catch (err) {
    el.innerHTML = `<div class="warn">${escapeHtml(err.message || err)}</div>`;
  }
}

function renderEsfTrail() {
  const el = $("esfTrail");
  el.innerHTML = esfState.trail
    .map((t, i) => `<button data-depth="${i}">${escapeHtml(t.name)}${t.label ? ` (${escapeHtml(t.label)})` : ""}</button>`)
    .join(" / ");
  el.querySelectorAll("[data-depth]").forEach((btn) => {
    btn.addEventListener("click", () => {
      esfState.trail = esfState.trail.slice(0, Number(btn.dataset.depth) + 1);
      loadEsfNodes();
    });
  });
}

async function loadEsfNodes() {
  renderEsfTrail();
  const el = $("esfNodes");
  const current = esfState.trail[esfState.trail.length - 1];
  el.innerHTML = `<p class="muted">Loading…</p>`;
  try {
    const data = await api(`/api/esf/children?path=${encodeURIComponent(esfState.path)}&offset=${current.offset}`);
    const multi = data.groups.length > 1;
    const rows = [];
    data.groups.forEach((group, gi) => {
      if (multi) rows.push(`<tr class="group-row"><td colspan="3">entry ${gi}</td></tr>`);
      group.forEach((n, ni) => rows.push(renderEsfNode(n, ni)));
    });
    el.innerHTML = `<table><thead><tr><th>#</th><th>node</th><th>value</th></tr></thead><tbody>${rows.join("") || `<tr><td colspan="3" class="muted">Empty record</td></tr>`}</tbody></table>`;
    el.querySelectorAll("[data-enter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        esfState.trail.push({
          offset: Number(btn.dataset.enter),
          name: btn.dataset.name,
          label: btn.dataset.label || "",
        });
        loadEsfNodes();
      });
    });
    wireEsfInputs(el, loadEsfNodes);
  } catch (err) {
    el.innerHTML = `<div class="warn">${escapeHtml(err.message || err)}</div>`;
  }
}

function renderEsfNode(n, index) {
  if (n.kind === "record") {
    return `<tr>
      <td class="rownum">${index}</td>
      <td><button class="link" data-enter="${n.offset}" data-name="${escapeAttr(n.name)}" data-label="${escapeAttr(n.label || "")}">${escapeHtml(n.name)}</button>${n.label ? ` <span class="muted">${escapeHtml(n.label)}</span>` : ""}</td>
      <td class="muted">${n.groups > 1 ? `${n.groups} entries` : "record"}</td>
    </tr>`;
  }
  if (n.kind === "array") {
    return `<tr><td class="rownum">${index}</td><td>${escapeHtml(n.type)}</td><td class="muted">${n.bytes} bytes (read-only)</td></tr>`;
  }
  const editable = n.editable && esfEditable(n.offset);
  const shown = Array.isArray(n.value) ? n.value.join(", ") : String(n.value);
  const cell = editable
    ? `<input class="esf-value" data-offset="${n.offset}" data-type="${escapeAttr(n.type)}" value="${escapeAttr(shown)}" />`
    : escapeHtml(shown);
  return `<tr><td class="rownum">${index}</td><td>${escapeHtml(n.type)}</td><td>${cell}</td></tr>`;
}

function wireEsfInputs(container, reload) {
  container.querySelectorAll("input.esf-value").forEach((input) => {
    const original = input.value;
    let busy = false;
    const commit = async () => {
      if (busy || input.value === original) return;
      busy = true;
      input.disabled = true;
      try {
        await api("/api/esf/set", {
          method: "POST",
          body: JSON.stringify({ path: esfState.path, offset: Number(input.dataset.offset), value: input.value }),
        });
        setDirty(true);
        await refreshStats();
        toast("Value updated (save to write the override pack)");
        // A value that grew in width shifts later offsets, so re-read both views.
        await reload();
        if (reload !== loadEsfFactions) loadEsfFactions();
        else loadEsfNodes();
      } catch (err) {
        toast(String(err.message || err), true);
        input.value = original;
        input.disabled = false;
        busy = false;
      }
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") commit();
      if (e.key === "Escape") input.value = original;
    });
    input.addEventListener("change", commit);
  });
}

function renderBinary(data) {
  return `
    <h2>${escapeHtml(data.path)}</h2>
    <div class="meta"><span>Binary</span><span>${data.size || 0} bytes</span></div>
    ${data.error ? `<div class="warn">${escapeHtml(data.error)}</div>` : ""}
    ${extractRow(data.path)}
    <pre class="muted">${escapeHtml(data.preview_hex || "")}</pre>
  `;
}

function extractRow(path) {
  const name = path.split("\\").pop();
  return `
    <div class="extract-row">
      <label for="extractDest">Extract to</label>
      <input id="extractDest" type="text" value="~/Downloads/rome_extract/${escapeAttr(name)}" />
      <button id="btnExtract">Extract</button>
    </div>`;
}

function wireExtract(path) {
  const btn = $("btnExtract");
  if (!btn) return;
  btn.addEventListener("click", async () => {
    const dest = $("extractDest").value.trim();
    if (!dest) {
      toast("Enter a destination path", true);
      return;
    }
    btn.disabled = true;
    try {
      const res = await api(`/api/extract?path=${encodeURIComponent(path)}&dest=${encodeURIComponent(dest)}`);
      toast(`Extracted to ${res.saved}`);
    } catch (err) {
      toast(String(err.message || err), true);
    } finally {
      btn.disabled = false;
    }
  });
}

function formatCell(val) {
  if (typeof val === "boolean") return val ? "true" : "false";
  if (Array.isArray(val)) return JSON.stringify(val);
  return String(val);
}

function escapeHtml(s) {
  return String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function escapeAttr(s) {
  return escapeHtml(s).replaceAll("`", "&#96;");
}

$("search").addEventListener("input", (e) => {
  clearTimeout(state._searchTimer);
  state._searchTimer = setTimeout(() => runSearch(e.target.value), 180);
});

$("btnSave").addEventListener("click", async () => {
  try {
    const res = await api("/api/save", { method: "POST", body: "{}" });
    setDirty(false);
    toast(`Saved ${res.override_pack} (${res.file_count} files)`);
    await refreshStats();
  } catch (err) {
    toast(String(err.message || err), true);
  }
});

(async function boot() {
  try {
    await refreshStats();
    await loadTree();
  } catch (err) {
    $("status").textContent = String(err.message || err);
  }
})();
