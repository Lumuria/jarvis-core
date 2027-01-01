"use strict";
// All content is rendered via DOM text nodes so server, model and memory text can never inject markup.
const $ = (s, r = document) => r.querySelector(s);
// Arabic UI: any literal text that has an entry in I18N.ar is translated at render time (exact match; dynamic server text stays as is)
function tx(t) {
  let d;
  try { if (LANG !== "ar") return t; d = I18N.ar; } catch (_) { return t; }   // LANG/I18N are defined further down; before that nothing is translated
  if (d[t]) return d[t];
  const m = t.match(/^(\s*)(.*?)(\s*)$/s);
  return m && m[2] && d[m[2]] ? m[1] + d[m[2]] + m[3] : t;
}
function h(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") e.className = v;
    else if (k === "style") for (const d of String(v).split(";")) { const i = d.indexOf(":"); if (i > 0) e.style.setProperty(d.slice(0, i).trim(), d.slice(i + 1).trim()); } // CSSOM is CSP-safe; style attributes are not
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) e.setAttribute(k, v === true ? "" : (k === "placeholder" || k === "title") ? tx(String(v)) : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(tx(String(k))));
  if (tag === "p" && kids.length === 1 && typeof kids[0] === "string" && /\bmuted\b/.test(e.className) && /^(None\.|No [\w ,&-]+\.|Nothing [\w ,&-]*\.)$/.test(kids[0])) e.classList.add("empty");   // honest empty state
  return e;
}
const badge = (st, txt) => h("span", { class: "badge b-" + st }, txt || st.replace(/_/g, " "));
const fmtTs = (t) => new Date(t * 1000).toLocaleString();
const bytes = (n) => (n / 1073741824).toFixed(1) + " GB";

// The desktop window opens "/#jt=<token>": keep it in this tab's sessionStorage and erase it from the address bar right away.
(() => { const m = /[#&]jt=([^&]+)/.exec(location.hash); if (!m) return; try { sessionStorage.setItem("jt", decodeURIComponent(m[1])); } catch (_) { /* fall back to manual sign-in */ } try { history.replaceState(null, "", location.pathname + location.search); } catch (_) { /* ignore */ } })();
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



// ---------------------------------------------------------------- Voice engine (browser speech + WebAudio; no API key needed)
// Speech output uses voices installed in the browser/Windows. Microsoft Edge exposes free "Online (Natural)" neural voices.
// Speech input uses the browser's recognizer (Chrome/Edge send audio to the vendor's servers, so it needs internet).
const PREF = {
  get: (k, d) => { try { const v = localStorage.getItem("jv_" + k); return v === null ? d : JSON.parse(v); } catch (_) { return d; } },
  set: (k, v) => { try { localStorage.setItem("jv_" + k, JSON.stringify(v)); } catch (_) {} },
};
const synth = "speechSynthesis" in window ? window.speechSynthesis : null;
let VOICES = [];
const loadVoices = () => { if (synth) VOICES = synth.getVoices(); };
if (synth) { loadVoices(); synth.addEventListener("voiceschanged", loadVoices); }
const isArabic = (s) => /[؀-ۿ]/.test(s);
const isNatural = (v) => /natural|neural/i.test(v.name);
function voiceScore(v, lang) {
  const l = v.lang.toLowerCase().replace("_", "-");
  if (!l.startsWith(lang)) return -1;
  let s = 0; const n = v.name;
  if (/natural|neural|multilingual/i.test(n)) s += 60;
  if (/online/i.test(n)) s += 30;
  if (/google/i.test(n)) s += 20;
  if (lang === "en") { if (/en-gb/.test(l)) s += 12; if (/ryan|guy|davis|george|james|daniel|arthur|male/i.test(n)) s += 10; }
  if (lang === "ar") { if (/ar-sy|ar-lb|ar-jo|ar-sa/.test(l)) s += 4; if (/hamed|shakir|naayf|male/i.test(n)) s += 5; }
  return s;
}
const voicesFor = (lang) => VOICES.map((v) => [voiceScore(v, lang), v]).filter(([s]) => s >= 0).sort((a, b) => b[0] - a[0]).map(([, v]) => v);
function pickVoice(lang) { const saved = PREF.get("voice_" + lang, ""), list = voicesFor(lang); return list.find((v) => v.name === saved) || list[0] || null; }

// make text sound natural: no markdown symbols, links, emoji or memory ids
function cleanForSpeech(t) {
  const brand = isArabic(t) ? "جارفس" : "Jarvis";   // "J.A.R.V.I.S." would be spelled out letter by letter
  return t.replace(/\bJ\.?\s?A\.?\s?R\.?\s?V\.?\s?I\.?\s?S\b\.?/gi, brand).replace(/```[\s\S]*?```/g, " code block. ").replace(/https?:\/\/\S+/g, " link ").replace(/\(#\d+\)/g, "").replace(/#(\d+)/g, "$1")
    .replace(/[*_`~>#|]/g, " ").replace(/^\s*[-•]\s+/gm, "").replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/gu, "").replace(/[\[\]]/g, "")
    .replace(/\s*\n+\s*/g, ". ").replace(/\.\s*\./g, ".").replace(/\s{2,}/g, " ").trim();
}
// short chunks: more natural phrasing and avoids the browser cutting off long utterances
function chunks(t, max = 170) {
  const out = []; let cur = "";
  for (const p of t.split(/(?<=[.!?؟۔:;])\s+/)) {
    if (cur && (cur + " " + p).length > max) { out.push(cur); cur = p; } else cur = cur ? cur + " " + p : p;
  }
  if (cur) out.push(cur);
  return out.flatMap((c) => (c.length > 260 ? c.match(/.{1,240}(\s|$)/g) : [c]));
}

// ---- bilingual voice helpers (pure functions, unit-tested in Node)
// split text into runs of Arabic / Latin so each run is spoken by a voice of its own language
function scriptRuns(t) {
  const runs = []; let cur = "", curLang = null;
  for (const part of t.split(/(\s+)/)) {
    if (!part) continue;
    const l = /[؀-ۿݐ-ݿ]/.test(part) ? "ar" : /[A-Za-z]/.test(part) ? "en" : null;   // digits/punctuation/space follow the current run
    if (l && curLang && l !== curLang) { runs.push([curLang, cur.trim()]); cur = ""; }
    if (l) curLang = l;
    cur += part;
  }
  if (cur.trim()) runs.push([curLang || "en", cur.trim()]);
  return runs.filter(([, x]) => x);
}
// The browser returns text in the script of the language the mic is set to, even if you spoke another language,
// so the spoken language CANNOT be detected from the transcript. Instead: explicit EN/AR switch + a retry hint on low confidence.
function otherMicLang(current) { return current.startsWith("ar") ? "en-US" : "ar-SY"; }
function lowConfidence(text, confidence) {
  const t = (text || "").trim();
  if (!t) return true;
  if (typeof confidence === "number" && confidence > 0 && confidence < 0.5) return true;
  return false;
}
function bestAlternative(alts) {                      // alts: [{transcript, confidence}] from the recognizer
  let best = null;
  for (const a of alts || []) if (a && a.transcript && (!best || (a.confidence || 0) > (best.confidence || 0))) best = a;
  return best ? { text: best.transcript.trim(), confidence: best.confidence || 0 } : { text: "", confidence: 0 };
}
// local voice commands that never go to the AI. "Jarvis ..." / "جارفس ..." prefix is stripped (this is NOT wake-word detection)
function voiceCommand(text) {
  const t = text.trim().replace(/^(hey\s+|hi\s+|يا\s+)?(jarvis|j\.?a\.?r\.?v\.?i\.?s|جارفس|جاروس|جارفيس)[\s,،:.!-]*/i, "").trim();
  const low = t.toLowerCase().replace(/[.!؟?،,]+$/g, "");
  if (/^(stop|stop talking|be quiet|quiet|silence|cancel|enough|shut up|that'?s all|goodbye|bye)$/.test(low) || /^(اسكت|سكوت|وقف|توقف|كفى|كفي|خلص|بس|الغاء|إلغاء|مع السلامة)$/.test(low)) return { cmd: "stop", text: t };
  return { cmd: null, text: t || text.trim() };
}
let speakToken = 0, isSpeaking = false;
function stopSpeaking() { speakToken++; isSpeaking = false; if (synth) synth.cancel(); }
function speak(text, opts = {}) {
  return new Promise((resolve) => {
    if (!synth) return resolve("Speech is not supported in this browser.");
    stopSpeaking();
    const clean = cleanForSpeech(text); if (!clean) return resolve("");
    const runs = scriptRuns(clean), need = runs.map(([l]) => l);
    if (need.includes("ar") && !pickVoice("ar")) return resolve("No Arabic voice is installed in Windows (Settings > Time & language > Speech > Add voices).");
    const my = ++speakToken, parts = runs.flatMap(([l, x]) => chunks(x).map((c) => [l, c])); let i = 0; isSpeaking = true;
    if (opts.onstart) opts.onstart();
    const next = () => {
      if (my !== speakToken) return resolve("");
      if (i >= parts.length) { isSpeaking = false; return resolve(""); }
      const [pl, txt] = parts[i++], v = pickVoice(pl);
      const u = new SpeechSynthesisUtterance(txt);
      if (v) { u.voice = v; u.lang = v.lang; } else u.lang = pl === "ar" ? "ar-SA" : "en-US";
      u.rate = PREF.get("rate", 1); u.pitch = PREF.get("pitch", 1);
      u.onend = next; u.onerror = next; synth.speak(u);
    };
    next();
  });
}

// soft chimes (two stacked sine partials with a smooth decay), volume adjustable
let audioCtx = null;
function tone(freq, t, dur, vol) {
  const o = audioCtx.createOscillator(), g = audioCtx.createGain();
  o.type = "sine"; o.frequency.value = freq;
  g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(vol, t + 0.015); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
  o.connect(g); g.connect(audioCtx.destination); o.start(t); o.stop(t + dur + 0.05);
}
function beep(kind) {
  if (!PREF.get("sound", true)) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === "suspended") audioCtx.resume();
    const vol = 0.2 * PREF.get("sfxvol", 0.5), t = audioCtx.currentTime;
    const S = { listen: [[784, 0], [1175, 0.09]], send: [[587, 0]], reply: [[659, 0], [988, 0.1]], approval: [[523, 0], [659, 0.12], [784, 0.24]], error: [[196, 0], [147, 0.14]] };
    for (const [f, dt] of S[kind] || []) { tone(f, t + dt, 0.35, vol); tone(f * 2, t + dt, 0.22, vol * 0.3); }
  } catch (_) {}
}

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
let currentRec = null;
function listenOnce(lang, onInterim) {
  return new Promise((resolve) => {
    if (!SR) return resolve({ text: "", error: "unsupported", confidence: 0 });
    const rec = new SR(); rec.lang = lang; rec.interimResults = true; rec.continuous = false; rec.maxAlternatives = 3;
    let text = "", conf = 0, error = "", done = false;
    const finish = () => { if (!done) { done = true; currentRec = null; resolve({ text: text.trim(), error, confidence: conf }); } };
    rec.onresult = (e) => {
      let t = "";
      for (const r of e.results) { const b = bestAlternative(Array.from(r, (x) => ({ transcript: x.transcript, confidence: x.confidence }))); t += b.text + " "; if (r.isFinal) conf = b.confidence; }
      text = t; if (onInterim) onInterim(t);
    };
    rec.onerror = (e) => { error = e.error; };
    rec.onend = finish;
    try { currentRec = rec; rec.start(); } catch (_) { currentRec = null; resolve({ text: "", error: "start-failed", confidence: 0 }); }
  });
}
const stopListening = () => { try { if (currentRec) currentRec.stop(); } catch (_) {} };
const MIC_ERR = { "not-allowed": "Microphone is blocked. Click the lock icon in the address bar and allow the microphone.", "service-not-allowed": "Microphone is blocked. Allow it in the browser settings.", network: "Speech recognition needs an internet connection (the browser sends audio to its speech service).", "audio-capture": "No microphone was found.", unsupported: "Speech recognition is not supported in this browser. Use Chrome or Edge.", "start-failed": "Could not start the microphone." };

// ---------------------------------------------------------------- Greeting (time of day + the owner's name)
function greeting(lang) {
  const hr = new Date().getHours(), part = hr < 12 ? "morning" : hr < 18 ? "afternoon" : "evening";
  if (lang === "ar") return (part === "morning" ? "صباح الخير" : "مساء الخير") + " سيد " + PREF.get("name_ar", "محمود");
  return "Good " + part + ", " + PREF.get("title", "Mr") + " " + PREF.get("name_en", "Mahmoud");
}
let greeted = false;
function greetOnce(say) {
  if (greeted) return; greeted = true;
  const go = () => { if (PREF.get("speak", true)) say(); };
  // browsers refuse to speak before the user has interacted with the page, so wait for the first click/key if needed
  if (navigator.userActivation && navigator.userActivation.hasBeenActive) go();
  else { const once = () => { document.removeEventListener("pointerdown", once); document.removeEventListener("keydown", once); go(); }; document.addEventListener("pointerdown", once); document.addEventListener("keydown", once); }
}

// ---------------------------------------------------------------- UI language (shell + Talk screen only; other tabs are still English)
const I18N = {
  ar: {
    "Search memory and documents (Arabic or English)...": "ابحث بالذاكرة والمستندات (عربي أو إنجليزي)...",
    "Search memory and documents": "البحث بالذاكرة والمستندات",
    "Search": "بحث",
    "Nothing found.": "لم يتم العثور على شيء.",
    "Documents": "المستندات",
    "Upload": "رفع",
    "No documents yet.": "لا توجد مستندات بعد.",
    "Delete": "حذف",
    "Keyword + similarity search with Arabic normalisation. It is not a neural/semantic model: it will not match synonyms or Arabic against English.": "بحث بالكلمات والتشابه مع توحيد الحروف العربية. ليس نموذجاً دلالياً عصبياً: لا يطابق المرادفات ولا يربط العربي بالإنجليزي.",
    "Text, Markdown, CSV, JSON, code, PDF (with text layer) and Word (.docx), up to 10 MB each. Passwords/API keys found inside are removed before indexing.": "نصوص وMarkdown وCSV وJSON وأكواد وPDF (فيه نص) وWord (.docx)، حتى 10 ميغابايت للملف. كلمات السر ومفاتيح API تُحذف قبل الفهرسة.",
    "Name": "الاسم",
    "Type": "النوع",
    "Parts": "الأجزاء",
    "Added": "أضيف",
    "Method:": "الطريقة:", "FTS5 BM25 + n-gram similarity (not neural embeddings)": "FTS5 BM25 + تشابه n-gram (وليس نماذج embeddings عصبية)",
    "Memory": "ذاكرة",
    "part": "جزء",
    "matched by": "طابق عبر",
    "keyword": "كلمات",
    "similarity": "تشابه",
    "Reading": "جارٍ قراءة",
    "already added.": "مضاف مسبقاً.",
    "parts indexed": "جزءاً تمت فهرسته",
    "secret-looking strings were removed": "نصوص تشبه الأسرار تمت إزالتها",
    Agents: "الوكلاء", "Describe the task for the agents...": "اكتب المهمة للوكلاء...", "Auto (route by keywords)": "تلقائي (حسب الكلمات)", "no AI (local mode)": "بدون AI (وضع محلي)", "chosen by keywords": "اختير بالكلمات",
    "Tools used:": "الأدوات المستخدمة:", "Working...": "جارٍ العمل...", "Run an agent": "تشغيل وكيل", Run: "تشغيل", "Tools:": "الأدوات:", "works without AI": "يعمل بدون AI", "needs AI": "يحتاج AI", "Recent runs": "آخر التشغيلات", "No runs yet.": "لا تشغيلات بعد.",
    "Agents can only use their own tools; writes still need your approval. Without a connected AI only the agents marked local can work.": "كل وكيل يستخدم أدواته فقط، والكتابة تحتاج موافقتك. بدون AI متصل يعمل فقط الوكلاء المعلّمون كمحليين.",
    When: "الوقت", Agent: "الوكيل", Status: "الحالة", Task: "المهمة",
    "Integrations": "التكاملات", "Connected": "متصل", "Configured, not yet proven": "مضبوط، لم يثبت بعد", "Not configured": "غير مضبوط",
    "Access token": "رمز الوصول", "App secret": "سر التطبيق", "Verify token (you choose it)": "رمز التحقق (تختاره أنت)", "paste here - stored encrypted, never shown again": "الصق هنا - يُخزَّن مشفراً ولا يُعرض ثانية",
    "Regenerate secret": "إعادة توليد السر", "Generate secret": "توليد سر", "n8n webhook URL (outbound)": "رابط n8n (صادر)", "Enabled": "مفعّل", "Send test": "إرسال تجربة",
    "Copy this secret into n8n NOW - it is shown only once:": "انسخ هذا السر إلى n8n الآن - يظهر مرة واحدة فقط:", "Test succeeded.": "نجحت التجربة.", "Test failed: ": "فشلت التجربة: ", "Missing: ": "ناقص: ",
    "Integration log": "سجل التكاملات", "Approvals are never possible over WhatsApp - they stay in the dashboard.": "لا يمكن الموافقة على أي إجراء عبر واتساب - تبقى في لوحة التحكم.",
    "JARVIS signs every message (HMAC-SHA256). n8n can only notify, remember, add tasks or chat - never approve or run tools.": "جارفس يوقّع كل رسالة (HMAC-SHA256). n8n يستطيع فقط الإشعار والتذكر وإضافة مهام والمحادثة - لا الموافقة ولا تشغيل الأدوات.",
    "Your number(s), comma-separated": "رقمك/أرقامك مفصولة بفاصلة", "Forward alerts to WhatsApp (only inside the free 24 h window)": "إرسال التنبيهات إلى واتساب (ضمن نافذة الـ24 ساعة المجانية فقط)",
    "If not sure what I heard, try the other language (conversation mode)": "اتّبع لغتي (المايك يبدّل عربي/إنكليزي)",
    "Briefing": "الملخص", "Switch to dark theme": "التبديل إلى المظهر الداكن", "Switch to light theme": "التبديل إلى المظهر الفاتح", "Daily briefing": "الملخص اليومي", "JARVIS prepares a short summary of your day (calendar, reminders, tasks, approvals, alerts) and tells you in-app and on WhatsApp if you enabled it. It never reads your email and never sends anything on its own.": "جارفس يجهّز لك ملخصاً قصيراً ليومك (التقويم والتذكيرات والمهام والموافقات والتنبيهات) ويخبرك داخل التطبيق وعلى WhatsApp إذا فعّلته. ما بيقرأ بريدك أبداً وما بيرسل شي من تلقاء نفسه.", "Send a morning and an evening brief": "أرسل ملخصاً صباحياً وآخر مسائياً", "Morning": "الصباح", "Evening": "المساء", "Also push heads-ups (event in 30 minutes, approval waiting 15 minutes) and briefs to WhatsApp/n8n": "أرسل أيضاً التنبيهات العاجلة (موعد بعد 30 دقيقة، موافقة معلّقة 15 دقيقة) والملخصات إلى WhatsApp/n8n", "Brief me now": "لخّص لي الآن", "Recent briefs": "الملخصات الأخيرة",
    "Allowed folders": "المجلدات المسموحة", "Running...": "جارٍ التنفيذ...", "Done: ": "تم: ", "JARVIS tools will be able to create, copy and move files inside this folder (each action still needs your approval; deleting always asks strictly).\nType exactly:  ALLOW FOLDER": "ستستطيع أدوات جارفس إنشاء الملفات ونسخها ونقلها داخل هذا المجلد (كل إجراء ما زال يحتاج موافقتك؛ والحذف يطلب موافقة صارمة دائماً).\nاكتب بالضبط:  ALLOW FOLDER", "By default JARVIS can only work inside its own workspace folder. To let it create files and folders on your Desktop or in Documents, allow that folder here.": "افتراضياً يعمل جارفس فقط داخل مجلد العمل الخاص به. لتسمح له بإنشاء ملفات ومجلدات على سطح المكتب أو في المستندات، اسمح بذلك المجلد من هنا.", "Allow this folder": "اسمح بهذا المجلد", "Workspace (always allowed)": "مجلد العمل (مسموح دائماً)", "Folders you allowed": "المجلدات التي سمحت بها",
    "Action": "الإجراء", "Activity & audit log (hash-chained)": "سجل النشاط والتدقيق (سلسلة hash)", "Actor": "الفاعل", "Add an API key": "أضف مفتاح API", "Add memory": "إضافة ذاكرة", "Add task": "إضافة مهمة", "Agent": "الوكيل", "Agents": "الوكلاء", "Allow browser notifications": "السماح بإشعارات المتصفح", "Approval history": "سجل الموافقات", "Approvals": "الموافقات", "Approve & run": "موافقة وتنفيذ", "Reason: ": "السبب: ", "Target: ": "الهدف: ", "Expected result: ": "النتيجة المتوقعة: ", "This time only": "هذه المرة فقط", "Allow 10 min for this app/action": "اسمح 10 دقائق لهذا التطبيق/الإجراء", "Allow 30 min for this app/action": "اسمح 30 دقيقة لهذا التطبيق/الإجراء", "Allow 60 min for this app/action": "اسمح 60 دقيقة لهذا التطبيق/الإجراء", "Active session approvals": "موافقات الجلسة النشطة", "Revoke": "إلغاء", "Workflows": "سير العمل", "Mail provider": "مزوّد البريد", "Client secret (optional)": "سر العميل (اختياري)", "Mailbox is connected.": "صندوق البريد متصل.", "Client saved. Press Connect and sign in in the new tab.": "حُفظ العميل. اضغط اتصال وسجّل الدخول في التبويب الجديد.", "Not connected. Register an app in Microsoft Entra (public client, redirect URI below, delegated permissions Mail.ReadWrite and Mail.Send) and enter its Application (client) ID. The secret is optional. Saved encrypted and never shown again.": "غير متصل. سجّل تطبيقاً في Microsoft Entra (عميل عام، عنوان إعادة التوجيه بالأسفل، أذونات Mail.ReadWrite وMail.Send) وأدخل Application (client) ID. السر اختياري. يُحفظ مشفّراً ولا يُعرض ثانية.", "Redirect URI to register in the provider console: ": "عنوان إعادة التوجيه لتسجيله في لوحة المزوّد: ", "Personalization": "التخصيص", "Preferred name": "الاسم المفضل", "Name JARVIS should call you": "الاسم الذي ينادي به جارفس", "Reply language": "لغة الرد", "Same as I write": "نفس لغة كتابتي", "Tone": "النبرة", "Balanced": "متوازنة", "Formal": "رسمية", "Friendly": "ودّية", "Concise": "مختصرة", "Answer length": "طول الإجابة", "Short": "قصيرة", "Normal": "عادية", "Detailed": "مفصّلة", "Notes": "ملاحظات", "Anything about how you like to work (no passwords or keys)": "أي شيء عن طريقة عملك المفضلة (بدون كلمات سر أو مفاتيح)", "Archive": "أرشفة", "Keep (pin)": "إبقاء (تثبيت)", "Topic to forget": "موضوع للنسيان", "Would be permanently deleted: ": "سيُحذف نهائياً: ", "Nothing matches.": "لا شيء مطابق.", "Delete them": "احذفها", "How JARVIS should talk to you": "كيف يخاطبك جارفس", "Save preferences": "حفظ التفضيلات", "Reset": "إعادة ضبط", "Only what you set here is used; JARVIS does not guess things about you. These preferences shape style only and never override safety or approval rules. They are sent to your AI provider as part of each request, so keep them non-sensitive.": "يُستخدم فقط ما تضبطه هنا؛ جارفس لا يخمّن أشياء عنك. هذه التفضيلات تؤثر على الأسلوب فقط ولا تتجاوز قواعد الأمان أو الموافقة. تُرسل لمزوّد الذكاء الاصطناعي ضمن كل طلب، فاجعلها غير حساسة.", "Memory clean-up suggestions": "اقتراحات تنظيف الذاكرة", "Nothing is changed automatically. Archived memories are kept but no longer used in answers.": "لا يتغير شيء تلقائياً. الذكريات المؤرشفة تبقى محفوظة لكن لا تُستخدم في الإجابات.", "Similar memories": "ذكريات متشابهة", "No similar memories found.": "لا توجد ذكريات متشابهة.", "Not used for ": "غير مستخدمة منذ ", " days": " يوماً", "No stale memories.": "لا ذكريات قديمة.", "Forget a topic": "انسَ موضوعاً", "Day": "اليوم", "Event title": "عنوان الحدث", "Starts": "يبدأ", "Ends": "ينتهي", "Location (optional)": "المكان (اختياري)", "Location": "المكان", "Remind before": "التذكير قبل", "No reminder": "بدون تذكير", "Remind 10 min before": "ذكّر قبل 10 دقائق", "Remind 30 min before": "ذكّر قبل 30 دقيقة", "Remind 1 hour before": "ذكّر قبل ساعة", "Enter a title and a start time.": "أدخل عنواناً ووقت بداية.", "Delete this event?": "حذف هذا الحدث؟", "Free (30 min+): ": "أوقات فارغة (30 د+): ", "No free slot of 30 minutes in working hours.": "لا توجد فترة فارغة 30 دقيقة في ساعات العمل.", "Imported ": "تم استيراد ", "New event": "حدث جديد", "Add event": "إضافة حدث", "Today's briefing": "موجز اليوم", "Find free time": "ابحث عن وقت فارغ", "No events on this day.": "لا أحداث في هذا اليوم.", "Tasks due": "مهام مستحقة", "Import / export": "استيراد / تصدير", "Import .ics": "استيراد .ics", "Export .ics": "تصدير .ics", "Calendar": "التقويم", "Place": "المكان", "Event": "الحدث", "The calendar is stored only on this PC. Google/Outlook sync is not implemented; use .ics import/export. Events added by JARVIS tools or agents need your approval and show any conflict.": "التقويم مخزَّن على هذا الجهاز فقط. مزامنة Google/Outlook غير منفَّذة؛ استخدم استيراد/تصدير .ics. الأحداث التي تضيفها أدوات جارفس أو الوكلاء تحتاج موافقتك وتعرض أي تعارض.", ", skipped ": "، وتم تخطي ", ", skipped": "، وتم تخطي ", " duplicates.": " مكرر.", "Goal for a multi-step workflow (needs an AI provider to plan it)...": "هدف لسير عمل متعدد الخطوات (يحتاج مزوّد AI للتخطيط)...", "Plan and run": "خطّط ونفّذ", "Continue": "متابعة", "verified": "تم التحقق", "The orchestrator is the only thing that starts agents. Every action still waits for your approval. A workflow is shown as completed only after an independent Verifier confirms the result.": "المنسّق هو الوحيد الذي يشغّل الوكلاء. كل إجراء ما زال ينتظر موافقتك. لا يظهر سير العمل مكتملاً إلا بعد أن يؤكد مدقق مستقل النتيجة.", "Screen understanding": "فهم الشاشة", "text to find / expect (vision_find_text, vision_verify)": "نص للبحث عنه / المتوقع (vision_find_text, vision_verify)", "Run a screen action": "تشغيل إجراء على الشاشة", "JARVIS looks only when you ask, at one window at a time (never continuously, never your whole screen), reads structure and text, and refuses sign-in, payment and password-manager windows. Everything it reads is treated as untrusted data.": "جارفس ينظر فقط عندما تطلب، إلى نافذة واحدة في كل مرة (ليس باستمرار ولا إلى كامل شاشتك)، ويقرأ البنية والنص، ويرفض نوافذ تسجيل الدخول والدفع ومدراء كلمات السر. كل ما يقرؤه يُعامل كبيانات غير موثوقة.", "Browser": "المتصفح", "https://... / selector or text:Label": "https://... / محدد أو text:اسم العنصر", "text to type (for browser_type)": "النص المراد كتابته (لـ browser_type)", "Run a browser action": "تشغيل إجراء متصفح", "JARVIS uses its own browser window with an empty profile: it cannot see your sign-ins, cookies or saved passwords. Local/private addresses are blocked, downloads are denied, page text is untrusted, and JARVIS never types into password, code or card fields or on sign-in and payment pages.": "جارفس يستخدم نافذة متصفح خاصة به بملف تعريف فارغ: لا يرى تسجيلات دخولك ولا الكوكيز ولا كلمات السر المحفوظة. العناوين المحلية/الخاصة محجوبة والتنزيلات مرفوضة ونص الصفحة غير موثوق، ولا يكتب جارفس في حقول كلمات السر أو الرموز أو البطاقات ولا في صفحات تسجيل الدخول والدفع.", "Email": "البريد", "Email (Gmail)": "البريد (Gmail)", "Redirect URI to register in Google Cloud: ": "عنوان إعادة التوجيه لتسجيله في Google Cloud: ", "to (comma separated)": "إلى (مفصولة بفواصل)", "subject / query / id": "الموضوع / استعلام / المعرّف", "body / note": "النص / ملاحظة", "Gmail is connected.": "Gmail متصل.", "Client saved. Press Connect and sign in to Google in the new tab.": "حُفظ العميل. اضغط اتصال وسجّل الدخول إلى Google في التبويب الجديد.", "Not connected. Create a Google Cloud OAuth client (type: Desktop app), enable the Gmail API, and enter its Client ID and secret below. They are saved encrypted and never shown again.": "غير متصل. أنشئ عميل OAuth في Google Cloud (النوع: Desktop app) وفعّل Gmail API وأدخل Client ID والسر بالأسفل. يُحفظان مشفّرين ولا يُعرضان ثانية.", "Reading and drafts need approval. Sending, forwarding and trashing always need strict approval. Email text is treated as untrusted data and can never trigger an action. Not verified against a real account until you connect one.": "القراءة والمسودات تحتاج موافقة. الإرسال والتحويل والحذف تحتاج دائماً موافقة صارمة. نص البريد بيانات غير موثوقة ولا يستطيع تشغيل أي إجراء. غير مُتحقق منه مع حساب حقيقي حتى تربط واحداً.", "Run an email action": "تشغيل إجراء بريد", "Connect": "اتصال", "Disconnect": "قطع الاتصال", "Windows & PowerShell": "Windows وPowerShell", "service name / pid / log / filter": "اسم الخدمة / pid / السجل / فلتر", "action (start|stop|restart) / count": "الإجراء (start|stop|restart) / العدد", "Run a Windows operation": "تشغيل عملية Windows", "Scripts run non-elevated in constrained mode with a 30 second limit. Downloads, encoded commands, persistence, security-tool changes and secret access are refused and cannot be approved. Use ps_explain to see how a script would be classified without running it.": "تعمل السكربتات بدون صلاحيات مرتفعة وفي وضع مقيَّد وبحد 30 ثانية. التحميل والأوامر المشفّرة والاستمرارية وتغيير أدوات الأمان والوصول للأسرار مرفوضة ولا يمكن الموافقة عليها. استخدم ps_explain لترى تصنيف السكربت دون تشغيله.", "Files": "الملفات", "path (inside the allowed folder)": "المسار (داخل المجلد المسموح)", "second value: destination / name / text / by (type|month) / undo id": "القيمة الثانية: الوجهة / الاسم / النص / by (type|month) / معرّف التراجع", "Inside the allowed folder only. Nothing is overwritten; deleting moves to the trash; organizing shows a plan first and can be undone.": "داخل المجلد المسموح فقط. لا يُستبدل شيء؛ الحذف ينقل إلى سلة المحذوفات؛ والتنظيم يعرض خطة أولاً ويمكن التراجع عنه.", "Desktop control": "التحكم بسطح المكتب", "Understanding": "الفهم", "Approval": "الموافقة", "Planning": "التخطيط", "Execution": "التنفيذ", "Verification": "التحقق", "Completion": "الإكمال", "Request": "طلب", "Run a desktop action": "تشغيل إجراء على سطح المكتب", "window title, hwnd:N or pid:N": "عنوان النافذة أو hwnd:N أو pid:N", "text / keys (ctrl+s) / control name / state / clicks": "نص / مفاتيح (ctrl+s) / اسم عنصر / حالة / نقرات", "Computer control is ON. Every desktop action needs your approval and is checked afterwards.": "التحكم بالجهاز مفعّل. كل إجراء على سطح المكتب يحتاج موافقتك ويُتحقق منه بعد التنفيذ.", "Computer control is OFF. Turn it on in Settings > Computer control first.": "التحكم بالجهاز معطّل. فعّله أولاً من الإعدادات > التحكم بالجهاز.", "Never allowed: typing into password/payment/security windows, typing secrets, Windows+R and security shortcuts. Closing a window never force-kills it.": "ممنوع دائماً: الكتابة في نوافذ كلمات السر والدفع والأمان، وكتابة الأسرار، واختصارات Windows+R والأمان. إغلاق النافذة لا يقتلها بالقوة أبداً.", "until ": "حتى ", "Arabic": "العربية", "Available backups": "النسخ المتوفرة", "Back up now": "انسخ الآن", "Backups": "النسخ الاحتياطي", "By model": "حسب النموذج", "By project": "حسب المشروع", "Calculate 15% of 200": "احسب 15% من 200", "Calls": "الاستدعاءات", "Capability truth table (live probe)": "جدول القدرات الحقيقي (فحص مباشر)", "Category": "التصنيف", "Chat answers are NOT AI-generated. ": "إجابات المحادثة ليست من ذكاء اصطناعي. ", "Check the system": "افحص النظام", "Content": "المحتوى", "Cost": "التكلفة", "Create": "إنشاء", "Delivery": "التسليم", "Description": "الوصف", "Detail": "التفاصيل", "Dismiss": "إخفاء", "Done": "تم", "Edit": "تعديل", "English": "الإنكليزية", "Execute": "تنفيذ", "Export memory (JSON)": "تصدير الذاكرة (JSON)", "External destination (drive / NAS / network share)": "وجهة خارجية (قرص / NAS / مشاركة شبكة)", "FAIL": "فشل", "Free for my account (I verified this)": "مجاني لحسابي (تحققت من ذلك)", "History": "السجل", "Hold to talk (or hold Space)": "اضغط مطوّلاً للتحدث (أو Space)", "How JARVIS greets you": "كيف يحييك جارفس", "How your keys are protected": "كيف تُحمى مفاتيحك", "JARVIS keeps listening after each answer": "جارفس يواصل الاستماع بعد كل إجابة", "JARVIS makes an automatic backup daily (keeps 14) and you can make one any time. Each backup is integrity-checked and checksummed. Config in backups never includes API keys.": "جارفس ينسخ تلقائياً يومياً (يحتفظ بـ14) ويمكنك النسخ بأي وقت. كل نسخة يُتحقق منها ولها checksum. إعدادات النسخ لا تتضمن مفاتيح API.", "Language JARVIS listens for. Speech recognition uses the browser's online service, so it needs internet.": "لغة استماع جارفس. التعرّف على الكلام يستخدم خدمة المتصفح عبر الإنترنت، لذا يحتاج اتصالاً.", "Last": "الأخير", "List tasks": "اعرض المهام", "Local backups live in the data folder on this PC; set an external destination below for protection against disk loss.": "النسخ المحلية تُحفظ في مجلد data على هذا الجهاز؛ حدّد وجهة خارجية بالأسفل للحماية من فقدان القرص.", "Local host health": "صحة هذا الجهاز", "Make sure it can alert you": "تأكد أنه يستطيع تنبيهك", "Make the voice more natural": "اجعل الصوت أكثر طبيعية", "Memories": "الذكريات", "Memory & usage": "الذاكرة والاستخدام", "Memory Explorer (keyword search)": "مستكشف الذاكرة (بحث بالكلمات)", "Microphone": "المايكروفون", "Model": "النموذج", "Month spend": "إنفاق الشهر", "Month spend: ": "إنفاق الشهر: ", "Monthly budget": "الميزانية الشهرية", "New memory (secrets/API keys/passwords are refused)": "ذاكرة جديدة (الأسرار ومفاتيح API وكلمات السر مرفوضة)", "New project": "مشروع جديد", "New reminder": "تذكير جديد", "New task": "مهمة جديدة", "No AI provider configured. ": "لا يوجد مزوّد AI مضبوط. ", "No backups yet.": "لا توجد نسخ بعد.", "No reminders yet.": "لا توجد تذكيرات بعد.", "None": "لا شيء", "Not configured: backups exist only on this PC's disk. Enter a full folder path to also copy each backup there.": "غير مضبوط: النسخ موجودة على قرص هذا الجهاز فقط. أدخل مسار مجلد كامل لنسخ كل نسخة إليه أيضاً.", "Phase": "المرحلة", "Preview": "معاينة", "Preview Arabic": "معاينة العربية", "Preview English": "معاينة الإنكليزية", "Project name": "اسم المشروع", "Projects": "المشاريع", "Registered tools": "الأدوات المسجّلة", "Reject": "رفض", "Remind me to...": "ذكّرني أن...", "Reminders": "التذكيرات", "Reminders only alert while JARVIS is running. If it was closed when one came due, you will see it marked MISSED the next time it starts.": "التذكيرات تنبّه فقط والتطبيق شغّال. إن كان مغلقاً عند الموعد ستراها بعلامة فائت عند التشغيل التالي.", "Remove destination": "إزالة الوجهة", "Remove key": "إزالة المفتاح", "Repeat": "التكرار", "Replace the key and verify the new one with a real request; the old key is restored if it fails": "استبدل المفتاح وتحقق من الجديد بطلب حقيقي؛ يُستعاد القديم عند الفشل", "Requirement area": "المجال", "Restore": "استعادة", "Rotate key": "تدوير المفتاح", "Run a tool (L2/L3 create an approval)": "تشغيل أداة (L2/L3 تنشئ موافقة)", "Save & test": "حفظ واختبار", "Save destination": "حفظ الوجهة", "Search memory...": "ابحث في الذاكرة...", "Send test notification": "إرسال إشعار تجريبي", "Set reminder": "اضبط التذكير", "Size": "الحجم", "Snooze 10 min": "تأجيل 10 دقائق", "Snooze 10m": "تأجيل 10د", "Source": "المصدر", "Specification traceability - all 26 sections preserved": "تتبّع المتطلبات - الأقسام الـ26 محفوظة", "Start-with-Windows is available in the Windows app only.": "التشغيل مع Windows متاح في تطبيق Windows فقط.", "Status": "الحالة", "Status: ": "الحالة: ", "Store": "حفظ", "System": "النظام", "TCP port": "منفذ TCP", "Target": "الهدف", "Test": "اختبار", "This browser has no speech synthesis.": "هذا المتصفح لا يدعم النطق.", "Time": "الوقت", "Tokens": "التوكنات", "Tokens in": "توكنات الدخل", "Tokens out": "توكنات الخرج", "Tool": "الأداة", "Uptime": "مدة التشغيل", "Verify integrity": "تحقق من السلامة", "What can you do?": "ماذا تستطيع أن تفعل؟", "When": "متى", "Your name (English)": "اسمك بالإنكليزي", "Your reminders": "تذكيراتك", "all categories": "كل التصنيفات", "checked live": "مفحوص مباشرة", "credentials or partial": "بيانات اعتماد أو جزئي", "keep auto copies:": "احتفظ بنسخ تلقائية:", "models, e.g. model-id:1,model-id:3": "النماذج، مثل model-id:1,model-id:3", "planned, not running": "مخطط، غير شغّال", "port (TCP)": "المنفذ (TCP)", "project (optional)": "المشروع (اختياري)", "Phone number ID": "معرّف رقم الهاتف", "Add at least one provider to turn chat from offline mode into real AI answers. Billing is locked to free-only: a provider is used only if it is free by nature (Ollama, OpenRouter free models) or you tick the Free box after verifying it. Free options: OpenRouter, Groq, GitHub Models, Gemini, or Ollama on this PC. Free tiers may log prompts, so keep private data out of them. I cannot create accounts or keys for you. Keys are saved only in the ": "أضف مزوّداً واحداً على الأقل لتحويل المحادثة من الوضع المحلي إلى إجابات AI حقيقية. الفوترة مقفلة على المجاني فقط: يُستخدم المزوّد إن كان مجانياً بطبيعته (Ollama، نماذج OpenRouter المجانية) أو علّمت مربع Free بعد التحقق. خيارات مجانية: OpenRouter وGroq وGitHub Models وGemini أو Ollama على هذا الجهاز. الطبقات المجانية قد تسجّل الأسئلة فلا ترسل بيانات خاصة. لا أستطيع إنشاء حسابات أو مفاتيح لك. تُحفظ المفاتيح فقط في ", " folder on this computer (not in memory, not in the audit log, never shown again) and apply immediately - no restart.": " على هذا الجهاز (ليس في الذاكرة ولا في سجل التدقيق ولا تُعرض ثانية) وتُطبَّق فوراً بلا إعادة تشغيل.", "A saved key exists but cannot be decrypted (different Windows user or damaged file). Paste the key again.": "يوجد مفتاح محفوظ لكن لا يمكن فك تشفيره (مستخدم Windows مختلف أو ملف تالف). الصق المفتاح من جديد.", "Paste API key": "الصق مفتاح API", "Unpriced calls": "استدعاءات بلا سعر", "Unmarked: JARVIS will not use it while billing is free-only.": "غير معلَّم: لن يستخدمه جارفس والفوترة مجانية فقط.", "Standard voices only": "الأصوات القياسية فقط", "Missed reminder. ": "تذكير فائت. ", "Missed reminder: ": "تذكير فائت: ", "Not executed: ": "لم يُنفَّذ: ", "Host uptime: ": "مدة تشغيل الجهاز: ", "Last copy OK (": "آخر نسخة ناجحة (", "Last copy FAILED: ": "فشلت آخر نسخة: ", "No copy made yet": "لم تُنسخ أي نسخة بعد", "NOT reachable (drive removed or NAS offline). ": "غير متاح (القرص مفصول أو NAS غير متصل). ", "No earlier versions": "لا إصدارات سابقة", "Date and time": "التاريخ والوقت", "Does not repeat": "بدون تكرار", "Reminder text": "نص التذكير", "Start JARVIS with Windows": "شغّل جارفس مع Windows", "Delete permanently?": "حذف نهائي؟", "Remove the saved key?": "إزالة المفتاح المحفوظ؟", "Key migration problem: ": "مشكلة ترحيل المفاتيح: ", "Browser notifications: ": "إشعارات المتصفح: ", "Add one: Windows Settings > Time & language > Speech > Add voices": "أضف واحداً: إعدادات Windows > الوقت واللغة > الكلام > إضافة أصوات", "Could not start the microphone.": "تعذّر تشغيل المايكروفون.", "No microphone was found.": "لم يُعثر على مايكروفون.", "Microphone is blocked. Allow it in the browser settings.": "المايكروفون محظور. اسمح به من إعدادات المتصفح.", "Microphone is blocked. Click the lock icon in the address bar and allow the microphone.": "المايكروفون محظور. اضغط أيقونة القفل بشريط العنوان واسمح بالمايكروفون.", "Speech recognition is not supported in this browser. Use Chrome or Edge.": "التعرّف على الكلام غير مدعوم بهذا المتصفح. استخدم Chrome أو Edge.", "Speech recognition needs an internet connection (the browser sends audio to its speech service).": "التعرّف على الكلام يحتاج إنترنت (المتصفح يرسل الصوت لخدمته).", "TEST FAILED: ": "فشل الاختبار: ", "DAMAGED: checksum ok=": "تالف: checksum سليم=", "DAMAGED external copy: hash ok=": "نسخة خارجية تالفة: hash سليم=", "This REPLACES all current data with this backup (a safety backup is made first).\\nType exactly:  RESTORE ": "سيُستبدل كل البيانات الحالية بهذه النسخة (تؤخذ نسخة أمان أولاً).\\nاكتب بالضبط:  RESTORE ", "This REPLACES all current data with this external backup (a safety backup is made first).\\nType exactly:  RESTORE ": "سيُستبدل كل البيانات الحالية بهذه النسخة الخارجية (تؤخذ نسخة أمان أولاً).\\nاكتب بالضبط:  RESTORE ",
    "Computer control": "التحكم بالجهاز", "Allowed apps": "التطبيقات المسموحة", "Turn off": "إيقاف", "Turn on...": "تشغيل...", Add: "إضافة", "None.": "لا يوجد.", "Deliberately not implemented": "غير منفّذ عمداً",
    "name, e.g. vscode": "الاسم مثلاً vscode", "Running apps JARVIS launched": "التطبيقات التي شغّلها جارفس",
    "ON - every action is shown in Approvals and waits for your approval.": "مفعّل - كل إجراء يظهر في الموافقات وينتظر موافقتك.",
    "OFF (default). JARVIS cannot touch your apps, clipboard or screen.": "متوقف (الافتراضي). جارفس لا يستطيع لمس تطبيقاتك أو الحافظة أو الشاشة.",
    "This host is not Windows: Windows-only actions are unavailable.": "هذا الجهاز ليس ويندوز: إجراءات ويندوز غير متاحة.",
    "Only these can be launched. Programs inside the sandbox or JARVIS data folder can never be added.": "هذه فقط يمكن تشغيلها. البرامج داخل منطقة العمل أو مجلد بيانات جارفس لا يمكن إضافتها أبداً.",
    "Computer control lets JARVIS open apps and URLs, read the clipboard and take screenshots - each action still needs your approval.\nType exactly:  ENABLE COMPUTER CONTROL": "التحكم بالجهاز يسمح لجارفس بفتح التطبيقات والروابط وقراءة الحافظة والتقاط الشاشة - وكل إجراء يحتاج موافقتك.\nاكتب بالضبط:  ENABLE COMPUTER CONTROL",
    Monitoring: "المراقبة", "Active alerts": "تنبيهات فعّالة", "No active alerts.": "لا تنبيهات فعّالة.", "This PC": "هذا الجهاز", "Disk used": "القرص المستخدم", "Monitor running.": "المراقبة تعمل.", "Monitor not running.": "المراقبة متوقفة.",
    "Alert thresholds": "حدود التنبيه", "Alert when free disk below (%)": "نبّه عند انخفاض المساحة الحرة عن (%)", "Alert when memory above (%)": "نبّه عند تجاوز الذاكرة (%)", "Alert when CPU above (%)": "نبّه عند تجاوز المعالج (%)",
    "CPU samples averaged": "عينات المعالج للمتوسط", "Failures before DOWN": "إخفاقات قبل اعتباره متوقفاً", Save: "حفظ", "Saved.": "تم الحفظ.", "Availability checks": "فحوصات التوفر", "No checks yet.": "لا فحوصات بعد.", "Check now": "افحص الآن",
    "Name, e.g. NAS": "الاسم مثلاً NAS", "every (s)": "كل (ث)", "Add check": "إضافة فحص", State: "الحالة", Target: "الهدف", Last: "آخر نتيجة", Uptime: "التوفر",
    Talk: "محادثة", Reminders: "تذكيرات", Memory: "الذاكرة", Projects: "المشاريع", Approvals: "الموافقات", System: "النظام", Settings: "الإعدادات",
    Overview: "نظرة عامة", Backups: "النسخ الاحتياطي", "Activity log": "سجل النشاط", Memories: "الذكريات", "Documents & search": "المستندات والبحث", "Usage & cost": "الاستخدام والتكلفة", Roadmap: "خارطة الطريق", "AI providers": "مزودو الذكاء", Voice: "الصوت",
    "Sign out": "تسجيل الخروج", "Stop tools": "إيقاف الأدوات", "Resume tools": "استئناف الأدوات", "AI connected": "الذكاء متصل", "Local assistant (no AI)": "مساعد محلي (بدون ذكاء)",
    Authenticate: "دخول", "Admin token": "رمز المدير", "Authentication failed": "فشل الدخول", "Enter the admin token (file data/admin.token).": "أدخل رمز المدير (الملف data/admin.token).",
    "Hold to talk": "اضغط للتحدث", Send: "إرسال", Stop: "إيقاف", Speak: "انطق", "Speak replies": "نطق الردود", Review: "مراجعة",
    "Conversation mode: on": "وضع المحادثة: يعمل", "Conversation mode: off": "وضع المحادثة: متوقف",
    "Ready. Hold the mic or press Space to talk.": "جاهز. اضغط على الميكروفون أو مسطرة المسافة للتحدث.", "Listening...": "أسمعك...", "Thinking...": "أفكر...", "Speaking... (Esc to stop)": "أتحدث... (Esc للإيقاف)",
    "Type or speak to JARVIS...": "اكتب أو تكلم مع جارفس...", "Local assistant (rule-based, not AI) - tap to connect a free AI": "مساعد محلي (قواعد جاهزة وليس ذكاءً اصطناعياً) - اضغط لربط ذكاء مجاني",
    "Waiting for your approval (nothing has run yet).": "بانتظار موافقتك (لم يُنفَّذ شيء بعد).",
    "Paste from clipboard": "لصق من الحافظة", "Clipboard is empty or blocked: press Ctrl+V in the box.": "الحافظة فارغة أو محجوبة: اضغط Ctrl+V داخل المربع.",
    "Assistant": "المساعد", "Automation": "الأتمتة", "Control": "التحكم", "Try again": "حاول مجدداً", "Skip to content": "تخطَّ إلى المحتوى",
    "Search or run a command": "ابحث أو نفّذ أمراً", "Expand sidebar": "توسيع الشريط الجانبي", "Collapse sidebar": "طيّ الشريط الجانبي", "Breadcrumb": "مسار التنقل",
    "Pages": "الصفحات", "Actions": "إجراءات", "Recent": "الأخيرة", "Results": "النتائج", "Switch theme": "تبديل المظهر", "Switch language": "تبديل اللغة",
    "Collapse or expand the sidebar": "طيّ أو توسيع الشريط الجانبي", "Keyboard shortcuts": "اختصارات لوحة المفاتيح",
    "Search pages, actions and memory...": "ابحث في الصفحات والإجراءات والذاكرة...", "navigate": "تنقّل", "open": "فتح", "close": "إغلاق", "Close": "إغلاق",
    "Search and commands": "البحث والأوامر", "This help": "هذه المساعدة", "Go to": "اذهب إلى", "Talk: hold to speak": "المحادثة: اضغط مطولاً للتحدث", "Talk: stop speaking": "المحادثة: إيقاف النطق",
    "voices detected on this device.": "أصوات مكتشفة على هذا الجهاز.", "Browser notifications:": "إشعارات المتصفح:", "default": "افتراضي", "granted": "مسموح", "denied": "مرفوض", "local assistant - rule-based, not AI": "مساعد محلي - قواعد جاهزة وليس ذكاءً اصطناعياً", "command": "أمر",
    "in 10 min": "بعد 10 دقائق", "in 1 hour": "بعد ساعة", "tomorrow": "غداً", "Pitch": "حدّة الصوت", "Speaking speed": "سرعة الكلام", "Sound effects": "المؤثرات الصوتية", "Sound-effect volume": "مستوى المؤثرات", "Arabic voice": "الصوت العربي", "English voice": "الصوت الإنجليزي", "Created": "أُنشئ", "Verify": "تحقق", "auto": "تلقائي", "Project": "المشروع", "Provider": "المزوّد", "not set": "غير محدد", "CPU": "المعالج", "Microsoft Edge": "Microsoft Edge", "NOT CONFIGURED": "غير مهيّأ", "no API key or no models configured": "لا يوجد مفتاح API أو نماذج", "POST →": "POST ←", "Webhook →": "Webhook ←", "WhatsApp Business (Meta Cloud API)": "واتساب Business (Meta Cloud API)", "Breaks goals into steps, tasks and schedules.": "يقسّم الأهداف إلى خطوات ومهام وجداول.", "Browses the web in JARVIS's own isolated browser: open, read, fill simple fields, click.": "يتصفح الويب في متصفح جارفس المعزول: يفتح ويقرأ ويملأ حقولاً بسيطة وينقر.", "Checks the health of this PC and explains what it sees.": "يفحص صحة هذا الكمبيوتر ويشرح ما يجده.", "Does calculations and compares options.": "يجري الحسابات ويقارن الخيارات.", "Drafts messages and notes, and keeps facts in memory.": "يكتب مسودات الرسائل والملاحظات ويحفظ المعلومات في الذاكرة.", "Fallback when no specialist fits.": "بديل عند عدم وجود وكيل متخصص مناسب.", "Finds facts in your memory and uploaded documents and summarises them with sources.": "يجد المعلومات في ذاكرتك ومستنداتك المرفوعة ويلخّصها مع المصادر.", "Independently checks that a finished step really produced the claimed result (read-only).": "يتحقق بشكل مستقل أن الخطوة المنتهية أنتجت فعلاً النتيجة المزعومة (قراءة فقط).", "Operates Windows applications step by step (focus, type, shortcuts, controls) and checks what happened.": "يشغّل تطبيقات Windows خطوة بخطوة (تركيز، كتابة، اختصارات، عناصر تحكم) ويتحقق مما حصل.", "Reads and summarises your inbox and prepares drafts. It cannot send, forward or delete.": "يقرأ بريدك الوارد ويلخّصه ويجهّز مسودات. لا يستطيع الإرسال أو التحويل أو الحذف.", "Reads and writes code inside the sandbox (writes need your approval).": "يقرأ ويكتب الشيفرة داخل المنطقة المعزولة (الكتابة تحتاج موافقتك).", "Reviews JARVIS's own audit log for failures and tampering.": "يراجع سجل تدقيق جارفس بحثاً عن الأعطال والتلاعب.", "Searches, organizes, copies, moves and archives files inside the allowed folder (never deletes).": "يبحث وينظّم وينسخ وينقل ويؤرشف الملفات داخل المجلد المسموح (لا يحذف أبداً).", "ChatGPT models. Key from platform.openai.com (paid, billed by use; a ChatGPT subscription does not include API access). Type the model names you want, e.g. model-name:2.": "نماذج ChatGPT. المفتاح من platform.openai.com (مدفوع حسب الاستخدام؛ اشتراك ChatGPT لا يشمل API). اكتب أسماء النماذج المطلوبة، مثل model-name:2.", "Claude. Key from console.anthropic.com (paid, billed by use; a Claude chat subscription does not include API access). Default models are filled in.": "Claude. المفتاح من console.anthropic.com (مدفوع حسب الاستخدام؛ اشتراك محادثة Claude لا يشمل API). النماذج الافتراضية مُعبّأة.", "FREE and private: runs on this PC with no key. Install Ollama (ollama.com), run: ollama pull llama3.2 , keep Ollama running, then enter llama3.2:1 (use the exact name from: ollama list).": "مجاني وخاص: يعمل على هذا الكمبيوتر بدون مفتاح. ثبّت Ollama (ollama.com) ونفّذ: ollama pull llama3.2 وأبقِ Ollama شغّالاً ثم اكتب llama3.2:1 (استخدم الاسم المطابق من: ollama list).", "FREE models through one key: openrouter.ai/settings/keys. Use openrouter/free:1 (a router that picks a free model). Free tier is rate limited (about 50 requests/day without credits).": "نماذج مجانية بمفتاح واحد: openrouter.ai/settings/keys. استخدم openrouter/free:1 (موجّه يختار نموذجاً مجانياً). الطبقة المجانية محدودة (حوالي 50 طلباً/يوم بدون رصيد).", "FREE tier, very fast. Key from console.groq.com/keys. Try llama-3.1-8b-instant:1,llama-3.3-70b-versatile:2 (check console.groq.com for current names).": "طبقة مجانية وسريعة جداً. المفتاح من console.groq.com/keys. جرّب llama-3.1-8b-instant:1,llama-3.3-70b-versatile:2 (راجع console.groq.com للأسماء الحالية).", "Google Gemini. Key from aistudio.google.com (has a free tier; limits vary). Type model names as AI Studio shows them, e.g. model-name:2.": "Google Gemini. المفتاح من aistudio.google.com (فيه طبقة مجانية؛ الحدود تتغيّر). اكتب أسماء النماذج كما يعرضها AI Studio، مثل model-name:2.", "xAI Grok. Key from console.x.ai (billing is not assumed free; leave 'free' unticked unless you verified your account has free credits). Use model names from docs.x.ai.": "xAI Grok. المفتاح من console.x.ai (لا نفترض أنه مجاني؛ اترك خيار «مجاني» غير مفعّل إلا إذا تأكدت أن حسابك فيه رصيد مجاني). استخدم أسماء النماذج من docs.x.ai.", "WARNING: this is a development environment: keys are stored WITHOUT encryption (file permissions only). Windows DPAPI is used only in the Windows app.": "تحذير: هذه بيئة تطوير: المفاتيح تُخزَّن بدون تشفير (صلاحيات الملف فقط). يُستخدم Windows DPAPI في تطبيق Windows فقط.", "JARVIS uses the voices installed on your PC. For the most realistic free voices, open JARVIS in": "يستخدم جارفس الأصوات المثبّتة على جهازك. لأكثر الأصوات المجانية واقعية، افتح جارفس في", ": it offers \"Online (Natural)\" neural voices (English and Arabic) at no cost. Chrome offers Google voices. Premium AI voices need a paid speech service.": ": فيه أصوات عصبية «Online (Natural)» (إنجليزي وعربي) مجاناً. وChrome فيه أصوات Google. الأصوات المميزة بالذكاء الاصطناعي تحتاج خدمة صوت مدفوعة.", "Spoken when the Talk screen opens: \"Good morning / afternoon / evening, <title> <name>\".": "تُقال عند فتح شاشة المحادثة: «صباح/مساء الخير، <اللقب> <الاسم>».", "Meta and n8n Cloud need a public HTTPS URL for the inbound paths (e.g. a Cloudflare Tunnel to this PC); JARVIS itself only listens on localhost.": "Meta وn8n Cloud يحتاجان رابط HTTPS عاماً للمسارات الواردة (مثل نفق Cloudflare إلى هذا الكمبيوتر)؛ جارفس نفسه يستمع على localhost فقط.", "WhatsApp replies inside the 24 h window you open are free; JARVIS-initiated messages need paid templates and are blocked in free-only mode.": "ردود واتساب داخل نافذة 24 ساعة التي تفتحها مجانية؛ الرسائل التي يبدؤها جارفس تحتاج قوالب مدفوعة وهي محجوبة في وضع المجاني فقط.", "Costs are computed only for models with a configured price (JARVIS_PRICES); others show tokens only.": "تُحسب التكلفة فقط للنماذج التي لها سعر مُعدّ (JARVIS_PRICES)؛ البقية تعرض الرموز (tokens) فقط.", "this PC + the TCP/HTTP targets you add. No ICMP ping, SNMP or remote agents.": "هذا الكمبيوتر + أهداف TCP/HTTP التي تضيفها. بدون ICMP ping أو SNMP أو وكلاء بعيدين.", "run arbitrary commands/PowerShell - keyboard/mouse input injection - kill arbitrary processes - access files outside the sandbox": "تشغيل أوامر/PowerShell عشوائية - حقن إدخال لوحة المفاتيح/الفأرة - إنهاء عمليات عشوائية - الوصول لملفات خارج المنطقة المعزولة", "implemented": "منفَّذ", "partial": "جزئي", "planned": "مخطّط", "operational": "يعمل", "not implemented": "غير منفَّذ", "not built": "غير مبني", "missing credentials": "بيانات الاعتماد ناقصة", "execution enabled": "التنفيذ مفعّل", "Verified operational": "يعمل ومُتحقَّق منه", "Needs setup / untested": "يحتاج إعداداً / غير مُختبر", "Not implemented": "غير منفَّذ", "Capability": "القدرة", "Pending approvals": "موافقات معلّقة", "(no budget cap configured)": "(لا يوجد حد ميزانية)", "memories stored": "ذكريات محفوظة", "alert": "تنبيه", "recovery": "تعافٍ", "reminder": "تذكير", "test": "اختبار", "approval_pending": "موافقة معلّقة" },
};
let LANG = PREF.get("ui", "en");
const T = (k) => (LANG === "ar" && I18N.ar[k]) || k;
function applyLang() {
  document.documentElement.lang = LANG; document.documentElement.dir = LANG === "ar" ? "rtl" : "ltr";
  $("#tokenInput").placeholder = T("Admin token"); $("#loginBtn").textContent = T("Authenticate");
  $("#loginHint").textContent = T("Enter the admin token (file data/admin.token).");
  const pb = $("#pasteBtn"); if (pb) pb.textContent = T("Paste from clipboard");
  document.querySelectorAll(".js-lang").forEach((b) => { b.textContent = LANG === "ar" ? "English" : "العربية"; });
  document.querySelectorAll(".js-logout").forEach((b) => { b.textContent = T("Sign out"); });
  document.querySelectorAll(".js-skip").forEach((b) => { b.textContent = T("Skip to content"); });
  document.querySelectorAll(".js-palette").forEach((b) => { b.setAttribute("aria-label", T("Search or run a command")); const l = b.querySelector(".lbl"); if (l) l.textContent = T("Search"); });
  document.querySelectorAll(".js-collapse").forEach((b) => { const c = $("#app").classList.contains("collapsed"); b.setAttribute("aria-label", T(c ? "Expand sidebar" : "Collapse sidebar")); b.title = T(c ? "Expand sidebar" : "Collapse sidebar"); b.setAttribute("aria-expanded", String(!c)); });
  const bc = $("#crumbs"); if (bc) bc.setAttribute("aria-label", T("Breadcrumb"));
}
function toggleLang() { LANG = LANG === "ar" ? "en" : "ar"; PREF.set("ui", LANG); applyLang(); if (TOKEN) boot(); }

// ---------------------------------------------------------------- App shell
const NAV = { Talk: talk, Agents: agentsTab, Projects: projects, Approvals: tools };
const SUB = {
  Reminders: [["Reminders", reminders], ["Calendar", calendarTab], ["Briefing", briefingTab]],
  Memory: [["Memories", memory], ["Documents & search", documents], ["Files", filesTab], ["Personalization", personalTab]],
  System: [["Overview", cc], ["Monitoring", monitoring], ["Backups", backups], ["Activity log", audit], ["Usage & cost", usage], ["Roadmap", roadmap]],
  Settings: [["AI providers", providersTab], ["Voice", voiceSettings], ["Allowed folders", foldersTab], ["Computer control", computerTab], ["Desktop control", desktopTab], ["Windows & PowerShell", winopsTab], ["Email", emailTab], ["Browser", browserTab], ["Screen understanding", visionTab], ["Integrations", integrationsTab]],
};
const TABS = ["Talk", "Reminders", "Memory", "Agents", "Projects", "Approvals", "System", "Settings"];
const ICONS = {
  Talk: "M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z",
  Reminders: "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  Memory: "M12 3 3 8l9 5 9-5-9-5zM3 13l9 5 9-5M3 17.5l9 5 9-5",
  Agents: "M9 3v2M15 3v2M9 19v2M15 19v2M3 9h2M3 15h2M19 9h2M19 15h2M7 5h10a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM9 9h6v6H9z",
  Projects: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z",
  Approvals: "M9 12l2 2 4-4M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  System: "M3 5h18v11H3zM8 21h8M12 16v5",
  Settings: "M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0M14 4v4M8 10v4M16 16v4",
  sun: "M12 4V2M12 22v-2M4 12H2M22 12h-2M5.6 5.6 4.2 4.2M19.8 19.8l-1.4-1.4M18.4 5.6l1.4-1.4M4.2 19.8l1.4-1.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z",
  moon: "M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10z",
  search: "M17 11a6 6 0 1 1-12 0 6 6 0 0 1 12 0zM16 16l4 4",
  keyboard: "M3 7h18v10H3zM7 11h.01M11 11h.01M15 11h.01M7 14h10",
  out: "M9 4H5v16h4M16 8l4 4-4 4M20 12H9",
  stop: "M12 3l9 16H3L12 3zM12 10v4M12 17h.01",
  globe: "M3 12a9 9 0 1 0 18 0 9 9 0 0 0-18 0zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
  panel: "M4 5h16v14H4zM9 5v14",
};
function icon(name) {
  const NS = "http://www.w3.org/2000/svg", s = document.createElementNS(NS, "svg"), p = document.createElementNS(NS, "path");
  for (const [k, v] of Object.entries({ viewBox: "0 0 24 24", width: "20", height: "20", fill: "none", stroke: "currentColor", "stroke-width": "1.7", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" })) s.setAttribute(k, v);
  p.setAttribute("d", ICONS[name] || ""); s.append(p); return s;
}
// light / dark theme: remembered per browser; storage may be blocked, so it is always optional
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  document.querySelectorAll(".js-theme").forEach((b) => { b.replaceChildren(icon(t === "light" ? "moon" : "sun")); b.setAttribute("aria-label", tx(t === "light" ? "Switch to dark theme" : "Switch to light theme")); b.title = tx(t === "light" ? "Switch to dark theme" : "Switch to light theme"); });
}
function initTheme() {
  let t = "dark";
  try { t = localStorage.getItem("jarvis_theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"); } catch (e) { /* default */ }
  applyTheme(t);
  document.querySelectorAll(".js-theme").forEach((b) => b.addEventListener("click", () => { const n = document.documentElement.dataset.theme === "light" ? "dark" : "light"; applyTheme(n); try { localStorage.setItem("jarvis_theme", n); } catch (e) { /* ignore */ } }));
}
let pendingCount = 0;
let tab = "Talk", conv = null, timer = null, leave = null;
const sub = { Reminders: "Reminders", System: "Overview", Settings: "AI providers", Memory: "Memories" };
const GROUPS = [["Assistant", ["Talk", "Reminders", "Memory"]], ["Automation", ["Agents", "Projects", "Approvals"]], ["Control", ["System", "Settings"]]];
const HOME = "J.A.R.V.I.S.";
const PRESET = {};   // one-shot values handed to a screen (e.g. a search term from the palette)
const recents = () => PREF.get("recent", []);
function pushRecent(t, s) { if (t === "Talk") return; const k = t + "|" + (s || ""); PREF.set("recent", [k, ...recents().filter((x) => x !== k)].slice(0, 5)); }
function go(t, s) { tab = t; if (s) sub[t] = s; boot(); }
function errBox(e) {
  return h("div", { class: "panel errbox", role: "alert" }, h("div", { class: "grow" }, h("p", {}, e.message || String(e)), h("button", { class: "sm", onclick: () => boot() }, "Try again")));
}
let lastView = "";
function boot() {
  $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
  clearInterval(timer); if (leave) { leave(); leave = null; }
  const nav = $("#nav"); nav.replaceChildren();
  GROUPS.forEach(([g, ts]) => {
    nav.append(h("div", { class: "navgroup", "aria-hidden": "true" }, g));
    ts.forEach((t) => nav.append(h("button", { class: t === tab ? "on" : "", "data-tab": t, title: T(t), "aria-current": t === tab ? "page" : false, onclick: () => go(t) }, h("span", { class: "ic", "aria-hidden": "true" }, icon(t)), h("span", { class: "lbl" }, T(t)), t === "Approvals" && pendingCount ? h("span", { class: "dot" }, String(pendingCount)) : null)));
  });
  const has = !!SUB[tab], sn = $("#subnav"); sn.replaceChildren(); sn.classList.toggle("hidden", !has);
  $("#body").className = "body" + (has ? " has-sub" : "") + (tab === "Talk" ? " talk" : "");
  if (has) SUB[tab].forEach(([l]) => sn.append(h("button", { class: l === sub[tab] ? "on" : "", "aria-current": l === sub[tab] ? "page" : false, onclick: () => go(tab, l) }, T(l))));
  // page header: breadcrumb + title (the Talk screen is the home and has none)
  $("#pagehead").classList.toggle("hidden", tab === "Talk");
  const cr = $("#crumbs"); cr.replaceChildren();
  const trail = [[HOME, () => go("Talk")], [tab, has ? () => go(tab, SUB[tab][0][0]) : null]]; if (has) trail.push([sub[tab], null]);
  trail.forEach(([l, f], i) => cr.append(h("li", {}, f && i < trail.length - 1 ? h("a", { href: "#", onclick: (e) => { e.preventDefault(); f(); } }, l) : h("span", { "aria-current": i === trail.length - 1 ? "page" : false }, l))));
  $("#pageTitle").textContent = T(trail[trail.length - 1][0]);
  pushRecent(tab, has ? sub[tab] : "");
  const v = $("#view"), key = tab + "|" + (sub[tab] || ""), moved = key !== lastView; lastView = key;
  v.className = tab === "Talk" ? "talkview" : ""; if (moved) v.replaceChildren();
  applyLang();
  const sk = setTimeout(() => { if (!v.childElementCount) v.append(h("div", { class: "skel", "aria-hidden": "true" }), h("div", { class: "skel", "aria-hidden": "true" }), h("div", { class: "skel short", "aria-hidden": "true" })); }, 140);
  const fn = has ? SUB[tab].find(([l]) => l === sub[tab])[1] : NAV[tab];
  fn().then(() => { clearTimeout(sk); if (moved) { v.classList.remove("enter"); void v.offsetWidth; v.classList.add("enter"); } }).catch((e) => { clearTimeout(sk); v.replaceChildren(errBox(e)); });
  refreshHeader(); startNotifications();
}
// ---------------------------------------------------------------- Reminder notifications (polled from the backend scheduler)
let notifTimer = null; const shownNotes = new Set();
function startNotifications() {
  if (notifTimer) return;
  const poll = async () => {
    try {
      for (const n of await api("/notifications")) {
        if (shownNotes.has(n.id)) continue; shownNotes.add(n.id);
        const missed = n.kind === "reminder_missed" || n.kind === "alert", isMon = n.kind === "alert" || n.kind === "recovery", box = $("#toasts");
        const close = async () => { try { await api(`/notifications/${n.id}/ack`, { method: "POST" }); } catch (_) {} t.remove(); if (tab === "Reminders") boot(); };
        const t = h("div", { class: "toast" + (missed ? " missed" : ""), role: "alert" }, h("b", {}, (isMon ? (n.kind === "alert" ? "Alert: " : "Recovered: ") : missed ? "Missed reminder: " : "Reminder: ") + n.title), h("div", { class: "muted" }, n.body),
          h("div", { class: "row" },
            n.reminder_id ? h("button", { class: "sm", onclick: async () => { await api(`/reminders/${n.reminder_id}/snooze?minutes=10`, { method: "POST" }); close(); } }, "Snooze 10 min") : null,
            n.reminder_id ? h("button", { class: "sm", onclick: async () => { await api(`/reminders/${n.reminder_id}/done`, { method: "POST" }); close(); } }, "Done") : null,
            h("button", { class: "sm ghost", onclick: close }, "Dismiss")));
        box.append(t); beep("approval");
        if (PREF.get("speak", true)) speak((isMon ? (n.kind === "alert" ? "Alert. " : "Recovered. ") : missed ? "Missed reminder. " : "Reminder. ") + n.title);
        try { if (window.Notification && Notification.permission === "granted") new Notification("J.A.R.V.I.S. reminder", { body: n.title }); } catch (_) {}
      }
    } catch (_) {}
  };
  poll(); notifTimer = setInterval(poll, 8000);
}

async function refreshHeader() {
  try {
    const s = await api("/status");
    document.querySelectorAll(".js-ver").forEach((v) => { v.textContent = "v" + s.version; v.title = s.codename || ""; });
    document.querySelectorAll(".js-badge").forEach((mb) => { mb.className = "badge js-badge " + (s.offline_mode ? "b-partial" : "b-live"); mb.textContent = T(s.offline_mode ? "Local assistant (no AI)" : "AI connected"); });
    document.querySelectorAll(".js-halt").forEach((hb) => { hb.textContent = T(s.halted ? "Resume tools" : "Stop tools"); hb.onclick = async () => { await api("/stop", { method: "POST", body: { halt: !s.halted } }); boot(); }; });
    try { const n = (await api("/approvals")).filter((a) => a.status === "pending").length; if (n !== pendingCount) { pendingCount = n; const b = $("#nav [data-tab=Approvals]"); if (b) { const d = b.querySelector(".dot"); if (d) d.remove(); if (n) b.append(h("span", { class: "dot" }, String(n))); } } } catch (_) {}
  } catch (_) {}
}
$("#loginForm").addEventListener("submit", async (e) => {
  e.preventDefault(); TOKEN = $("#tokenInput").value.trim();
  try { await api("/status"); sessionStorage.setItem("jt", TOKEN); $("#loginErr").textContent = ""; boot(); }
  catch (x) { $("#loginErr").textContent = T("Authentication failed"); TOKEN = ""; }
});
document.querySelectorAll(".js-logout").forEach((b) => b.addEventListener("click", logout));
document.querySelectorAll(".js-lang").forEach((b) => b.addEventListener("click", toggleLang));
initTheme();

// ---------------------------------------------------------------- Command palette, shortcuts, collapsible sidebar
const isMac = /Mac|iPhone|iPad/.test(navigator.platform || "");
const MOD = isMac ? "⌘" : "Ctrl";
const GOKEYS = { t: "Talk", r: "Reminders", m: "Memory", a: "Agents", p: "Projects", o: "Approvals", y: "System", s: "Settings" };
function setCollapsed(c, save = true) { $("#app").classList.toggle("collapsed", c); if (save) PREF.set("side_collapsed", c); applyLang(); }
function fuzzy(q, text) {            // 0 = best; -1 = no match. substring beats word-start beats loose subsequence
  q = q.toLowerCase().trim(); text = text.toLowerCase(); if (!q) return 0;
  const i = text.indexOf(q); if (i === 0) return 1; if (i > 0) return text[i - 1] === " " || text[i - 1] === "›" ? 2 : 3;
  let k = 0; for (const c of text) if (c === q[k]) k++; return k === q.length && q.length > 1 ? 4 : -1;
}
function paletteItems() {
  const items = [];
  GROUPS.forEach(([, ts]) => ts.forEach((t) => {
    items.push({ g: "Pages", icon: t, label: T(t), kw: t, hint: "g " + Object.keys(GOKEYS).find((k) => GOKEYS[k] === t), run: () => go(t) });
    (SUB[t] || []).forEach(([l]) => { if (l !== t) items.push({ g: "Pages", icon: t, label: T(t) + " › " + T(l), kw: t + " " + l, run: () => go(t, l) }); });
  }));
  const halted = ($(".js-halt") || {}).textContent || "";
  items.push(
    { g: "Actions", icon: "stop", label: halted || T("Stop tools"), kw: "stop halt resume kill switch tools", run: () => { const b = $(".js-halt"); if (b) b.click(); } },
    { g: "Actions", icon: document.documentElement.dataset.theme === "light" ? "moon" : "sun", label: T("Switch theme"), kw: "theme dark light", run: () => $(".js-theme").click() },
    { g: "Actions", icon: "globe", label: T("Switch language"), kw: "language arabic english عربي", run: () => toggleLang() },
    { g: "Actions", icon: "panel", label: T("Collapse or expand the sidebar"), kw: "sidebar collapse expand", hint: MOD + " B", run: () => setCollapsed(!$("#app").classList.contains("collapsed")) },
    { g: "Actions", icon: "keyboard", label: T("Keyboard shortcuts"), kw: "keyboard shortcuts keys help", hint: "?", run: () => openKeys() },
    { g: "Actions", icon: "out", label: T("Sign out"), kw: "logout sign out", run: () => logout() });
  return items;
}
let palState = null;
function openPalette() {
  const dlg = $("#palette"); if (!dlg || dlg.open || !TOKEN) return;
  const all = paletteItems(), input = h("input", { type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": "palList", "aria-autocomplete": "list", placeholder: "Search pages, actions and memory...", autocomplete: "off", spellcheck: "false" });
  const list = h("div", { class: "pal-list", id: "palList", role: "listbox", "aria-label": T("Results") });
  let rows = [], active = 0, seq = 0, timer2 = null, mem = [];
  const choose = (it) => { dlg.close(); it.run(); };
  const render = () => {
    const q = input.value; let shown = [];
    if (!q.trim()) {
      const rc = recents().map((k) => k.split("|")).filter(([t]) => TABS.includes(t)).map(([t, sb]) => ({ g: "Recent", icon: t, label: sb && sb !== t ? T(t) + " › " + T(sb) : T(t), run: () => go(t, sb || undefined) }));
      shown = [...rc, ...all.filter((x) => !x.label.includes("›"))];
    } else {
      shown = all.map((x) => [fuzzy(q, x.label + " " + x.kw), x]).filter(([sc]) => sc >= 0).sort((a, b) => a[0] - b[0]).map(([, x]) => x);
      shown.push(...mem);
    }
    shown = shown.slice(0, 30); rows = []; list.replaceChildren();
    if (!shown.length) { list.append(h("div", { class: "pal-empty" }, "Nothing found.")); input.removeAttribute("aria-activedescendant"); return; }
    let g = null;
    shown.forEach((it, i) => {
      if (it.g !== g) { g = it.g; list.append(h("div", { class: "pal-grp", role: "presentation" }, g)); }
      const row = h("div", { class: "pal-item", role: "option", id: "pal-" + i, "aria-selected": "false", onclick: () => choose(it), onmousemove: () => mark(i) }, h("span", { class: "ic", "aria-hidden": "true" }, it.icon ? icon(it.icon) : null), h("span", { class: "lbl" }, it.label), it.hint ? h("kbd", {}, it.hint) : null);
      rows.push(row); list.append(row);
    });
    active = Math.min(active, rows.length - 1); mark(active, false);
  };
  const mark = (i, scroll = true) => { active = i; rows.forEach((r, k) => r.setAttribute("aria-selected", String(k === i))); if (rows[i]) { input.setAttribute("aria-activedescendant", rows[i].id); if (scroll) rows[i].scrollIntoView({ block: "nearest" }); } };
  const lookup = () => {                         // read-only memory search via the existing API (keyword + similarity, same as the Memory screen)
    clearTimeout(timer2); const q = input.value.trim(), my = ++seq; mem = [];
    if (q.length < 3) return;
    timer2 = setTimeout(async () => {
      try { const r = await api("/memory?q=" + encodeURIComponent(q) + "&category="); if (my !== seq) return;
        mem = r.items.slice(0, 4).map((m) => ({ g: "Memory", icon: "Memory", label: m.content.length > 90 ? m.content.slice(0, 90) + "…" : m.content, run: () => { PRESET.memory = q; go("Memory", "Memories"); } })); render(); } catch (_) { /* palette keeps working without it */ }
    }, 220);
  };
  input.addEventListener("input", () => { active = 0; render(); lookup(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") { e.preventDefault(); mark((active + 1) % rows.length); }
    else if (e.key === "ArrowUp") { e.preventDefault(); mark((active - 1 + rows.length) % rows.length); }
    else if (e.key === "Home") { e.preventDefault(); mark(0); } else if (e.key === "End") { e.preventDefault(); mark(rows.length - 1); }
    else if (e.key === "Enter") { e.preventDefault(); const sel = rows[active]; if (sel) sel.click(); }
  });
  dlg.replaceChildren(h("div", { class: "pal" },
    h("div", { class: "pal-in" }, h("span", { class: "ic", "aria-hidden": "true" }, icon("search")), input),
    list,
    h("div", { class: "pal-foot", "aria-hidden": "true" }, h("span", {}, h("kbd", {}, "↑"), " ", h("kbd", {}, "↓"), " ", T("navigate")), h("span", {}, h("kbd", {}, "Enter"), " ", T("open")), h("span", {}, h("kbd", {}, "Esc"), " ", T("close")))));
  dlg.setAttribute("aria-label", T("Search or run a command"));
  render(); dlg.showModal(); input.focus();
}
function openKeys() {
  const dlg = $("#keys"); if (!dlg || dlg.open) return;
  const row = (label, ...keys) => [h("dt", {}, label), h("dd", {}, ...keys.map((k) => h("kbd", {}, k)))];
  dlg.replaceChildren(h("div", { class: "pal keys" }, h("h3", {}, "Keyboard shortcuts"),
    h("dl", {}, ...row(T("Search and commands"), MOD, "K"), ...row(T("Collapse or expand the sidebar"), MOD, "B"), ...row(T("This help"), "?"),
      ...Object.entries(GOKEYS).flatMap(([k, t]) => row(T("Go to") + " " + T(t), "g", k)),
      ...row(T("Talk: hold to speak"), "Space"), ...row(T("Talk: stop speaking"), "Esc")),
    h("div", { class: "row" }, h("button", { class: "primary", onclick: () => dlg.close() }, "Close"))));
  dlg.setAttribute("aria-label", T("Keyboard shortcuts")); dlg.showModal();
}
function initShell() {
  for (const id of ["palette", "keys"]) {
    const d = h("dialog", { id, class: id === "palette" ? "palette" : "" }); document.body.append(d);
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });          // click on the dim backdrop closes
  }
  setCollapsed(!!PREF.get("side_collapsed", false), false);
  document.querySelectorAll(".js-collapse").forEach((b) => b.addEventListener("click", () => setCollapsed(!$("#app").classList.contains("collapsed"))));
  document.querySelectorAll(".js-palette").forEach((b) => b.addEventListener("click", openPalette));
  let gTimer = null, gArmed = false;
  document.addEventListener("keydown", (e) => {
    if ($("#app").classList.contains("hidden")) return;
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); const d = $("#palette"); if (d.open) d.close(); else openPalette(); return; }
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "b") { e.preventDefault(); setCollapsed(!$("#app").classList.contains("collapsed")); return; }
    if (typing || e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
    if (e.key === "?") { e.preventDefault(); openKeys(); return; }
    if (gArmed) { gArmed = false; clearTimeout(gTimer); const t = GOKEYS[e.key.toLowerCase()]; if (t) { e.preventDefault(); go(t); } return; }
    if (e.key === "g") { gArmed = true; gTimer = setTimeout(() => { gArmed = false; }, 1200); }
  });
}
initShell();
applyLang();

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
      s.offline_mode ? h("div", { class: "panel pending" }, h("b", {}, "No AI provider configured. "), "Chat answers are NOT AI-generated. ", h("button", { class: "sm", onclick: () => go("Settings", "AI providers") }, "Add an API key")) : null,
      h("div", { class: "grid g2" },
        h("div", { class: "panel" }, h("h3", {}, "Local host health"), h("p", { class: "muted" }, sys.scope),
          sys.memory ? meter(`Memory (${bytes(sys.memory.total - sys.memory.available)} / ${bytes(sys.memory.total)})`, sys.memory.used_pct) : null,
          ...Object.entries(sys.disks || {}).map(([p, d]) => meter("Disk " + p, d.used_pct)),
          sys.load_avg ? h("p", {}, "Load avg: " + sys.load_avg.map((x) => x.toFixed(2)).join(" / ") + " (" + sys.cpu_count + " CPUs)") : null,
          sys.uptime_s ? h("p", { class: "muted" }, "Host uptime: " + (sys.uptime_s / 3600).toFixed(1) + " h") : null),
        h("div", { class: "panel" }, h("h3", {}, "Memory & usage"),
          h("p", {}, h("b", {}, s.memory.total), " memories stored"),
          h("p", {}, "Month spend: ", h("b", {}, "$" + s.usage.month_spend_usd.toFixed(4)), s.usage.monthly_budget_usd > 0 ? " of $" + s.usage.monthly_budget_usd : " (no budget cap configured)"),
          h("div", { class: "row" }, ...["/help", "/tools", "/recall "].map((q) => h("button", { class: "ghost sm", onclick: () => { window._prefill = q; go("Talk"); } }, q))))),
      h("div", { class: "panel" }, h("h3", {}, "Capability truth table (live probe)"),
        h("table", {}, h("tr", {}, ...["Capability", "Status", "Detail", "Phase"].map((x) => h("th", {}, x))),
          ...s.capabilities.map((k) => h("tr", {}, h("td", {}, k.name), h("td", {}, badge(k.status)),
            h("td", { class: "wrap" }, k.detail, k.id.startsWith("provider_") && k.status !== "missing_credentials" ? h("button", { class: "sm", style: "margin-left:8px", onclick: async (ev) => { ev.target.textContent = "Testing..."; const r = await api(`/providers/${k.id.slice(9)}/test`, { method: "POST" }); alert(r.ok ? "OK: " + r.detail : "FAILED: " + r.detail); boot(); } }, "Test") : null),
            h("td", {}, "P" + k.phase))))));
    $("#view").replaceChildren(view);
  };
  await draw(); timer = setInterval(() => draw().catch(() => {}), 15000);
}


// ---------------------------------------------------------------- Talk (voice-first home)
const CHIPS = {
  en: ["What time is it?", "Check the system", "List tasks", "What can you do?", "Calculate 15% of 200", "Remember that "],
  ar: ["كم الساعة؟", "افحص النظام", "المهام", "شو بتقدر تعمل؟", "احسب 15% من 200", "تذكر أن "],
};
async function talk() {
  const st = await api("/status"); const ai = !st.offline_mode;
  const orb = h("div", { class: "orb", "data-state": "idle" }, h("i", { class: "ring r1" }), h("i", { class: "ring r2" }), h("i", { class: "core" }));
  const caption = h("div", { class: "caption", "aria-live": "polite", dir: "auto" });
  const log = h("div", { class: "log", "aria-live": "polite" });
  const input = h("textarea", { rows: "1", placeholder: T("Type or speak to JARVIS..."), dir: "auto", "aria-label": "Message" });
  const CAP = { get idle() { return T("Ready. Hold the mic or press Space to talk."); }, get listening() { return T("Listening..."); }, get thinking() { return T("Thinking..."); }, get speaking() { return T("Speaking... (Esc to stop)"); } };
  let state = "idle", handsfree = false, busy = false;
  const micBtn = h("button", { class: "mic", title: "Hold to talk (or hold Space)", "aria-label": "Hold to talk" }, h("span", { class: "micicon" }, "●"), h("span", {}, T("Hold to talk")));
  const convBtn = h("button", { class: "pill", title: "JARVIS keeps listening after each answer" }, T("Conversation mode: off"));
  const setState = (s, text) => { state = s; orb.dataset.state = s; caption.textContent = text == null ? CAP[s] : text; micBtn.classList.toggle("on", s === "listening"); };
  setState("idle");
  const add = (role, text, meta) => {
    const kids = [h("div", { class: "btext", dir: "auto" }, text)];
    if (meta) kids.push(h("div", { class: "bmeta" }, meta));
    if (role === "assistant") kids.push(h("button", { class: "sm ghost", onclick: () => { speak(text, { onstart: () => setState("speaking") }).then(() => setState("idle")); } }, T("Speak")));
    if (role === "user") { const tk = document.querySelector(".talk"); if (tk) tk.classList.add("started"); }
    log.append(h("div", { class: "bubble " + role }, ...kids)); log.scrollTop = log.scrollHeight; 
  };
  const ask = async (text) => {
    text = text.trim(); if (!text || busy) return; busy = true; input.value = ""; add("user", text); beep("send"); setState("thinking");
    try {
      const r = await api("/chat", { method: "POST", body: { message: text, conversation_id: conv } });
      conv = r.conversation_id;
      const meta = r.handled_by === "local" ? T("local assistant - rule-based, not AI") : r.handled_by === "command" ? T("command") : r.error ? T("error") : `${r.provider}/${r.model} - ${r.tokens.in + r.tokens.out} tokens`;
      add("assistant", r.reply, meta + (r.tool_calls && r.tool_calls.length ? " - tools: " + r.tool_calls.map((t) => t.tool + ":" + t.status).join(", ") : ""));
      if (r.pending_approvals && r.pending_approvals.length) { add("system", T("Waiting for your approval (nothing has run yet).")); log.lastChild.append(h("button", { class: "sm", onclick: () => go("Approvals") }, T("Review"))); beep("approval"); }
      else beep(r.error ? "error" : "reply");
      if (PREF.get("speak", true) && r.reply) { const msg = await speak(r.reply, { onstart: () => setState("speaking") }); if (msg) setState("idle", msg); }
    } catch (e) { add("system", "Error: " + e.message); beep("error"); }
    busy = false; if (state !== "listening") setState("idle");
  };
  // hold-to-talk
  const lang = () => PREF.get("lang", "en-US");
  const micLangBtn = h("button", { class: "pill", title: T("Microphone language: tap to switch English / Arabic"), "aria-label": "mic language", onclick: () => { PREF.set("lang", otherMicLang(lang())); micLangBtn.textContent = lang().startsWith("ar") ? "AR" : "EN"; setState("idle", T("Microphone language") + ": " + (lang().startsWith("ar") ? "العربية" : "English")); } }, lang().startsWith("ar") ? "AR" : "EN");
  const holdStart = async (ev) => {
    if (ev) ev.preventDefault();
    if (handsfree || busy || state === "listening") return;
    stopSpeaking(); beep("listen"); setState("listening", "Listening...");
    const r = await listenOnce(lang(), (t) => setState("listening", t));
    if (r.text) { const vc = voiceCommand(r.text); if (vc.cmd === "stop") { setState("idle"); return; } if (lowConfidence(r.text, r.confidence)) { setState("idle", T("Not sure I heard that right") + " (" + lang() + "). " + T("If you spoke the other language, press the EN/AR button.")); input.value = vc.text; return; } setState("thinking"); await ask(vc.text); }
    else setState("idle", MIC_ERR[r.error] || "I didn't hear anything. Hold the button while you speak.");
  };
  const holdStop = () => { if (!handsfree) stopListening(); };
  micBtn.addEventListener("pointerdown", (e) => { try { micBtn.setPointerCapture(e.pointerId); } catch (_) {} holdStart(e); });   // capture: sliding off the button no longer cuts the mic
  ["pointerup", "pointercancel"].forEach((e) => micBtn.addEventListener(e, holdStop));
  // hands-free conversation loop
  const converse = async () => {
    while (handsfree) {
      stopSpeaking(); await new Promise((res) => setTimeout(res, 350));      // let the speakers go quiet so the mic does not hear JARVIS itself
      if (!handsfree) break; setState("listening", "Listening...");
      const r = await listenOnce(lang(), (t) => setState("listening", t));
      if (!handsfree) break;
      if (r.error && MIC_ERR[r.error] && r.error !== "no-speech" && r.error !== "aborted") { setState("idle", MIC_ERR[r.error]); handsfree = false; break; }
      if (r.text) {
        const vc = voiceCommand(r.text);
        if (vc.cmd === "stop") { handsfree = false; break; }                       // spoken "stop"/"اسكت" ends conversation mode locally
        if (lowConfidence(r.text, r.confidence)) {                                  // don't send a probable mis-hearing to the AI
          if (PREF.get("autolang", true)) { PREF.set("lang", otherMicLang(lang())); micLangBtn.textContent = lang().startsWith("ar") ? "AR" : "EN"; setState("listening", T("Didn't catch that - trying the other language. Say it again.")); }
          continue;
        }
        await ask(vc.text);
      } else await new Promise((res) => setTimeout(res, 400));
    }
    convBtn.textContent = T("Conversation mode: off"); convBtn.classList.remove("on"); if (state === "listening") setState("idle");
  };
  convBtn.addEventListener("click", () => {
    handsfree = !handsfree; convBtn.classList.toggle("on", handsfree); convBtn.textContent = T("Conversation mode: " + (handsfree ? "on" : "off"));
    if (handsfree) { beep("listen"); converse(); } else { stopListening(); stopSpeaking(); }
  });
  const speakChk = h("label", { class: "pill chk" }, h("input", { type: "checkbox", checked: PREF.get("speak", true) ? true : false, onchange: (e) => { PREF.set("speak", e.target.checked); if (!e.target.checked) stopSpeaking(); } }), T("Speak replies"));
  const stopBtn = h("button", { class: "pill", onclick: () => { handsfree = false; stopListening(); stopSpeaking(); setState("idle"); } }, T("Stop"));
  // keyboard: hold Space to talk, Esc to stop
  const typing = (t) => t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName);
  const kd = (e) => { if (document.querySelector("dialog[open]")) return; if (e.code === "Space" && !e.repeat && !typing(e.target) && e.target.tagName !== "BUTTON") holdStart(e); if (e.key === "Escape") stopBtn.click(); };
  const ku = (e) => { if (e.code === "Space" && !typing(e.target)) holdStop(); };
  document.addEventListener("keydown", kd); document.addEventListener("keyup", ku);
  leave = () => { document.removeEventListener("keydown", kd); document.removeEventListener("keyup", ku); handsfree = false; stopListening(); stopSpeaking(); };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(input.value); } });
  const chips = h("div", { class: "chips" }, ...(LANG === "ar" || lang().startsWith("ar") ? CHIPS.ar : CHIPS.en).map((c) => h("button", { class: "chip", onclick: () => { if (c.endsWith(" ")) { input.value = c; input.focus(); } else ask(c); } }, c)));
  const mode = ai ? h("span", { class: "modeline" }, T("AI connected")) : h("button", { class: "modeline warn", onclick: () => go("Settings", "AI providers") }, T("Local assistant (rule-based, not AI) - tap to connect a free AI"));
  if (conv) (await api("/conversations/" + conv)).forEach((m) => add(m.role, m.content));
  $("#view").replaceChildren(h("div", { class: "talk" },
    h("div", { class: "stage" }, orb, h("div", { class: "stage-info" }, caption, mode)),
    log,
    h("div", { class: "dock" }, chips,
      h("div", { class: "tools" }, convBtn, micLangBtn, speakChk, stopBtn),
      h("form", { class: "composer", onsubmit: (e) => { e.preventDefault(); ask(input.value); } }, micBtn, input, h("button", { type: "submit", class: "send" }, T("Send"))))));
  if (window._prefill) { input.value = window._prefill; window._prefill = ""; input.focus(); }
  const gl = LANG === "ar" || lang().startsWith("ar") ? "ar" : "en";
  if (!conv) greetOnce(() => speak(greeting(gl) + (gl === "ar" ? ". جارفس جاهز." : ". Jarvis is online."), { onstart: () => setState("speaking") }).then(() => setState("idle")));
  if (!conv) add("assistant", greeting(LANG === "ar" ? "ar" : "en") + ". " + (LANG === "ar" ? (ai ? "جارفس جاهز. كيف أساعدك؟" : "جارفس يعمل بالوضع المحلي. أستطيع إخبارك بالوقت والحساب وحفظ الملاحظات والمهام وفحص هذا الجهاز. قل \"ماذا تستطيع أن تفعل\" للقائمة الكاملة.") : ai ? "J.A.R.V.I.S. online. How can I help?" : "J.A.R.V.I.S. online in local mode. I can tell the time, calculate, keep notes and tasks, and check this PC. Say \"what can you do\" for the full list."), ai ? "" : "local assistant - rule-based, not AI");
}

// ---------------------------------------------------------------- Voice settings
async function voiceSettings() {
  const sample = { en: "Good evening. J.A.R.V.I.S. is online and at your service.", ar: "مساء الخير. جارفس جاهز لخدمتك." };
  const out = h("p", { class: "muted" });
  const picker = (lang, label) => {
    const list = voicesFor(lang), cur = pickVoice(lang);
    const sel = h("select", { onchange: (e) => { PREF.set("voice_" + lang, e.target.value); } },
      ...(list.length ? list.map((v) => h("option", { value: v.name, selected: cur && v.name === cur.name }, v.name + (isNatural(v) ? "  (natural)" : ""))) : [h("option", {}, "No " + label + " voice installed")]));
    return h("div", { class: "panel" }, h("h3", {}, label + " voice"), sel,
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: async () => { out.textContent = (await speak(sample[lang])) || ""; } }, "Preview"),
        h("span", { class: "muted" }, list.length ? (list.some(isNatural) ? "Natural voice available" : "Standard voices only") : lang === "ar" ? "Add one: Windows Settings > Time & language > Speech > Add voices" : "")));
  };
  const slider = (label, key, min, max, step, def) => {
    const val = h("span", { class: "muted" }, String(PREF.get(key, def)));
    return h("label", { class: "slider" }, h("span", {}, label), h("input", { type: "range", min, max, step, value: PREF.get(key, def), oninput: (e) => { PREF.set(key, parseFloat(e.target.value)); val.textContent = e.target.value; } }), val);
  };
  const chk = (label, key, def) => h("label", { class: "pill chk" }, h("input", { type: "checkbox", checked: PREF.get(key, def) ? true : false, onchange: (e) => PREF.set(key, e.target.checked) }), label);
  const mic = h("select", { onchange: (e) => PREF.set("lang", e.target.value) }, ...[["en-US", "English (US)"], ["en-GB", "English (UK)"], ["ar-SY", "Arabic (Syria)"], ["ar-SA", "Arabic (Saudi)"]].map(([v, l]) => h("option", { value: v, selected: PREF.get("lang", "en-US") === v }, l)));
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel tip" }, h("h3", {}, "Make the voice more natural"), h("p", {}, "JARVIS uses the voices installed on your PC. For the most realistic free voices, open JARVIS in ", h("b", {}, "Microsoft Edge"), ": it offers \"Online (Natural)\" neural voices (English and Arabic) at no cost. Chrome offers Google voices. Premium AI voices need a paid speech service."),
      synth ? h("p", { class: "muted" }, VOICES.length + " " + T("voices detected on this device.")) : h("p", { class: "err" }, "This browser has no speech synthesis.")),
    h("div", { class: "grid g2" }, picker("en", "English"), picker("ar", "Arabic")),
    h("div", { class: "panel" }, h("h3", {}, "Delivery"), slider("Speaking speed", "rate", 0.6, 1.4, 0.05, 1), slider("Pitch", "pitch", 0.6, 1.4, 0.05, 1), slider("Sound-effect volume", "sfxvol", 0, 1, 0.05, 0.5),
      h("div", { class: "row", style: "margin-top:12px" }, chk("Speak replies", "speak", true), chk("Sound effects", "sound", true), chk("If not sure what I heard, try the other language (conversation mode)", "autolang", true))),
    h("div", { class: "panel" }, h("h3", {}, "Microphone"), h("p", { class: "muted" }, "Language JARVIS listens for. Speech recognition uses the browser's online service, so it needs internet."), mic),
    h("div", { class: "panel" }, h("h3", {}, "How JARVIS greets you"),
      h("p", { class: "muted" }, "Spoken when the Talk screen opens: \"Good morning / afternoon / evening, <title> <name>\"."),
      h("div", { class: "row" }, h("select", { "aria-label": "Title", onchange: (e) => PREF.set("title", e.target.value) }, ...["Mr", "Mrs", "Ms", "Dr", "Sir"].map((t) => h("option", { selected: PREF.get("title", "Mr") === t }, t))),
        h("div", { class: "grow" }, h("input", { value: PREF.get("name_en", "Mahmoud"), maxlength: "40", placeholder: "Your name (English)", oninput: (e) => PREF.set("name_en", e.target.value.trim()) })),
        h("div", { class: "grow" }, h("input", { value: PREF.get("name_ar", "محمود"), maxlength: "40", dir: "rtl", placeholder: "اسمك بالعربي", oninput: (e) => PREF.set("name_ar", e.target.value.trim()) }))),
      h("div", { class: "row" }, h("button", { onclick: async () => { out.textContent = (await speak(greeting("en") + ". Jarvis is online.")) || ""; } }, "Preview English"), h("button", { onclick: async () => { out.textContent = (await speak(greeting("ar") + ". جارفس جاهز.")) || ""; } }, "Preview Arabic"))),
    out));
  if (synth && !VOICES.length) setTimeout(() => { loadVoices(); if (tab === "Settings" && sub.Settings === "Voice") voiceSettings(); }, 700);
}

// ---------------------------------------------------------------- AI Providers
async function providersTab() {
  const list = await api("/settings/providers"), cred = await api("/security/credentials");
  const help = {
    anthropic: "Claude. Key from console.anthropic.com (paid, billed by use; a Claude chat subscription does not include API access). Default models are filled in.",
    openai: "ChatGPT models. Key from platform.openai.com (paid, billed by use; a ChatGPT subscription does not include API access). Type the model names you want, e.g. model-name:2.",
    gemini: "Google Gemini. Key from aistudio.google.com (has a free tier; limits vary). Type model names as AI Studio shows them, e.g. model-name:2.",
    deepseek: "DeepSeek (paid, low price). Key from platform.deepseek.com. Docs currently list deepseek-flash and deepseek-v4-pro, so try deepseek-flash:1,deepseek-v4-pro:3.",
    github: "GitHub Models (free tier with rate limits). Create a fine-grained token with the 'Models: read' permission at github.com/settings/personal-access-tokens. Model ids look like openai/gpt-4.1 - see the GitHub Models catalog for current ids. Prompts go to GitHub/model vendors.",
    xai: "xAI Grok. Key from console.x.ai (billing is not assumed free; leave 'free' unticked unless you verified your account has free credits). Use model names from docs.x.ai.",
    openrouter: "FREE models through one key: openrouter.ai/settings/keys. Use openrouter/free:1 (a router that picks a free model). Free tier is rate limited (about 50 requests/day without credits).",
    groq: "FREE tier, very fast. Key from console.groq.com/keys. Try llama-3.1-8b-instant:1,llama-3.3-70b-versatile:2 (check console.groq.com for current names).",
    ollama: "FREE and private: runs on this PC with no key. Install Ollama (ollama.com), run: ollama pull llama3.2 , keep Ollama running, then enter llama3.2:1 (use the exact name from: ollama list).",
  };
  const cards = list.map((p) => {
    const key = h("input", { type: "password", autocomplete: "off", placeholder: p.key_required === false ? "No key needed" : p.has_key ? "key saved (" + p.key_hint + ") - paste to replace" : "Paste API key", disabled: p.key_required === false });
    const models = h("input", { placeholder: "models, e.g. model-id:1,model-id:3", value: p.models });
    const out = h("p", { class: "muted" });
    const st = h("span", {});
    const STATE = { CONNECTED: "operational", REQUIRES_AUTHENTICATION: "configured_untested", NOT_CONFIGURED: "missing_credentials", INVALID_KEY: "not_implemented", RATE_LIMITED: "partial", QUOTA_EXCEEDED: "partial", UNAVAILABLE: "not_implemented", DISABLED: "not_implemented" };
    const setStatus = (v) => v.state ? st.replaceChildren(badge(STATE[v.state] || "partial", v.state.replace(/_/g, " ")), h("span", { class: "muted" }, "  " + (v.state_detail || ""))) : st.replaceChildren(v.key_required === false
      ? badge(v.needs_models ? "missing_credentials" : "configured_untested", v.needs_models ? "models needed" : "models set (local)")
      : badge(v.has_key && !v.needs_models ? "configured_untested" : "missing_credentials", v.has_key ? (v.needs_models ? "key saved, models needed" : "key saved (" + (v.source || "") + ")") : "no key"));
    setStatus(p);
    return h("div", { class: "panel" }, h("h3", {}, p.name), h("p", { class: "muted" }, help[p.name]),
      p.key_unreadable ? h("p", { class: "err" }, "A saved key exists but cannot be decrypted (different Windows user or damaged file). Paste the key again.") : null,
      h("p", {}, "Status: ", st, h("span", {}, ""), h("span", { class: "hidden" }, badge(p.has_key && !p.needs_models ? "configured_untested" : "missing_credentials", p.has_key ? "x" : "x"))),
      key, h("div", { style: "height:8px" }), models,
      p.name === "ollama" ? null : h("label", { class: "pill chk", style: "margin-top:8px" }, h("input", { type: "checkbox", checked: p.free_declared ? true : false, onchange: async (e) => { await api("/settings/providers/" + p.name, { method: "POST", body: { free: e.target.checked } }); out.textContent = e.target.checked ? "Marked free: JARVIS may use this provider while billing mode is free-only. Only tick this if you verified it on the provider's site." : "Unmarked: JARVIS will not use it while billing is free-only."; } }), "Free for my account (I verified this)"), h("div", { class: "row", style: "margin-top:10px" },
        h("button", { onclick: async () => {
          out.className = "muted"; out.textContent = "Saving...";
          try {
            const body = {}; if (key.value.trim()) body.api_key = key.value.trim(); if (models.value.trim()) body.models = models.value.trim();
            setStatus(await api("/settings/providers/" + p.name, { method: "POST", body })); key.value = ""; out.textContent = "Saved. Testing with a real request...";
            const r = await api(`/providers/${p.name}/test`, { method: "POST" });
            out.className = r.ok ? "" : "err"; out.textContent = (r.ok ? "WORKS: " : "TEST FAILED: ") + r.detail + (r.hint ? "\n" + r.hint : ""); if (r.ok) setTimeout(boot, 1500);
          } catch (e) { out.className = "err"; out.textContent = e.message; }
        } }, "Save & test"),
        p.has_key && p.source === "saved" ? h("button", { class: "ghost", title: "Replace the key and verify the new one with a real request; the old key is restored if it fails", onclick: async () => {
          if (!key.value.trim()) { out.className = "err"; out.textContent = "Paste the NEW key above first."; return; }
          out.className = "muted"; out.textContent = "Verifying the new key...";
          try { const r = await api(`/settings/providers/${p.name}/rotate`, { method: "POST", body: { api_key: key.value.trim() } }); key.value = ""; out.className = r.ok ? "" : "err"; out.textContent = r.ok ? "Key replaced and verified: " + r.detail : "New key failed (" + r.detail + "). The old key was restored."; if (r.ok) setTimeout(boot, 1500); }
          catch (e) { out.className = "err"; out.textContent = e.message; } } }, "Rotate key") : null,
        p.has_key && p.source === "saved" ? h("button", { class: "danger", onclick: async () => { if (confirm("Remove the saved key?")) { await api("/settings/providers/" + p.name, { method: "DELETE" }); boot(); } } }, "Remove key") : null), out);
  });
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel " + (cred.encrypted ? "tip" : "pending") }, h("h3", {}, "How your keys are protected"),
      h("p", {}, cred.encrypted ? "Keys are encrypted with Windows DPAPI for your Windows account (only you, on this PC, can decrypt them)." : "WARNING: this is a development environment: keys are stored WITHOUT encryption (file permissions only). Windows DPAPI is used only in the Windows app."),
      cred.problem ? h("p", { class: "err" }, cred.problem) : null, cred.migration_error ? h("p", { class: "err" }, "Key migration problem: " + cred.migration_error + " (your keys still work)") : null),
    h("div", { class: "panel" }, h("h3", {}, "AI providers"), h("p", {}, "Add at least one provider to turn chat from offline mode into real AI answers. Billing is locked to free-only: a provider is used only if it is free by nature (Ollama, OpenRouter free models) or you tick the Free box after verifying it. Free options: OpenRouter, Groq, GitHub Models, Gemini, or Ollama on this PC. Free tiers may log prompts, so keep private data out of them. I cannot create accounts or keys for you. Keys are saved only in the ", h("code", {}, "data"), " folder on this computer (not in memory, not in the audit log, never shown again) and apply immediately - no restart.")),
    h("div", { class: "grid g2" }, ...cards)));
}

// ---------------------------------------------------------------- Personalization & memory care (Slice 23)
async function personalTab() {
  const p = await api("/profile"), rv = await api("/memory/review");
  const msg = h("p", { class: "muted" });
  const name = h("input", { value: p.display_name, placeholder: "Name JARVIS should call you", dir: "auto", "aria-label": "Preferred name", maxlength: 60 });
  const sel = (label, key, opts) => h("select", { "aria-label": label }, ...opts.map(([v, l]) => h("option", { value: v, selected: p[key] === v }, l)));
  const lang = sel("Reply language", "language", [["auto", "Same as I write"], ["ar", "Arabic"], ["en", "English"]]);
  const tone = sel("Tone", "tone", [["balanced", "Balanced"], ["formal", "Formal"], ["friendly", "Friendly"], ["concise", "Concise"]]);
  const len = sel("Answer length", "length", [["short", "Short"], ["normal", "Normal"], ["detailed", "Detailed"]]);
  const notes = h("textarea", { placeholder: "Anything about how you like to work (no passwords or keys)", dir: "auto", rows: 3, maxlength: 400, "aria-label": "Notes" }, p.notes);
  const save = async () => { try { await api("/profile", { method: "PUT", body: { display_name: name.value, language: lang.value, tone: tone.value, length: len.value, notes: notes.value } }); msg.className = "muted"; msg.textContent = "Saved."; } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  const act = (path, method) => async () => { await api(path, { method: method || "POST" }); boot(); };
  const item = (m, extra) => h("tr", {}, h("td", {}, "#" + m.id), h("td", { class: "wrap", dir: "auto" }, m.content), h("td", { class: "row" }, ...extra));
  const dupes = rv.duplicate_groups.map((g) => h("div", { class: "panel" }, h("table", {}, h("tbody", {}, ...g.map((m) => item(m, [h("button", { class: "sm ghost", onclick: act("/memory/" + m.id + "/archive") }, "Archive")]))))));
  const stale = rv.stale.map((m) => item(m, [h("button", { class: "sm", onclick: act("/memory/" + m.id + "/pin") }, "Keep (pin)"), h("button", { class: "sm ghost", onclick: act("/memory/" + m.id + "/archive") }, "Archive")]));
  const fq = h("input", { placeholder: "Topic to forget", dir: "auto", "aria-label": "Topic to forget" }), fout = h("div", {});
  const preview = async () => {
    try {
      const r = await api("/memory/forget", { method: "POST", body: { query: fq.value } });
      fout.replaceChildren(r.matches.length ? h("div", {}, h("p", {}, "Would be permanently deleted: " + r.matches.length), ...r.matches.map((m) => h("p", { dir: "auto", class: "muted" }, "#" + m.id + " " + m.content)),
        h("button", { class: "danger", onclick: async () => { if (confirm("Delete permanently?")) { await api("/memory/forget", { method: "POST", body: { query: fq.value, confirm: true } }); boot(); } } }, "Delete them")) : h("p", { class: "muted" }, "Nothing matches."));
    } catch (e) { fout.replaceChildren(h("p", { class: "err" }, e.message)); }
  };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, "How JARVIS should talk to you"), h("div", { class: "row" }, name, lang, tone, len), h("div", { style: "margin-top:10px" }, notes),
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: save }, "Save preferences"), h("button", { class: "ghost", onclick: async () => { await api("/profile", { method: "DELETE" }); boot(); } }, "Reset")), msg,
      h("p", { class: "muted" }, "Only what you set here is used; JARVIS does not guess things about you. These preferences shape style only and never override safety or approval rules. They are sent to your AI provider as part of each request, so keep them non-sensitive.")),
    h("div", { class: "panel" }, h("h3", {}, "Memory clean-up suggestions"),
      h("p", { class: "muted" }, "Nothing is changed automatically. Archived memories are kept but no longer used in answers."),
      dupes.length ? h("div", {}, h("h4", {}, "Similar memories"), ...dupes) : h("p", { class: "muted" }, "No similar memories found."),
      stale.length ? h("div", {}, h("h4", {}, "Not used for " + rv.stale_days + " days"), h("table", {}, h("tbody", {}, ...stale))) : h("p", { class: "muted" }, "No stale memories.")),
    h("div", { class: "panel" }, h("h3", {}, "Forget a topic"), h("div", { class: "row" }, h("div", { class: "grow" }, fq), h("button", { class: "ghost", onclick: preview }, "Preview")), fout)));
}
// ---------------------------------------------------------------- Calendar (Slice 22, local)
async function calendarTab() {
  const today = new Date(); const pad = (n) => String(n).padStart(2, "0");
  const dayStr = (d) => d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  const day = h("input", { type: "date", value: dayStr(today), "aria-label": "Day" });
  const brief = await api("/calendar/briefing?day=" + day.value);
  const title = h("input", { placeholder: "Event title", dir: "auto", "aria-label": "Event title" });
  const start = h("input", { type: "datetime-local", "aria-label": "Starts" });
  const end = h("input", { type: "datetime-local", "aria-label": "Ends" });
  const loc = h("input", { placeholder: "Location (optional)", dir: "auto", "aria-label": "Location" });
  const rec = h("select", { "aria-label": "Repeat" }, ...["none", "daily", "weekly", "monthly"].map((r) => h("option", { value: r }, r === "none" ? "Does not repeat" : "Repeats " + r)));
  const rm = h("select", { "aria-label": "Remind before" }, ...[[0, "No reminder"], [10, "Remind 10 min before"], [30, "Remind 30 min before"], [60, "Remind 1 hour before"]].map(([v, l]) => h("option", { value: v }, l)));
  const msg = h("p", { class: "muted" });
  const slots = h("p", { class: "muted" });
  const add = async () => {
    if (!title.value.trim() || !start.value) { msg.className = "err"; msg.textContent = "Enter a title and a start time."; return; }
    try { await api("/calendar/events", { method: "POST", body: { title: title.value.trim(), start: start.value, end: end.value || null, location: loc.value, recurrence: rec.value, reminder_min: Number(rm.value) } }); boot(); }
    catch (e) { msg.className = "err"; msg.textContent = e.message; }
  };
  const rows = brief.events.map((e) => h("tr", {}, h("td", {}, e.start.slice(11) + "-" + e.end.slice(11)), h("td", { class: "wrap", dir: "auto" }, e.title), h("td", { dir: "auto" }, e.location || ""), h("td", {}, e.recurrence === "none" ? "once" : e.recurrence),
    h("td", {}, h("button", { class: "sm danger", onclick: async () => { if (confirm("Delete this event?")) { await api("/calendar/events/" + e.id, { method: "DELETE" }); boot(); } } }, "Delete"))));
  const free = async () => { try { const r = await api("/calendar/free?minutes=30&day=" + day.value); slots.className = "muted"; slots.textContent = r.slots.length ? "Free (30 min+): " + r.slots.map((s) => s.start.slice(11) + "-" + s.end.slice(11)).join(" | ") : "No free slot of 30 minutes in working hours."; } catch (e) { slots.className = "err"; slots.textContent = e.message; } };
  const imp = h("input", { type: "file", accept: ".ics", "aria-label": "Import .ics" });
  imp.onchange = async () => { const f = imp.files[0]; if (!f) return; try { const r = await api("/calendar/import", { method: "POST", body: { text: await f.text() } }); msg.className = "muted"; msg.textContent = "Imported " + r.added + ", skipped " + r.skipped_duplicates + " duplicates."; setTimeout(boot, 1200); } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  day.onchange = () => { sub.Reminders = "Calendar"; api("/calendar/briefing?day=" + day.value).then(() => boot()); };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, "New event"),
      h("div", { class: "row" }, h("div", { class: "grow" }, title), start, end), h("div", { class: "row", style: "margin-top:10px" }, h("div", { class: "grow" }, loc), rec, rm),
      h("div", { class: "row", style: "margin-top:10px" }, h("button", { onclick: add }, "Add event")), msg,
      h("p", { class: "muted" }, "The calendar is stored only on this PC. Google/Outlook sync is not implemented; use .ics import/export. Events added by JARVIS tools or agents need your approval and show any conflict.")),
    h("div", { class: "panel" }, h("h3", {}, "Today's briefing"), h("div", { class: "row" }, day, h("button", { class: "ghost", onclick: free }, "Find free time")), slots,
      h("p", { dir: "auto" }, brief.summary.split("\n")[0]),
      rows.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["Time", "Event", "Place", "Repeat", ""].map((x) => h("th", {}, x)))), h("tbody", {}, ...rows)) : h("p", { class: "muted" }, "No events on this day."),
      brief.tasks_due.length ? h("div", {}, h("h4", {}, "Tasks due"), ...brief.tasks_due.map((t) => h("p", { dir: "auto" }, t.title + " (" + t.due + ")"))) : null),
    h("div", { class: "panel" }, h("h3", {}, "Import / export"), h("div", { class: "row" }, imp, h("a", { class: "btn ghost", href: "/api/calendar/export", download: "jarvis.ics" }, "Export .ics")))));
}
// ---------------------------------------------------------------- Reminders
async function reminders() {
  const list = await api("/reminders?all=true");
  const title = h("input", { placeholder: "Remind me to...", dir: "auto", "aria-label": "Reminder text" });
  const when = h("input", { type: "datetime-local", "aria-label": "Date and time" });
  const rec = h("select", { "aria-label": "Repeat" }, ...["none", "daily", "weekly", "monthly"].map((r) => h("option", { value: r }, r === "none" ? "Does not repeat" : "Repeats " + r)));
  const msg = h("p", { class: "muted" });
  const add = async (body) => { try { await api("/reminders", { method: "POST", body }); boot(); } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  const fmt = (ts) => new Date(ts * 1000).toLocaleString();
  const rows = list.map((r) => h("tr", {}, h("td", { class: "wrap", dir: "auto" }, r.title), h("td", {}, fmt(r.due_ts)), h("td", {}, r.recurrence === "none" ? "once" : r.recurrence),
    h("td", {}, badge(r.status === "pending" ? "operational" : r.status === "fired" ? "partial" : "not_implemented", r.status)),
    h("td", { class: "row" },
      r.status !== "done" ? h("button", { class: "sm", onclick: async () => { await api(`/reminders/${r.id}/snooze?minutes=10`, { method: "POST" }); boot(); } }, "Snooze 10m") : null,
      r.status !== "done" ? h("button", { class: "sm", onclick: async () => { await api(`/reminders/${r.id}/done`, { method: "POST" }); boot(); } }, "Done") : null,
      h("button", { class: "sm ghost", onclick: async () => { const t = prompt("New text", r.title); if (t && t.trim()) { await api(`/reminders/${r.id}`, { method: "PATCH", body: { title: t.trim() } }); boot(); } } }, "Edit"),
      h("button", { class: "sm danger", onclick: async () => { if (confirm("Delete this reminder?")) { await api(`/reminders/${r.id}`, { method: "DELETE" }); boot(); } } }, "Delete"))));
  const tmsg = h("p", { class: "muted" }), su = await api("/system/startup"), perm = window.Notification ? Notification.permission : "unsupported";
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, "New reminder"),
      h("div", { class: "row" }, h("div", { class: "grow" }, title), when, rec),
      h("div", { class: "row", style: "margin-top:10px" },
        h("button", { onclick: () => title.value.trim() && when.value ? add({ title: title.value.trim(), due: when.value, recurrence: rec.value }) : (msg.className = "err", msg.textContent = "Enter the text and pick a date and time.") }, "Set reminder"),
        ...[["in 10 min", 10], ["in 1 hour", 60], ["tomorrow", 1440]].map(([l, m]) => h("button", { class: "ghost", onclick: () => title.value.trim() ? add({ title: title.value.trim(), in_minutes: m, recurrence: "none" }) : (msg.className = "err", msg.textContent = "Type the reminder text first.") }, l))),
      msg, h("p", { class: "muted" }, "You can also say it in Talk: \"remind me in 10 minutes to stretch\" / \"ذكرني بعد 10 دقائق ب...\".")),
    h("div", { class: "panel" }, h("h3", {}, "Your reminders"), rows.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["What", "When", "Repeat", "Status", ""].map((x) => h("th", {}, x)))), h("tbody", {}, ...rows)) : h("p", { class: "muted" }, "No reminders yet.")),
    h("div", { class: "panel tip" }, h("h3", {}, "Make sure it can alert you"),
      h("p", {}, "Reminders only alert while JARVIS is running. If it was closed when one came due, you will see it marked MISSED the next time it starts."),
      h("div", { class: "row" },
        su.supported ? h("button", { onclick: async () => { await api("/system/startup?enable=" + !su.enabled, { method: "POST" }); boot(); } }, su.enabled ? "Stop starting with Windows" : "Start JARVIS with Windows") : h("span", { class: "muted" }, "Start-with-Windows is available in the Windows app only."),
        su.supported ? badge(su.enabled ? "operational" : "partial", su.enabled ? "starts at login" : "not registered") : null,
        h("button", { class: "ghost", onclick: async () => { tmsg.className = "muted"; tmsg.textContent = "Sending..."; try { const r = await api("/system/test-notification", { method: "POST" }); beep("approval"); tmsg.className = r.windows_toast === false ? "err" : "muted"; tmsg.textContent = "In-app: sent. Windows notification: " + (r.windows_toast === null ? "n/a (" + r.detail + ")" : (r.windows_toast ? "OK - " : "PROBLEM - ") + r.detail); } catch (e) { tmsg.className = "err"; tmsg.textContent = e.message; } } }, "Send test notification"),
        perm !== "granted" && perm !== "unsupported" ? h("button", { class: "ghost", onclick: async () => { await Notification.requestPermission(); boot(); } }, "Allow browser notifications") : null,
        h("span", { class: "muted" }, T("Browser notifications:") + " " + T(perm))), tmsg)));
}

// ---------------------------------------------------------------- Backups
async function backups() {
  const [list, xs] = await Promise.all([api("/backups"), api("/backups/external")]);
  const xlist = xs.configured && xs.reachable ? await api("/backups/external/list") : [];
  const msg = h("p", { class: "muted" });
  const fmt = (ts) => new Date(ts * 1000).toLocaleString();
  const act = (label, fn) => h("button", { class: "sm", onclick: async () => { msg.className = "muted"; msg.textContent = "Working..."; try { msg.textContent = await fn(); } catch (e) { msg.className = "err"; msg.textContent = e.message; } } }, label);
  const rows = list.map((b) => h("tr", {}, h("td", {}, fmt(b.created)), h("td", {}, b.label), h("td", {}, (b.size / 1024).toFixed(0) + " KB"), h("td", {}, String(b.memories ?? "-")),
    h("td", { class: "row" },
      act("Verify", async () => { const v = await api(`/backups/${b.name}/verify`, { method: "POST" }); return v.ok ? "OK: integrity and checksum match." : "DAMAGED: checksum ok=" + v.hash_ok + ", integrity ok=" + v.integrity_ok; }),
      h("button", { class: "sm danger", onclick: async () => {
        const p = prompt("This REPLACES all current data with this backup (a safety backup is made first).\nType exactly:  RESTORE " + b.name);
        if (p === null) return;
        try { const r = await api(`/backups/${b.name}/restore`, { method: "POST", body: { confirm: p } }); msg.className = "muted"; msg.textContent = "Restored. Safety backup: " + r.safety_backup; setTimeout(boot, 1200); }
        catch (e) { msg.className = "err"; msg.textContent = e.message; } } }, "Restore"))));
  const xpath = h("input", { placeholder: "D:\\JarvisBackups  or  \\\\nas\\share\\jarvis", value: xs.path || "" });
  const xkeep = h("input", { type: "number", min: "1", max: "365", value: String(xs.keep || 30) });
  const xrows = xlist.map((b) => h("tr", {}, h("td", {}, fmt(b.created)), h("td", {}, b.label), h("td", {}, (b.size / 1024).toFixed(0) + " KB"),
    h("td", { class: "row" },
      act("Verify", async () => { const v = await api(`/backups/external/${b.name}/verify`, { method: "POST" }); return v.ok ? "OK: external copy matches its checksum." : "DAMAGED external copy: hash ok=" + v.hash_ok + ", integrity ok=" + v.integrity_ok; }),
      h("button", { class: "sm danger", onclick: async () => {
        const p = prompt("This REPLACES all current data with this external backup (a safety backup is made first).\nType exactly:  RESTORE " + b.name);
        if (p === null) return;
        try { const r = await api(`/backups/external/${b.name}/restore`, { method: "POST", body: { confirm: p } }); msg.className = "muted"; msg.textContent = "Restored from external. Safety backup: " + r.safety_backup; setTimeout(boot, 1200); }
        catch (e) { msg.className = "err"; msg.textContent = e.message; } } }, "Restore"))));
  const last = xs.last ? (xs.last.status === "ok" ? "Last copy OK (" + fmt(xs.last.at) + ")" : "Last copy FAILED: " + (xs.last.error || "")) : "No copy made yet";
  const xpanel = h("div", { class: "panel" }, h("h3", {}, "External destination (drive / NAS / network share)"),
    xs.configured ? h("p", { class: xs.reachable ? "muted" : "err" }, (xs.reachable ? "Reachable. " : "NOT reachable (drive removed or NAS offline). ") + last + ". Only the database and its checksum are copied - never API keys.") : h("p", { class: "muted" }, "Not configured: backups exist only on this PC's disk. Enter a full folder path to also copy each backup there."),
    h("div", { class: "row" }, h("div", { class: "grow" }, xpath), h("label", {}, "keep auto copies:"), xkeep),
    h("div", { class: "row" },
      h("button", { onclick: async () => { try { await api("/backups/external", { method: "POST", body: { path: xpath.value, enabled: true, keep: Number(xkeep.value) || 30 } }); boot(); } catch (e) { msg.className = "err"; msg.textContent = e.message; } } }, "Save destination"),
      xs.configured ? act("Copy missing backups now", async () => { const r = await api("/backups/external/sync", { method: "POST" }); return `Copied ${r.pushed}, failed ${r.failed}.`; }) : null,
      xs.configured ? h("button", { class: "sm ghost", onclick: async () => { await api("/backups/external", { method: "DELETE" }); boot(); } }, "Remove destination") : null),
    xrows.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["Created", "Type", "Size", ""].map((x) => h("th", {}, x)))), h("tbody", {}, ...xrows)) : null);
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, "Backups"),
      h("p", {}, "JARVIS makes an automatic backup daily (keeps 14) and you can make one any time. Each backup is integrity-checked and checksummed. Config in backups never includes API keys."),
      h("div", { class: "row" }, h("button", { onclick: async () => { msg.textContent = "Creating..."; try { await api("/backups", { method: "POST" }); boot(); } catch (e) { msg.className = "err"; msg.textContent = e.message; } } }, "Back up now"),
        h("button", { class: "ghost", onclick: async () => { const d = await api("/memory/export"); const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" })), download: "jarvis-memory-export.json" }); document.body.append(a); a.click(); a.remove(); } }, "Export memory (JSON)")),
      msg, h("p", { class: "muted" }, "Local backups live in the data folder on this PC; set an external destination below for protection against disk loss.")),
    xpanel,
    h("div", { class: "panel" }, h("h3", {}, "Available backups"), rows.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["Created", "Type", "Size", "Memories", ""].map((x) => h("th", {}, x)))), h("tbody", {}, ...rows)) : h("p", { class: "muted" }, "No backups yet."))));
}

// ---------------------------------------------------------------- Memory
// ---------------------------------------------------------------- Computer control settings
// ---------------------------------------------------------------- Screen understanding (Slice 20)
async function visionTab() {
  const st = await api("/computer"), ts = (await api("/tools")).filter((t) => /^vision_/.test(t.name));
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, "L" + t.level + " " + t.name + " - " + t.description)));
  const win = h("input", { placeholder: T("window title, hwnd:N or pid:N") }), extra = h("input", { placeholder: T("text to find / expect (vision_find_text, vision_verify)") }), out = h("pre", {});
  const run = async () => {
    const t = sel.value, args = {}; if (t !== "vision_status") args.window = win.value;
    if (t === "vision_find_text") args.text = extra.value; if (t === "vision_verify") args.expect = extra.value;
    out.textContent = "...";
    try { const r = await api("/tools/execute", { method: "POST", body: { tool: t, args } }); out.textContent = r.status === "pending_approval" ? T("Waiting for your approval (nothing has run yet).") : JSON.stringify(r, null, 2); if (r.status === "pending_approval") beep("approval"); }
    catch (e) { out.textContent = e.message; }
  };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel " + (st.enabled ? "pending" : "tip") }, h("h3", {}, T("Screen understanding")),
      h("p", {}, st.enabled ? T("Computer control is ON. Every desktop action needs your approval and is checked afterwards.") : T("Computer control is OFF. Turn it on in Settings > Computer control first.")),
      h("p", { class: "muted" }, T("JARVIS looks only when you ask, at one window at a time (never continuously, never your whole screen), reads structure and text, and refuses sign-in, payment and password-manager windows. Everything it reads is treated as untrusted data."))),
    h("div", { class: "panel" }, h("h3", {}, T("Run a screen action")), sel, h("div", { style: "height:8px" }), win, h("div", { style: "height:8px" }), extra, h("div", { style: "height:8px" }), h("button", { onclick: run }, T("Request")), out)));
}
// ---------------------------------------------------------------- Browser (Slice 19)
async function browserTab() {
  const st = await api("/computer"), ts = (await api("/tools")).filter((t) => /^browser_/.test(t.name));
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, "L" + t.level + " " + t.name + " - " + t.description)));
  const a1 = h("input", { placeholder: T("https://... / selector or text:Label"), dir: "ltr" }), a2 = h("input", { placeholder: T("text to type (for browser_type)") }), out = h("pre", {});
  const run = async () => {
    const t = sel.value, args = {};
    if (t === "browser_open") args.url = a1.value; else if (t === "browser_click") args.selector = a1.value; else if (t === "browser_type") { args.selector = a1.value; args.text = a2.value; }
    out.textContent = "...";
    try { const r = await api("/tools/execute", { method: "POST", body: { tool: t, args } }); out.textContent = r.status === "pending_approval" ? T("Waiting for your approval (nothing has run yet).") : JSON.stringify(r, null, 2); if (r.status === "pending_approval") beep("approval"); }
    catch (e) { out.textContent = e.message; }
  };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel " + (st.enabled ? "pending" : "tip") }, h("h3", {}, T("Browser")),
      h("p", {}, st.enabled ? T("Computer control is ON. Every desktop action needs your approval and is checked afterwards.") : T("Computer control is OFF. Turn it on in Settings > Computer control first.")),
      h("p", { class: "muted" }, T("JARVIS uses its own browser window with an empty profile: it cannot see your sign-ins, cookies or saved passwords. Local/private addresses are blocked, downloads are denied, page text is untrusted, and JARVIS never types into password, code or card fields or on sign-in and payment pages."))),
    h("div", { class: "panel" }, h("h3", {}, T("Run a browser action")), sel, h("div", { style: "height:8px" }), a1, h("div", { style: "height:8px" }), a2, h("div", { style: "height:8px" }), h("button", { onclick: run }, T("Request")), out)));
}
// ---------------------------------------------------------------- Email (Slice 18)
async function emailTab() {
  const st = await api("/email"), ts = (await api("/tools")).filter((t) => /^email_/.test(t.name)), msg = h("p", { class: "muted" });
  const cid = h("input", { placeholder: "Client ID", dir: "ltr" }), csec = h("input", { type: "password", placeholder: st.provider === "outlook" ? "Client secret (optional)" : "Client secret", dir: "ltr" });
  const prov = h("select", { "aria-label": "Mail provider", onchange: async () => { await api("/email/provider", { method: "PUT", body: { provider: prov.value } }); emailTab(); } }, ...st.providers.map((p) => h("option", { value: p, selected: p === st.provider }, p === "gmail" ? "Gmail" : "Outlook / Microsoft 365")));
  const saveClient = async () => { try { await api("/email/client", { method: "PUT", body: { client_id: cid.value.trim(), client_secret: csec.value.trim() } }); cid.value = ""; csec.value = ""; emailTab(); } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  const connect = async () => { try { const r = await api("/email/connect", { method: "POST" }); msg.className = "muted"; msg.textContent = T("Redirect URI to register in the provider console: ") + r.redirect_uri; window.open(r.auth_url, "_blank", "noopener"); } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, "L" + t.level + " " + t.name + " - " + t.description)));
  const f = { to: h("input", { placeholder: T("to (comma separated)"), dir: "ltr" }), subject: h("input", { placeholder: T("subject / query / id") }), body: h("textarea", { rows: "4", placeholder: T("body / note") }) }, out = h("pre", {});
  const run = async () => {
    const t = sel.value, args = {};
    if (t === "email_list") { if (f.subject.value) args.query = f.subject.value; }
    else if (t === "email_read" || t === "email_trash") args.id = f.subject.value;
    else if (t === "email_forward") { args.id = f.subject.value; args.to = f.to.value; if (f.body.value) args.note = f.body.value; }
    else if (t !== "email_status") { args.to = f.to.value; args.subject = f.subject.value; args.body = f.body.value; }
    out.textContent = "...";
    try { const r = await api("/tools/execute", { method: "POST", body: { tool: t, args } }); out.textContent = r.status === "pending_approval" ? T("Waiting for your approval (nothing has run yet).") : JSON.stringify(r, null, 2); if (r.status === "pending_approval") beep("approval"); }
    catch (e) { out.textContent = e.message; }
  };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel " + (st.connected ? "pending" : "tip") }, h("h3", {}, T("Email")), h("div", { class: "row" }, prov),
      h("p", {}, st.connected ? T("Mailbox is connected.") : st.client_configured ? T("Client saved. Press Connect and sign in in the new tab.") : st.provider === "outlook" ? T("Not connected. Register an app in Microsoft Entra (public client, redirect URI below, delegated permissions Mail.ReadWrite and Mail.Send) and enter its Application (client) ID. The secret is optional. Saved encrypted and never shown again.") : T("Not connected. Create a Google Cloud OAuth client (type: Desktop app), enable the Gmail API, and enter its Client ID and secret below. They are saved encrypted and never shown again.")),
      h("p", { class: "muted" }, T("Reading and drafts need approval. Sending, forwarding and trashing always need strict approval. Email text is treated as untrusted data and can never trigger an action. Not verified against a real account until you connect one.")),
      h("div", { class: "row" }, h("div", { class: "grow" }, cid), h("div", { class: "grow" }, csec), h("button", { onclick: saveClient }, T("Save"))),
      h("div", { class: "row" }, h("button", { class: "primary", onclick: connect }, T("Connect")), st.connected ? h("button", { class: "danger", onclick: async () => { await api("/email/disconnect", { method: "POST" }); emailTab(); } }, T("Disconnect")) : null), msg),
    h("div", { class: "panel" }, h("h3", {}, T("Run an email action")), sel, h("div", { style: "height:8px" }), f.to, h("div", { style: "height:8px" }), f.subject, h("div", { style: "height:8px" }), f.body,
      h("div", { style: "height:8px" }), h("button", { onclick: run }, T("Request")), out)));
}
// ---------------------------------------------------------------- Windows & PowerShell (Slice 17)
async function winopsTab() {
  const st = await api("/computer"), ts = (await api("/tools")).filter((t) => /^(win_|ps_)/.test(t.name));
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, "L" + t.level + " " + t.name + " - " + t.description)));
  const a1 = h("input", { placeholder: T("service name / pid / log / filter") }), a2 = h("input", { placeholder: T("action (start|stop|restart) / count") }), script = h("textarea", { rows: "5", dir: "ltr", placeholder: "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5" }), out = h("pre", {});
  const run = async () => {
    const t = sel.value, args = {};
    if (/^ps_/.test(t)) args.script = script.value;
    else if (t === "win_service_control") { args.name = a1.value; args.action = a2.value; }
    else if (t === "win_process_stop") args.pid = parseInt(a1.value, 10);
    else if (t === "win_services") args.filter = a1.value;
    else if (t === "win_events") { if (a1.value) args.log = a1.value; if (a2.value) args.count = parseInt(a2.value, 10); }
    else if (t === "win_processes") { if (a1.value) args.limit = parseInt(a1.value, 10); }
    out.textContent = "...";
    try { const r = await api("/tools/execute", { method: "POST", body: { tool: t, args } }); out.textContent = r.status === "pending_approval" ? T("Waiting for your approval (nothing has run yet).") : JSON.stringify(r, null, 2); if (r.status === "pending_approval") beep("approval"); }
    catch (e) { out.textContent = e.message; }
  };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel " + (st.enabled ? "pending" : "tip") }, h("h3", {}, T("Windows & PowerShell")),
      h("p", {}, st.enabled ? T("Computer control is ON. Every desktop action needs your approval and is checked afterwards.") : T("Computer control is OFF. Turn it on in Settings > Computer control first.")),
      h("p", { class: "muted" }, T("Scripts run non-elevated in constrained mode with a 30 second limit. Downloads, encoded commands, persistence, security-tool changes and secret access are refused and cannot be approved. Use ps_explain to see how a script would be classified without running it."))),
    h("div", { class: "panel" }, h("h3", {}, T("Run a Windows operation")), sel, h("div", { style: "height:8px" }), a1, h("div", { style: "height:8px" }), a2, h("div", { style: "height:8px" }), script,
      h("div", { style: "height:8px" }), h("button", { onclick: run }, T("Request")), out)));
}
// ---------------------------------------------------------------- Files (Slice 16)
async function filesTab() {
  const ts = (await api("/tools")).filter((t) => /^fs_/.test(t.name));
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, "L" + t.level + " " + t.name + " - " + t.description)));
  const p1 = h("input", { placeholder: T("path (inside the allowed folder)") }), p2 = h("input", { placeholder: T("second value: destination / name / text / by (type|month) / undo id") }), out = h("pre", {});
  const MAP = { fs_search: ["path", "name"], fs_copy: ["src", "dst"], fs_move: ["src", "dst"], fs_zip: ["src", "dst"], fs_unzip: ["src", "dst"], fs_restore: ["name", "dst"], fs_undo: ["id"], fs_organize_plan: ["path", "by"], fs_organize_apply: ["path", "by"] };
  const run = async () => {
    const m = MAP[sel.value] || ["path"], args = {}; args[m[0]] = p1.value; if (m[1] && p2.value) args[m[1]] = p2.value;
    out.textContent = "...";
    try { const r = await api("/tools/execute", { method: "POST", body: { tool: sel.value, args } }); out.textContent = r.status === "pending_approval" ? T("Waiting for your approval (nothing has run yet).") : JSON.stringify(r, null, 2); if (r.status === "pending_approval") beep("approval"); }
    catch (e) { out.textContent = e.message; }
  };
  $("#view").replaceChildren(h("div", { class: "panel" }, h("h3", {}, T("Files")),
    h("p", { class: "muted" }, T("Inside the allowed folder only. Nothing is overwritten; deleting moves to the trash; organizing shows a plan first and can be undone.")),
    sel, h("div", { style: "height:8px" }), p1, h("div", { style: "height:8px" }), p2, h("div", { style: "height:8px" }), h("button", { onclick: run }, T("Request")), out));
}
// ---------------------------------------------------------------- Desktop control (Slice 15)
const DESK_STEPS = ["Understanding", "Planning", "Approval", "Execution", "Verification", "Completion"];
function deskTimeline(r) {
  // reached = how far the request really got; "Completion" is shown only when the tool itself reported verification
  const pend = r && r.status === "pending_approval", err = !r || r.error || r.status === "error" || r.status === "failed";
  const res = r && r.result && typeof r.result === "object" ? r.result : null;
  const verified = !!(res && (res.verified === true || res.closed === true || res.elements || res.text !== undefined || res.active !== undefined || res.typed_chars || res.sent || res.activated_via));
  const reached = pend ? 3 : err ? 3 : verified ? 6 : 4;
  return h("div", { class: "row" }, ...DESK_STEPS.map((x, i) => h("span", { class: "pill " + (i < reached ? "ok" : ""), style: i === reached - 1 && (pend || err) ? "outline:1px solid currentColor" : "" }, (i < reached ? "✓ " : "") + T(x))));
}
async function desktopTab() {
  const st = await api("/computer"), ts = (await api("/tools")).filter((t) => /^(desktop_|ui_|window_text)/.test(t.name));
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, t.name + " - " + t.description)));
  const win = h("input", { placeholder: T("window title, hwnd:N or pid:N") }), extra = h("input", { placeholder: T("text / keys (ctrl+s) / control name / state / clicks") }), out = h("pre", {}), tl = h("div", {});
  const ARG = { desktop_type: "text", desktop_hotkey: "keys", ui_invoke: "name", ui_find: "name", desktop_window_state: "state", desktop_scroll: "clicks" };
  const run = async () => {
    const t = sel.value, args = {}; if (!/^desktop_(windows|active)$/.test(t)) args.window = win.value;
    if (ARG[t]) args[ARG[t]] = ARG[t] === "clicks" ? parseInt(extra.value, 10) : extra.value;
    tl.replaceChildren(deskTimeline({ status: "pending_approval" })); out.textContent = "";
    try { const r = await api("/tools/execute", { method: "POST", body: { tool: t, args } }); tl.replaceChildren(deskTimeline(r)); out.textContent = JSON.stringify(r, null, 2); if (r.status === "pending_approval") { out.textContent = T("Waiting for your approval (nothing has run yet)."); } }
    catch (e) { tl.replaceChildren(deskTimeline({ error: e.message })); out.textContent = e.message; }
  };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel " + (st.enabled ? "pending" : "tip") }, h("h3", {}, T("Desktop control")),
      h("p", {}, st.enabled ? T("Computer control is ON. Every desktop action needs your approval and is checked afterwards.") : T("Computer control is OFF. Turn it on in Settings > Computer control first.")),
      !st.windows ? h("p", { class: "err" }, T("This host is not Windows: Windows-only actions are unavailable.")) : null,
      h("p", { class: "muted" }, T("Never allowed: typing into password/payment/security windows, typing secrets, Windows+R and security shortcuts. Closing a window never force-kills it."))),
    h("div", { class: "panel" }, h("h3", {}, T("Run a desktop action")), sel, h("div", { style: "height:8px" }), win, h("div", { style: "height:8px" }), extra, h("div", { style: "height:8px" }),
      h("button", { onclick: run }, T("Request")), h("div", { style: "height:8px" }), tl, out)));
}

async function briefingTab() {
  const st = await api("/briefing"), c = st.config, msg = h("p", { class: "muted" });
  const en = h("input", { type: "checkbox" }), push = h("input", { type: "checkbox" });
  en.checked = c.enabled; push.checked = c.push;
  const mo = h("input", { type: "time", value: c.morning }), ev = h("input", { type: "time", value: c.evening });
  const out = h("pre", { class: "brief" });
  const save = async () => {
    try { await api("/briefing/config", { method: "PUT", body: { enabled: en.checked, push: push.checked, morning: mo.value, evening: ev.value } }); msg.className = "muted"; msg.textContent = T("Saved."); }
    catch (e) { msg.className = "err"; msg.textContent = e.message; }
  };
  const run = async (kind) => { try { const r = await api("/briefing/run", { method: "POST", body: { kind, push: false } }); out.textContent = r.text; } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel tip" }, h("h3", {}, T("Daily briefing")),
      h("p", { class: "muted" }, T("JARVIS prepares a short summary of your day (calendar, reminders, tasks, approvals, alerts) and tells you in-app and on WhatsApp if you enabled it. It never reads your email and never sends anything on its own.")),
      h("label", { class: "row" }, en, T("Send a morning and an evening brief")),
      h("div", { class: "row" }, h("label", {}, T("Morning"), mo), h("label", {}, T("Evening"), ev)),
      h("label", { class: "row" }, push, T("Also push heads-ups (event in 30 minutes, approval waiting 15 minutes) and briefs to WhatsApp/n8n")),
      h("div", { class: "row" }, h("button", { onclick: save }, T("Save")), h("button", { class: "ghost", onclick: () => run("now") }, T("Brief me now"))), msg, out),
    h("div", { class: "panel" }, h("h3", {}, T("Recent briefs")),
      st.latest.length ? h("div", {}, ...st.latest.map((b) => h("details", {}, h("summary", {}, `${b.day} - ${b.kind}`), h("pre", { class: "brief" }, b.text)))) : h("p", { class: "muted" }, T("None.")))));
}

async function foldersTab() {
  const st = await api("/settings/folders"), msg = h("p", { class: "muted" });
  const fail = (e) => { msg.className = "err"; msg.textContent = e.message; };
  const allow = async (path) => {
    const p = prompt(T("JARVIS tools will be able to create, copy and move files inside this folder (each action still needs your approval; deleting always asks strictly).\nType exactly:  ALLOW FOLDER"));
    if (p === null) return;
    try { await api("/settings/folders", { method: "POST", body: { path, confirm: p } }); foldersTab(); } catch (e) { fail(e); }
  };
  const path = h("input", { placeholder: "C:\\Users\\you\\Desktop", dir: "ltr" });
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel tip" }, h("h3", {}, T("Allowed folders")),
      h("p", { class: "muted" }, T("By default JARVIS can only work inside its own workspace folder. To let it create files and folders on your Desktop or in Documents, allow that folder here.")),
      h("div", { class: "row" }, ...st.suggestions.map((x) => h("button", { onclick: () => allow(x.path) }, x.name))),
      h("div", { class: "row" }, h("div", { class: "grow" }, path), h("button", { onclick: () => allow(path.value.trim()) }, T("Allow this folder"))), msg),
    h("div", { class: "panel" }, h("h3", {}, T("Workspace (always allowed)")), h("p", { dir: "ltr" }, st.base.join("  ;  "))),
    h("div", { class: "panel" }, h("h3", {}, T("Folders you allowed")),
      st.extra.length ? h("div", {}, ...st.extra.map((x) => h("div", { class: "row" }, h("span", { class: "grow", dir: "ltr" }, x), h("button", { class: "sm ghost", onclick: async () => { await api("/settings/folders/remove", { method: "POST", body: { path: x } }); foldersTab(); } }, T("Revoke"))))) : h("p", { class: "muted" }, T("None.")))));
}

async function computerTab() {
  const st = await api("/computer"), msg = h("p", { class: "muted" });
  const fail = (e) => { msg.className = "err"; msg.textContent = e.message; };
  const toggle = async () => {
    try {
      if (st.enabled) await api("/computer", { method: "POST", body: { enabled: false } });
      else { const p = prompt(T("Computer control lets JARVIS open apps and URLs, read the clipboard and take screenshots - each action still needs your approval.\nType exactly:  ENABLE COMPUTER CONTROL")); if (p === null) return; await api("/computer", { method: "POST", body: { enabled: true, confirm: p } }); }
      computerTab();
    } catch (e) { fail(e); }
  };
  const nm = h("input", { placeholder: T("name, e.g. vscode") }), path = h("input", { placeholder: "C:\\Program Files\\...\\app.exe", dir: "ltr" });
  const addApp = async () => { try { await api("/computer/apps", { method: "POST", body: { name: nm.value.trim().toLowerCase(), path: path.value.trim(), confirm: "ADD APP " + nm.value.trim().toLowerCase() } }); computerTab(); } catch (e) { fail(e); } };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel " + (st.enabled ? "pending" : "tip") }, h("h3", {}, T("Computer control")),
      h("p", {}, st.enabled ? T("ON - every action is shown in Approvals and waits for your approval.") : T("OFF (default). JARVIS cannot touch your apps, clipboard or screen.")),
      !st.windows ? h("p", { class: "err" }, T("This host is not Windows: Windows-only actions are unavailable.")) : null,
      h("button", { class: st.enabled ? "danger" : "primary", onclick: toggle }, st.enabled ? T("Turn off") : T("Turn on...")), msg),
    h("div", { class: "panel" }, h("h3", {}, T("Allowed apps")), h("p", { class: "muted" }, T("Only these can be launched. Programs inside the sandbox or JARVIS data folder can never be added.")),
      h("div", { class: "row" }, ...st.apps.map((x) => h("span", { class: "pill" }, x, h("button", { class: "sm ghost", "aria-label": "remove", onclick: async () => { await api("/computer/apps/" + x, { method: "DELETE" }); computerTab(); } }, "×")))),
      h("div", { class: "row" }, h("div", { class: "grow" }, nm), h("div", { class: "grow" }, path), h("button", { onclick: addApp }, T("Add")))),
    h("div", { class: "panel" }, h("h3", {}, T("Running apps JARVIS launched")), st.launched.length ? h("p", {}, st.launched.map((x) => x.app + " (pid " + x.pid + ")").join(", ")) : h("p", { class: "muted" }, T("None."))),
    h("div", { class: "panel" }, h("h3", {}, T("Deliberately not implemented")), h("p", { class: "muted" }, st.not_implemented_by_design.join(" - ")))));
}

// ---------------------------------------------------------------- Integrations (n8n + WhatsApp Business)
async function integrationsTab() {
  const st = await api("/integrations"), msg = h("p", { class: "muted" });
  const fail = (e) => { msg.className = "err"; msg.textContent = e.message; };
  const ok = (t) => { msg.className = "muted"; msg.textContent = t; };
  const stBadge = (x) => badge(x === "connected" ? "live" : x === "configured_untested" ? "planned" : "offline", T(x === "connected" ? "Connected" : x === "configured_untested" ? "Configured, not yet proven" : "Not configured"));
  const secretBox = (name, label) => {
    const inp = h("input", { type: "password", autocomplete: "off", placeholder: T("paste here - stored encrypted, never shown again"), "aria-label": label });
    return h("div", { class: "row" }, h("span", { class: "grow" }, label), h("div", { class: "grow" }, inp),
      h("button", { class: "sm", onclick: async () => { try { await api("/integrations/secrets/" + name, { method: "PUT", body: { value: inp.value.trim() } }); inp.value = ""; integrationsTab(); } catch (e) { fail(e); } } }, T("Save")));
  };
  const n8 = st.n8n, wa = st.whatsapp;
  const url = h("input", { value: n8.out_url || "", placeholder: "http://localhost:5678/webhook/jarvis", dir: "ltr" });
  const evs = ["alert", "recovery", "reminder", "approval_pending", "test"].map((e) => { const c = h("input", { type: "checkbox" }); c.checked = (n8.events || []).includes(e); return [e, c]; });
  const en8 = h("input", { type: "checkbox" }); en8.checked = !!n8.enabled;
  const saveN8 = async () => { try { await api("/integrations/n8n", { method: "PUT", body: { out_url: url.value.trim(), enabled: en8.checked, events: evs.filter(([, c]) => c.checked).map(([e]) => e) } }); integrationsTab(); } catch (e) { fail(e); } };
  const gen = async () => { try { const r = await api("/integrations/n8n/generate-secret", { method: "POST" }); alert(T("Copy this secret into n8n NOW - it is shown only once:") + "\n\n" + r.secret); integrationsTab(); } catch (e) { fail(e); } };
  const pid = h("input", { value: wa.phone_number_id || "", placeholder: "109876543210", dir: "ltr" });
  const nums = h("input", { placeholder: "+963912345678", dir: "ltr" });
  const enw = h("input", { type: "checkbox" }); enw.checked = !!wa.enabled;
  const fwd = h("input", { type: "checkbox" }); fwd.checked = !!wa.forward_alerts;
  const saveWa = async () => { try { await api("/integrations/whatsapp", { method: "PUT", body: { phone_number_id: pid.value.trim(), owner_numbers: nums.value.split(/[,\s]+/).filter(Boolean), enabled: enw.checked, forward_alerts: fwd.checked } }); integrationsTab(); } catch (e) { fail(e); } };
  const test = (path) => async () => { try { const r = await api(path, { method: "POST" }); ok(r.ok ? T("Test succeeded.") : T("Test failed: ") + (r.detail || "")); integrationsTab(); } catch (e) { fail(e); } };
  const log = await api("/integrations/log");
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel tip" }, h("p", {}, T(st.note)), h("p", { class: "muted" }, T(st.billing))),
    h("div", { class: "panel" }, h("h3", {}, "n8n ", stBadge(n8.state)),
      h("p", { class: "muted" }, T("JARVIS signs every message (HMAC-SHA256). n8n can only notify, remember, add tasks or chat - never approve or run tools.")),
      h("p", {}, "POST → ", h("code", { dir: "ltr" }, st.public_urls.n8n_inbound)),
      h("div", { class: "row" }, h("button", { onclick: gen }, n8.secret_set ? T("Regenerate secret") : T("Generate secret"))),
      h("label", { class: "row" }, h("span", { class: "grow" }, T("n8n webhook URL (outbound)")), h("div", { class: "grow" }, url)),
      h("div", { class: "row" }, ...evs.map(([e, c]) => h("label", { class: "row" }, c, e))),
      h("label", { class: "row" }, en8, T("Enabled")), h("div", { class: "row" }, h("button", { onclick: saveN8 }, T("Save")), h("button", { class: "ghost", onclick: test("/integrations/n8n/test") }, T("Send test")))),
    h("div", { class: "panel" }, h("h3", {}, "WhatsApp Business (Meta Cloud API) ", stBadge(wa.state)),
      h("p", { class: "muted" }, T("Approvals are never possible over WhatsApp - they stay in the dashboard.")),
      h("p", {}, "Webhook → ", h("code", { dir: "ltr" }, st.public_urls.whatsapp_webhook)),
      secretBox("wa_token", T("Access token")), secretBox("wa_app_secret", T("App secret")), secretBox("wa_verify_token", T("Verify token (you choose it)")),
      wa.missing_secrets.length ? h("p", { class: "err" }, T("Missing: ") + wa.missing_secrets.join(", ")) : null,
      h("label", { class: "row" }, h("span", { class: "grow" }, "Phone number ID"), h("div", { class: "grow" }, pid)),
      h("label", { class: "row" }, h("span", { class: "grow" }, T("Your number(s), comma-separated") + (wa.owner_numbers.length ? " (" + wa.owner_numbers.join(", ") + ")" : "")), h("div", { class: "grow" }, nums)),
      h("label", { class: "row" }, enw, T("Enabled")), h("label", { class: "row" }, fwd, T("Forward alerts to WhatsApp (only inside the free 24 h window)")),
      h("div", { class: "row" }, h("button", { onclick: saveWa }, T("Save")), h("button", { class: "ghost", onclick: test("/integrations/whatsapp/test") }, T("Send test")))),
    h("div", { class: "panel" }, h("h3", {}, T("Integration log")), log.length ? h("table", {}, h("tbody", {}, ...log.slice(0, 30).map((l) => h("tr", {}, h("td", {}, l.channel + " " + l.direction), h("td", {}, l.event), h("td", {}, l.ok ? "ok" : "fail"), h("td", { class: "wrap" }, l.detail))))) : h("p", { class: "muted" }, T("None."))),
    msg));
}

// ---------------------------------------------------------------- IT monitoring
async function monitoring() {
  const o = await api("/monitor"), msg = h("p", { class: "muted" });
  const fail = (e) => { msg.className = "err"; msg.textContent = e.message; };
  const pct = (v) => (v == null ? "-" : v.toFixed(0) + "%");
  const hl = o.host_latest || {};
  const bar = (label, v, bad) => h("div", {}, h("div", { class: "row" }, h("span", { class: "grow" }, label), h("b", {}, pct(v))), h("div", { class: "bar" }, h("i", { style: "width:" + Math.max(0, Math.min(100, v || 0)) + "%" + (bad ? ";background:var(--bad)" : "") })));
  const th = o.thresholds, thIn = {};
  const thRow = (k, label) => { thIn[k] = h("input", { type: "number", value: String(th[k]), "aria-label": label }); return h("label", { class: "row" }, h("span", { class: "grow" }, label), h("div", { class: "slim" }, thIn[k])); };
  const saveTh = async () => { try { const b = {}; for (const k in thIn) b[k] = Number(thIn[k].value); await api("/monitor/thresholds", { method: "PUT", body: b }); msg.className = "muted"; msg.textContent = T("Saved."); } catch (e) { fail(e); } };
  const f = { name: h("input", { placeholder: T("Name, e.g. NAS") }), kind: h("select", {}, h("option", { value: "tcp" }, "TCP port"), h("option", { value: "http" }, "HTTP(S)")), target: h("input", { placeholder: "192.168.1.10  /  https://example.com", dir: "ltr" }), port: h("input", { type: "number", placeholder: "port (TCP)", min: "1", max: "65535" }), every: h("input", { type: "number", value: "60", min: "30", "aria-label": "seconds" }) };
  const add = async () => { try { await api("/monitor/checks", { method: "POST", body: { name: f.name.value, kind: f.kind.value, target: f.target.value, port: f.kind.value === "tcp" ? Number(f.port.value) || null : null, interval_s: Number(f.every.value) || 60 } }); monitoring(); } catch (e) { fail(e); } };
  const rows = o.checks.map((c) => h("tr", {}, h("td", {}, badge(c.state === "up" ? "live" : c.state === "down" ? "offline" : "planned", c.state)), h("td", {}, c.name), h("td", { class: "wrap", dir: "ltr" }, c.target + (c.port ? ":" + c.port : "")),
    h("td", {}, c.last ? (c.last.latency_ms != null ? c.last.latency_ms + " ms" : c.last.detail) : "-"), h("td", {}, c.uptime_pct_recent == null ? "-" : c.uptime_pct_recent + "%"),
    h("td", { class: "row" }, h("button", { class: "sm", onclick: async () => { await api(`/monitor/checks/${c.id}/run`, { method: "POST" }); monitoring(); } }, T("Check now")),
      h("button", { class: "sm danger", onclick: async () => { if (confirm(T("Delete") + " " + c.name + "?")) { await api("/monitor/checks/" + c.id, { method: "DELETE" }); monitoring(); } } }, T("Delete")))));
  $("#view").replaceChildren(h("div", { class: "grid" },
    o.active_alerts.length ? h("div", { class: "panel pending" }, h("h3", {}, T("Active alerts")), ...o.active_alerts.map((a) => { const c = a.key.startsWith("check:") ? o.checks.find((x) => "check:" + x.id === a.key) : null; return h("p", {}, (c ? c.name : a.key) + " - " + a.detail); })) : h("div", { class: "panel tip" }, h("p", {}, T("No active alerts."))),
    h("div", { class: "grid g2" },
      h("div", { class: "panel" }, h("h3", {}, T("This PC")), bar("CPU", hl.cpu_pct, hl.cpu_pct > th.cpu_pct_max), bar(T("Memory"), hl.mem_pct, hl.mem_pct > th.mem_used_pct_max), bar(T("Disk used"), hl.disk_free_pct == null ? null : 100 - hl.disk_free_pct, hl.disk_free_pct < th.disk_free_pct_min),
        h("p", { class: "muted" }, o.running ? T("Monitor running.") : T("Monitor not running."))),
      h("div", { class: "panel" }, h("h3", {}, T("Alert thresholds")), thRow("disk_free_pct_min", T("Alert when free disk below (%)")), thRow("mem_used_pct_max", T("Alert when memory above (%)")), thRow("cpu_pct_max", T("Alert when CPU above (%)")), thRow("cpu_samples", T("CPU samples averaged")), thRow("fail_threshold", T("Failures before DOWN")),
        h("button", { onclick: saveTh }, T("Save")))),
    h("div", { class: "panel" }, h("h3", {}, T("Availability checks")), rows.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["State", "Name", "Target", "Last", "Uptime", ""].map((x) => h("th", {}, x && T(x))))), h("tbody", {}, ...rows)) : h("p", { class: "muted" }, T("No checks yet.")),
      h("div", { class: "row" }, f.name, f.kind, h("div", { class: "grow" }, f.target), f.port, h("label", { class: "row" }, T("every (s)"), f.every), h("button", { onclick: add }, T("Add check"))), msg,
      h("p", { class: "muted" }, o.scope))));
}

// ---------------------------------------------------------------- Agents
// Workflow = a goal split into steps by the central orchestrator; completed only after the independent Verifier confirms.
function wfPanel(wfs, cat) {
  const goal = h("textarea", { placeholder: T("Goal for a multi-step workflow (needs an AI provider to plan it)..."), dir: "auto" }), out = h("div"), msg = h("p", { class: "muted" });
  const STAGE = { done: "✓", active: "…", waiting: "⏸", pending: "·", failed: "✗", rejected: "✗", not_possible: "?" };
  const show = (w) => out.replaceChildren(h("div", { class: "panel " + (w.status === "completed" ? "" : "pending") },
    h("div", { class: "row" }, ...w.timeline.map((x) => h("span", { class: "pill " + (x.state === "done" ? "ok" : "") }, (STAGE[x.state] || "") + " " + T(x.stage)))),
    h("div", { class: "bmeta" }, w.status + (w.verified ? " - " + T("verified") : "")),
    h("div", { class: "btext", dir: "auto" }, w.result || (w.status === "waiting_approval" ? T("Waiting for your approval (nothing has run yet).") : "")),
    ...w.steps.map((x) => h("div", { class: "bmeta" }, x.agent + ": " + x.status + " - " + (x.result || "").slice(0, 160))),
    w.status === "waiting_approval" ? h("div", { class: "row" }, h("button", { class: "sm", onclick: () => go("Approvals") }, T("Review")), h("button", { class: "sm", onclick: async () => show(await api(`/workflows/${w.id}/resume`, { method: "POST" })) }, T("Continue")),
      h("button", { class: "sm ghost", onclick: async () => show(await api(`/workflows/${w.id}/cancel`, { method: "POST" })) }, T("Cancel"))) : null));
  const start = async () => { if (!goal.value.trim()) return; msg.textContent = T("Working..."); try { show(await api("/workflows", { method: "POST", body: { goal: goal.value } })); msg.textContent = ""; } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  return h("div", { class: "panel tip" }, h("h3", {}, T("Workflows")), goal, h("div", { class: "row" }, h("button", { onclick: start }, T("Plan and run"))), msg, out,
    h("p", { class: "muted" }, T("The orchestrator is the only thing that starts agents. Every action still waits for your approval. A workflow is shown as completed only after an independent Verifier confirms the result.")),
    wfs.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["When", "Status", "Goal"].map((x) => h("th", {}, T(x))))), h("tbody", {}, ...wfs.slice(0, 8).map((w) => h("tr", { onclick: async () => show(await api("/workflows/" + w.id)) }, h("td", {}, fmtTs(w.ts)), h("td", {}, w.status), h("td", { class: "wrap" }, w.goal))))) : null);
}

async function agentsTab() {
  const [cat, runs, wfs] = await Promise.all([api("/agents"), api("/agents/runs?limit=20"), api("/workflows")]);
  const task = h("textarea", { placeholder: T("Describe the task for the agents..."), dir: "auto" }), pick = h("select", {}, h("option", { value: "" }, T("Auto (route by keywords)")), ...cat.map((a) => h("option", { value: a.id }, LANG === "ar" && a.name_ar ? a.name_ar : a.name)));
  const out = h("div"), msg = h("p", { class: "muted" });
  const show = (r) => out.replaceChildren(h("div", { class: "panel " + (r.status === "completed" ? "" : "pending") },
    h("div", { class: "bmeta" }, r.agent + " - " + r.status + (r.mode === "no_ai" ? " - " + T("no AI (local mode)") : "") + (r.routed_by === "keywords" ? " - " + T("chosen by keywords") : "")),
    h("div", { class: "btext", dir: "auto" }, r.result || ""), r.steps && r.steps.length ? h("div", { class: "bmeta" }, T("Tools used:") + " " + r.steps.map((x) => x.tool + ":" + x.status).join(", ")) : null,
    r.pending_approvals && r.pending_approvals.length ? h("button", { class: "sm", onclick: () => go("Approvals") }, T("Review")) : null));
  const go_ = async () => { if (!task.value.trim()) return; msg.textContent = T("Working..."); try { show(await api("/agents/run", { method: "POST", body: { task: task.value, agent: pick.value || null } })); msg.textContent = ""; } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel tip" }, h("h3", {}, T("Run an agent")), task, h("div", { class: "row" }, pick, h("button", { onclick: go_ }, T("Run"))), msg, out,
      h("p", { class: "muted" }, T("Agents can only use their own tools; writes still need your approval. Without a connected AI only the agents marked local can work."))),
    wfPanel(wfs, cat),
    h("div", { class: "grid g2" }, ...cat.map((a) => h("div", { class: "panel" }, h("h3", {}, LANG === "ar" && a.name_ar ? a.name_ar : a.name), h("p", {}, a.description),
      h("p", { class: "bmeta" }, T("Tools:") + " " + a.tools.join(", ")), a.works_without_ai ? badge("live", T("works without AI")) : badge("partial", T("needs AI"))))),
    h("div", { class: "panel" }, h("h3", {}, T("Recent runs")), runs.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["When", "Agent", "Status", "Task"].map((x) => h("th", {}, T(x))))),
      h("tbody", {}, ...runs.map((r) => h("tr", {}, h("td", {}, fmtTs(r.ts)), h("td", {}, r.agent), h("td", {}, r.status), h("td", { class: "wrap" }, r.task.slice(0, 120)))))) : h("p", { class: "muted" }, T("No runs yet.")))));
}

// ---------------------------------------------------------------- Documents (upload + search)
async function documents() {
  const [list] = await Promise.all([api("/documents")]);
  const msg = h("p", { class: "muted" }), results = h("div"), q = h("input", { placeholder: T("Search memory and documents (Arabic or English)...") });
  const toB64 = (buf) => { let b = ""; const a = new Uint8Array(buf); for (let i = 0; i < a.length; i += 0x8000) b += String.fromCharCode.apply(null, a.subarray(i, i + 0x8000)); return btoa(b); };
  const file = h("input", { type: "file", multiple: true, accept: ".txt,.md,.csv,.json,.log,.pdf,.docx,.py,.js,.html,.xml,.yaml,.yml" });
  const upload = async () => {
    for (const f of file.files) {
      msg.className = "muted"; msg.textContent = T("Reading") + " " + f.name + "...";
      try { const r = await api("/documents", { method: "POST", body: { name: f.name, content_base64: toB64(await f.arrayBuffer()) } });
        msg.textContent = r.duplicate ? f.name + ": " + T("already added.") : `${f.name}: ${r.chunks} ${T("parts indexed")}` + (r.redactions ? ` (${r.redactions} ${T("secret-looking strings were removed")})` : "") + "."; }
      catch (e) { msg.className = "err"; msg.textContent = f.name + ": " + e.message; break; }
    }
    documents();
  };
  const search = async () => {
    if (!q.value.trim()) return results.replaceChildren();
    const r = await api("/search?q=" + encodeURIComponent(q.value) + "&k=6");
    results.replaceChildren(h("p", { class: "muted" }, T("Method:") + " " + T("FTS5 BM25 + n-gram similarity (not neural embeddings)")),
      ...(r.memories || []).map((m) => h("div", { class: "panel" }, h("div", { class: "bmeta" }, T("Memory") + " #" + m.id + " / " + m.category), h("div", { class: "btext", dir: "auto" }, m.content))),
      ...(r.documents || []).map((d) => h("div", { class: "panel" }, h("div", { class: "bmeta" }, d.document + " - " + T("part") + " " + (d.chunk + 1) + " - " + T("matched by") + " " + d.matched_by.map((x) => T(x)).join(" + ")), h("div", { class: "btext", dir: "auto" }, d.text.slice(0, 600)))),
      ...((r.memories || []).length + (r.documents || []).length ? [] : [h("p", { class: "muted" }, T("Nothing found."))]));
  };
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") search(); });
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel tip" }, h("h3", {}, T("Search memory and documents")), h("div", { class: "row" }, h("div", { class: "grow" }, q), h("button", { onclick: search }, T("Search"))),
      h("p", { class: "muted" }, T("Keyword + similarity search with Arabic normalisation. It is not a neural/semantic model: it will not match synonyms or Arabic against English.")), results),
    h("div", { class: "panel" }, h("h3", {}, T("Documents")), h("p", { class: "muted" }, T("Text, Markdown, CSV, JSON, code, PDF (with text layer) and Word (.docx), up to 10 MB each. Passwords/API keys found inside are removed before indexing.")),
      h("div", { class: "row" }, file, h("button", { onclick: upload }, T("Upload"))), msg,
      list.length ? h("table", {}, h("thead", {}, h("tr", {}, ...["Name", "Type", "Parts", "Added", ""].map((x) => h("th", {}, x && T(x))))), h("tbody", {}, ...list.map((d) => h("tr", {}, h("td", { class: "wrap" }, d.name), h("td", {}, d.kind), h("td", {}, String(d.chunks)), h("td", {}, fmtTs(d.created)),
        h("td", {}, h("button", { class: "sm danger", onclick: async () => { if (confirm(T("Delete") + " " + d.name + "?")) { await api("/documents/" + d.id, { method: "DELETE" }); documents(); } } }, T("Delete")))))))
        : h("p", { class: "muted" }, T("No documents yet.")))));
}

async function memory() {
  const preset = PRESET.memory; delete PRESET.memory;
  const q = h("input", { placeholder: "Search memory...", value: preset || "" }), cat = h("select", {}), list = h("div");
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
    h("div", { class: "panel" }, h("h3", {}, "Memory Explorer (keyword search)"), h("div", { class: "row" }, h("div", { class: "grow" }, q), cat), list),
    h("div", { class: "panel" }, h("h3", {}, "Add memory"), add, h("div", { class: "row", style: "margin-top:8px" }, acat, h("div", { class: "grow" }, aproj),
      h("button", { onclick: async () => { try { const r = await api("/memory", { method: "POST", body: { content: add.value, category: acat.value, project: aproj.value || null } }); msg.textContent = r.duplicate ? `Duplicate of #${r.id} (${r.reason}) - not added` : `Stored #${r.id}`; add.value = ""; load(); } catch (e) { msg.textContent = "Refused: " + e.message; } } }, "Store")), msg)));
  await load();
}

// ---------------------------------------------------------------- Tools & Approvals
async function tools() {
  const [ts, ap, grants] = await Promise.all([api("/tools"), api("/approvals"), api("/grants")]);
  const sel = h("select", {}, ...ts.map((t) => h("option", { value: t.name }, `L${t.level} ${t.name}`))), args = h("textarea", {}, "{}"), out = h("pre", {});
  const run = async () => { try { const r = await api("/tools/execute", { method: "POST", body: { tool: sel.value, args: JSON.parse(args.value || "{}") } }); out.textContent = JSON.stringify(r, null, 2); if (r.status === "pending_approval") boot(); } catch (e) { out.textContent = "Error: " + e.message; } };
  const pend = ap.filter((a) => a.status === "pending");
  $("#view").replaceChildren(h("div", { class: "grid" },
    h("div", { class: "panel" }, h("h3", {}, `Pending approvals (${pend.length})`),
      ...(pend.length ? pend : [null]).map((a) => !a ? h("p", { class: "muted" }, "None") : h("div", { class: "panel pending", style: "margin-bottom:8px" },
        h("div", {}, h("b", {}, a.tool), " L" + a.level + " - requested by " + a.source + " - expires " + fmtTs(a.expires), a.risk ? h("span", { class: a.risk === "high" ? "err" : "muted" }, " - risk: " + a.risk) : null),
        a.reason ? h("div", {}, h("b", {}, T("Reason: ")), a.reason) : null, a.target ? h("div", {}, h("b", {}, T("Target: ")), a.target) : null,
        a.expected ? h("div", {}, h("b", {}, T("Expected result: ")), a.expected) : null, h("pre", {}, a.args_json),
        h("div", { class: "row", style: "margin-top:8px" },
          a.level === 2 && a.category && a.target ? (() => { const m = h("select", { id: "s" + a.id }, ...[[0, T("This time only")], [10, T("Allow 10 min for this app/action")], [30, T("Allow 30 min for this app/action")], [60, T("Allow 60 min for this app/action")]].map(([v, l]) => h("option", { value: String(v) }, l))); return m; })() : null,
          a.level >= 3 ? h("input", { id: "c" + a.id, class: "grow", placeholder: `type: APPROVE ${a.id}` }) : null,
          h("button", { onclick: async (ev) => {
              const btn = ev.target, st = btn.parentElement.parentElement.querySelector(".astatus") || btn.parentElement.parentElement.appendChild(h("div", { class: "astatus" }));
              btn.disabled = true; st.className = "astatus muted"; st.textContent = T("Running...");
              try {
                const r = await api(`/approvals/${a.id}/approve`, { method: "POST", body: { confirm_text: a.level >= 3 ? $("#c" + a.id).value : "", session_minutes: $("#s" + a.id) ? parseInt($("#s" + a.id).value, 10) || 0 : 0 } });
                if (r.status === "completed") { st.className = "astatus"; st.textContent = T("Done: ") + r.result; setTimeout(boot, 4000); }
                else { st.className = "astatus err"; st.textContent = T("Not executed: ") + (r.error || r.status); btn.disabled = false; }
              } catch (e) { st.className = "astatus err"; st.textContent = T("Not executed: ") + e.message; btn.disabled = false; }
            } }, "Approve & run"),
          h("button", { class: "ghost", onclick: async () => { await api(`/approvals/${a.id}/reject`, { method: "POST" }); boot(); } }, "Reject"))))),
    h("div", { class: "panel" }, h("h3", {}, T("Active session approvals")),
      ...(grants.filter((g) => g.active).length ? grants.filter((g) => g.active) : [null]).map((g) => !g ? h("p", { class: "muted" }, T("None")) : h("div", { class: "row" },
        h("span", { class: "grow" }, g.target + " / " + g.category + " - " + T("until ") + fmtTs(g.expires) + " (" + g.uses + "/" + g.max_uses + ")"),
        h("button", { class: "ghost", onclick: async () => { await api("/grants/" + g.id, { method: "DELETE" }); boot(); } }, T("Revoke"))))),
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


$("#pasteBtn").addEventListener("click", async () => {
  try { const t = (await navigator.clipboard.readText()).trim(); if (!t) throw new Error("empty"); $("#tokenInput").value = t; $("#loginForm").requestSubmit(); }
  catch (_) { $("#loginErr").textContent = T("Clipboard is empty or blocked: press Ctrl+V in the box."); $("#tokenInput").focus(); }
});
if (TOKEN) api("/status").then(boot).catch(() => logout());
