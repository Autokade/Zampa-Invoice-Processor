// The screens. Each one asks the server for data and draws it. No framework.
const main = document.getElementById("main");
const dialog = document.getElementById("dialog");

const NAMES = { approve: "Approved", needs_review: "Needs review", reject: "Rejected", failed: "Not finished", running: "Checking" };
const ICONS = {
  pass: '<path d="M3 8.5l3.2 3.2L13 5"/>', review: '<path d="M8 3v6M8 12.2v.3"/>', reject: '<path d="M4 4l8 8M12 4l-8 8"/>',
  failed: '<path d="M8 3v6M8 12.2v.3"/>', skipped: '<path d="M4 8h8"/>', waiting: "", running: "",
};
ICONS.approve = ICONS.pass; ICONS.needs_review = ICONS.review;

// Everything read from an invoice goes through esc(), so text in a PDF can never act as code on the page.
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const rs = (v) => (v == null ? "" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 }));
const icon = (s) => (s === "running" ? '<span class="spin"></span>' : `<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true">${ICONS[s]}</svg>`);
const chip = (s) => `<span class="chip is-${s}">${icon(s)}${NAMES[s]}</span>`;
const state = (r) => (r.status === "done" ? r.decision : r.status);
const time = (iso) => new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const took = (ms) => (ms == null ? "" : ms < 1 ? "under 1 ms" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

async function api(path, options) {
  let answer;
  try { answer = await fetch("/api" + path, options); } catch { throw new Error("The server cannot be reached. Check your connection and try again."); }
  const body = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again.");
  return body;
}
const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });

function ask(html) {
  dialog.innerHTML = html;
  dialog.querySelectorAll("[data-close]").forEach((b) => (b.onclick = () => dialog.close()));
  if (!dialog.open) dialog.showModal();
}
const tell = (title, message) => ask(`<h2>${esc(title)}</h2><p>${esc(message)}</p><div class="actions"><button class="primary" data-close>OK</button></div>`);

// Every screen gets a number. If the person has moved on, late answers for the old screen are dropped.
let screen = 0;
async function route() {
  const mine = ++screen;
  const [, page = "", id] = location.hash.split("/");
  document.querySelectorAll(".top nav a").forEach((a) => {
    a.getAttribute("href") === (page === "orders" ? "#/orders" : "#/") && page !== "new" ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  });
  if (dialog.open) dialog.close();
  const current = () => mine === screen;
  try {
    await ({ "": runsScreen, new: newScreen, run: runScreen, orders: ordersScreen }[page] ?? runsScreen)(current, id);
  } catch (error) {
    if (current()) main.innerHTML = `<div class="card empty"><h1>This page could not be shown</h1><p>${esc(error.message)}</p><a class="button" href="#/">Go to runs</a></div>`;
  }
}

// ---------- Runs ----------
let filter = "all";
async function runsScreen(current) {
  const runs = await api("/runs");
  if (!current()) return;
  if (!runs.length) {
    main.innerHTML = `<div class="card empty"><h1>No invoices checked yet</h1><p class="soft">Upload a PDF or use one of the test invoices.</p><a class="button primary" href="#/new">Check an invoice</a></div>`;
    return;
  }
  const count = (s) => runs.filter((r) => state(r) === s).length;
  const toPay = runs.filter((r) => state(r) === "approve").reduce((sum, r) => sum + Number(r.total), 0);
  const tiles = [["all", "All runs", runs.length], ...["needs_review", "approve", "reject", "failed"].map((s) => [s, NAMES[s], count(s)])];
  const shown = runs.filter((r) => filter === "all" || state(r) === filter);
  main.innerHTML = `
    <div class="head"><div><h1>Runs</h1><p class="soft">Approved to pay: <span class="num">${rs(toPay)}</span> including tax</p></div>
      <button class="danger" id="reset">Clear history</button></div>
    <div class="filters" role="group" aria-label="Show">${tiles.map(([k, n, c]) => `<button data-filter="${k}" aria-pressed="${filter === k}"><strong>${c}</strong>${n}</button>`).join("")}</div>
    <div class="card scroll">${shown.length ? `<table class="runs"><thead><tr><th>Invoice</th><th>Vendor</th><th>Order</th><th class="right">Total</th><th>Decision</th><th>Main reason</th><th>Checked</th></tr></thead>
      <tbody>${shown.map((r) => `<tr data-id="${r.id}"><td class="nowrap"><a href="#/run/${r.id}">${esc(r.invoice_number || r.file_name)}</a></td><td>${esc(r.vendor)}</td>
        <td class="nowrap">${r.order ? esc(r.order.po_number) + (r.order.confirmed ? "" : '<br><span class="soft">suggested</span>') : ""}</td><td class="right">${rs(r.total)}</td>
        <td>${chip(state(r))}${r.reviewed ? '<br><span class="soft">by a person</span>' : ""}</td><td class="why soft">${esc(r.headline)}</td>
        <td class="nowrap soft">${time(r.created_at)}<br>${r.status === "running" ? "" : `took ${r.seconds} s`}</td></tr>`).join("")}</tbody></table>`
      : `<div class="empty"><p class="soft">No runs with this result.</p></div>`}</div>`;
  main.querySelectorAll("[data-filter]").forEach((b) => (b.onclick = () => { filter = b.dataset.filter; route(); }));
  main.querySelectorAll("tr[data-id]").forEach((row) => (row.onclick = (e) => { if (!e.target.closest("a")) location.hash = `#/run/${row.dataset.id}`; }));
  document.getElementById("reset").onclick = confirmReset;
  if (count("running")) setTimeout(() => current() && !dialog.open && route(), 1500);
}

function confirmReset() {
  ask(`<h2>Clear the history?</h2><p>This deletes every run and sets all orders back to unbilled. It cannot be undone.</p>
    <div class="actions"><button data-close>Keep it</button><button class="danger" id="yes">Clear history</button></div>`);
  document.getElementById("yes").onclick = async () => {
    try { await post("/reset"); dialog.close(); filter = "all"; route(); } catch (e) { tell("The history was not cleared", e.message); }
  };
}

// ---------- Check an invoice ----------
async function newScreen(current) {
  const [samples, runs] = await Promise.all([api("/samples"), api("/runs")]);
  if (!current()) return;
  const last = (file) => runs.find((r) => r.file_name === file);
  main.innerHTML = `
    <div class="head"><div><h1>Check an invoice</h1><p class="soft">It is read, checked against your orders and past invoices, and given a decision.</p></div></div>
    <div class="two">
      <section class="card"><h2>Upload a PDF</h2>
        <label class="drop" id="drop"><input type="file" id="file" accept="application/pdf,.pdf"><span><strong>Choose a PDF, or drop it here</strong><span class="soft">One invoice, up to 10 MB and 10 pages. Scans are fine.</span></span></label></section>
      <section class="card"><h2>Or use a test invoice</h2>
        <p class="soft">Run them in this order. Each one is really read and checked, so running one twice counts as a duplicate.</p>
        <ul class="samples">${samples.map((s) => { const r = last(s.file); return `<li><div><b>${esc(s.file)}</b><br><span class="soft">${esc(s.case)}</span></div><span>${r ? `<a href="#/run/${r.id}" aria-label="Last result for ${esc(s.file)}">${chip(state(r))}</a>` : ""}</span><button data-sample="${esc(s.file)}">Run</button></li>`; }).join("")}</ul></section>
    </div>`;
  const go = async (work) => {
    main.querySelectorAll("button, input").forEach((x) => (x.disabled = true));
    try { location.hash = `#/run/${(await work()).id}`; } catch (e) { tell("The invoice was not checked", e.message); newScreen(current); }
  };
  const send = (file) => { if (!file) return; const form = new FormData(); form.append("file", file); go(() => api("/runs", { method: "POST", body: form })); };
  const drop = document.getElementById("drop");
  document.getElementById("file").onchange = (e) => send(e.target.files[0]);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); send(e.dataTransfer.files[0]); };
  main.querySelectorAll("[data-sample]").forEach((b) => (b.onclick = () => go(() => post(`/samples/${b.dataset.sample}/run`))));
}

// ---------- One run, live ----------
async function runScreen(current, id) {
  let run = await api(`/runs/${id}`);
  if (!current()) return;
  main.innerHTML = `
    <div class="head"><div><h1 id="title"></h1><p class="soft" id="sub"></p></div></div>
    <div class="run">
      <section class="paper" aria-label="The invoice"><iframe title="Invoice PDF" src="/api/runs/${esc(id)}/pdf#toolbar=0&navpanes=0&view=FitH"></iframe><p><a href="/api/runs/${esc(id)}/pdf" target="_blank" rel="noopener">Open the PDF in a new tab</a></p></section>
      <div class="stack"><div id="verdict" role="status"></div><div id="review"></div><section class="card"><h2>What happened</h2><ol class="stages" id="stages"></ol></section><div id="read"></div></div>
    </div>`;
  let drawn = "";
  for (;;) {
    const now = JSON.stringify(run);
    if (now !== drawn) { drawRun(run); drawn = now; }
    if (run.status !== "running") return;
    await new Promise((r) => setTimeout(r, 300));
    if (!current()) return;
    try { run = await api(`/runs/${id}`); } catch { /* try again on the next turn */ }
    if (!current()) return;
  }
}

function drawRun(run) {
  const set = (el, html) => (document.getElementById(el).innerHTML = html);
  const s = state(run);
  set("title", esc(run.invoice_number ? `Invoice ${run.invoice_number}` : run.file_name));
  set("sub", [run.vendor, run.total && rs(run.total), time(run.created_at)].filter(Boolean).map(esc).join(" · "));

  const done = run.stages.filter((x) => !["waiting", "running"].includes(x.status)).length;
  const active = run.stages.find((x) => x.status === "running");
  const byPerson = run.review ? `<p>${run.review.decision === "approve" ? "Approved" : "Rejected"} by a person on ${time(run.review.at)}.${run.review.note ? ` Note: “${esc(run.review.note)}”` : ""}</p>` : "";
  set("verdict", s === "running"
    ? `<div class="card"><b>${active ? esc(active.name) : "Starting"}…</b><div class="bar"><i style="width:${(done / run.stages.length) * 100}%"></i></div></div>`
    : `<div class="verdict is-${s}"><b>${NAMES[s]}</b>${byPerson}<p>${run.review ? "The checks said: " : ""}${esc(run.headline)}</p>${s === "failed" && !run.bad_file ? '<div class="actions" style="margin-top:12px"><button id="retry">Run it again</button></div>' : ""}</div>`);
  const retry = document.getElementById("retry");
  if (retry) retry.onclick = async () => { retry.disabled = true; try { location.hash = `#/run/${(await post(`/runs/${run.id}/retry`)).id}`; } catch (e) { retry.disabled = false; tell("The run did not start", e.message); } };

  set("stages", run.stages.map((x) => {
    const st = run.status === "failed" && x.status === "running" ? "failed" : x.status;
    return `<li class="stage ${["waiting", "skipped"].includes(st) ? "idle" : ""}"><span class="mark is-${st}">${icon(st)}</span><h3>${esc(x.name)}${st === "skipped" ? " (not needed)" : ""}</h3><span class="ms">${st === "skipped" ? "" : took(x.ms)}</span>
      ${x.findings.length ? `<ul>${x.findings.map((f) => `<li class="${f.status === "pass" ? "" : `problem is-${f.status}`}">${esc(f.message)}${f.next_step ? `<span class="next"><b>Next:</b> ${esc(f.next_step)}</span>` : ""}</li>`).join("")}</ul>` : ""}</li>`;
  }).join(""));

  if (run.invoice) {
    const inv = run.invoice, removed = run.removed || [];
    const fact = (label, key, show = esc) => `<dt>${label}</dt><dd class="num">${inv[key] == null ? `<span class="blank">${removed.includes(key) ? "removed, because it is not printed" : "not found"}</span>` : show(inv[key])}</dd>`;
    set("read", `<section class="card"><h2>What the AI read</h2><dl class="facts">${fact("Vendor", "vendor_name")}${fact("GSTIN", "vendor_gstin")}${fact("Invoice number", "invoice_number")}${fact("Invoice date", "invoice_date")}${fact("PO number", "po_number")}${fact("Before tax", "before_tax", rs)}${fact("Tax", "tax", rs)}${fact("Total", "total", rs)}${fact("Bank account", "bank_account")}</dl>
      <div class="lines"><table><thead><tr><th>Item</th><th class="right">Quantity</th><th class="right">Price</th><th class="right">Amount</th></tr></thead><tbody>${inv.lines.map((l) => `<tr><td>${esc(l.description)}</td><td class="right">${l.quantity == null ? "–" : esc(Number(l.quantity))}</td><td class="right">${rs(l.unit_price) || "–"}</td><td class="right">${rs(l.amount) || "–"}</td></tr>`).join("")}</tbody></table></div></section>`);
  }
  set("review", s === "needs_review" ? reviewForm(run) : "");
  if (s === "needs_review") wireReview(run);
}

function reviewForm(run) {
  const choose = !(run.order && run.order.confirmed) && run.open_orders.length;
  const best = run.order?.po_number;
  return `<form class="card" id="decide"><h2>Your decision</h2>
    ${choose ? `<div class="field"><label for="po">Which order is this invoice for?</label><select id="po"><option value="">Choose an order</option>${run.open_orders.map((o) => `<option value="${esc(o.po_number)}">${esc(o.po_number)}: ${esc(o.description)}${o.po_number === best ? " (most likely)" : ""}</option>`).join("")}</select></div>` : ""}
    <div class="field"><label for="note">Note <span class="soft">(optional)</span></label><input id="note" maxlength="500" placeholder="For example: confirmed with the facilities team"></div>
    <div class="actions"><button type="submit" class="primary">Approve</button><button type="button" class="danger" id="no">Reject</button></div><p class="error" id="problem" hidden></p></form>`;
}

function wireReview(run) {
  const form = document.getElementById("decide"), problem = document.getElementById("problem");
  const send = async (decision, confirm) => {
    problem.hidden = true;
    try {
      const answer = await post(`/runs/${run.id}/review`, { decision, confirm, po_number: document.getElementById("po")?.value || null, note: document.getElementById("note").value });
      if (answer.done) { dialog.close(); return route(); }
      ask(`<h2>Approve against ${esc(answer.po_number)}?</h2>${answer.problems.length ? `<p>Checked again just now. These problems are still there:</p><ul>${answer.problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : "<p>Checked again just now, and no problems are left.</p>"}
        <div class="actions"><button data-close>Go back</button><button class="primary" id="yes">Approve${answer.problems.length ? " anyway" : ""}</button></div>`);
      document.getElementById("yes").onclick = () => send("approve", true);
    } catch (e) { dialog.close(); problem.textContent = e.message; problem.hidden = false; }
  };
  form.onsubmit = (e) => { e.preventDefault(); send("approve", false); };
  document.getElementById("no").onclick = () => {
    ask(`<h2>Reject this invoice?</h2><p>It will not be paid. The vendor can send a corrected one with the same number.</p><div class="actions"><button data-close>Go back</button><button class="danger" id="yes">Reject</button></div>`);
    document.getElementById("yes").onclick = () => send("reject", true);
  };
}

// ---------- Orders ----------
async function ordersScreen(current) {
  const orders = await api("/orders");
  if (!current()) return;
  main.innerHTML = `<div class="head"><div><h1>Orders</h1><p class="soft">What was ordered, and how much has been billed by approved invoices. Amounts are before tax.</p></div></div>
    <div class="orders">${orders.map((o) => { const part = Math.min(100, (o.billed / o.total) * 100); return `<section class="card"><div class="row"><h2>${esc(o.po_number)}</h2>${o.is_open ? "" : '<span class="chip is-skipped">Closed</span>'}</div>
      <p>${esc(o.description)}</p><p class="soft">${esc(o.vendor)}</p>
      <div class="bar" role="img" aria-label="${Math.round(part)}% billed"><i style="width:${part}%"></i></div><p class="num">${rs(o.billed)} of ${rs(o.total)} billed</p>
      <ul>${o.lines.map((l) => `<li class="row"><span>${esc(l.description)}</span><span class="num nowrap soft">${l.billed} of ${l.ordered}</span></li>`).join("")}</ul>
      ${o.invoices.length || o.waiting ? `<p class="soft foot">${o.invoices.length ? `Approved: ${o.invoices.map(esc).join(", ")}` : ""}${o.invoices.length && o.waiting ? ". " : ""}${o.waiting ? `Waiting for review: ${o.waiting}` : ""}</p>` : ""}${o.no_quantities.length ? `<p class="soft foot">${o.no_quantities.map(esc).join(", ")} gave no quantities, so the item counts leave it out.</p>` : ""}</section>`; }).join("")}</div>`;
}

addEventListener("hashchange", () => { route(); main.focus(); scrollTo(0, 0); });
route();
