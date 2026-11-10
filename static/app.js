"use strict";

const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="local-token"]').content;
const pageSize = 50;
const descriptions = {
  videos: "One YouTube video or Shorts URL per row. Lines beginning with # are ignored.",
  codes: "A codebook CSV with code and description columns. Code names must be unique.",
  comments: "Scraped comment metadata. Changes here are used in the next analysis.",
  results: "Coded comments. Each code: column contains true or false; results can be reviewed and edited."
};
let current = "videos";
let table = null;
let dirty = false;
let page = 0;
let busy = false;
let jobState = "idle";

async function api(url, options = {}) {
  const headers = { ...options.headers };
  if (options.method && options.method !== "GET") {
    headers["X-Local-Token"] = token;
    headers["Content-Type"] = "application/json";
  }
  const result = await fetch(url, { ...options, headers });
  let data;
  try { data = await result.json(); } catch (_) { throw new Error(`Request failed (${result.status}).`); }
  if (!result.ok) throw new Error(data.error || `Request failed (${result.status}).`);
  return data;
}

function alertMessage(message, type = "danger") {
  const alert = $("alert");
  alert.className = `alert alert-${type}`;
  alert.textContent = message;
}

function setDirty(value) {
  dirty = value;
  $("save-state").textContent = dirty ? "Unsaved changes" : "No unsaved changes";
}

function confirmDiscard() {
  return !dirty || window.confirm("Discard unsaved changes?");
}

function updateControls() {
  for (const id of ["scrape", "analyze", "save", "add-row", "import", "reload"]) {
    $(id).disabled = busy || jobState === "running" || jobState === "cancelling";
  }
  $("cancel").disabled = busy || jobState !== "running";
}

async function loadFile(kind) {
  const data = await api(`/api/files/${kind}`);
  current = kind;
  table = data;
  page = 0;
  $("filter").value = "";
  $("filter-list").replaceChildren();
  $("additional-filters").classList.toggle("d-none", kind !== "results");
  setDirty(false);
  document.querySelectorAll("[data-file]").forEach(button => button.classList.toggle("active", button.dataset.file === kind));
  $("file-description").textContent = descriptions[kind];
  $("download").href = `/api/files/${kind}/download`;
  $("download").classList.toggle("disabled", data.revision === null);
  $("import-input").accept = kind === "videos" ? ".txt,text/plain" : ".csv,text/csv";
  updateColumns();
  render();
  updateControls();
}

function updateColumns() {
  const select = $("filter-column");
  select.replaceChildren(new Option("All columns", ""));
  table.headers.forEach((header, index) => select.add(new Option(header, String(index))));
}

function matchingRows() {
  const filters = [{
    query: $("filter").value.toLocaleLowerCase(),
    column: $("filter-column").value
  }];
  for (const filter of $("filter-list").children) {
    filters.push({
      query: filter.querySelector("input").value.toLocaleLowerCase(),
      column: filter.querySelector("select").value
    });
  }
  return table.rows.map((row, index) => ({ row, index })).filter(({ row }) =>
    filters.every(({ query, column }) =>
      (column === "" ? row : [row[Number(column)]]).some(value => value.toLocaleLowerCase().includes(query))
    )
  );
}

function addFilter() {
  const filter = document.createElement("div");
  filter.className = "row g-2 align-items-end mb-2";
  const searchGroup = document.createElement("div");
  searchGroup.className = "col-md-5";
  const searchLabel = document.createElement("label");
  searchLabel.className = "form-label d-block";
  const search = document.createElement("input");
  search.type = "search";
  search.className = "form-control form-control-sm";
  search.placeholder = "Search any column";
  searchLabel.textContent = "Filter rows";
  searchLabel.append(search);
  searchGroup.append(searchLabel);
  const columnGroup = document.createElement("div");
  columnGroup.className = "col-md-4";
  const columnLabel = document.createElement("label");
  columnLabel.className = "form-label d-block";
  columnLabel.textContent = "In column";
  const column = document.createElement("select");
  column.className = "form-select form-select-sm";
  column.add(new Option("All columns", ""));
  table.headers.forEach((header, index) => column.add(new Option(header, String(index))));
  columnLabel.append(column);
  columnGroup.append(columnLabel);
  const removeGroup = document.createElement("div");
  removeGroup.className = "col-md-3";
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "btn btn-outline-danger btn-sm";
  remove.textContent = "Remove filter";
  remove.onclick = () => { filter.remove(); page = 0; render(); };
  removeGroup.append(remove);
  filter.append(searchGroup, columnGroup, removeGroup);
  for (const input of [search, column]) {
    input.addEventListener("input", () => { page = 0; render(); });
  }
  $("filter-list").append(filter);
  search.focus();
}

function render() {
  if (!table) return;
  const matching = matchingRows();
  const pages = Math.max(1, Math.ceil(matching.length / pageSize));
  page = Math.min(page, pages - 1);
  $("row-count").textContent = `${matching.length} of ${table.rows.length} rows`;
  $("page").textContent = `Page ${page + 1} of ${pages}`;
  $("previous").disabled = page === 0;
  $("next").disabled = page >= pages - 1;
  const el = $("table");
  el.replaceChildren();
  const head = el.createTHead().insertRow();
  for (const name of ["Row", ...table.headers]) {
    const th = document.createElement("th");
    th.scope = "col";
    th.textContent = name;
    head.append(th);
  }
  const body = el.createTBody();
  for (const { row, index } of matching.slice(page * pageSize, (page + 1) * pageSize)) {
    const tr = body.insertRow();
    const first = tr.insertCell();
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn btn-outline-danger btn-sm";
    remove.textContent = "Remove";
    remove.setAttribute("aria-label", `Remove row ${index + 1}`);
    remove.onclick = () => {
      if (window.confirm(`Remove row ${index + 1}?`)) {
        table.rows.splice(index, 1);
        setDirty(true);
        render();
      }
    };
    first.append(document.createTextNode(`${index + 1} `), remove);
    row.forEach((value, column) => {
      const input = document.createElement("textarea");
      input.className = "form-control form-control-sm";
      input.value = value;
      input.setAttribute("aria-label", `${table.headers[column]}, row ${index + 1}`);
      input.addEventListener("input", () => { row[column] = input.value; setDirty(true); });
      tr.insertCell().append(input);
    });
  }
}

async function save() {
  table = await api(`/api/files/${current}`, {
    method: "PUT",
    body: JSON.stringify({ headers: table.headers, rows: table.rows, revision: table.revision })
  });
  setDirty(false);
  $("download").classList.remove("disabled");
  render();
  alertMessage("File saved.", "success");
}

async function action(callback) {
  if (busy) return;
  busy = true;
  updateControls();
  try { await callback(); } catch (error) { alertMessage(error.message); }
  finally { busy = false; updateControls(); }
}

document.querySelectorAll("[data-file]").forEach(button => {
  button.addEventListener("click", () => action(async () => {
    if (button.dataset.file !== current && confirmDiscard()) await loadFile(button.dataset.file);
  }));
});
$("save").onclick = () => action(save);
$("reload").onclick = () => action(async () => { if (confirmDiscard()) await loadFile(current); });
$("add-row").onclick = () => {
  table.rows.push(table.headers.map(() => ""));
  $("filter").value = "";
  $("filter-column").value = "";
  $("filter-list").replaceChildren();
  page = Math.floor((table.rows.length - 1) / pageSize);
  setDirty(true);
  render();
};
$("add-filter").onclick = addFilter;
$("import").onclick = () => { if (confirmDiscard()) $("import-input").click(); };
$("import-input").onchange = () => action(async () => {
  const file = $("import-input").files[0];
  $("import-input").value = "";
  if (!file) return;
  if (!window.confirm(`Replace the saved ${current} file with ${file.name}?`)) return;
  table = await api(`/api/files/${current}/import`, {
    method: "POST", body: JSON.stringify({ content: await file.text(), revision: table.revision })
  });
  page = 0;
  $("filter").value = "";
  $("filter-list").replaceChildren();
  setDirty(false);
  updateColumns();
  render();
  $("download").classList.remove("disabled");
  alertMessage("File imported and saved.", "success");
});
for (const id of ["filter", "filter-column"]) $(id).addEventListener("input", () => { page = 0; render(); });
$("previous").onclick = () => { page--; render(); };
$("next").onclick = () => { page++; render(); };
window.addEventListener("beforeunload", event => { if (dirty) event.preventDefault(); });

async function start(operation) {
  let maxComments;
  if (operation === "scrape") {
    const rawLimit = $("max-comments").value.trim();
    maxComments = Number(rawLimit);
    if (!/^[0-9]+$/.test(rawLimit) || !Number.isSafeInteger(maxComments) || maxComments < 1) {
      throw new Error("Comment limit must be a positive integer.");
    }
  }
  if (dirty) {
    if (!window.confirm("Save the current file before starting?")) return;
    await save();
  }
  const target = operation === "scrape" ? "comments" : "coded results";
  if (!window.confirm(`This will replace the saved ${target} file if the operation succeeds. Continue?`)) return;
  const settings = { operation };
  if (operation === "scrape") settings.max_comments = maxComments;
  if (operation === "analyze") Object.assign(settings, {
    model: $("model").value, base_url: $("base-url").value, api_key: $("api-key").value
  });
  await api("/api/job", { method: "POST", body: JSON.stringify(settings) });
  jobState = "running";
  await refreshJob();
}
$("scrape").onclick = () => action(() => start("scrape"));
$("analyze").onclick = () => action(() => start("analyze"));
$("cancel").onclick = () => action(async () => {
  await api("/api/job/cancel", { method: "POST", body: "{}" });
  await refreshJob();
});

async function refreshJob() {
  const job = await api("/api/job");
  const previous = jobState;
  jobState = job.state;
  $("job-state").textContent = job.state.charAt(0).toUpperCase() + job.state.slice(1);
  $("job-message").textContent = job.message;
  updateControls();
  if (["running", "cancelling"].includes(previous) && !["running", "cancelling"].includes(jobState)) {
    if (job.state === "completed" && !dirty) await loadFile(job.operation === "scrape" ? "comments" : "results");
    alertMessage(job.message, job.state === "completed" ? "success" : "warning");
  }
}

action(async () => { await loadFile(current); await refreshJob(); });
setInterval(() => { refreshJob().catch(error => alertMessage(error.message)); }, 1500);
