let state = { calls: [], settings: { persona: {} }, case_stages: {}, stages: [] };

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const fmtWhen = (w) => new Date(w).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const money = (n) => "$" + n.toLocaleString();
const pretty = (n) => { const d = String(n || "").replace(/\D/g, "").slice(-10); return d.length === 10 ? `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}` : n; };
const calls = () => state.calls;
const dateOnly = (d) => (d ? new Date(d + "T12:00").toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : "");

async function api(method, path, body) {
  const res = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `Something went wrong (${res.status})`);
  return data;
}

function groups() {
  const map = new Map();
  for (const c of calls()) {
    const key = c.company || c.number || "Unknown number";
    if (!map.has(key)) map.set(key, { key, company: c.company, numbers: new Set(), calls: [] });
    const g = map.get(key);
    if (c.number) g.numbers.add(c.number);
    g.calls.push(c);
  }
  return [...map.values()].sort((a, b) => b.calls.length - a.calls.length);
}

function caseFor(g) {
  const s = state.settings;
  const robo = g.calls.filter((c) => c.kind.startsWith("Recorded") || c.kind.startsWith("Voicemail")).length;
  const yearAgo = new Date(Date.now() - 365 * 864e5).toISOString();
  const recent = g.calls.filter((c) => c.when >= yearAgo.slice(0, 16)).length;
  const dncEligible = s.on_dnc_list && recent >= 2;
  const violations = (dncEligible ? recent : 0) + robo;
  return { robo, dncEligible, violations, low: violations * 500, high: violations * 1500 };
}

function renderStats() {
  const cases = groups().filter((g) => g.company).map(caseFor);
  const high = cases.reduce((s, c) => s + c.high, 0);
  const low = cases.reduce((s, c) => s + c.low, 0);
  const wasted = Math.round(calls().reduce((s, c) => s + (c.ai ? c.ai.minutes : 0), 0));
  $("#stats").innerHTML = `
    <div class="stat"><b>${calls().length}</b><span>spam calls logged</span></div>
    <div class="stat"><b>${groups().filter((g) => g.calls.length > 1).length}</b><span>repeat offenders</span></div>
    <div class="stat money"><b>${money(low)}${low ? "+" : ""}</b><span>they could owe you (up to ${money(high)})</span></div>
    <div class="stat"><b>${wasted} min</b><span>of their time wasted by your AI</span></div>`;
}

function renderCalls() {
  $("#calls-empty").classList.toggle("hidden", calls().length > 0);
  $("#call-list").innerHTML = calls().map((c) => `
    <li data-call-id="${c.id}">
      <div class="line1"><span class="num">${esc(c.number || "Number not known yet")}</span><span class="meta">${fmtWhen(c.when)}</span></div>
      <div class="meta">${esc(c.company || "Unknown company")}${c.pitch ? " · " + esc(c.pitch) : ""}</div>
      <div style="margin-top:6px">
        ${c.ai ? `<span class="tag ai">AI answered · ${Math.round(c.ai.minutes)} min</span>` : ""}
        ${c.spam_risk ? '<span class="tag red">Spam Risk</span>' : ""}
        <span class="tag">${esc(c.kind)}</span>
        ${c.ftc ? '<span class="tag green">FTC reported</span>' : ""}
        ${c.fcc ? '<span class="tag green">FCC reported</span>' : ""}
      </div>
    </li>`).join("");
}

function renderOffenders() {
  const gs = groups();
  $("#offender-list").innerHTML = gs.length ? gs.map((g) => `
    <li data-offender="${esc(g.key)}">
      <div class="line1"><span class="num">${esc(g.company || g.key)}</span><span class="tag ${g.calls.length > 1 ? "red" : ""}">${g.calls.length} call${g.calls.length > 1 ? "s" : ""}</span></div>
      <div class="meta">${g.numbers.size ? "From " + [...g.numbers].map(esc).join(", ") : "Number not known"}</div>
      <div class="meta">Last call ${fmtWhen(g.calls.map((c) => c.when).sort().pop())}${g.company ? " · <b>Can be sued</b>" : " · No company name yet: send their next call to your AI"}</div>
    </li>`).join("") : '<p class="hint empty">Nobody yet.</p>';
}

function renderCases() {
  const s = state.settings;
  const sueable = groups().filter((g) => g.company);
  $("#case-list").innerHTML = `
    <p class="hint">A case opens for every caller you got a real company name from. Only US companies can be sued; overseas scammers can't. This is not legal advice.</p>
    ${sueable.length ? "" : '<p class="hint empty">No cases yet. You need a company name, which your AI answerer is built to get.</p>'}
    ${sueable.map((g) => {
      const k = caseFor(g);
      const stage = state.case_stages[g.key] ?? (k.violations ? 1 : 0);
      return `<div class="case" data-case="${esc(g.key)}">
        <div class="line1"><h2>${esc(g.company)}</h2><span class="tag">${g.calls.length} call${g.calls.length > 1 ? "s" : ""}</span></div>
        <div class="owed">${money(k.low)} to ${money(k.high)}</div>
        <div class="meta">${k.violations} possible violations · $500 each, up to $1,500 if they did it on purpose</div>
        <ul class="checklist">
          <li class="${s.on_dnc_list ? "ok" : "no"}">Your number is on the Do Not Call list${s.dnc_since ? " (since " + dateOnly(s.dnc_since) + ")" : ""}</li>
          <li class="${k.dncEligible ? "ok" : "no"}">More than one call from them in 12 months</li>
          <li class="${k.robo ? "ok" : "no"}">${k.robo} used a recorded or robot voice</li>
          <li class="${g.calls.some((c) => c.callback) ? "ok" : "no"}">You have a callback number or website for them</li>
          <li class="${g.calls.some((c) => c.ai && c.ai.address) ? "ok" : "no"}">You have their mailing address</li>
        </ul>
        <div class="stage">${state.stages.map((st, j) => `<span class="${j <= stage ? "done" : ""}" data-stage="${j}" data-company="${esc(g.key)}">${st}</span>`).join("")}</div>
        <div class="row">
          <button class="primary small" data-letter="${esc(g.key)}">Write demand letter</button>
          <button class="ghost small" data-evidence="${esc(g.key)}">See call log for court</button>
        </div>
      </div>`;
    }).join("")}`;
}

function renderReports() {
  $("#report-list").innerHTML = calls().map((c) => `
    <li>
      <div class="line1"><span class="num">${esc(c.number || "Number not known")}</span><span class="meta">${fmtWhen(c.when)}</span></div>
      <div class="meta">${esc(c.company || "Unknown company")}${c.pitch ? " · " + esc(c.pitch) : ""}</div>
      <div class="row" style="margin-top:8px">
        <button class="${c.ftc ? "ghost" : "primary"} small" data-report="ftc" data-id="${c.id}">${c.ftc ? "FTC reported" : "Report to FTC"}</button>
        <button class="${c.fcc ? "ghost" : "primary"} small" data-report="fcc" data-id="${c.id}">${c.fcc ? "FCC reported" : "Report to FCC"}</button>
      </div>
    </li>`).join("");
}

function renderAi() {
  const s = state.settings;
  $("#ai-number").textContent = s.phone_number ? pretty(s.phone_number) : "Not set up";
  $("#ai-status").textContent = s.phone_number ? "Ready to take calls" : "Not set up";
  $("#ai-contact").href = "/spam-bot.vcf";
  $("#ai-contact").classList.toggle("hidden", !s.phone_number);
  $("#setup-form").classList.toggle("hidden", !!s.phone_number);
  const pf = $("#persona-form");
  for (const k of ["character_name", "character", "voice", "fake_details", "first_message"]) if (document.activeElement !== pf[k]) pf[k].value = s.persona[k] ?? "";
  const mf = $("#me-form");
  if (document.activeElement !== mf.my_number) mf.my_number.value = s.my_number || "";
  mf.on_dnc_list.checked = !!s.on_dnc_list;
  mf.dnc_since.value = s.dnc_since || "";
}

function openSheet(html) { $("#sheet-body").innerHTML = html + '<div class="row" style="margin-top:14px"><button class="ghost" id="close-sheet">Close</button></div>'; $("#sheet").classList.remove("hidden"); }
const closeSheet = () => $("#sheet").classList.add("hidden");

function letterFor(key) {
  const g = groups().find((x) => x.key === key);
  const k = caseFor(g);
  const s = state.settings;
  const address = g.calls.map((c) => c.ai && c.ai.address).find(Boolean) || "[Company address]";
  const lines = g.calls.slice().sort((a, b) => a.when.localeCompare(b.when)).map((c) => `  - ${fmtWhen(c.when)}${c.number ? " from " + c.number : ""} (${c.kind.toLowerCase()})`).join("\n");
  return `[Your name]
[Your address]
${new Date().toLocaleDateString(undefined, { month: "long", day: "numeric", year: "numeric" })}

${g.company}
${address}

Re: Violations of the Telephone Consumer Protection Act, 47 U.S.C. § 227

To whom it may concern:

My telephone number, ${s.my_number ? pretty(s.my_number) : "[your number]"}, has been registered on the National Do Not Call Registry since ${s.dnc_since ? dateOnly(s.dnc_since) : "[date]"}. I have never done business with ${g.company} or given consent to be called.

Your company, or someone calling on its behalf, called my number ${g.calls.length} time${g.calls.length > 1 ? "s" : ""}:
${lines}

${k.robo ? `${k.robo} of these calls used an artificial or prerecorded voice. ` : ""}These calls violate ${k.robo ? "47 U.S.C. § 227(b) and " : ""}§ 227(c)(5), which provide statutory damages of $500 per violation, and up to $1,500 per violation when the violations are willful or knowing.

I am prepared to settle this matter for ${money(k.low)}. If I do not receive payment within 30 days of this letter, I will file a claim in small claims court seeking up to ${money(k.high)}.

Please also add my number to your company's internal do-not-call list and send me a copy of your do-not-call policy, as 47 C.F.R. § 64.1200(d) requires.

Sincerely,
[Your name]`;
}

function detailFor(c) {
  const ai = c.ai;
  const field = (label, name, value) => `<dt>${label}</dt><dd><input data-edit="${name}" data-id="${c.id}" value="${esc(value)}" placeholder="Not found"></dd>`;
  let html = `<h2>${esc(c.number || "Number not known yet")}</h2><div class="meta">${fmtWhen(c.when)}${ai ? ` · AI kept them on ${Math.round(ai.minutes)} minutes` : " · Logged by hand"}</div>`;
  if (ai && ai.recording_url) html += `<audio controls preload="none" src="${esc(ai.recording_url)}" style="width:100%;margin:10px 0"></audio>`;
  if (ai && ai.summary) html += `<p>${esc(ai.summary)}</p>`;
  html += `<dl class="facts">
    ${field("Number", "number", c.number)}
    ${field("Company", "company", c.company)}
    ${field("Callback / website", "callback", c.callback)}
    ${field("Selling", "pitch", c.pitch)}
    ${ai ? `<dt>Address</dt><dd>${esc(ai.address) || '<span class="tag red">Not found</span>'}</dd><dt>Agent</dt><dd>${esc(ai.agent) || "Not found"}</dd><dt>Calling from</dt><dd>${esc(ai.in_us) || "Not found"}</dd>` : ""}
    <dt>Type of call</dt><dd>${esc(c.kind)}</dd>
    ${field("Notes", "notes", c.notes)}
  </dl><div class="meta">Edits save when you leave a box.</div>`;
  if (ai) {
    html += `<h3 style="margin-top:12px">Transcript</h3><div class="transcript">${ai.transcript.length ? ai.transcript.map(([who, line]) => `<p class="${who === "AI" ? "bot" : ""}"><span class="who">${who === "AI" ? "Your AI" : "Caller"}:</span>${esc(line)}</p>`).join("") : '<p class="hint">No transcript yet.</p>'}</div>
      <div class="row" style="margin-top:8px"><a href="/api/calls/${c.id}/raw" target="_blank" rel="noopener" class="small">View raw record</a><a href="https://dashboard.vapi.ai/calls/${esc(ai.vapi_call_id)}" target="_blank" rel="noopener" class="small">Open in Vapi</a></div>`;
  }
  html += `<div class="row" style="margin-top:12px"><button class="ghost small" data-delete="${c.id}">Delete this call</button></div>`;
  return html;
}

function renderAll() { renderStats(); renderCalls(); renderOffenders(); renderCases(); renderReports(); renderAi(); }

async function load() { state = await api("GET", "/api/state"); renderAll(); }

async function sync(quiet) {
  const status = $("#sync-status");
  status.textContent = "Checking...";
  try {
    const r = await api("POST", "/api/sync");
    state = r.state; renderAll();
    status.textContent = r.added ? `${r.added} new AI call${r.added > 1 ? "s" : ""}` : (quiet ? "" : "No new AI calls");
  } catch (e) { status.innerHTML = `<span class="error">${esc(e.message)}</span>`; }
}

async function copy(text, btn) {
  try { await navigator.clipboard.writeText(text); btn.textContent = "Copied"; } catch { btn.textContent = "Select and copy the text above"; }
}

document.addEventListener("change", async (e) => {
  const t = e.target;
  if (t.dataset.edit) {
    try { state = await api("PATCH", `/api/calls/${t.dataset.id}`, { [t.dataset.edit]: t.value }); renderAll(); } catch (err) { alert(err.message); }
  }
});

document.addEventListener("click", async (e) => {
  const t = e.target;
  try {
    if (t.matches("#tabs button")) {
      document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b === t));
      document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === "tab-" + t.dataset.tab));
    } else if (t.id === "sync") {
      await sync(false);
    } else if (t.id === "open-log") {
      $("#log-form").classList.remove("hidden"); t.classList.add("hidden");
      $("#log-form [name=when]").value = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    } else if (t.id === "cancel-log") {
      $("#log-form").reset(); $("#log-form").classList.add("hidden"); $("#open-log").classList.remove("hidden");
    } else if (t.id === "save-call") {
      const f = new FormData($("#log-form"));
      if (!f.get("number")) { alert("Add the number that called."); return; }
      state = await api("POST", "/api/calls", { number: pretty(f.get("number")), when: f.get("when"), spam_risk: !!f.get("spamRisk"), kind: f.get("kind"), pitch: f.get("pitch"), company: f.get("company"), callback: f.get("callback"), notes: f.get("notes") });
      $("#log-form").reset(); $("#log-form").classList.add("hidden"); $("#open-log").classList.remove("hidden");
      renderAll();
    } else if (t.closest("#call-list li[data-call-id]")) {
      openSheet(detailFor(calls().find((x) => x.id === t.closest("li").dataset.callId)));
    } else if (t.dataset.delete) {
      if (!confirm("Delete this call from your log?")) return;
      state = await api("DELETE", `/api/calls/${t.dataset.delete}`); closeSheet(); renderAll();
    } else if (t.dataset.stage) {
      state = await api("PUT", "/api/cases", { company: t.dataset.company, stage: Number(t.dataset.stage) }); renderAll();
    } else if (t.dataset.letter) {
      openSheet(`<h2>Demand letter</h2><p class="hint">Fill in the bracketed parts, print it, and send it by certified mail so you have proof it arrived. Not legal advice.</p><div class="letter" id="letter-text">${esc(letterFor(t.dataset.letter))}</div><div class="row" style="margin-top:10px"><button class="primary" id="copy-letter">Copy letter</button><button class="ghost" data-stage="2" data-company="${esc(t.dataset.letter)}">Mark as sent</button></div>`);
    } else if (t.id === "copy-letter") {
      await copy($("#letter-text").textContent, t);
    } else if (t.dataset.evidence) {
      const g = groups().find((x) => x.key === t.dataset.evidence);
      openSheet(`<h2>Call log: ${esc(g.company)}</h2><p class="hint">Print this and bring it to small claims court, with the recordings.</p><div class="copybox">${g.calls.slice().sort((a, b) => a.when.localeCompare(b.when)).map((c) => `${fmtWhen(c.when)}  ${c.number || "number unknown"}  ${c.kind}${c.pitch ? "  " + c.pitch : ""}${c.ai ? `  (AI call, ${Math.round(c.ai.minutes)} min, recorded)` : ""}${c.notes ? "\n    " + c.notes : ""}`).map(esc).join("\n")}</div>`);
    } else if (t.dataset.report) {
      const c = calls().find((x) => x.id === t.dataset.id);
      const ftc = t.dataset.report === "ftc";
      const url = ftc ? "https://reportfraud.ftc.gov/" : "https://consumercomplaints.fcc.gov/";
      const details = `Date and time: ${fmtWhen(c.when)}\nNumber that called: ${c.number || "unknown"}\nType of call: ${c.kind}\nWhat they were selling: ${c.pitch || "unknown"}\nCompany named: ${c.company || "none given"}\nCallback number/website: ${c.callback || "none"}\nMy number is on the Do Not Call list: ${state.settings.on_dnc_list ? "yes" : "no"}\nDetails: ${(c.ai && c.ai.summary) || c.notes || ""}`;
      openSheet(`<h2>Report to the ${ftc ? "FTC" : "FCC"}</h2><p class="hint">Copy the details, open the form, and paste them in.</p><div class="copybox" id="report-text">${esc(details)}</div><div class="row" style="margin-top:10px"><button class="primary" id="copy-report">Copy details</button><a href="${url}" target="_blank" rel="noopener">Open ${ftc ? "reportfraud.ftc.gov" : "consumercomplaints.fcc.gov"}</a><button class="ghost" data-mark="${t.dataset.report}" data-id="${c.id}">Mark as reported</button></div>`);
    } else if (t.id === "copy-report") {
      await copy($("#report-text").textContent, t);
    } else if (t.dataset.mark) {
      state = await api("PATCH", `/api/calls/${t.dataset.id}`, { [t.dataset.mark]: true }); closeSheet(); renderAll();
    } else if (t.id === "save-persona") {
      const pf = $("#persona-form");
      const persona = Object.fromEntries(["character_name", "character", "voice", "fake_details", "first_message"].map((k) => [k, pf[k].value]));
      $("#persona-saved").textContent = "Saving...";
      state = await api("PUT", "/api/settings", { persona }); renderAll();
      $("#persona-saved").textContent = "Saved. The next call uses it.";
    } else if (t.id === "set-up-line") {
      $("#setup-status").textContent = "Setting up...";
      try {
        state = await api("POST", "/api/setup", { area_code: $("#setup-form").area_code.value }); renderAll();
        $("#setup-status").textContent = "";
      } catch (err) { $("#setup-status").innerHTML = `<span class="error">${esc(err.message)}</span>`; }
    } else if (t.id === "save-me") {
      const mf = $("#me-form");
      state = await api("PUT", "/api/settings", { my_number: mf.my_number.value, on_dnc_list: mf.on_dnc_list.checked, dnc_since: mf.dnc_since.value }); renderAll();
      $("#me-saved").textContent = "Saved.";
    } else if (t.id === "close-sheet" || t.id === "sheet") {
      closeSheet();
    }
  } catch (err) {
    alert(err.message);
  }
});

load().then(() => sync(true));
