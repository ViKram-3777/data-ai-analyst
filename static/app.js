(() => {
  "use strict";
  const { el } = Viz;
  const $ = (id) => document.getElementById(id);
  const thread = $("thread");
  const input = $("input");

  const state = { tables: [], saved: [], ready: false, busy: false, mode: "ask", drafts: { ask: "", sql: "" }, items: [] };

  async function api(path, options = {}) {
    if (options.json) {
      options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options.json) };
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw new Error("The app is not responding. Check that it is still running in your terminal.");
    }
    if (response.ok) return response;
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : `Something went wrong (${response.status}).`);
  }
  const getJson = async (path, options) => (await api(path, options)).json();

  // Data -----------------------------------------------------------------------

  function setData(next) {
    state.tables = next.tables;
    state.saved = next.saved;
    const open = new Set([...document.querySelectorAll(".tbl[open]")].map((d) => d.dataset.name));
    $("tables").replaceChildren(...state.tables.map((t) => el("details", { class: "tbl", "data-name": t.name, open: open.has(t.name) },
      el("summary", {}, el("span", {}, t.name), el("span", {}, `${t.rows.toLocaleString("en")} ${t.rows === 1 ? "row" : "rows"}`)),
      el("p", {}, t.source),
      el("ul", {}, t.columns.map((c) => el("li", {}, el("span", {}, c.name), el("span", { title: c.type }, c.kind)))),
      el("div", {},
        el("button", { type: "button", class: "link", onclick: () => checkTable(t.name) }, "Check quality"),
        el("button", { type: "button", class: "link", onclick: () => removeTable(t.name) }, "Remove")))));
    if (!state.tables.length) $("tables").append(el("p", { class: "hint" }, "No data yet. Add a file to begin."));
    drawStarters();
  }

  async function upload(files) {
    $("upload-problem").hidden = true;
    const button = $("pick");
    button.disabled = true;
    const problems = [];
    for (const file of files) {
      button.textContent = `Adding ${file.name}`;
      const body = new FormData();
      body.append("file", file);
      try {
        const next = await getJson("/api/upload", { method: "POST", body });
        setData(next);
        for (const name of next.added) document.querySelector(`.tbl[data-name="${CSS.escape(name)}"]`).open = true;
      } catch (error) {
        problems.push(error.message);
      }
    }
    button.disabled = false;
    button.textContent = "Add a file";
    if (problems.length) {
      $("upload-problem").textContent = problems.join("\n");
      $("upload-problem").hidden = false;
      showPane("data");
    }
  }

  async function removeTable(name) {
    if (!confirm(`Remove ${name} from the app? Your original file is not affected.`)) return;
    try { setData(await getJson(`/api/tables/${encodeURIComponent(name)}`, { method: "DELETE" })); }
    catch (error) { $("upload-problem").textContent = error.message; $("upload-problem").hidden = false; }
  }

  async function checkTable(name) {
    showPane("talk");
    const turn = newTurn(`Check the quality of ${name}`);
    await guard(turn, async () => {
      const p = await getJson(`/api/tables/${encodeURIComponent(name)}/profile`);
      const missing = p.columns.filter((c) => c.missing);
      const points = [
        `**${p.rows.toLocaleString("en")}** rows and **${p.columns.length}** columns.`,
        p.duplicate_rows ? `**${p.duplicate_rows.toLocaleString("en")}** rows are exact copies of another row.` : "No row is an exact copy of another.",
        missing.length ? `Missing values in ${missing.map((c) => `\`${c.name}\` (${c.missing_pct}%)`).join(", ")}.` : "No missing values.",
      ];
      const common = (c) => (c.top || []).slice(0, 3).map((t) => t.value).join(", ") || null;
      turn.append(
        Viz.markdown(points.map((s) => `- ${s}`).join("\n")),
        Viz.table(["Column", "Type", "Missing", "Distinct", "Lowest", "Median", "Highest", "Outliers", "Most common"],
          p.columns.map((c) => [c.name, c.type.toLowerCase(), c.missing, c.distinct, c.min ?? "", c.median ?? "", c.max ?? "", c.outliers ?? "", common(c)].map((v) => (v === "" ? "–" : v))),
          { caption: `Columns in ${name}` }),
        el("p", { class: "meta" }, "Outliers are values more than 1.5 times the interquartile range beyond the middle half. They are worth a look, not always wrong."));
    });
  }

  // Conversation ---------------------------------------------------------------

  function newTurn(question, code = false) {
    const turn = el("section", { class: "turn" }, el("h2", { class: code ? "question code" : "question" }, question));
    // The newest turn fills the view, so its question can sit at the top while it is answered.
    thread.querySelectorAll(".turn").forEach((t) => { t.style.minHeight = ""; });
    turn.style.minHeight = `${thread.clientHeight - 44}px`;
    thread.append(turn);
    thread.scrollTop = turn.offsetTop - thread.offsetTop - 22;
    return turn;
  }
  const failure = (message) => el("p", { class: "failed-note", role: "alert" }, message);

  async function guard(turn, work) {
    setBusy(true);
    const wait = el("p", { class: "working" }, "Working");
    turn.append(wait);
    try { await work(wait); } catch (error) { turn.append(failure(error.message)); }
    wait.remove();
    setBusy(false);
  }

  function chartCard(chart) {
    const add = el("button", { type: "button", class: "pill", onclick: () => addToReport(chart) });
    const node = Viz.card(chart, { action: add });
    syncAdd(node);
    return node;
  }

  function reportLink(report) {
    return el("div", { class: "ready" }, el("strong", {}, report.title),
      el("span", { class: "links" }, el("a", { href: `/reports/${report.id}`, target: "_blank" }, "Open"),
        el("a", { href: `/reports/${report.id}?download=true` }, "Download")));
  }

  function stepNode(event) {
    const what = el("span", { class: "what" }, event.title || "Query");
    const result = el("span", { class: "result" }, "Running");
    const inner = event.sql
      ? el("details", {}, el("summary", {}, what, result), el("pre", { class: "sql", tabindex: "0" }, el("code", {}, event.sql)))
      : el("p", {}, what, result);
    const node = el("li", { class: "step" }, inner);
    node.finish = (done) => {
      result.textContent = done.ok ? done.detail : "Failed";
      if (!done.ok) { node.classList.add("failed"); node.append(el("p", { class: "why" }, done.detail)); }
    };
    return node;
  }

  async function askAgent(question) {
    const turn = newTurn(question);
    await guard(turn, async (wait) => {
      const response = await api("/api/ask", { json: { question } });
      const steps = new Map();
      let list = null;
      const put = (node) => { turn.insertBefore(node, wait); };
      const handle = (event) => {
        if (event.type === "step") {
          if (!list) put((list = el("ol", { class: "steps" })));
          const node = stepNode(event);
          steps.set(event.id, node);
          list.append(node);
        } else if (event.type === "step_done") {
          steps.get(event.id)?.finish(event);
        } else if (event.type === "done") {
          handle.done = true;
        } else {
          list = null;
          if (event.type === "text") put(Viz.markdown(event.text));
          if (event.type === "chart") put(chartCard(event.chart));
          if (event.type === "report") put(reportLink(event.report));
          if (event.type === "error") { put(failure(event.message)); handle.done = true; }
        }
      };
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value;
        const lines = buffer.split("\n");
        buffer = lines.pop();
        for (const line of lines) if (line) handle(JSON.parse(line));
      }
      if (!handle.done) throw new Error("The answer stopped before it was finished. Ask again.");
    });
  }

  async function runSaved(item) {
    const turn = newTurn(item.question);
    turn.append(el("p", { class: "saved-mark" }, "Saved query, no AI used"));
    await guard(turn, async () => {
      const result = await getJson(`/api/saved/${item.id}`, { method: "POST" });
      turn.append(...result.charts.map(chartCard));
    });
  }

  async function runSql(sql) {
    const turn = newTurn(sql, true);
    await guard(turn, async () => {
      const result = await getJson("/api/sql", { json: { sql } });
      const count = `${result.rows.length.toLocaleString("en")} ${result.rows.length === 1 ? "row" : "rows"}`;
      turn.append(el("p", { class: "meta" }, result.truncated ? `First ${count}, in ${result.ms} ms. There are more.` : `${count} in ${result.ms} ms`));
      if (!result.rows.length) return;
      turn.append(Viz.table(result.columns, result.rows));
      const maker = chartMaker(sql, result, turn);
      if (maker) turn.append(maker);
    });
  }

  function chartMaker(sql, result, turn) {
    const isNumber = result.columns.map((_, i) => result.rows.some((r) => typeof r[i] === "number"));
    const numeric = result.columns.filter((_, i) => isNumber[i]);
    if (!numeric.length) return null;
    const other = result.columns.filter((c) => !numeric.includes(c));
    const pick = (name, label, options, value) => el("label", {}, label,
      el("select", { name }, options.map(([v, text]) => el("option", { value: v, selected: v === value }, text))));
    const all = result.columns.map((c) => [c, c]);
    const x = other[0] || result.columns[0];
    const y = numeric.filter((c) => c !== x).pop() || numeric[0];
    const isDate = /^(DATE|TIMESTAMP)/.test(result.types[result.columns.indexOf(x)]);
    return el("form", { class: "maker", onsubmit: async (e) => {
      e.preventDefault();
      const form = new FormData(e.target);
      await guard(turn, async () => {
        const type = form.get("type");
        turn.append(chartCard(await getJson("/api/chart", { json: {
          sql, type, title: form.get("title") || `${form.get("y")} by ${form.get("x")}`,
          x: form.get("x"), y: form.get("y"), series: form.get("series") || null, unit: form.get("unit") || null,
        } })));
      });
    } },
      pick("type", "Chart", [["bar", "Bar"], ["line", "Line"], ["scatter", "Scatter"], ["number", "Number"]], isDate ? "line" : result.rows.length === 1 && result.columns.length === 1 ? "number" : "bar"),
      pick("x", "Across", all, x),
      pick("y", "Value", numeric.map((c) => [c, c]), y),
      pick("series", "Split by", [["", "Nothing"], ...all], other[1] || ""),
      el("label", {}, "Unit", el("input", { name: "unit", maxlength: "12", placeholder: "$, %" })),
      el("label", {}, "Title", el("input", { name: "title", maxlength: "200" })),
      el("button", { class: "pill" }, "Draw chart"));
  }

  function setBusy(busy) {
    state.busy = busy;
    $("send").disabled = busy;
    $("new-chat").disabled = busy;
    for (const b of document.querySelectorAll("#starters button, .maker button, .tbl .link")) b.disabled = busy;
  }

  function drawStarters() {
    const nodes = [];
    if (state.saved.length) {
      nodes.push(el("p", {}, "The sample data is an invented tea-shop chain. Try one of these:"),
        ...state.saved.map((item) => el("button", { type: "button", class: "pill", disabled: state.busy, onclick: () => (state.ready ? askAgent(item.question) : runSaved(item)) }, item.question)));
    }
    $("starters").replaceChildren(...nodes);
  }

  // Connection -----------------------------------------------------------------

  async function checkConnection() {
    $("recheck").disabled = true;
    try {
      const result = await getJson("/api/connection");
      state.ready = result.ready;
      $("notice-text").textContent = result.message;
      $("using").textContent = result.ready ? `Answers by ${result.provider} (${result.model})` : "";
    } catch (error) {
      state.ready = false;
      $("notice-text").textContent = error.message;
    }
    $("recheck").disabled = false;
    showNotice();
    drawStarters();
  }
  function showNotice() {
    $("notice").hidden = state.ready || state.mode === "sql" || !$("notice-text").textContent;
    $("using").hidden = !state.ready || state.mode === "sql";
  }

  // Composer -------------------------------------------------------------------

  function setMode(mode) {
    state.drafts[state.mode] = input.value;
    state.mode = mode;
    input.value = state.drafts[mode];
    const sql = mode === "sql";
    input.classList.toggle("code", sql);
    input.placeholder = sql ? "SELECT channel, sum(revenue) AS revenue FROM orders GROUP BY channel" : "Why did Harbour's revenue fall in 2025?";
    input.setAttribute("aria-label", sql ? "Your SQL query" : "Your question");
    $("send").textContent = sql ? "Run" : "Ask";
    for (const b of document.querySelectorAll("[data-mode]")) b.setAttribute("aria-pressed", String(b.dataset.mode === mode));
    showNotice();
    grow();
    input.focus();
  }
  function grow() {
    input.style.height = "auto";
    input.style.height = Math.max(input.scrollHeight + 2, state.mode === "sql" ? 96 : 0) + "px";
  }
  function submit() {
    const text = input.value.trim();
    if (!text || state.busy) return;
    if (state.mode === "ask" && !state.ready) return $("connect").showModal();
    if (state.mode === "ask") { input.value = ""; askAgent(text); } else runSql(text);
    grow();
  }

  // Report ---------------------------------------------------------------------

  const inReport = (id) => state.items.some((item) => item.chart.id === id);
  function syncAdd(node) {
    const button = node.querySelector(".chart-tools > .pill");
    if (!button) return;
    const added = inReport(node.dataset.chart);
    button.textContent = added ? "In report" : "Add to report";
    button.disabled = added;
  }
  function addToReport(chart) {
    if (!inReport(chart.id)) state.items.push({ chart, note: "" });
    drawReport();
  }
  function drawReport() {
    const { items } = state;
    $("report-empty").hidden = items.length > 0;
    $("report-form").hidden = !items.length;
    $("report-count").textContent = items.length ? `(${items.length})` : "";
    const move = (i, by) => { items.splice(i + by, 0, ...items.splice(i, 1)); drawReport(); };
    $("r-items").replaceChildren(...items.map((item, i) => el("li", {},
      el("strong", {}, item.chart.title),
      el("textarea", { rows: 2, maxlength: "10000", "aria-label": `Note for ${item.chart.title}`, placeholder: "What this shows", oninput: (e) => { item.note = e.target.value; } }, item.note),
      el("div", {},
        el("button", { type: "button", class: "link", disabled: i === 0, onclick: () => move(i, -1) }, "Up"),
        el("button", { type: "button", class: "link", disabled: i === items.length - 1, onclick: () => move(i, 1) }, "Down"),
        el("button", { type: "button", class: "link", onclick: () => { items.splice(i, 1); drawReport(); } }, "Remove")))));
    document.querySelectorAll(".chart[data-chart]").forEach(syncAdd);
  }
  async function createReport(event) {
    event.preventDefault();
    $("report-problem").hidden = true;
    try {
      const report = await getJson("/api/reports", { json: {
        title: $("r-title").value.trim() || "Data report",
        summary: $("r-summary").value,
        sections: state.items.map((item) => ({ body: item.note, chart_id: item.chart.id })),
      } });
      $("made").prepend(reportLink(report));
      $("made").scrollIntoView({ block: "nearest" });
    } catch (error) {
      $("report-problem").textContent = error.message;
      $("report-problem").hidden = false;
    }
  }

  // Wiring ---------------------------------------------------------------------

  function showPane(name) {
    document.querySelector(".layout").dataset.pane = name;
    for (const b of document.querySelectorAll(".panes button")) b.setAttribute("aria-pressed", String(b.dataset.pane === name));
  }
  for (const b of document.querySelectorAll(".panes button")) b.addEventListener("click", () => showPane(b.dataset.pane));
  for (const b of document.querySelectorAll("[data-mode]")) b.addEventListener("click", () => setMode(b.dataset.mode));
  $("pick").addEventListener("click", () => $("file").click());
  $("file").addEventListener("change", (e) => { upload([...e.target.files]); e.target.value = ""; });
  $("form").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    // Enter asks a question. SQL often has several lines, so there it needs Ctrl or Cmd.
    if (state.mode === "ask" ? !e.shiftKey : e.ctrlKey || e.metaKey) { e.preventDefault(); submit(); }
  });
  $("how").addEventListener("click", () => $("connect").showModal());
  $("recheck").addEventListener("click", checkConnection);
  $("report-form").addEventListener("submit", createReport);
  $("new-chat").addEventListener("click", async () => {
    try { await api("/api/reset", { method: "POST" }); } catch (error) { thread.append(failure(error.message)); return; }
    thread.replaceChildren($("welcome"));
    showPane("talk");
  });

  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  let depth = 0;
  addEventListener("dragenter", (e) => { if (hasFiles(e)) { depth++; $("drop").hidden = false; } });
  addEventListener("dragleave", (e) => { if (hasFiles(e) && --depth <= 0) { depth = 0; $("drop").hidden = true; } });
  addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    $("drop").hidden = true;
    upload([...e.dataTransfer.files]);
  });

  (async () => {
    // A reload starts a new conversation on the page, so start one on the server too.
    api("/api/reset", { method: "POST" }).catch(() => {});
    try { setData(await getJson("/api/state")); } catch (error) { thread.append(failure(error.message)); }
    checkConnection();
  })();
})();
