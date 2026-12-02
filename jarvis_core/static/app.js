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


// ---------------------------------------------------------------- Voice & sound (browser features)
// Read-aloud uses the browser/Windows voices. Push-to-talk uses the browser's speech recognition
// (in Chrome/Edge this sends audio to the browser vendor's servers). Nothing is recorded unless you hold the button.
const PREF = {
  get: (k, d) => { try { const v = localStorage.getItem("jv_" + k); return v === null ? d : JSON.parse(v); } catch (_) { return d; } },
  set: (k, v) => { try { localStorage.setItem("jv_" + k, JSON.stringify(v)); } catch (_) {} },
};
let audioCtx = null;
function beep(kind) {
  if (!PREF.get("sound", true)) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const seqs = { send: [[500, 0.05]], reply: [[660, 0.08], [880, 0.1]], approval: [[520, 0.1], [520, 0.1], [780, 0.14]], error: [[220, 0.22]] };
    let t = audioCtx.currentTime;
    for (const [f, d] of seqs[kind] || []) {
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.type = "sine"; o.frequency.value = f;
      g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.12, t + 0.01); g.gain.exponentialRampToValueAtTime(0.0001, t + d);
      o.connect(g); g.connect(audioCtx.destination); o.start(t); o.stop(t + d + 0.02); t += d + 0.03;
    }
  } catch (_) {}
}
const isArabic = (s) => /[؀-ۿ]/.test(s);
if ("speechSynthesis" in window) speechSynthesis.getVoices(); // voices load asynchronously
function speak(text) {
  if (!("speechSynthesis" in window)) return "Speech is not supported in this browser.";
  speechSynthesis.cancel();
  const ar = isArabic(text), voices = speechSynthesis.getVoices();
  const v = voices.find((x) => x.lang.toLowerCase().startsWith(ar ? "ar" : "en"));
  if (ar && !v) return "No Arabic voice is installed in Windows (Settings > Time & language > Speech > Add voices).";
  const u = new SpeechSynthesisUtterance(text.slice(0, 1500));
  if (v) u.voice = v;
  u.lang = v ? v.lang : "en-US"; u.rate = PREF.get("rate", 1);
  speechSynthesis.speak(u);
  return "";
}
function makeMic(onText, onState) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) return null;
  let rec = null;
  return {
    start() {
      rec = new SR(); rec.lang = PREF.get("lang", "en-US"); rec.interimResults = true; rec.continuous = false;
      rec.onresult = (e) => { let t = ""; for (const r of e.results) t += r[0].transcript; onText(t, e.results[e.results.length - 1].isFinal); };
      rec.onerror = (e) => onState("error: " + e.error);
      rec.onend = () => onState("idle");
      try { rec.start(); onState("listening"); } catch (_) {}
    },
    stop() { try { rec && rec.stop(); } catch (_) {} },
  };
}

const TABS = ["Command Center", "Chat", "AI Providers", "Memory", "Tools & Approvals", "Projects", "Audit", "Usage & Cost", "Roadmap"];
let tab = "Command Center", conv = null, timer = null;

function boot() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  const nav = $("#nav"); nav.replaceChildren();
  TABS.forEach((t) => nav.append(h("button", { class: t === tab ? "on" : "", onclick: () => { tab = t; boot(); } }, t)));
  clearInterval(timer);
  const views = { "Command Center": cc, Chat: chat, "AI Providers": providersTab, Memory: memory, "Tools & Approvals": tools, Projects: projects, Audit: audit, "Usage & Cost": usage, Roadmap: roadmap };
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
      s.offline_mode ? h("div", { class: "panel pending" }, h("b", {}, "No AI provider configured. "), "Chat answers are NOT AI-generated. ", h("button", { class: "sm", onclick: () => { tab = "AI Providers"; boot(); } }, "Add an API key")) : null,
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
  const status = h("span", { class: "muted" });
  if (window._prefill) { input.value = window._prefill; window._prefill = ""; }
  const add = (role, text, meta) => {
    const kids = [text];
    if (meta) kids.push(h("small", {}, meta));
    if (role === "assistant" && text) kids.push(h("button", { class: "sm ghost", style: "margin-top:6px", onclick: () => { status.textContent = speak(text); } }, "Speak"));
    msgs.append(h("div", { class: "msg " + role }, ...kids)); msgs.scrollTop = msgs.scrollHeight;
  };
  const send = async () => {
    const m = input.value.trim(); if (!m) return; input.value = ""; add("user", m); beep("send");
    try {
      const r = await api("/chat", { method: "POST", body: { message: m, conversation_id: conv, project: proj.value || null } });
      conv = r.conversation_id;
      const meta = r.handled_by === "command" ? "command (no model)" : r.offline ? "OFFLINE STUB - not an AI" : r.error ? "error" : `${r.provider}/${r.model} - ${r.tokens.in}+${r.tokens.out} tokens - ${r.complexity}`;
      add("assistant", r.reply, meta + (r.tool_calls.length ? " - tools: " + r.tool_calls.map((t) => t.tool + ":" + t.status).join(", ") : ""));
      if (r.pending_approvals.length) { add("assistant", "Pending approval(s): " + r.pending_approvals.join(", ") + " - see Tools & Approvals.", ""); beep("approval"); }
      else beep(r.error ? "error" : "reply");
      if (PREF.get("autoread", false) && r.reply) status.textContent = speak(r.reply);
    } catch (e) { add("assistant", "Error: " + e.message, ""); beep("error"); }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } });
  // voice controls
  const micBtn = h("button", { id: "micBtn", title: "Hold to talk" }, "Hold to talk");
  const mic = makeMic((t, fin) => { input.value = t; if (fin && PREF.get("autosend", false)) send(); },
    (st) => { status.textContent = st === "listening" ? "Listening... release to stop" : st === "idle" ? "" : st; micBtn.classList.toggle("danger", st === "listening"); });
  if (!mic) { micBtn.disabled = true; status.textContent = "Speech recognition is not supported in this browser (use Chrome or Edge)."; }
  else {
    const go = (ev) => { ev.preventDefault(); mic.start(); };
    micBtn.addEventListener("mousedown", go); micBtn.addEventListener("touchstart", go);
    ["mouseup", "mouseleave", "touchend"].forEach((e) => micBtn.addEventListener(e, () => mic.stop()));
  }
  const chk = (label, key, def) => h("label", { class: "row", style: "gap:4px;cursor:pointer" }, h("input", { type: "checkbox", style: "width:auto", checked: PREF.get(key, def) ? true : false, onchange: (e) => PREF.set(key, e.target.checked) }), label);
  const lang = h("select", { style: "width:auto", onchange: (e) => PREF.set("lang", e.target.value) }, ...[["en-US", "English (US)"], ["ar-SY", "Arabic (Syria)"], ["ar-SA", "Arabic (Saudi)"]].map(([v, l]) => h("option", { value: v, selected: PREF.get("lang", "en-US") === v }, l)));
  const voiceRow = h("div", { class: "row", style: "margin-top:8px" }, micBtn, "Mic language:", lang, chk("Auto-send after speaking", "autosend", false), chk("Read replies aloud", "autoread", false), chk("Sound effects", "sound", true),
    h("button", { class: "sm ghost", onclick: () => { if ("speechSynthesis" in window) speechSynthesis.cancel(); } }, "Stop speaking"), status);
  if (conv) (await api("/conversations/" + conv)).forEach((m) => add(m.role, m.content));
  $("#view").replaceChildren(h("div", { class: "panel chat" }, msgs, h("div", { class: "row", style: "margin-top:10px" }, h("div", { class: "grow" }, input), proj, h("button", { onclick: send }, "Send")), voiceRow));
}


// ---------------------------------------------------------------- AI Providers
async function providersTab() {
  const list = await api("/settings/providers");
  const help = { anthropic: "Key from console.anthropic.com (paid, billed by use). Default models are filled in.",
                 openai: "Key from platform.openai.com. Enter the model names you want, e.g. model-name:2 (tier 1 fast .. 3 strongest).",
                 gemini: "Key from aistudio.google.com (has a free tier, limits vary). Enter model names as shown there, e.g. model-name:2." };
  const cards = list.map((p) => {
    const key = h("input", { type: "password", autocomplete: "off", placeholder: p.has_key ? "key saved (" + p.key_hint + ") - paste to replace" : "Paste API key" });
    const models = h("input", { placeholder: "models, e.g. model-id:1,model-id:3", value: p.models });
    const out = h("p", { class: "muted" });
    const st = h("span", {});
    const setStatus = (v) => st.replaceChildren(badge(v.has_key && !v.needs_models ? "configured_untested" : "missing_credentials", v.has_key ? (v.needs_models ? "key saved, models needed" : "key saved (" + (v.source || "") + ")") : "no key"));
    setStatus(p);
    return h("div", { class: "panel" }, h("h3", {}, p.name), h("p", { class: "muted" }, help[p.name]),
      h("p", {}, "Status: ", st, h("span", {}, ""), h("span", { class: "hidden" }, badge(p.has_key && !p.needs_models ? "configured_untested" : "missing_credentials", p.has_key ? "x" : "x"))),
      key, h("div", { style: "height:8px" }), models, h("div", { class: "row", style: "margin-top:10px" },
        h("button", { onclick: async () => {
          out.className = "muted"; out.textContent = "Saving...";
          try {
            const body = {}; if (key.value.trim()) body.api_key = key.value.trim(); if (models.value.trim()) body.models = models.value.trim();
            setStatus(await api("/settings/providers/" + p.name, { method: "POST", body })); key.value = ""; out.textContent = "Saved. Testing with a real request...";
            const r = await api(`/providers/${p.name}/test`, { method: "POST" });
            out.className = r.ok ? "" : "err"; out.textContent = (r.ok ? "WORKS: " : "TEST FAILED: ") + r.detail; if (r.ok) setTimeout(boot, 1500);
          } catch (e) { out.className = "err"; out.textContent = e.message; }
        } }, "Save & test"),
        p.has_key && p.source === "saved" ? h("button", { class: "danger", onclick: async () => { if (confirm("Remove the saved key?")) { await api("/settings/providers/" + p.name, { method: "DELETE" }); boot(); } } }, "Remove key") : null), out);
  });
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, "AI providers"), h("p", {}, "Add at least one key to turn chat from offline mode into real AI answers. Keys are saved only in the ", h("code", {}, "data"), " folder on this computer (not in memory, not in the audit log, never shown again) and apply immediately - no restart.")),
    h("div", { class: "grid g2" }, ...cards)));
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
