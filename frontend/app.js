/* RAG-SLCM front-end. Vanilla JS, no build step. Hash routes: #/c/<courseId>/<view>[/<id>] */
"use strict";

// ------------------------------------------------------------------ utilities
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDate = (ts) => new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const plural = (n, word) => `${Number(n).toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
const pct = (x) => (x == null ? "–" : `${Math.round(x * 100)}%`);

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.method = init.method || "POST";
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.json);
  }
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail
        : Array.isArray(j.detail) ? j.detail.map((d) => String(d.msg || "").replace(/^Value error, /, "")).join("; ")
        : JSON.stringify(j.detail);
    } catch {}
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res;
}

function toast(msg, kind = "") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), kind === "error" ? 7000 : 3500);
}

/** Markdown + KaTeX + highlighter citations. Math is protected from the Markdown parser first. */
function renderMarkdown(text, sources = []) {
  const math = [];
  let src = String(text || "").replace(/\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$/g, (m) => { math.push(m); return `@@MATH${math.length - 1}@@`; });
  let html = DOMPurify.sanitize(marked.parse(src, { breaks: false }));
  html = html.replace(/@@MATH(\d+)@@/g, (_, i) => esc(math[+i]));
  html = html.replace(/\[(S\d+)\]/g, (m, tag) => {
    const s = sources.find((x) => x.tag === tag);
    const title = s ? `${s.filename}, ${s.unit_label} ${s.pages}` : tag;
    return `<button class="cite" data-tag="${tag}" title="${esc(title)}">${s ? `${{ slide: "slide", page: "p.", section: "sec." }[s.unit_label] || ""} ${esc(s.pages)}` : tag}</button>`;
  });
  return html;
}
function typeset(el) {
  if (window.renderMathInElement) {
    renderMathInElement(el, { delimiters: [{ left: "$$", right: "$$", display: true }, { left: "$", right: "$", display: false }], throwOnError: false });
  }
}
function md(el, text, sources) { el.innerHTML = renderMarkdown(text, sources); typeset(el); }

/** Run a background job and show honest progress inside `host`. Resolves with the result. */
async function runJob(startPromise, host, label = "Working") {
  const box = document.createElement("div");
  box.className = "job";
  box.innerHTML = `<span class="msg">${esc(label)}…</span><span class="job-bar"><i></i></span>`;
  host.prepend(box);
  try {
    const { job_id } = await startPromise;
    for (;;) {
      await new Promise((r) => setTimeout(r, 700));
      const job = await api(`/api/jobs/${job_id}`);
      $(".msg", box).textContent = job.message;
      $("i", box).style.width = `${Math.max(5, job.progress * 100)}%`;
      if (job.status === "done") return job.result;
      if (job.status === "failed") throw new Error(job.error);
    }
  } finally { box.remove(); }
}

function confirmDelete(what) { return window.confirm(`Delete ${what}? This can't be undone.`); }

// ------------------------------------------------------------------ state & routing
const state = { courses: [], course: null, docs: [], topics: null, health: null };

const NAV = [
  ["Learn", [["ask", "Ask"], ["notes", "Notes"], ["cards", "Flashcards"]]],
  ["Practice", [["quiz", "Quiz"], ["evaluate", "Answer check"]]],
  ["Exams", [["paper", "Question paper"], ["pastpapers", "Past papers"], ["plan", "Study plan"]]],
  ["Course", [["materials", "Materials"], ["topics", "Topics"], ["progress", "Progress"]]],
];

function route() {
  const parts = location.hash.replace(/^#\/?/, "").split("/");
  if (parts[0] === "c" && parts[1]) return { cid: parts[1], view: parts[2] || "ask", id: parts[3] };
  return { cid: null, view: "home" };
}
const go = (view, id) => { location.hash = `#/c/${state.course.id}/${view}${id ? "/" + id : ""}`; };

async function refreshCourses() {
  state.courses = await api("/api/courses");
  const pick = $("#coursePicker");
  pick.innerHTML = `<option value="">All courses…</option>` + state.courses.map((c) => `<option value="${c.id}">${esc(c.code ? c.code + " · " : "")}${esc(c.name)}</option>`).join("");
  pick.value = state.course?.id || "";
}

async function render() {
  const r = route();
  if (!r.cid) { state.course = null; renderNav(); $("#coursePicker").value = ""; return viewHome(); }
  if (state.course?.id !== r.cid) {
    try { state.course = await api(`/api/courses/${r.cid}`); } catch { location.hash = "#/"; return; }
    state.topics = null;
  }
  state.docs = await api(`/api/courses/${r.cid}/documents`);
  $("#coursePicker").value = r.cid;
  renderNav(r.view);
  const main = $("#main");
  main.innerHTML = "";
  main.focus({ preventScroll: true });
  const view = VIEWS[r.view] || VIEWS.ask;
  const readyDocs = state.docs.filter((d) => d.status === "ready" && d.kind !== "past_paper");
  if (!["materials", "progress", "pastpapers"].includes(r.view) && readyDocs.length === 0) return viewNeedsMaterial();
  try { await view(r.id); } catch (e) { main.innerHTML = `<div class="page"><div class="panel error-text">${esc(e.message)}</div></div>`; }
}

async function renderNav(active) {
  const nav = $("#nav");
  if (!state.course) { nav.innerHTML = ""; return; }
  let due = 0;
  try { due = (await api(`/api/courses/${state.course.id}/flashcards/due`)).length; } catch {}
  nav.innerHTML = NAV.map(([group, items]) => `<div class="nav-group"><span>${group}</span>${items.map(([v, label]) =>
    `<a href="#/c/${state.course.id}/${v}" ${v === active ? 'aria-current="page"' : ""}>${label}${v === "cards" && due ? `<span class="nav-badge" title="Cards due">${due}</span>` : ""}</a>`).join("")}</div>`).join("");
}

async function loadTopics(force = false) {
  if (!state.topics || force) state.topics = await api(`/api/courses/${state.course.id}/topics`);
  return state.topics;
}
const allTopics = () => (state.topics?.units || []).flatMap((u) => u.topics);
const materialDocs = () => state.docs.filter((d) => d.status === "ready" && d.kind !== "past_paper");

function page(title, intro, actions = "") {
  const el = document.createElement("div");
  el.className = "page";
  el.innerHTML = `<div class="page-head"><div><h1>${title}</h1>${intro ? `<p>${intro}</p>` : ""}</div><div class="row no-print">${actions}</div></div>`;
  $("#main").append(el);
  return el;
}

/** Reusable scope picker: topics (chips) + documents (select). */
async function scopePicker(host, { topics = true, docs = true } = {}) {
  await loadTopics();
  const wrap = document.createElement("div");
  const tlist = allTopics();
  wrap.innerHTML = `
    ${docs ? `<label class="field" style="margin-bottom:12px"><span>Material</span><select class="scope-doc"><option value="">All lecture material</option>${materialDocs().map((d) => `<option value="${d.id}">${esc(d.filename)}</option>`).join("")}</select></label>` : ""}
    ${topics ? `<div class="field"><span>Topics</span>${tlist.length ? `<div class="chips scope-topics">${tlist.map((t) => `<button type="button" class="chip" aria-pressed="false" data-name="${esc(t.name)}">${esc(t.name)}</button>`).join("")}</div><small class="muted">None selected = whole course.</small>` : `<small>No topic map yet. <a href="#/c/${state.course.id}/topics">Build it</a> to target specific topics.</small>`}</div>` : ""}`;
  host.append(wrap);
  $$(".scope-topics .chip", wrap).forEach((b) => b.addEventListener("click", () => b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") === "true" ? "false" : "true")));
  const preset = sessionStorage.getItem("slcm.topics");
  if (preset) {
    const names = JSON.parse(preset);
    $$(".scope-topics .chip", wrap).forEach((b) => names.includes(b.dataset.name) && b.setAttribute("aria-pressed", "true"));
    sessionStorage.removeItem("slcm.topics");
  }
  return () => {
    const doc = docs ? $(".scope-doc", wrap).value : "";
    const ts = $$('.scope-topics .chip[aria-pressed="true"]', wrap).map((b) => b.dataset.name);
    return { doc_ids: doc ? [doc] : null, topics: ts.length ? ts : null };
  };
}

// ------------------------------------------------------------------ home
async function viewHome() {
  $("#main").innerHTML = "";
  const p = page("Your courses", "Each course keeps its own materials, topic map, chats, papers and progress.");
  p.insertAdjacentHTML("beforeend", `
    <div class="grid-2">
      <div class="panel"><h2>Courses</h2><ul class="list" id="courseList"></ul></div>
      <form class="panel" id="newCourse">
        <h2>New course</h2>
        <div class="row" style="margin-bottom:12px">
          <label class="field grow"><span>Course name</span><input name="name" required placeholder="Operating Systems"></label>
          <label class="field" style="width:140px"><span>Code</span><input name="code" placeholder="CSE 3101"></label>
        </div>
        <label class="field" style="margin-bottom:14px"><span>Course outcomes</span><textarea name="outcomes" rows="4" placeholder="One per line, e.g.&#10;Explain process management concepts&#10;Analyse memory management schemes"></textarea><small>Optional. Used to tag exam questions CO1, CO2…</small></label>
        <button class="btn">Create course</button>
      </form>
    </div>`);
  const ul = $("#courseList");
  ul.innerHTML = state.courses.length ? state.courses.map((c) => `<li><div class="grow"><div class="title"><a href="#/c/${c.id}/ask">${esc(c.name)}</a></div><div class="small muted">${esc(c.code)} ${c.docs ? `· ${c.docs} document${c.docs > 1 ? "s" : ""}` : "· no material yet"}</div></div><button class="btn danger" data-del="${c.id}">Delete</button></li>`).join("")
    : `<li class="muted">No courses yet. Create one to start uploading lecture slides.</li>`;
  $$("[data-del]", ul).forEach((b) => b.onclick = async () => {
    if (!confirmDelete("this course and everything in it")) return;
    await api(`/api/courses/${b.dataset.del}`, { method: "DELETE" }); await refreshCourses(); viewHome();
  });
  $("#newCourse").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const c = await api("/api/courses", { json: { name: f.get("name"), code: f.get("code"), outcomes: String(f.get("outcomes")).split("\n").filter(Boolean) } });
    await refreshCourses();
    location.hash = `#/c/${c.id}/materials`;
  };
}

function viewNeedsMaterial() {
  const busy = state.docs.some((d) => d.status === "processing");
  page(esc(state.course.name), "");
  $(".page").insertAdjacentHTML("beforeend", `<div class="panel empty"><h2>${busy ? "Your material is being processed" : "Add lecture material to begin"}</h2>
    <p>${busy ? "This page will be ready as soon as indexing finishes." : "Upload slides (PDF or PPTX), notes or a syllabus. Every answer, quiz and paper is built from what you upload."}</p>
    <a class="btn" href="#/c/${state.course.id}/materials">${busy ? "View progress" : "Upload material"}</a></div>`);
  if (busy) setTimeout(() => route().view !== "materials" && render(), 3000);
}

// ------------------------------------------------------------------ materials
async function viewMaterials() {
  const c = state.course;
  const p = page("Materials", "Upload lecture slides, notes, the syllabus and past papers. Files are split slide by slide so answers can cite the exact slide.");
  p.insertAdjacentHTML("beforeend", `
    <div class="panel">
      <div class="row" style="margin-bottom:14px">
        <label class="field"><span>Upload as</span><select id="kind"><option value="material">Lecture material</option><option value="syllabus">Syllabus</option><option value="past_paper">Past paper</option></select></label>
        <p class="small muted grow" style="margin:0">PDF, PPTX, DOCX, TXT or Markdown · up to 50 MB each · duplicates are skipped</p>
      </div>
      <label class="drop" id="drop"><input type="file" id="file" multiple accept=".pdf,.pptx,.docx,.txt,.md" hidden>
        <strong>Drop files here</strong><span class="muted">or click to choose</span></label>
    </div>
    <div class="panel"><h2>In this course</h2><ul class="list" id="docList"></ul></div>
    <form class="panel" id="courseForm"><h2>Course details</h2>
      <div class="row" style="margin-bottom:12px"><label class="field grow"><span>Name</span><input name="name" value="${esc(c.name)}"></label><label class="field" style="width:160px"><span>Code</span><input name="code" value="${esc(c.code)}"></label></div>
      <label class="field" style="margin-bottom:12px"><span>Course outcomes (one per line)</span><textarea name="outcomes" rows="4">${esc((c.outcomes || []).join("\n"))}</textarea></label>
      <button class="btn ghost">Save details</button>
      <span class="small muted" style="margin-left:10px">Retrieval: ${c.index?.dense ? `hybrid (keyword + ${esc(c.index.embedding_model)})` : "keyword (BM25) only"} · ${c.index?.chunks ?? 0} passages indexed</span>
    </form>`);

  const drop = $("#drop"), input = $("#file");
  const upload = async (files) => {
    if (!files.length) return;
    const fd = new FormData();
    [...files].forEach((f) => fd.append("files", f));
    fd.append("kind", $("#kind").value);
    try {
      const res = await api(`/api/courses/${c.id}/documents`, { method: "POST", body: fd });
      res.forEach((r) => r.status === "rejected" ? toast(`${r.filename}: ${r.error}`, "error") : r.duplicate ? toast(`${r.filename} is already uploaded`) : null);
    } catch (e) { toast(e.message, "error"); }
    await refreshDocs();
  };
  input.onchange = () => upload(input.files);
  ["dragenter", "dragover"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => upload(e.dataTransfer.files));
  $("#courseForm").onsubmit = async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    state.course = { ...state.course, ...(await api(`/api/courses/${c.id}`, { method: "PATCH", json: { name: f.get("name"), code: f.get("code"), outcomes: String(f.get("outcomes")).split("\n").map((s) => s.trim()).filter(Boolean) } })) };
    await refreshCourses(); toast("Course details saved");
  };

  const KIND = { material: "Lecture material", syllabus: "Syllabus", past_paper: "Past paper" };
  async function refreshDocs() {
    state.docs = await api(`/api/courses/${c.id}/documents`);
    const ul = $("#docList");
    if (!ul) return;
    ul.innerHTML = state.docs.length ? state.docs.map((d) => `<li>
      <div class="grow"><div class="title">${esc(d.filename)}</div>
        <div class="small muted">${KIND[d.kind]}${d.status === "ready" ? ` · ${plural(d.pages, d.unit_kind === "slide" ? "slide" : d.unit_kind === "section" ? "section" : "page")} · ${plural(d.words, "word")} · ${plural(d.chunks, "passage")}` : ""}</div>
        ${(d.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("")}
        ${d.error ? `<div class="error-text">${esc(d.error)}</div>` : ""}</div>
      <span class="status ${d.status}">${d.status === "processing" ? "Indexing" : d.status === "ready" ? "Ready" : "Failed"}</span>
      ${d.status === "failed" ? `<button class="btn ghost small" data-re="${d.id}">Retry</button>` : `<a class="btn ghost small" href="/api/documents/${d.id}/file" target="_blank" rel="noopener">Open</a>`}
      <button class="btn danger" data-del="${d.id}" aria-label="Delete ${esc(d.filename)}">Delete</button></li>`).join("")
      : `<li class="muted">Nothing uploaded yet.</li>`;
    $$("[data-del]", ul).forEach((b) => b.onclick = async () => { if (confirmDelete("this document")) { await api(`/api/documents/${b.dataset.del}`, { method: "DELETE" }); refreshDocs(); } });
    $$("[data-re]", ul).forEach((b) => b.onclick = async () => { await api(`/api/documents/${b.dataset.re}/reprocess`, { method: "POST" }); refreshDocs(); });
    if (state.docs.some((d) => d.status === "processing")) setTimeout(() => route().view === "materials" && refreshDocs(), 1500);
  }
  refreshDocs();
}

// ------------------------------------------------------------------ ask (chat)
const MODES = [["tutor", "Tutor"], ["concise", "Concise"], ["eli5", "Simple"], ["socratic", "Socratic"], ["exam", "Exam answer"]];

async function viewAsk(sessionId) {
  const c = state.course;
  const sessions = await api(`/api/courses/${c.id}/sessions`);
  const main = $("#main");
  main.innerHTML = `
    <div class="chat">
      <section class="chat-main" aria-label="Conversation">
        <div class="chat-top">
          <select id="sessionPick" aria-label="Conversation"><option value="">New conversation</option>${sessions.map((s) => `<option value="${s.id}" ${s.id === sessionId ? "selected" : ""}>${esc(s.title)}</option>`).join("")}</select>
          <select id="docScope" aria-label="Search within"><option value="">All material</option>${materialDocs().map((d) => `<option value="${d.id}">${esc(d.filename)}</option>`).join("")}</select>
          ${sessionId ? `<button class="btn danger" id="delSession">Delete conversation</button>` : ""}
        </div>
        <div class="thread" id="thread"></div>
        <div class="composer">
          <form id="ask"><textarea id="q" rows="1" placeholder="Ask about your lectures, e.g. “Why does Round Robin need a good time quantum?”" aria-label="Your question"></textarea><button class="btn" id="send">Ask</button></form>
          <div class="composer-opts">
            <div class="segmented" role="group" aria-label="Answer style">${MODES.map(([m, l], i) => `<button type="button" data-mode="${m}" aria-pressed="${i === 0}">${l}</button>`).join("")}</div>
            <label class="check" id="marksWrap" hidden>for <select id="marks">${[2, 3, 5, 8, 10, 15].map((m) => `<option ${m === 5 ? "selected" : ""}>${m}</option>`).join("")}</select> marks</label>
            <label class="check"><input type="checkbox" id="general"> Allow general knowledge (clearly marked)</label>
          </div>
        </div>
      </section>
      <aside class="sources" id="sources" aria-label="Sources"><h3>Sources</h3><p class="small muted">The slides and pages used for each answer appear here. Click a highlighted citation to jump to it.</p></aside>
    </div>`;

  let mode = "tutor", sid = sessionId || null, lastSources = [];
  $$("[data-mode]").forEach((b) => b.onclick = () => {
    $$("[data-mode]").forEach((x) => x.setAttribute("aria-pressed", "false"));
    b.setAttribute("aria-pressed", "true"); mode = b.dataset.mode;
    $("#marksWrap").hidden = mode !== "exam";
  });
  $("#sessionPick").onchange = (e) => go("ask", e.target.value);
  if ($("#delSession")) $("#delSession").onclick = async () => { if (confirmDelete("this conversation")) { await api(`/api/sessions/${sid}`, { method: "DELETE" }); go("ask"); } };

  const thread = $("#thread"), q = $("#q");
  q.addEventListener("input", () => { q.style.height = "auto"; q.style.height = Math.min(200, q.scrollHeight) + "px"; });
  q.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#ask").requestSubmit(); } });

  function showSources(sources, used = [], conf = null) {
    lastSources = sources;
    const box = $("#sources");
    box.innerHTML = `<h3>Sources</h3>${conf != null ? `<div class="confidence small ${conf < 0.3 ? "low" : ""}" title="How closely the best passage matches your question"><i style="--c:${Math.round(conf * 100)}%"></i>${conf < 0.3 ? "Weak match — check the answer against your notes" : "Match strength"}</div>` : ""}` +
      (sources.length ? sources.map((s) => `<article class="source ${used.includes(+s.tag.slice(1)) ? "used" : ""}" id="src-${s.tag}">
        <div class="source-head"><span class="source-tag">${s.tag}</span><span class="source-file" title="${esc(s.filename)}">${esc(s.filename)}</span><span class="source-loc">${s.unit_label} ${esc(s.pages)}</span></div>
        ${s.heading ? `<div class="small"><b>${esc(s.heading)}</b></div>` : ""}<div class="source-text">${esc(s.text)}</div>
        <div class="small" style="margin-top:6px"><a href="/api/documents/${s.document_id}/file${s.filename.toLowerCase().endsWith(".pdf") ? "#page=" + String(s.pages).split("–")[0] : ""}" target="_blank" rel="noopener">Open file</a> · <a href="#" data-expand>Show all</a></div></article>`).join("")
        : `<p class="small muted">No matching passages were found in your material.</p>`);
    $$("[data-expand]", box).forEach((a) => a.onclick = (e) => { e.preventDefault(); a.closest(".source").classList.toggle("open"); });
  }
  thread.addEventListener("click", (e) => {
    const b = e.target.closest(".cite");
    if (!b) return;
    const msgSources = JSON.parse(b.closest(".msg")?.dataset.sources || "null");
    if (msgSources && msgSources !== lastSources) showSources(msgSources, [], null);
    const card = $(`#src-${b.dataset.tag}`);
    if (card) { card.scrollIntoView({ behavior: "smooth", block: "center" }); card.classList.remove("flash"); void card.offsetWidth; card.classList.add("flash"); card.classList.add("open"); }
  });

  function addMsg(role, content, meta = {}) {
    const el = document.createElement("div");
    el.className = `msg ${role}`;
    if (role === "user") el.innerHTML = `<div class="bubble">${esc(content)}</div>`;
    else {
      el.innerHTML = `<div class="bubble md"></div><div class="meta"></div>`;
      if (meta.sources) el.dataset.sources = JSON.stringify(meta.sources);
      if (content) md($(".bubble", el), content, meta.sources || []);
    }
    thread.append(el);
    thread.scrollTop = thread.scrollHeight;
    return el;
  }

  if (sid) {
    const msgs = await api(`/api/sessions/${sid}/messages`);
    msgs.forEach((m) => addMsg(m.role, m.content, m.meta || {}));
    const last = [...msgs].reverse().find((m) => m.role === "assistant");
    if (last?.meta?.sources) showSources(last.meta.sources, last.meta.used || [], last.meta.confidence);
  } else {
    thread.innerHTML = `<div class="msg"><h2>Ask anything about ${esc(c.name)}</h2><p class="muted">Answers come only from your uploaded material, with every claim linked to the slide it came from. Try <b>Exam answer</b> to get a model answer sized for the marks, or <b>Socratic</b> to be guided instead of told.</p></div>`;
  }

  $("#ask").onsubmit = async (e) => {
    e.preventDefault();
    const question = q.value.trim();
    if (!question) return;
    if (!sid) thread.innerHTML = "";
    q.value = ""; q.style.height = "auto";
    $("#send").disabled = true;
    $(".suggest", thread)?.remove();
    addMsg("user", question);
    const el = addMsg("assistant", "");
    const bubble = $(".bubble", el);
    bubble.classList.add("typing");
    let text = "", sources = [], conf = null;
    try {
      const res = await fetch(`/api/courses/${c.id}/chat`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, session_id: sid, mode, marks: +$("#marks").value, allow_general: $("#general").checked, doc_ids: $("#docScope").value ? [$("#docScope").value] : null }),
      });
      const reader = res.body.getReader(), dec = new TextDecoder();
      let buf = "", lastPaint = 0;
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        const events = buf.split("\n\n"); buf = events.pop();
        for (const raw of events) {
          if (!raw.startsWith("data: ")) continue;
          const ev = JSON.parse(raw.slice(6));
          if (ev.type === "session" && !sid) { sid = ev.session_id; history.replaceState(null, "", `#/c/${c.id}/ask/${sid}`); }
          else if (ev.type === "sources") { sources = ev.sources; conf = ev.confidence; el.dataset.sources = JSON.stringify(sources); showSources(sources, [], conf); }
          else if (ev.type === "token") {
            text += ev.text;
            if (performance.now() - lastPaint > 60) { bubble.innerHTML = renderMarkdown(text, sources); lastPaint = performance.now(); thread.scrollTop = thread.scrollHeight; }
          } else if (ev.type === "done") { showSources(sources, ev.used, conf); }
          else if (ev.type === "error") { throw new Error(ev.message); }
        }
      }
      bubble.classList.remove("typing");
      md(bubble, text, sources);
      $(".meta", el).innerHTML = `<span>${MODES.find((m) => m[0] === mode)[1]} answer</span><button class="btn ghost small" data-copy>Copy</button>`;
      $("[data-copy]", el).onclick = () => { navigator.clipboard.writeText(text); toast("Answer copied"); };
      api("/api/followups", { json: { question, answer: text } }).then(({ followups }) => {
        if (!followups?.length) return;
        const s = document.createElement("div");
        s.className = "suggest chips";
        s.innerHTML = followups.map((f) => `<button class="chip">${esc(f)}</button>`).join("");
        $$("button", s).forEach((b) => b.onclick = () => { q.value = b.textContent; $("#ask").requestSubmit(); });
        thread.append(s); thread.scrollTop = thread.scrollHeight;
      }).catch(() => {});
    } catch (err) {
      bubble.classList.remove("typing");
      bubble.innerHTML = `<p class="error-text">${esc(err.message)}</p>`;
    } finally { $("#send").disabled = false; q.focus(); }
  };
  q.focus();
}

// ------------------------------------------------------------------ topics
async function viewTopics() {
  const p = page("Topics", "A syllabus map extracted from your material. It drives balanced question papers, targeted quizzes and the study plan.",
    `<button class="btn" id="build">${(await loadTopics(true)).count ? "Rebuild map" : "Build topic map"}</button>`);
  const body = document.createElement("div");
  p.append(body);
  const draw = () => {
    const tm = state.topics;
    if (!tm.count) { body.innerHTML = `<div class="panel empty"><h2>No topic map yet</h2><p>Building reads every document once and takes about a minute with a real model.</p></div>`; return; }
    body.innerHTML = tm.units.map((u) => `<section class="unit"><h3>${esc(u.name)}</h3>${u.topics.map((t) => {
      const m = t.mastery, cls = m == null ? "" : m < 0.45 ? "weak" : m < 0.7 ? "mid" : "";
      return `<label class="topic"><input type="checkbox" value="${esc(t.name)}"><div><div class="name">${esc(t.name)}</div><div class="desc">${esc(t.description)}</div></div>
        <span class="dots" title="Importance ${t.weight}/5">${[1, 2, 3, 4, 5].map((i) => `<i class="${i <= t.weight ? "on" : ""}"></i>`).join("")}</span>
        <span title="${m == null ? "Not practised yet" : `Mastery ${pct(m)} over ${t.attempts} answers`}">${m == null ? `<span class="small muted">Not practised</span>` : `<div class="meter ${cls}"><i style="width:${pct(m)}"></i></div>`}</span></label>`;
    }).join("")}</section>`).join("") + `<div class="selection-bar" id="selbar" hidden><span id="selcount"></span><span class="grow"></span>
      <button class="btn small" data-go="quiz">Quiz me</button><button class="btn small" data-go="cards">Make flashcards</button><button class="btn small" data-go="notes">Write notes</button><button class="btn small" data-go="paper">Set a paper</button></div>`;
    const update = () => {
      const sel = $$(".topic input:checked", body).map((i) => i.value);
      $("#selbar").hidden = !sel.length;
      $("#selcount").textContent = `${sel.length} topic${sel.length > 1 ? "s" : ""} selected`;
      return sel;
    };
    $$(".topic input", body).forEach((i) => i.onchange = update);
    $$("[data-go]", body).forEach((b) => b.onclick = () => { sessionStorage.setItem("slcm.topics", JSON.stringify(update())); go(b.dataset.go); });
  };
  draw();
  $("#build").onclick = async () => {
    $("#build").disabled = true;
    try { state.topics = await runJob(api(`/api/courses/${state.course.id}/topics/build`, { method: "POST" }), p, "Reading your material"); draw(); toast("Topic map built"); }
    catch (e) { toast(e.message, "error"); } finally { $("#build").disabled = false; }
  };
}

// ------------------------------------------------------------------ question paper
const BLOOMS = ["Remember", "Understand", "Apply", "Analyze", "Evaluate", "Create"];
const BL = { Remember: "L1", Understand: "L2", Apply: "L3", Analyze: "L4", Evaluate: "L5", Create: "L6" };

async function viewPaper(artId) {
  if (artId) return showPaper(artId);
  const presets = await api("/api/exam/presets");
  let bp = structuredClone(presets.mid), presetKey = "mid";
  const p = page("Question paper", "Set a Mid-Semester, End-Semester or class-test paper from your material — with marks, Bloom's levels, course outcomes, an answer key and a marking scheme.");
  p.insertAdjacentHTML("beforeend", `
    <div class="panel">
      <div class="row" style="margin-bottom:16px">
        <div class="segmented" role="group" aria-label="Paper type" id="presetPick">
          <button type="button" data-p="mid" aria-pressed="true">Mid-semester</button><button type="button" data-p="end" aria-pressed="false">End-semester</button><button type="button" data-p="quiz" aria-pressed="false">Class test</button></div>
        <label class="field grow"><span>Exam title</span><input id="examName"></label>
        <label class="field" style="width:160px"><span>Duration</span><input id="duration"></label>
      </div>
      <table class="blueprint"><thead><tr><th>Section</th><th>Title</th><th>Questions</th><th>Marks each</th><th>Bloom's levels</th><th>Choice</th><th>Style</th><th></th></tr></thead><tbody id="bpRows"></tbody></table>
      <div class="row" style="margin-top:10px;justify-content:space-between"><button class="btn ghost small" id="addSec" type="button">Add section</button><b id="totalMarks"></b></div>
    </div>
    <div class="panel"><div class="grid-2"><div id="scope"></div>
      <div><div class="field" style="margin-bottom:12px"><span>Difficulty mix</span>
        <div class="row">${["easy", "medium", "hard"].map((d, i) => `<label class="field" style="width:96px">${d[0].toUpperCase() + d.slice(1)} %<input type="number" min="0" max="100" step="10" data-diff="${d}" value="${[30, 50, 20][i]}"></label>`).join("")}</div></div>
        <label class="field"><span>Instructions for the examiner</span><textarea id="extra" rows="3" placeholder="e.g. Include at least two numerical problems; avoid questions on Unit 1."></textarea></label></div></div>
      <div class="row" style="margin-top:16px"><button class="btn" id="gen">Generate paper</button><span class="small muted">Takes 1–3 minutes with a real model: each section is written from targeted passages.</span></div>
    </div>
    <div class="panel"><h2>Previous papers</h2><ul class="list" id="prev"></ul></div>`);
  const getScope = await scopePicker($("#scope"));

  const drawRows = () => {
    $("#examName").value = bp.exam_name; $("#duration").value = bp.duration;
    $("#bpRows").innerHTML = bp.sections.map((s, i) => `<tr data-i="${i}">
      <td><input data-k="name" value="${esc(s.name)}" aria-label="Section name"></td><td><input data-k="title" value="${esc(s.title || "")}" aria-label="Section title"></td>
      <td class="num"><input type="number" min="1" max="30" data-k="count" value="${s.count}" aria-label="Number of questions"></td>
      <td class="num"><input type="number" min="1" max="50" step="0.5" data-k="marks" value="${s.marks}" aria-label="Marks each"></td>
      <td><div class="bloom-pick">${BLOOMS.map((b) => `<button type="button" data-b="${b}" aria-pressed="${s.bloom.includes(b)}" title="${b}">${BL[b]}</button>`).join("")}</div></td>
      <td><select data-k="choice" aria-label="Choice"><option value="none" ${s.choice === "none" ? "selected" : ""}>Answer all</option><option value="either_or" ${s.choice === "either_or" ? "selected" : ""}>Either / or</option></select></td>
      <td><select data-k="type" aria-label="Style">${["short", "long", "numerical", "mixed"].map((t) => `<option ${s.type === t ? "selected" : ""}>${t}</option>`).join("")}</select></td>
      <td><button type="button" class="btn danger" data-rm aria-label="Remove section">✕</button></td></tr>`).join("");
    $("#totalMarks").textContent = `Total: ${bp.sections.reduce((a, s) => a + s.count * s.marks, 0)} marks`;
  };
  drawRows();
  $("#bpRows").addEventListener("input", (e) => {
    const tr = e.target.closest("tr"), s = bp.sections[+tr.dataset.i], k = e.target.dataset.k;
    if (!k) return;
    s[k] = ["count", "marks"].includes(k) ? +e.target.value : e.target.value;
    $("#totalMarks").textContent = `Total: ${bp.sections.reduce((a, s) => a + s.count * s.marks, 0)} marks`;
  });
  $("#bpRows").addEventListener("click", (e) => {
    const tr = e.target.closest("tr"); if (!tr) return;
    const s = bp.sections[+tr.dataset.i];
    if (e.target.dataset.b) {
      const b = e.target.dataset.b;
      s.bloom = s.bloom.includes(b) ? s.bloom.filter((x) => x !== b) : [...s.bloom, b].sort((a, c) => BLOOMS.indexOf(a) - BLOOMS.indexOf(c));
      if (!s.bloom.length) s.bloom = [b];
      drawRows();
    } else if (e.target.hasAttribute("data-rm") && bp.sections.length > 1) { bp.sections.splice(+tr.dataset.i, 1); drawRows(); }
  });
  $("#addSec").onclick = () => { bp.sections.push({ name: `Section ${String.fromCharCode(65 + bp.sections.length)}`, title: "", count: 2, marks: 5, bloom: ["Apply"], choice: "none", type: "long" }); drawRows(); };
  $$("#presetPick button").forEach((b) => b.onclick = () => {
    $$("#presetPick button").forEach((x) => x.setAttribute("aria-pressed", "false")); b.setAttribute("aria-pressed", "true");
    presetKey = b.dataset.p; bp = structuredClone(presets[presetKey]); drawRows();
  });
  $("#gen").onclick = async () => {
    bp.exam_name = $("#examName").value; bp.duration = $("#duration").value;
    const mix = Object.fromEntries($$("[data-diff]").map((i) => [i.dataset.diff, +i.value / 100]));
    $("#gen").disabled = true;
    try {
      const art = await runJob(api(`/api/courses/${state.course.id}/exam`, { json: { blueprint: bp, difficulty_mix: mix, instructions: $("#extra").value, ...getScope() } }), $("#gen").closest(".panel"), "Planning the paper");
      go("paper", art.id);
    } catch (e) { toast(e.message, "error"); $("#gen").disabled = false; }
  };
  listArtifacts("exam", $("#prev"), "paper");
}

async function listArtifacts(kind, ul, view) {
  const arts = await api(`/api/courses/${state.course.id}/artifacts?kind=${kind}`);
  ul.innerHTML = arts.length ? arts.map((a) => `<li><div class="grow"><div class="title"><a href="#/c/${state.course.id}/${view}/${a.id}">${esc(a.title)}</a></div><div class="small muted">${fmtDate(a.created_at)}</div></div><button class="btn danger" data-del="${a.id}">Delete</button></li>`).join("") : `<li class="muted">Nothing generated yet.</li>`;
  $$("[data-del]", ul).forEach((b) => b.onclick = async () => { if (confirmDelete("this item")) { await api(`/api/artifacts/${b.dataset.del}`, { method: "DELETE" }); listArtifacts(kind, ul, view); } });
}

async function showPaper(artId) {
  const art = await api(`/api/artifacts/${artId}`);
  const paper = art.payload;
  let showKey = false;
  const p = page(esc(art.title), "", `
    <label class="check"><input type="checkbox" id="keyToggle"> Show answer key</label>
    <a class="btn ghost" href="/api/artifacts/${artId}/export?format=docx">Word paper</a>
    <a class="btn ghost" href="/api/artifacts/${artId}/export?format=docx&key=true">Word answer key</a>
    <button class="btn ghost" onclick="window.print()">Print / PDF</button>
    <a class="btn ghost" href="#/c/${state.course.id}/paper">New paper</a>`);
  const wrap = document.createElement("div");
  wrap.className = "split";
  p.append(wrap);
  const draw = () => {
    const r = paper.report;
    wrap.innerHTML = `<article class="paper" id="paperSheet">
      <header class="paper-head"><h2>${esc(paper.exam_name.toUpperCase())}</h2><div>${esc(paper.course.code)} ${esc(paper.course.name)}</div>
        <div class="paper-meta"><span>Duration: ${esc(paper.duration)}</span><span>Max. Marks: ${paper.total_marks}</span></div></header>
      ${paper.instructions?.length ? `<b>Instructions to candidates</b><ol class="instr">${paper.instructions.map((i) => `<li>${esc(i)}</li>`).join("")}</ol>` : ""}
      ${paper.sections.map((s, si) => `<h3>${esc(s.name)}: ${esc(s.title || "")} (${s.count} × ${s.marks} = ${s.count * s.marks} marks)</h3>
        <table class="qtable"><thead><tr><th>Q.No</th><th>Question</th><th>Marks</th><th>CO</th><th>BL</th></tr></thead><tbody>
        ${s.questions.map((q, qi) => `${q.alt === "b" ? `<tr class="or"><td colspan="5">OR</td></tr>` : ""}<tr>
          <td class="c">${q.number}${q.alt ? `(${q.alt})` : ""}</td>
          <td><div class="md qt">${renderMarkdown(q.text)}</div>${(q.sub_parts || []).map((sp) => `<div class="q-sub">(${esc(sp.label)}) ${renderMarkdown(sp.text).replace(/^<p>|<\/p>\s*$/g, "")} [${sp.marks}]</div>`).join("")}
            ${showKey ? `<div class="q-key"><b>Answer:</b> <div class="md">${renderMarkdown(q.answer_key)}</div>${q.marking_scheme?.length ? `<b>Marking scheme</b><ul>${q.marking_scheme.map((m) => `<li>${esc(m.point)} — ${m.marks}</li>`).join("")}</ul>` : ""}
              ${q.citations?.length ? `<div class="small muted">From: ${q.citations.map((c) => `${esc(c.filename)} ${c.unit_label} ${esc(c.pages)}`).join("; ")}</div>` : ""}<div class="small muted">Topic: ${esc(q.topic)} · ${esc(q.difficulty)}</div></div>` : ""}
            <div class="q-tools"><button data-regen="${si},${qi}">Replace question</button><button data-practice="${si},${qi}">Practise this answer</button></div></td>
          <td class="c">${q.marks}</td><td class="c">${esc(q.co)}</td><td class="c">${BL[q.bloom] || ""}</td></tr>`).join("")}</tbody></table>`).join("")}
      <p class="small" style="margin-top:14px"><i>BL — Bloom's taxonomy level: L1 Remember · L2 Understand · L3 Apply · L4 Analyze · L5 Evaluate · L6 Create</i></p>
    </article>
    <aside class="panel report no-print"><h3>Paper review</h3>
      ${r.warnings.map((w) => `<div class="warn">${esc(w)}</div>`).join("") || `<p class="small muted">Balanced across levels and topics.</p>`}
      <h4>Marks by Bloom's level</h4><dl>${Object.entries(r.bloom_pct).map(([k, v]) => `<dt>${k}</dt><dd>${v}%</dd><div class="bar"><i style="width:${v}%"></i></div>`).join("")}</dl>
      <h4>Marks by difficulty</h4><dl>${Object.entries(r.difficulty_pct).map(([k, v]) => `<dt>${k[0].toUpperCase() + k.slice(1)}</dt><dd>${v}%</dd>`).join("")}</dl>
      <h4>Marks by topic</h4><dl>${Object.entries(r.topic_marks).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>
      ${Object.keys(r.co_pct).length ? `<h4>Course outcomes</h4><dl>${Object.entries(r.co_pct).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}%</dd>`).join("")}</dl>` : ""}
    </aside>`;
    typeset(wrap);
    $$("[data-regen]", wrap).forEach((b) => b.onclick = async () => {
      const [si, qi] = b.dataset.regen.split(",").map(Number);
      const instruction = prompt("Optional: what should the new question do differently?", "") ?? null;
      if (instruction === null) return;
      b.textContent = "Writing a new question…"; b.disabled = true;
      try { paper.sections[si].questions[qi] = await api(`/api/courses/${state.course.id}/artifacts/${artId}/regenerate`, { json: { section_index: si, question_index: qi, instruction } }); draw(); toast("Question replaced"); }
      catch (e) { toast(e.message, "error"); b.textContent = "Replace question"; b.disabled = false; }
    });
    $$("[data-practice]", wrap).forEach((b) => b.onclick = () => {
      const [si, qi] = b.dataset.practice.split(",").map(Number);
      const q = paper.sections[si].questions[qi];
      sessionStorage.setItem("slcm.evaluate", JSON.stringify({ question: q.text + (q.sub_parts || []).map((s) => ` (${s.label}) ${s.text}`).join(""), marks: q.marks, rubric: q.marking_scheme }));
      go("evaluate");
    });
  };
  draw();
  $("#keyToggle").onchange = (e) => { showKey = e.target.checked; draw(); };
}

// ------------------------------------------------------------------ quiz
async function viewQuiz(artId) {
  if (artId) return playQuiz(artId);
  const dash = await api(`/api/courses/${state.course.id}/dashboard`);
  const p = page("Quiz", "Multiple-choice practice from your material. Every question is checked against the source before you see it, and your results update your topic mastery.");
  p.insertAdjacentHTML("beforeend", `<div class="panel"><div class="grid-2"><div id="scope"></div><div>
      <div class="row" style="margin-bottom:14px"><label class="field" style="width:110px"><span>Questions</span><input type="number" id="n" min="1" max="50" value="10"></label>
      <label class="field"><span>Difficulty</span><select id="diff"><option value="mixed">Mixed</option><option value="easy">Easy</option><option value="medium">Medium</option><option value="hard">Hard</option></select></label></div>
      <label class="field" style="margin-bottom:12px"><span>Focus (optional)</span><input id="query" placeholder="e.g. page replacement numericals"></label>
      <label class="check"><input type="checkbox" id="adaptive" ${dash.mastery.length ? "" : "disabled"}> Target my weakest topics${dash.mastery.length ? ` (${dash.mastery.slice(0, 3).map((m) => esc(m.topic)).join(", ")})` : " — take a quiz first"}</label></div></div>
    <div class="row" style="margin-top:16px"><button class="btn" id="gen">Start quiz</button></div></div>
    <div class="panel"><h2>Previous quizzes</h2><ul class="list" id="prev"></ul></div>`);
  const getScope = await scopePicker($("#scope"));
  $("#gen").onclick = async () => {
    $("#gen").disabled = true;
    try {
      const art = await runJob(api(`/api/courses/${state.course.id}/mcq`, { json: { n: +$("#n").value, difficulty: $("#diff").value, query: $("#query").value || null, adaptive: $("#adaptive").checked, ...getScope() } }), $("#gen").closest(".panel"), "Writing questions");
      if (!art.payload.questions.length) throw new Error("No questions passed verification. Try a broader scope.");
      go("quiz", art.id);
    } catch (e) { toast(e.message, "error"); $("#gen").disabled = false; }
  };
  listArtifacts("mcq_set", $("#prev"), "quiz");
}

async function playQuiz(artId) {
  const art = await api(`/api/artifacts/${artId}`);
  const qs = art.payload.questions;
  const p = page(esc(art.title), "", `<a class="btn ghost" href="/api/artifacts/${artId}/export?format=docx">Word</a><a class="btn ghost" href="/api/artifacts/${artId}/export?format=md">Markdown</a><a class="btn ghost" href="#/c/${state.course.id}/quiz">New quiz</a>`);
  const box = document.createElement("div");
  box.className = "quiz";
  p.append(box);
  const answers = [], marks = [];
  let i = 0, t0 = performance.now();
  const L = "ABCD";
  const show = () => {
    const q = qs[i];
    box.innerHTML = `<div class="q-progress" aria-hidden="true">${qs.map((_, j) => `<i class="${j < i ? (marks[j] ? "ok" : "bad") : j === i ? "cur" : ""}"></i>`).join("")}</div>
      <div class="small muted">Question ${i + 1} of ${qs.length} · ${esc(q.topic)} · ${esc(q.difficulty)}</div>
      <div class="q-text md">${renderMarkdown(q.question)}</div>
      <div role="group" aria-label="Options">${q.options.map((o, j) => `<button class="option" data-j="${j}"><span class="letter">${L[j]}</span><span class="md">${renderMarkdown(o).replace(/^<p>|<\/p>\s*$/g, "")}</span></button>`).join("")}</div>
      <div id="after"></div>`;
    typeset(box);
    $$(".option", box).forEach((b) => b.onclick = () => choose(+b.dataset.j));
  };
  const choose = (j) => {
    const q = qs[i], ok = j === q.answer_index;
    answers.push({ question_id: q.id, chosen_index: j, time_ms: Math.round(performance.now() - t0) });
    marks.push(ok);
    $$(".option", box).forEach((b) => { b.disabled = true; const k = +b.dataset.j; if (k === q.answer_index) b.classList.add("correct"); else if (k === j) b.classList.add("wrong"); });
    const after = $("#after");
    after.innerHTML = `<div class="explain"><b>${ok ? "Correct." : `Not quite — the answer is ${L[q.answer_index]}.`}</b> <span class="md">${renderMarkdown(q.explanation)}</span>
      ${q.citations?.length ? `<div class="small muted">Source: ${q.citations.map((c) => `${esc(c.filename)} ${c.unit_label} ${esc(c.pages)}`).join("; ")}</div>` : ""}</div>
      <button class="btn" id="next">${i + 1 < qs.length ? "Next question" : "See results"}</button>`;
    typeset(after);
    $("#next").onclick = () => { i++; t0 = performance.now(); i < qs.length ? show() : finish(); };
    $("#next").focus();
  };
  const finish = async () => {
    const res = await api(`/api/courses/${state.course.id}/quiz/${artId}/submit`, { json: { answers } });
    const wrong = qs.filter((_, j) => !marks[j]);
    box.innerHTML = `<div class="panel"><div class="score-big">${res.score} / ${res.total}</div><p class="muted">${res.score === res.total ? "Full marks." : `${res.total - res.score} to review.`}</p>
      <h3>Mastery change</h3><ul class="list">${Object.entries(res.mastery_change).map(([t, d]) => `<li><span class="grow">${esc(t)}</span><b style="color:${d >= 0 ? "var(--green)" : "var(--red)"}">${d >= 0 ? "+" : ""}${Math.round(d * 100)}</b></li>`).join("")}</ul>
      ${wrong.length ? `<h3>Review these</h3><ul class="pen-list missing">${wrong.map((q) => `<li>${esc(q.question)} <b>${esc(q.options[q.answer_index])}</b></li>`).join("")}</ul>` : ""}
      <div class="row" style="margin-top:14px"><button class="btn" id="again">Quiz my weak topics</button><a class="btn ghost" href="#/c/${state.course.id}/progress">View progress</a></div></div>`;
    $("#again").onclick = async () => {
      $("#again").disabled = true;
      try { const a = await runJob(api(`/api/courses/${state.course.id}/mcq`, { json: { n: 8, adaptive: true } }), box, "Writing targeted questions"); go("quiz", a.id); }
      catch (e) { toast(e.message, "error"); $("#again").disabled = false; }
    };
  };
  show();
}

// ------------------------------------------------------------------ flashcards
async function viewCards(deckId) {
  const c = state.course;
  const due = await api(`/api/courses/${c.id}/flashcards/due${deckId ? `?deck_id=${deckId}` : ""}`);
  const p = page("Flashcards", "Spaced repetition: cards you find hard come back sooner, easy ones later. Review a little every day.");
  const stage = document.createElement("div");
  p.append(stage);
  let k = 0;
  const showCard = () => {
    if (k >= due.length) {
      stage.innerHTML = `<div class="panel empty"><h2>${due.length ? "Review done for now" : "No cards due"}</h2><p>${due.length ? `You reviewed ${due.length} card${due.length > 1 ? "s" : ""}. The next ones come back on schedule.` : "Generate a deck below, or come back when cards are due."}</p></div>`;
      renderNav("cards");
      return;
    }
    const card = due[k];
    stage.innerHTML = `<p class="small muted" style="text-align:center">${due.length - k} due · ${esc(card.topic)}</p>
      <div class="card-stage"><div class="flash" id="flash" tabindex="0" role="button" aria-label="Flip card">
        <div class="flash-face"><div class="big md">${renderMarkdown(card.front)}</div><span class="hint">Space or click to flip</span></div>
        <div class="flash-face back"><div class="md">${renderMarkdown(card.back)}</div>${card.source?.filename ? `<span class="hint">${esc(card.source.filename)} ${card.source.unit_label} ${esc(card.source.pages)}</span>` : ""}</div></div></div>
      <div class="grades" hidden id="grades">${[[1, "Again", "10 min"], [3, "Hard", "soon"], [4, "Good", "later"], [5, "Easy", "much later"]].map(([g, l, s]) => `<button class="btn ${g === 1 ? "ghost" : ""}" data-g="${g}">${l}<small>${s}</small></button>`).join("")}</div>`;
    typeset(stage);
    const flash = $("#flash");
    const flip = () => { flash.classList.toggle("flipped"); $("#grades").hidden = false; };
    flash.onclick = flip;
    flash.onkeydown = (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); flip(); } };
    flash.focus();
    $$("[data-g]", stage).forEach((b) => b.onclick = async () => {
      await api(`/api/courses/${c.id}/flashcards/${card.id}/review`, { json: { grade: +b.dataset.g } });
      if (+b.dataset.g === 1) due.push(card);
      k++; showCard();
    });
  };
  showCard();
  p.insertAdjacentHTML("beforeend", `<div class="panel" style="margin-top:22px"><h2>Make a deck</h2><div class="grid-2"><div id="scope"></div>
    <div><label class="field" style="width:120px;margin-bottom:12px"><span>Cards</span><input type="number" id="n" min="4" max="60" value="20"></label><button class="btn" id="gen">Generate deck</button></div></div></div>
    <div class="panel"><h2>Decks</h2><ul class="list" id="decks"></ul></div>`);
  const getScope = await scopePicker($("#scope"));
  $("#gen").onclick = async () => {
    $("#gen").disabled = true;
    try { const a = await runJob(api(`/api/courses/${c.id}/flashcards`, { json: { n: +$("#n").value, ...getScope() } }), $("#gen").closest(".panel"), "Writing cards"); toast(`${a.payload.count} cards added`); go("cards", a.id); }
    catch (e) { toast(e.message, "error"); $("#gen").disabled = false; }
  };
  const decks = await api(`/api/courses/${c.id}/artifacts?kind=flashcard_deck`);
  $("#decks").innerHTML = decks.length ? decks.map((d) => `<li><div class="grow"><div class="title"><a href="#/c/${c.id}/cards/${d.id}">${esc(d.title)}</a></div><div class="small muted">${fmtDate(d.created_at)}</div></div><a class="btn ghost small" href="/api/artifacts/${d.id}/export?format=csv" title="Import into Anki: File → Import">Anki CSV</a><button class="btn danger" data-del="${d.id}">Delete</button></li>`).join("") : `<li class="muted">No decks yet.</li>`;
  $$("[data-del]", $("#decks")).forEach((b) => b.onclick = async () => { if (confirmDelete("this deck")) { await api(`/api/artifacts/${b.dataset.del}`, { method: "DELETE" }); go("cards"); render(); } });
}

// ------------------------------------------------------------------ answer check
async function viewEvaluate() {
  const pre = JSON.parse(sessionStorage.getItem("slcm.evaluate") || "null");
  sessionStorage.removeItem("slcm.evaluate");
  const p = page("Answer check", "Write an answer the way you would in the exam. It is marked against your course material — and the marking scheme, if the question came from a generated paper.");
  p.insertAdjacentHTML("beforeend", `<form class="panel" id="evalForm">
      <div class="row" style="margin-bottom:12px"><label class="field grow"><span>Question</span><textarea id="question" rows="2" required>${esc(pre?.question || "")}</textarea></label>
      <label class="field" style="width:100px"><span>Marks</span><input type="number" id="max" min="1" max="50" step="0.5" value="${pre?.marks || 5}"></label></div>
      <label class="field"><span>Your answer</span><textarea id="answer" rows="12" required placeholder="Write from memory — don't copy from the slides."></textarea></label>
      <div class="row" style="margin-top:12px;justify-content:space-between"><span class="small muted" id="wc">0 words</span><button class="btn" id="go">Mark my answer</button></div>
    </form><div id="result"></div>`);
  const rubric = pre?.rubric || null;
  $("#answer").oninput = (e) => { $("#wc").textContent = `${e.target.value.trim().split(/\s+/).filter(Boolean).length} words`; };
  $("#evalForm").onsubmit = async (e) => {
    e.preventDefault();
    $("#go").disabled = true; $("#go").textContent = "Marking…";
    try {
      const r = await api(`/api/courses/${state.course.id}/evaluate`, { json: { question: $("#question").value, answer: $("#answer").value, max_marks: +$("#max").value, rubric } });
      const out = $("#result");
      out.innerHTML = `<div class="panel marked"><div class="row" style="align-items:center;gap:24px"><span class="mark-score">${r.score}<small> / ${r.max_marks}</small></span><p class="grow" style="font-size:var(--t-lg)">${esc(r.verdict)}</p></div>
        ${r.rubric?.length ? `<h3 style="margin-top:18px">Marks awarded</h3><table class="md rubric"><tbody>${r.rubric.map((x) => `<tr><td>${esc(x.criterion)}</td><td>${x.awarded} / ${x.max}</td><td>${esc(x.comment)}</td></tr>`).join("")}</tbody></table>` : ""}
        <div class="grid-2" style="margin-top:12px"><div>${r.strengths?.length ? `<h3>What earned marks</h3><ul class="pen-list good">${r.strengths.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}</div>
        <div>${r.missing_points?.length ? `<h3>Missing</h3><ul class="pen-list missing md">${r.missing_points.map((s) => `<li>${renderMarkdown(s, r.sources).replace(/^<p>|<\/p>\s*$/g, "")}</li>`).join("")}</ul>` : ""}</div></div>
        ${r.misconceptions?.length ? `<h3>Corrections</h3><ul class="pen-list missing">${r.misconceptions.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}
        ${r.improved_answer ? `<h3>A full-marks answer</h3><div class="md" id="improved"></div>` : ""}
        ${r.next_steps?.length ? `<h3>Next</h3><ul>${r.next_steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}</div>`;
      if (r.improved_answer) md($("#improved"), r.improved_answer, r.sources);
      out.scrollIntoView({ behavior: "smooth" });
    } catch (err) { toast(err.message, "error"); } finally { $("#go").disabled = false; $("#go").textContent = "Mark my answer"; }
  };
}

// ------------------------------------------------------------------ notes
async function viewNotes(artId) {
  if (artId) {
    const art = await api(`/api/artifacts/${artId}`);
    const p = page(esc(art.title), "", `<a class="btn ghost" href="/api/artifacts/${artId}/export?format=docx">Word</a><a class="btn ghost" href="/api/artifacts/${artId}/export?format=md">Markdown</a><button class="btn ghost" onclick="window.print()">Print / PDF</button><a class="btn ghost" href="#/c/${state.course.id}/notes">All notes</a>`);
    const body = document.createElement("article");
    body.className = "panel md"; p.append(body);
    md(body, art.payload.markdown, art.payload.sources);
    body.addEventListener("click", (e) => { const b = e.target.closest(".cite"); if (!b) return; const s = art.payload.sources.find((x) => x.tag === b.dataset.tag); if (s) toast(`${s.filename}, ${s.unit_label} ${s.pages}${s.heading ? " — " + s.heading : ""}`); });
    return;
  }
  const p = page("Notes", "Revision notes, a one-page cheat sheet or a glossary — written from your material, with citations back to the slides.");
  p.insertAdjacentHTML("beforeend", `<div class="panel"><div class="grid-2"><div id="scope"></div><div>
    <div class="field" style="margin-bottom:14px"><span>Format</span><div class="segmented" role="group" id="kindPick"><button type="button" data-k="summary" aria-pressed="true">Revision notes</button><button type="button" data-k="cheatsheet" aria-pressed="false">Cheat sheet</button><button type="button" data-k="glossary" aria-pressed="false">Glossary</button></div></div>
    <button class="btn" id="gen">Write notes</button></div></div></div><div class="panel"><h2>Saved notes</h2><ul class="list" id="prev"></ul></div>`);
  let kind = "summary";
  $$("#kindPick button").forEach((b) => b.onclick = () => { $$("#kindPick button").forEach((x) => x.setAttribute("aria-pressed", "false")); b.setAttribute("aria-pressed", "true"); kind = b.dataset.k; });
  const getScope = await scopePicker($("#scope"));
  $("#gen").onclick = async () => {
    $("#gen").disabled = true;
    try { const a = await runJob(api(`/api/courses/${state.course.id}/summary`, { json: { kind, ...getScope() } }), $("#gen").closest(".panel"), "Reading"); go("notes", a.id); }
    catch (e) { toast(e.message, "error"); $("#gen").disabled = false; }
  };
  listArtifacts("summary", $("#prev"), "notes");
}

// ------------------------------------------------------------------ past papers
async function viewPastPapers(artId) {
  const c = state.course;
  const papers = state.docs.filter((d) => d.kind === "past_paper");
  const p = page("Past papers", "Find out what your examiners actually ask: topic frequency across years, important topics never asked yet, and likely questions.",
    papers.some((d) => d.status === "ready") ? `<button class="btn" id="analyze">Analyse ${papers.length} paper${papers.length > 1 ? "s" : ""}</button>` : "");
  if (!papers.length) {
    p.insertAdjacentHTML("beforeend", `<div class="panel empty"><h2>No past papers uploaded</h2><p>Upload previous Mid-Sem or End-Sem papers with “Upload as: Past paper”. They are kept separate from lecture material, so they never pollute answers.</p><a class="btn" href="#/c/${c.id}/materials">Upload past papers</a></div>`);
    return;
  }
  const out = document.createElement("div");
  p.append(out);
  const draw = (art) => {
    const d = art.payload, max = Math.max(1, ...d.topic_stats.map((s) => s.questions));
    out.innerHTML = `<div class="grid-2"><div class="panel"><h2>Most-asked topics</h2><dl class="report" style="display:block">${d.topic_stats.map((s) => `<div style="margin-bottom:10px"><b>${esc(s.topic)}</b><div class="small muted">${s.questions} question${s.questions > 1 ? "s" : ""}, ${s.marks} marks, in ${s.papers_pct}% of papers</div><div class="bar"><i style="width:${(100 * s.questions) / max}%"></i></div></div>`).join("")}</dl></div>
      <div class="panel"><h2>Never asked yet</h2>${d.never_asked.length ? `<p class="small muted">Important topics in your syllabus that haven't appeared — examiners often rotate to these.</p><div class="chips">${d.never_asked.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : `<p class="muted">Build the topic map to see gaps.</p>`}
        <h2 style="margin-top:20px">Advice</h2><ul>${d.advice.map((a) => `<li>${esc(a)}</li>`).join("")}</ul></div></div>
      <div class="panel"><h2>Likely questions</h2><p class="small muted">Predictions from patterns, not certainties. Practise them with Answer check.</p><ul class="list">${d.predictions.map((q, i) => `<li><div class="grow"><div><b>${esc(q.question)}</b> <span class="small muted">[${q.marks ?? "?"} marks]</span></div><div class="small muted">${esc(q.topic)} — ${esc(q.reason)}</div></div><button class="btn ghost small" data-pr="${i}">Practise</button></li>`).join("")}</ul></div>
      <div class="panel"><h2>Questions found</h2>${d.papers.map((pp) => `<h3>${esc(pp.exam || pp.filename)} ${esc(pp.year)}</h3><ol class="small">${pp.questions.map((q) => `<li>${esc(q.text)} <span class="muted">— ${esc(q.topic)}${q.marks ? `, ${q.marks}M` : ""}</span></li>`).join("")}</ol>`).join("")}</div>`;
    $$("[data-pr]", out).forEach((b) => b.onclick = () => { const q = d.predictions[+b.dataset.pr]; sessionStorage.setItem("slcm.evaluate", JSON.stringify({ question: q.question, marks: q.marks || 5 })); go("evaluate"); });
  };
  const prev = await api(`/api/courses/${c.id}/artifacts?kind=past_paper_analysis`);
  const target = artId || prev[0]?.id;
  if (target) draw(await api(`/api/artifacts/${target}`));
  else out.innerHTML = `<div class="panel empty"><h2>Ready to analyse</h2><p>Tip: build the topic map first so questions are matched to your syllabus topics.</p></div>`;
  $("#analyze")?.addEventListener("click", async (e) => {
    e.target.disabled = true;
    try { draw(await runJob(api(`/api/courses/${c.id}/past-papers/analyze`, { method: "POST" }), p, "Reading papers")); }
    catch (err) { toast(err.message, "error"); } finally { e.target.disabled = false; }
  });
}

// ------------------------------------------------------------------ plan
async function viewPlan(artId) {
  const c = state.course;
  const p = page("Study plan", "A day-by-day plan to your exam date, weighted by topic importance and how well you know each topic. Rebuild it after quizzes — it adapts.");
  const soon = new Date(Date.now() + 14 * 864e5).toISOString().slice(0, 10);
  p.insertAdjacentHTML("beforeend", `<form class="panel row" id="planForm">
    <label class="field"><span>Exam</span><input id="ename" value="End-Semester Exam"></label>
    <label class="field"><span>Exam date</span><input type="date" id="edate" value="${soon}" required></label>
    <label class="field" style="width:120px"><span>Hours per day</span><input type="number" id="hours" min="0.5" max="16" step="0.5" value="2"></label>
    <button class="btn">Build plan</button></form><div id="planOut"></div>`);
  const draw = (art) => {
    const d = art.payload;
    $("#planOut").innerHTML = `<div class="panel">${d.warning ? `<div class="warn">${esc(d.warning)}</div>` : ""}
      <p class="small muted">Priority topics: ${d.priority_topics.map(esc).join(", ")}</p>
      ${d.days.map((day) => `<div class="plan-day"><div class="d">${day.weekday}<small>${day.date}</small></div><div>${day.sessions.length ? day.sessions.map((s) => `<div class="session ${s.activity === "Mock exam" ? "mock" : ""}"><span class="act">${esc(s.activity)}</span><span>${esc(s.topic)} <span class="muted">— ${esc(s.detail)}</span></span></div>`).join("") : `<span class="small muted">Rest / buffer</span>`}</div><div class="small muted">${day.minutes ? `${Math.floor(day.minutes / 60)}h ${day.minutes % 60}m` : ""}</div></div>`).join("")}
      <div class="plan-day exam"><div class="d">Exam<small>${d.exam_date}</small></div><div><b>${esc(d.exam_name)}</b></div><div></div></div></div>`;
  };
  $("#planForm").onsubmit = async (e) => {
    e.preventDefault();
    try { await loadTopics(); if (!state.topics.count) throw new Error("Build the topic map first (Course → Topics)."); draw(await api(`/api/courses/${c.id}/plan`, { json: { exam_date: $("#edate").value, hours_per_day: +$("#hours").value, exam_name: $("#ename").value } })); }
    catch (err) { toast(err.message, "error"); }
  };
  const prev = await api(`/api/courses/${c.id}/artifacts?kind=plan`);
  if (artId || prev[0]) draw(await api(`/api/artifacts/${artId || prev[0].id}`));
}

// ------------------------------------------------------------------ progress
async function viewProgress() {
  const c = state.course;
  const d = await api(`/api/courses/${c.id}/dashboard`);
  const p = page("Progress", "Mastery per topic, from your quiz answers and flashcard reviews. Wrong answers on easy questions count more than wrong answers on hard ones.");
  if (!d.total_attempts) {
    p.insertAdjacentHTML("beforeend", `<div class="panel empty"><h2>No practice yet</h2><p>Take a quiz to see which topics you've mastered and which need work.</p><a class="btn" href="#/c/${c.id}/quiz">Take a quiz</a></div>`);
    return;
  }
  p.insertAdjacentHTML("beforeend", `<div class="panel kv"><div><b>${d.total_attempts}</b>questions answered</div><div><b>${pct(d.overall_accuracy)}</b>accuracy</div><div><b>${d.mastery.length}</b>topics practised</div><div><b>${d.cards_due}</b>flashcards due</div></div>
    <div class="grid-2" style="margin-top:16px"><div class="panel"><h2>Study next</h2><p class="small muted">Importance × knowledge gap.</p><ul class="list">${d.study_next.map((s) => `<li><span class="grow"><b>${esc(s.topic)}</b><br><span class="small muted">mastery ${pct(s.mastery)} · importance ${s.importance}/5</span></span><button class="btn ghost small" data-t="${esc(s.topic)}">Quiz this</button></li>`).join("")}</ul></div>
    <div class="panel"><h2>Not practised yet</h2>${d.untested_topics.length ? `<div class="chips">${d.untested_topics.map((t) => `<button class="chip" data-t="${esc(t)}">${esc(t)}</button>`).join("")}</div>` : `<p class="muted">You've practised every topic.</p>`}</div></div>
    <div class="panel"><h2>All topics</h2><ul class="list">${d.mastery.map((m) => `<li><span class="grow">${esc(m.topic)}</span><span class="small muted" style="width:150px">${m.attempts} answers · ${pct(m.accuracy)} right</span><div class="meter ${m.score < 0.45 ? "weak" : m.score < 0.7 ? "mid" : ""}" style="width:140px"><i style="width:${pct(m.score)}"></i></div></li>`).join("")}</ul></div>`);
  $$("[data-t]", p).forEach((b) => b.onclick = () => { sessionStorage.setItem("slcm.topics", JSON.stringify([b.dataset.t])); go("quiz"); });
}

// ------------------------------------------------------------------ boot
const VIEWS = { ask: viewAsk, materials: viewMaterials, topics: viewTopics, paper: viewPaper, quiz: viewQuiz, cards: viewCards,
  evaluate: viewEvaluate, notes: viewNotes, pastpapers: viewPastPapers, plan: viewPlan, progress: viewProgress };

$("#coursePicker").onchange = (e) => { location.hash = e.target.value ? `#/c/${e.target.value}/ask` : "#/"; };
// Safety net: any action that fails without its own handler still tells the user what happened.
window.addEventListener("unhandledrejection", (e) => { toast(e.reason?.message || String(e.reason), "error"); e.preventDefault(); });
window.addEventListener("hashchange", render);
(async () => {
  try {
    state.health = await api("/api/health");
    $("#railFoot").innerHTML = `Model <b>${esc(state.health.llm_provider === "mock" ? "offline demo" : state.health.llm_model)}</b><br>Search <b>${state.health.dense_retrieval ? "hybrid" : "keyword"}</b>`;
    if (state.health.llm_provider === "mock") toast("Running in offline demo mode. Add an LLM key in .env for real answers.");
    else if (!state.health.has_api_key && state.health.llm_provider !== "ollama") {
      document.body.insertAdjacentHTML("afterbegin", `<div class="setup-banner" role="alert">No API key is set for <b>${esc(state.health.llm_provider)}</b>, so answers and generators will fail. Add <code>LLM_API_KEY=…</code> to the <code>.env</code> file in the project folder, then restart the app.</div>`);
    }
  } catch {}
  await refreshCourses();
  render();
})();
