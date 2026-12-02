"use strict";
// All content is rendered via DOM text nodes so server, model and memory text can never inject markup.
const $ = (s, r = document) => r.querySelector(s);
function h(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") e.className = v;
    else if (k === "style") for (const d of String(v).split(";")) { const i = d.indexOf(":"); if (i > 0) e.style.setProperty(d.slice(0, i).trim(), d.slice(i + 1).trim()); } // CSSOM is CSP-safe; style attributes are not
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  return e;
}
const badge = (st, txt) => h("span", { class: "badge b-" + st }, txt || st.replace(/_/g, " "));
const fmtTs = (t) => new Date(t * 1000).toLocaleString();
const bytes = (n) => (n / 1073741824).toFixed(1) + " GB";

let TOKEN = sessionStorage.getItem("jt") || "";
async function api(path, opts = {}) {
  const r = await fetch("/api" + path, {
    method: opts.method || "GET",
    headers: { Authorization: "Bearer " + TOKEN, "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (r.status === 401) { logout(); throw new Error("unauthorized"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || "HTTP " + r.status);
  return j;
}
function logout() { sessionStorage.removeItem("jt"); TOKEN = ""; $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); }

const TABS = ["Command Center", "Chat", "Memory", "Tools & Approvals", "Projects", "Audit", "Usage & Cost", "Roadmap"];
let tab = "Command Center", conv = null, timer = null;

function boot() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  const nav = $("#nav"); nav.replaceChildren();
  TABS.forEach((t) => nav.append(h("button", { class: t === tab ? "on" : "", onclick: () => { tab = t; boot(); } }, t)));
  clearInterval(timer);
  const views = { "Command Center": cc, Chat: chat, Memory: memory, "Tools & Approvals": tools, Projects: projects, Audit: audit, "Usage & Cost": usage, Roadmap: roadmap };
  views[tab]().catch((e) => $("#view").replaceChildren(h("div", { class: "panel err" }, e.message)));
  refreshHeader();
}
async function refreshHeader() {
  try {
    const s = await api("/status");
    const mb = $("#modeBadge"); mb.className = "badge " + (s.offline_mode ? "b-offline" : "b-live");
    mb.textContent = s.offline_mode ? "NO AI PROVIDER (offline)" : "AI provider configured";
    const hb = $("#haltBtn"); hb.textContent = s.halted ? "Resume execution" : "STOP execution";
    hb.onclick = async () => { await api("/stop", { method: "POST", body: { halt: !s.halted } }); boot(); };
  } catch (_) {}
}
$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault(); TOKEN = $("#tokenInput").value.trim();
  try { await api("/status"); sessionStorage.setItem("jt", TOKEN); $("#loginErr").textContent = ""; boot(); }
  catch (x) { $("#loginErr").textContent = "Authentication failed"; TOKEN = ""; }
});
$("#logoutBtn").addEventListener("click", logout);

// ---------------------------------------------------------------- Command Center
async function cc() {
  const draw = async () => {
    const s = await api("/status"), c = s.counts, sys = s.system;
    const stat = (label, v, sub) => h("div", { class: "panel" }, h("h3", {}, label), h("div", { class: "stat" }, v), h("div", { class: "muted" }, sub || ""));
    const meter = (label, pct) => h("div", {}, h("div", { class: "row" }, h("span", { class: "grow" }, label), h("span", {}, pct + "%")), h("div", { class: "bar" }, h("i", { style: `width:${Math.min(100, pct)}%` })));
    const view = h("div", { class: "grid" },
      h("div", { class: "grid g4" },
        stat("Verified operational", c.operational || 0, "checked live"),
        stat("Needs setup / untested", (c.missing_credentials || 0) + (c.configured_untested || 0) + (c.partial || 0), "credentials or partial"),
        stat("Not implemented", c.not_implemented || 0, "planned, not running"),
        stat("Pending approvals", s.pending_approvals, s.halted ? "EXECUTION HALTED" : "execution enabled")),
      s.offline_mode ? h("div", { class: "panel pending" }, h("b", {}, "No AI provider configured. "), "Chat answers are NOT AI-generated. Set ", h("code", {}, "JARVIS_ANTHROPIC_API_KEY"), " (or OpenAI/Gemini key + models), restart, then press Test on the provider below.") : null,
      h("div", { class: "grid g2" },
        h("div", { class: "panel" }, h("h3", {}, "Local host health"), h("p", { class: "muted" }, sys.scope),
          sys.memory ? meter(`Memory (${bytes(sys.memory.total - sys.memory.available)} / ${bytes(sys.memory.total)})`, sys.memory.used_pct) : null,
          ...Object.entries(sys.disks || {}).map(([p, d]) => meter("Disk " + p, d.used_pct)),
          sys.load_avg ? h("p", {}, "Load avg: " + sys.load_avg.map((x) => x.toFixed(2)).join(" / ") + " (" + sys.cpu_count + " CPUs)") : null,
          sys.uptime_s ? h("p", { class: "muted" }, "Host uptime: " + (sys.uptime_s / 3600).toFixed(1) + " h") : null),
        h("div", { class: "panel" }, h("h3", {}, "Memory & usage"),
          h("p", {}, h("b", {}, s.memory.total), " memories stored"),
          h("p", {}, "Month spend: ", h("b", {}, "$" + s.usage.month_spend_usd.toFixed(4)), s.usage.monthly_budget_usd > 0 ? " of $" + s.usage.monthly_budget_usd : " (no budget cap configured)"),
          h("div", { class: "row" }, ...["/help", "/tools", "/recall "].map((q) => h("button", { class: "ghost sm", onclick: () => { tab = "Chat"; window._prefill = q; boot(); } }, q))))),
      h("div", { class: "panel" }, h("h3", {}, "Capability truth table (live probe)"),
        h("table", {}, h("tr", {}, ...["Capability", "Status", "Detail", "Phase"].map((x) => h("th", {}, x))),
          ...s.capabilities.map((k) => h("tr", {}, h("td", {}, k.name), h("td", {}, badge(k.status)),
            h("td", { class: "wrap" }, k.detail, k.id.startsWith("provider_") && k.status !== "missing_credentials" ? h("button", { class: "sm", style: "margin-left:8px", onclick: async (ev) => { ev.target.textContent = "Testing..."; const r = await api(`/providers/${k.id.slice(9)}/test`, { method: "POST" }); alert(r.ok ? "OK: " + r.detail : "FAILED: " + r.detail); boot(); } }, "Test") : null),
            h("td", {}, "P" + k.phase))))));
    $("#view").replaceChildren(view);
  };
  await draw(); timer = setInterval(() => draw().catch(() => {}), 15000);
}

// ---------------------------------------------------------------- Chat
async function chat() {
  const msgs = h("div", { class: "msgs" }), input = h("textarea", { placeholder: "Message JARVIS...  (/help for commands)", style: "min-height:50px" }), proj = h("input", { placeholder: "project (optional)", style: "max-width:200px" });
  if (window._prefill) { input.value = window._prefill; window._prefill = ""; }
  const add = (role, text, meta) => { msgs.append(h("div", { class: "msg " + role }, text, meta ? h("small", {}, meta) : null)); msgs.scrollTop = msgs.scrollHeight; };
  const send = async () => {
    const m = input.value.trim(); if (!m) return; input.value = ""; add("user", m);
    try {
      const r = await api("/chat", { method: "POST", body: { message: m, conversation_id: conv, project: proj.value || null } });
      conv = r.conversation_id;
      const meta = r.handled_by === "command" ? "command (no model)" : r.offline ? "OFFLINE STUB - not an AI" : r.error ? "error" : `${r.provider}/${r.model} - ${r.tokens.in}+${r.tokens.out} tokens - ${r.complexity}`;
      add("assistant", r.reply, meta + (r.tool_calls.length ? " - tools: " + r.tool_calls.map((t) => t.tool + ":" + t.status).join(", ") : ""));
      if (r.pending_approvals.length) add("assistant", "Pending approval(s): " + r.pending_approvals.join(", ") + " - see Tools & Approvals.", "");
    } catch (e) { add("assistant", "Error: " + e.message, ""); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  if (conv) (await api("/conversations/" + conv)).forEach((m) => add(m.role, m.content));
  $("#view").replaceChildren(h("div", { class: "panel chat" }, msgs, h("div", { class: "row", style: "margin-top:10px" }, h("div", { class: "grow" }, input), proj, h("button", { onclick: send }, "Send"))));
}

// ---------------------------------------------------------------- Memory
async function memory() {
  const q = h("input", { placeholder: "Search memory..." }), cat = h("select", {}), list = h("div");
  const add = h("textarea", { placeholder: "New memory (secrets/API keys/passwords are refused)" }), acat = h("select", {}), aproj = h("input", { placeholder: "project (optional)" }), msg = h("p", { class: "muted" });
  const load = async () => {
    const r = await api(`/memory?q=${encodeURIComponent(q.value)}&category=${encodeURIComponent(cat.value)}`);
    if (!cat.options.length) { cat.append(h("option", { value: "" }, "all categories")); r.categories.forEach((c) => { cat.append(h("option", { value: c }, c)); acat.append(h("option", { value: c }, c)); }); }
    list.replaceChildren(h("table", {}, h("tr", {}, ...["#", "Category", "Content", "v", ""].map((x) => h("th", {}, x))),
      ...r.items.map((m) => h("tr", {}, h("td", {}, m.id), h("td", {}, m.category + (m.project ? " / " + m.project : "")), h("td", { class: "wrap" }, m.content), h("td", {}, m.version),
        h("td", {}, h("div", { class: "row" },
          h("button", { class: "sm", onclick: async () => { const n = prompt("Edit memory", m.content); if (n) { try { await api("/memory/" + m.id, { method: "PATCH", body: { content: n } }); } catch (e) { alert(e.message); } load(); } } }, "Edit"),
          h("button", { class: "sm ghost", onclick: async () => { const v = await api(`/memory/${m.id}/versions`); alert(v.length ? v.map((x) => `v${x.version}: ${x.content}`).join("\n") : "No earlier versions"); } }, "History"),
          h("button", { class: "sm danger", onclick: async () => { if (confirm("Delete permanently?")) { await api("/memory/" + m.id, { method: "DELETE" }); load(); } } }, "Delete")))))));
  };
  q.addEventListener("input", load); cat.addEventListener("change", load);
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, "Memory Explorer (keyword search; semantic search not yet implemented)"), h("div", { class: "row" }, h("div", { class: "grow" }, q), cat), list),
    h("div", { class: "panel" }, h("h3", {}, "Add memory"), add, h("div", { class: "row", style: "margin-top:8px" }, acat, h("div", { class: "grow" }, aproj),
      h("button", { onclick: async () => { try { const r = await api("/memory", { method: "POST", body: { content: add.value, category: acat.value, project: aproj.value || null } }); msg.textContent = r.duplicate ? `Duplicate of #${r.id} (${r.reason}) - not added` : `Stored #${r.id}`; add.value = ""; load(); } catch (e) { msg.textContent = "Refused: " + e.message; } } }, "Store")), msg)));
  await load();
}

// ---------------------------------------------------------------- Tools & Approvals
async function tools() {
  const [ts, ap] = await Promise.all([api("/tools"), api("/approvals")]);
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, `L${t.level} ${t.name}`))), args = h("textarea", {}, "{}"), out = h("pre", {});
  const run = async () => { try { const r = await api("/tools/execute", { method: "POST", body: { tool: sel.value, args: JSON.parse(args.value || "{}") } }); out.textContent = JSON.stringify(r, null, 2); if (r.status === "pending_approval") boot(); } catch (e) { out.textContent = "Error: " + e.message; } };
  const pend = ap.filter((a) => a.status === "pending");
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, `Pending approvals (${pend.length})`),
      ...(pend.length ? pend : [null]).map((a) => !a ? h("p", { class: "muted" }, "None") : h("div", { class: "panel pending", style: "margin-bottom:8px" },
        h("div", {}, h("b", {}, a.tool), " L" + a.level + " - requested by " + a.source + " - expires " + fmtTs(a.expires)), h("pre", {}, a.args_json),
        h("div", { class: "row", style: "margin-top:8px" },
          a.level >= 3 ? h("input", { id: "c" + a.id, class: "grow", placeholder: `type: APPROVE ${a.id}` }) : null,
          h("button", { onclick: async () => { const r = await api(`/approvals/${a.id}/approve`, { method: "POST", body: { confirm_text: a.level >= 3 ? $("#c" + a.id).value : "" } }); alert(r.status === "completed" ? "Executed: " + r.result : "Not executed: " + (r.error || r.status)); boot(); } }, "Approve & run"),
          h("button", { class: "ghost", onclick: async () => { await api(`/approvals/${a.id}/reject`, { method: "POST" }); boot(); } }, "Reject"))))),
    h("div", { class: "grid g2" },
      h("div", { class: "panel" }, h("h3", {}, "Registered tools"), h("table", {}, h("tr", {}, ...["Level", "Tool", "Description"].map((x) => h("th", {}, x))), ...ts.map((t) => h("tr", {}, h("td", {}, "L" + t.level), h("td", {}, t.name), h("td", { class: "wrap" }, t.description))))),
      h("div", { class: "panel" }, h("h3", {}, "Run a tool (L2/L3 create an approval)"), sel, h("div", { style: "height:8px" }), args, h("div", { style: "height:8px" }), h("button", { onclick: run }, "Execute"), out)),
    h("div", { class: "panel" }, h("h3", {}, "Approval history"), h("table", {}, h("tr", {}, ...["Tool", "L", "Status", "Source", "Requested"].map((x) => h("th", {}, x))), ...ap.map((a) => h("tr", {}, h("td", {}, a.tool), h("td", {}, a.level), h("td", {}, a.status), h("td", {}, a.source), h("td", {}, fmtTs(a.requested))))))));
}

// ---------------------------------------------------------------- Projects
async function projects() {
  const [ps, ts] = await Promise.all([api("/projects"), api("/tasks")]);
  const name = h("input", { placeholder: "Project name" }), desc = h("input", { placeholder: "Description" });
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, "New project"), h("div", { class: "row" }, h("div", { class: "grow" }, name), h("div", { class: "grow" }, desc),
      h("button", { onclick: async () => { try { await api("/projects", { method: "POST", body: { name: name.value, description: desc.value } }); boot(); } catch (e) { alert(e.message); } } }, "Create"))),
    ...ps.map((p) => {
      const title = h("input", { placeholder: "New task" });
      return h("div", { class: "panel" }, h("h3", {}, `${p.name} - ${p.done}/${p.tasks} done`), h("p", { class: "muted" }, p.description || ""),
        h("div", { class: "bar" }, h("i", { style: `width:${p.tasks ? (100 * p.done) / p.tasks : 0}%` })),
        h("table", {}, ...ts.filter((t) => t.project === p.name).map((t) => h("tr", {}, h("td", {}, t.title), h("td", {}, "P" + t.priority),
          h("td", {}, h("select", { onchange: async (e) => { await api("/tasks/" + t.id, { method: "PATCH", body: { status: e.target.value } }); boot(); } }, ...["todo", "doing", "blocked", "done"].map((s) => h("option", { value: s, selected: s === t.status }, s))))))),
        h("div", { class: "row", style: "margin-top:8px" }, h("div", { class: "grow" }, title), h("button", { onclick: async () => { if (title.value) { await api("/tasks", { method: "POST", body: { project: p.name, title: title.value } }); boot(); } } }, "Add task")));
    })));
}

// ---------------------------------------------------------------- Audit
async function audit() {
  const f = h("input", { placeholder: "action prefix, e.g. tool." }), res = h("span", { class: "muted" }), box = h("div");
  const load = async () => { const rows = await api("/audit?limit=200&action=" + encodeURIComponent(f.value)); box.replaceChildren(h("table", {}, h("tr", {}, ...["#", "Time", "Actor", "Action", "OK", "Detail"].map((x) => h("th", {}, x))), ...rows.map((r) => h("tr", {}, h("td", {}, r.seq), h("td", {}, fmtTs(r.ts)), h("td", {}, r.actor), h("td", {}, r.action), h("td", {}, r.ok ? "yes" : badge("offline", "FAIL")), h("td", { class: "wrap" }, h("pre", {}, r.detail)))))); };
  f.addEventListener("input", load);
  $("#view").replaceChildren(h("div", { class: "panel" }, h("h3", {}, "Activity & audit log (hash-chained)"), h("div", { class: "row" }, h("div", { class: "grow" }, f),
    h("button", { onclick: async () => { const v = await api("/audit/verify"); res.textContent = v.ok ? `Chain intact (${v.checked} entries)` : `TAMPERING at entry ${v.broken_at_seq}`; res.className = v.ok ? "" : "err"; } }, "Verify integrity"), res), box));
  await load();
}

// ---------------------------------------------------------------- Usage
async function usage() {
  const u = await api("/usage");
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "grid g4" }, h("div", { class: "panel" }, h("h3", {}, "Month spend"), h("div", { class: "stat" }, "$" + u.month_spend_usd.toFixed(4))), h("div", { class: "panel" }, h("h3", {}, "Monthly budget"), h("div", { class: "stat" }, u.monthly_budget_usd > 0 ? "$" + u.monthly_budget_usd : "not set"))),
    h("div", { class: "panel" }, h("h3", {}, "By model"), h("p", { class: "muted" }, u.note), h("table", {}, h("tr", {}, ...["Provider", "Model", "Calls", "OK", "Tokens in", "Tokens out", "Cost", "Unpriced calls"].map((x) => h("th", {}, x))), ...u.by_model.map((m) => h("tr", {}, h("td", {}, m.provider), h("td", {}, m.model), h("td", {}, m.calls), h("td", {}, m.ok_calls), h("td", {}, m.tin), h("td", {}, m.tout), h("td", {}, m.cost == null ? "unknown" : "$" + m.cost.toFixed(4)), h("td", {}, m.unpriced))))),
    h("div", { class: "panel" }, h("h3", {}, "By project"), h("table", {}, h("tr", {}, ...["Project", "Calls", "Tokens", "Cost"].map((x) => h("th", {}, x))), ...u.by_project.map((p) => h("tr", {}, h("td", {}, p.project), h("td", {}, p.calls), h("td", {}, p.tokens), h("td", {}, p.cost == null ? "unknown" : "$" + p.cost.toFixed(4))))))));
}

// ---------------------------------------------------------------- Roadmap
async function roadmap() {
  const r = await api("/requirements");
  $("#view").replaceChildren(h("div", { class: "panel" }, h("h3", {}, "Specification traceability - all 26 sections preserved"),
    h("table", {}, h("tr", {}, ...["§", "Requirement area", "Phase", "Status", "What exists / what remains"].map((x) => h("th", {}, x))),
      ...r.map((s) => h("tr", {}, h("td", {}, s.id), h("td", {}, s.title), h("td", {}, "P" + s.phase), h("td", {}, badge(s.status === "implemented" ? "implemented" : s.status === "partial" ? "partial" : "planned", s.status)), h("td", { class: "wrap" }, s.notes))))));
}

if (TOKEN) api("/status").then(boot).catch(() => logout());
