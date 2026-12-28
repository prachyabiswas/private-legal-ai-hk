"use strict";
// Every word of a paper goes into the page as text, never as HTML, so a hostile paper cannot change the page.
const $ = (id) => document.getElementById(id), main = $("main");
let me = null, asking = null, withheld = false, picture = null, timer = null;
let view = 0;   // goes up with every change of the page, so that a slow reply never lands in a later one, or in the session of another person

function el(tag, props = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k in e && typeof v !== "string") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return e;
}
const button = (words, kind, onclick, more = {}) => el("button", { type: "button", class: kind, onclick, ...more }, words);
const day = (d) => !d ? "date unknown" : new Date(d + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const at = (ts) => new Date(ts * 1000).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });
const badges = (list) => list.map(([words, kind]) => el("span", { class: `badge ${kind}` }, words));

function say(words, bad = false) {
  clearTimeout(say.timer);
  $("say").textContent = words;
  $("say").className = bad ? "bad" : "";
  say.timer = setTimeout(() => { $("say").textContent = ""; }, bad ? 7000 : 4000);
}

// ---- talking to the server ----
const head = (more = {}) => ({ "X-Session": me ? me.token : "", ...more });
async function call(path, body, more = {}) {
  let r;
  const mine = me;
  try {
    r = await fetch("/api/" + path, body === undefined ? { headers: head(), cache: "no-store", ...more } : { method: "POST", headers: head({ "Content-Type": "application/json" }), body: body instanceof Blob ? body : JSON.stringify(body), ...more });
  } catch { if (me === mine) end("The connection to the server has ended."); throw new Error(""); }
  if (me !== mine) throw new Error("");   // a reply to the session before this one
  if (r.status === 401) { end(); throw new Error(""); }
  if (!r.ok) { const x = await r.json().catch(() => ({ why: "the server had an error" })); throw Object.assign(new Error(x.why), x); }
  return r;
}
const ask = async (path, body) => (await call(path, body)).json();
const attempt = (run) => async (...args) => { try { return await run(...args); } catch (e) { if (e.message) say(e.message[0].toUpperCase() + e.message.slice(1), true); } };

const openTab = () => document.querySelector(".tabs [aria-selected=true]")?.textContent;
const holdsText = () => me.role !== "risk" || openTab() === "Records";   // the other pages of the risk partner hold names and numbers only

/** Every two seconds: is the access still there? If not, or if nobody answers, nothing of the matter stays on the page.
    A withdrawal can hold the reply back for some seconds. After one second the page covers itself until the reply is there. */
async function check() {
  if (!me || check.busy) return;
  const mine = me;
  check.busy = true;
  const cover = setTimeout(() => { if (me && me === mine && holdsText()) { main.classList.add("wait"); say("Your access is being checked"); } }, 1000);
  try {
    const x = await (await call("session", undefined, { signal: AbortSignal.timeout(20000) })).json();
    if (me !== mine) return;
    if (me.role === "lawyer") {
      const before = String([me.matters, me.closed]);
      [me.matters, me.closed] = [x.matters, x.closed];
      if (me.matter && !me.matters.includes(me.matter)) shut(me.matter);
      else if (choose.open && before !== String([me.matters, me.closed])) pickMatter();
    } else {   // an open record holds the question, the answer and the names of papers
      const gone = x.withdrawn.filter((m) => !me.withdrawn.includes(m));
      me.withdrawn = x.withdrawn;
      if (gone.length && (me.role === "partner" || openTab() === "Records")) { again(); say(`${gone.join(", ")} was withdrawn. Nothing of it is on this page any more`); }
    }
    check.last = performance.now();
  } catch { if (me && me === mine) end("The connection to the server has ended."); }
  finally { clearTimeout(cover); check.busy = false; main.classList.remove("wait"); }
}
setInterval(check, 2000);
document.addEventListener("visibilitychange", () => {   // a browser slows the clock of a hidden tab down, so its page can be old
  if (me && !document.hidden && performance.now() - (check.last || 0) > 5000) main.classList.add("wait");
  check();
});
window.addEventListener("pageshow", (e) => { if (e.persisted) end(); });

function clear() {
  if (asking) asking.abort();
  if (picture) URL.revokeObjectURL(picture);
  clearInterval(timer);
  asking = picture = beside.now = null;
  withheld = false;
  choose.open = false;
  view++;
  main.classList.remove("wait");
  main.replaceChildren();
}
function end(why = "Your access has ended.") {
  const writing = asking || withheld;
  me = null;
  clear();
  $("top").hidden = true;
  document.title = "Access ended";
  main.append(el("div", { class: "ended" }, el("h1", { tabindex: "-1" }, why), el("p", {}, `${writing ? "The answer that was being written is not shown. " : ""}Nothing of the matter is on this page any more.`), button("Sign in again", "do", signIn)));
  main.querySelector("h1").focus();
}
function shut(matter) {
  const writing = asking || withheld;
  me.matter = null;
  clear();
  bar(null);
  main.append(el("div", { class: "ended" }, el("h1", { tabindex: "-1" }, `${matter} is closed to you now.`), el("p", {}, `${writing ? "The answer that was being written is not shown. " : ""}Nothing of it is on this page any more.`), button("Choose another matter", "do", choose)));
  main.querySelector("h1").focus();
}

// ---- sign-in, and the choice of a matter ----
function bar(tab, small) {
  $("top").hidden = false;
  $("tab").hidden = !tab;
  $("tab").replaceChildren(tab || "", small ? el("span", {}, small) : "");
  $("who").replaceChildren(el("span", {}, me.user + (me.team ? `, ${me.team}` : "")), me.role === "lawyer" && tab ? button("Change matter", "", choose) : "", button("Sign out", "", attempt(async () => { await call("sign-out", {}); me = null; signIn(); })));
}
const signIn = attempt(async () => {
  clear();
  $("top").hidden = true;
  document.title = "Private legal assistant";
  const mine = view, r = await fetch("/api/people", { cache: "no-store" }).catch(() => null);
  if (mine !== view) return;
  if (!r || !r.ok) {
    main.append(el("div", { class: "ended" }, el("h1", {}, "The server does not answer."), el("p", {}, "Start it again in the terminal. The address of the page can change."), button("Try again", "do", signIn)));
    return;
  }
  const x = await r.json(), teams = [...new Set(x.lawyers.map((p) => p.team))];
  const list = el("select", { "aria-label": "Who is working" },
    teams.map((t) => el("optgroup", { label: t }, x.lawyers.filter((p) => p.team === t).map((p) => el("option", {}, p.user)))),
    el("optgroup", { label: "Partners" }, x.partners.map((p) => el("option", {}, p.user)), el("option", {}, x.risk)));
  const go = attempt(async () => {
    const x = await ask("sign-in", { user: list.value });
    if (me || !list.isConnected) return;   // a double click
    me = x;
    ({ lawyer: choose, partner: partnerRoom, risk: riskRoom })[me.role]();
  });
  list.onkeydown = (e) => { if (e.key === "Enter") go(); };
  main.append(el("div", { class: "door" }, el("h1", {}, "Who is working?"), list, button("Sign in", "do", go),
    el("p", { class: "soft gap" }, "This is a demo sign-in without a password. In the firm, the staff directory does this."),
    el("p", { class: "soft" }, x.model === "none" ? "No model is running: an answer is the best matching clause or sentence." : `Model: ${x.model}, on this computer.`)));
  list.focus();
});
async function choose() {
  await check();
  if (me) pickMatter();
}
function pickMatter() {
  me.matter = null;
  clear();
  choose.open = true;
  bar(null);
  main.append(el("div", { class: "door" }, el("h1", {}, me.matters.length ? "Which matter?" : "No matter is open to you."),
    el("div", { class: "files" }, me.matters.map((m) => button(m, "", attempt(() => desk(m))))),
    me.closed.map((m) => el("p", { class: "soft gap" }, `${m} is closed to you because of a conflict, until the risk partner decides.`))));
  const first = main.querySelector(".files button");
  if (first) first.focus();
}

// ---- the desk of a lawyer ----
const JOBS = { "": ["Question", "What is the current indemnity cap?"], risk: ["Risk note", "clause 9.2"], advice: ["Advice note", "Can a contract limit liability for negligence?"], issues: ["Issues", ""], chronology: ["Chronology", ""] };
async function desk(matter) {
  const mine = view, x = await ask("matter", { matter });
  if (mine !== view) return;
  me.matter = matter;
  clear();
  bar(matter, me.team);
  let job = "";
  const words = el("textarea", { rows: 2, "aria-label": "Question or clause", placeholder: JOBS[""][1] }), old = el("input", { type: "checkbox" }), chinese = el("input", { type: "checkbox" });
  const oldLine = el("label", { class: "check" }, old, "Include old drafts"), chineseLine = el("label", { class: "check" }, chinese, "In Chinese (中文)"), go = button("Ask", "do", () => send());
  const jobs = Object.entries(JOBS).map(([key, [name]]) => button(name, "", () => {
    job = key;
    jobs.forEach((b, i) => b.setAttribute("aria-pressed", Object.keys(JOBS)[i] === job));
    words.placeholder = JOBS[job][1];
    words.parentNode.firstChild.hidden = !JOBS[job][1];
    oldLine.hidden = Boolean(job);
    chineseLine.hidden = Boolean(JOBS[job][1]);   // with words of the lawyer, their language counts
    go.textContent = job ? `Write the ${JOBS[job][0].toLowerCase()}` : "Ask";
  }));
  const said = el("div"), paper = el("section", { id: "paper", tabindex: "0", "aria-label": "Page of the paper" });
  words.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
  main.append(el("div", { class: "desk" }, el("section", {}, el("div", { class: "jobs" }, jobs), el("div", { class: "ask" }, words, go), oldLine, chineseLine, said), paper));
  jobs[0].click();
  papers(paper, x.papers);
  words.focus();
  const send = attempt(async () => {
    if (asking) return;
    if (!job && !words.value.trim()) words.value = JOBS[""][1];
    said.replaceChildren();
    papers(paper, x.papers);
    withheld = false;
    go.disabled = true;
    const mine = asking = new AbortController();
    try { await answer(said, paper, x.papers, { question: JOBS[job][1] ? words.value : chinese.checked ? "中文" : "", job, old: old.checked && !job }, mine); }
    finally { if (asking === mine) asking = null; go.disabled = false; clearInterval(timer); }
  });
}
function papers(paper, list) {
  paper.replaceChildren(el("h2", {}, "Papers of this matter"), el("table", {}, el("thead", {}, el("tr", {}, ["No.", "Paper", "Date", "Status"].map((h) => el("th", {}, h)))),
    el("tbody", {}, list.map((p) => el("tr", {}, el("td", {}, String(p.number)), el("td", { class: "wide" }, p.name, p.unread ? el("div", { class: "soft" }, p.unread) : null), el("td", { class: "day" }, day(p.date)), el("td", {}, badges(p.badges)))))));
}
async function answer(said, paper, list, question, mine) {
  let r;
  try { r = await fetch("/api/ask", { method: "POST", headers: head({ "Content-Type": "application/json" }), body: JSON.stringify(question), signal: mine.signal }); }
  catch (e) { if (mine.signal.aborted) return; end("The connection to the server has ended."); return; }
  if (r.status === 401) return end();
  if (!r.ok) throw new Error((await r.json()).why);
  const reader = r.body.pipeThrough(new TextDecoderStream()).getReader(), writing = el("div", { class: "writing" });
  let rest = "", read = null;
  for (;;) {
    let part;
    try { part = await reader.read(); } catch { part = { done: true }; }
    if (mine.signal.aborted) return;
    if (part.done) {   // the last line never came
      withheld = true;
      writing.remove();
      said.append(box("The answer did not arrive.", "stop"));
      return check();
    }
    const lines = (rest + part.value).split("\n");
    rest = lines.pop();
    for (const x of lines.filter(Boolean).map((l) => JSON.parse(l))) {
      if (x.kind === "sources") {
        const start = performance.now() - x.seconds * 1000, clock = el("span");
        said.append(read = el("details", { class: "read gap", open: true }, el("summary", {}, el("strong", {}, `${x.sources.length} source${x.sources.length === 1 ? "" : "s"}`), ` read before the answer, after ${x.seconds.toFixed(1)} s`), sources(x.sources)));
        if (question.job !== "chronology") {
          writing.append(el("i"), clock, button("Stop", "plain", attempt(() => { mine.byHand = true; return call("stop", {}); })));
          said.append(writing);
          const tick = () => { clock.textContent = `The answer is being written, ${((performance.now() - start) / 1000).toFixed(0)} s`; };
          tick(); timer = setInterval(tick, 500);
        }
      } else {
        clearInterval(timer);
        writing.remove();
        if (read && x.kind === "answer") read.open = false;   // the answer comes to the top. One click shows them again
        if (x.kind === "answer") show(said, paper, list, x);
        else if (x.kind === "stopped" && mine.byHand) said.append(box("Stopped. No answer is shown.", "stop"));
        else if (x.kind === "failed") said.append(box(`${x.why[0].toUpperCase()}${x.why.slice(1)}.`, "stop"));
        else { withheld = true; said.append(box("The answer is not shown, because your access has ended.", "stop")); await check(); }
        return;
      }
    }
  }
}
const box = (words, kind = "", ...more) => el("div", { class: `box ${kind}` }, el("p", {}, words), ...more);
const sources = (list) => el("ul", { class: "sources" }, list.map((s) => el("li", {}, el("div", {}, el("div", { class: "name" }, (s.number ? `${s.number}. ` : "") + s.name), el("div", { class: "soft" }, [...s.places, day(s.date)].join(", "))), el("div", {}, badges(s.badges)))));

function show(said, paper, list, x) {
  const claims = [], open = attempt(async (n, clicked) => {
    claims.forEach((c, i) => c.setAttribute("aria-current", i === n));
    await beside(paper, list, x.claims[n], n, clicked);
  });
  const claim = (c, n) => claims[n] = el("button", { type: "button", class: "claim", onclick: () => open(n, true) }, el("div", { class: "text" }, c.date ? `${c.date}: ` : "", c.text), el("div", { class: "quote" }, el("mark", {}, c.quote)), el("div", { class: "from" }, `${c.source}, ${day(c.dated)}`), badges(c.badges));
  said.append(el("h2", { class: "gap" }, x.note ? x.note.title[0] + x.note.title.slice(1).toLowerCase() : "Answer"));
  if (x.note) said.append(el("p", { class: "soft" }, x.note.whose + "."));
  if (x.message) said.append(box(x.message));
  if (x.nearby.length) said.append(box("Law that may fit. It was not used for an answer:", "", el("ul", {}, x.nearby.map((n) => el("li", {}, `Cap. ${n.cap}, ${n.section}: ${n.heading}`))), el("p", { class: "soft" }, "Name the section in your question, or write an advice note.")));
  if (x.note && x.note.job !== "chronology") {
    for (const row of [...new Set(x.claims.map((c) => c.row))].concat(x.claims.length ? [] : [0]).sort((a, b) => a - b)) {
      for (const [key, name] of x.note.parts) {
        const here = x.claims.map((c, n) => [c, n]).filter(([c]) => c.row === row && c.part === key);
        said.append(el("div", { class: "part" }, `${x.note.job === "issues" && key === x.note.parts[0][0] ? `${row + 1}. ` : ""}${name}`, x.note.decide.includes(key) ? el("span", { class: "soft" }, `  (${x.note.words.decide})`) : null));
        if (here.length) said.append(...here.map(([c, n]) => claim(c, n)));
        else said.append(el("p", { class: "empty" }, x.note.absent[key] || x.note.words.empty));
      }
    }
  } else {
    if (x.note && x.note.undated.length) said.append(el("p", { class: "soft" }, `No full date in: ${x.note.undated.join(", ")}.`));
    said.append(...x.claims.map(claim));
  }
  if (x.checks.length || x.warnings.length) said.append(box("Please note", "stop", el("ul", {}, [...x.warnings, ...x.checks].map((w) => el("li", {}, w)))));
  said.append(el("div", { class: "foot" }, x.claims.length ? button("Save as Word", "plain", attempt(() => save(x))) : null, el("span", { class: "soft" }, `${x.seconds.toFixed(1)} s. Audit record `, el("code", {}, x.code))));
  if (claims.length) open(0);
}
async function beside(paper, list, claim, n, clicked) {
  const mark = beside.now = {}, title = el("h2", {}, claim.source), back = button("All papers", "plain", () => { beside.now = null; papers(paper, list); });
  const bring = (y) => {   // the mark into view. In a narrow window the paper is below the answer, and the answer goes away only for a click
    const narrow = matchMedia("(max-width: 1000px)").matches, box = narrow ? main.querySelector(".desk") : paper;
    if (!narrow || clicked) box.scrollTop += y - box.getBoundingClientRect().top - box.clientHeight / 3;
  };
  paper.replaceChildren(el("div", { class: "row" }, title, back), el("p", { class: "soft" }, "Opening the page"));
  const x = await ask("beside", { n });
  if (beside.now !== mark) return;
  const out = [el("div", { class: "row" }, title, back)];
  if (x.page) out.push(el("p", { class: "soft" }, `Page ${x.page} of ${x.pages}`));
  if (x.note) out.push(el("p", { class: "gap" }, x.note));
  if (x.page) {
    const blob = await (await call(`picture/${n}`)).blob();
    if (beside.now !== mark) return;
    if (picture) URL.revokeObjectURL(picture);
    picture = URL.createObjectURL(blob);
    const image = el("img", { src: picture, alt: `Page ${x.page} with the quote marked` });
    const place = () => { image.className = beside.large ? "large" : ""; size.textContent = beside.large ? "Smaller" : "Larger"; paper.scrollLeft = beside.large ? image.clientWidth * 0.1 : 0; bring(image.getBoundingClientRect().top + x.top * image.clientHeight); };
    const size = button("Larger", "plain", () => { beside.large = !beside.large; clicked = true; place(); });
    out[0].append(size);
    out.push(image);
    image.onload = place;
  } else out.push(el("div", { class: "words" }, x.before, el("mark", {}, x.quote), x.after));
  paper.replaceChildren(...out);
  const m = paper.querySelector("mark");
  if (m) bring(m.getBoundingClientRect().top);
}
async function save(x) {
  const mine = view, file = await (await call("word", {})).blob();
  if (mine !== view) return;
  const url = URL.createObjectURL(file), a = el("a", { href: url, download: `${me.matter} ${x.note ? x.note.job + " note" : "answer"} ${x.code}.docx` });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  say("Saved. The log says who saved it. This program cannot delete a file that you saved");
}

// ---- partners ----
function room(tabs) {
  clear();
  bar(me.role === "risk" ? "Risk partner" : `Partner, ${me.team}`);
  const place = el("div"), names = Object.keys(tabs), buttons = names.map((n) => button(n, "", attempt(async () => {
    buttons.forEach((b) => b.setAttribute("aria-selected", b.textContent === n));
    clearInterval(timer);
    const fresh = el("div");   // of its own, so that a slow answer for an earlier tab never lands in this one
    place.replaceChildren(fresh);
    await tabs[n](fresh);
  }), { role: "tab" }));
  main.append(el("div", { class: "room", tabindex: "0" }, el("div", {}, el("div", { class: "tabs", role: "tablist" }, buttons), place)));
  buttons[0].click();
}
const again = () => { const tab = document.querySelector(".tabs [aria-selected=true]"); if (tab) tab.click(); };
const table = (heads, rows) => el("table", {}, el("thead", {}, el("tr", {}, heads.map((h) => el("th", {}, h)))), el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c) => el("td", { class: "wide" }, c))))));
const field = (name, input) => el("label", {}, name, input);
const pick = (list, empty) => el("select", {}, empty ? el("option", { value: "" }, empty) : null, list.map((x) => Array.isArray(x) ? el("option", { value: x[0] }, x[1]) : el("option", {}, x)));

const partnerRoom = () => room({ "House style": style, Records: records });
async function style(place) {
  const x = await ask("pack", {}), wait = x.items.filter((i) => !i.approved).length;
  const names = { headings: "Headings of a note", term: "Term in both languages", party: "Word for a party", dates: "Form of a date", amounts: "Form of an amount" };
  place.append(el("h2", {}, "What your team does in its closed matters"), el("p", { class: "soft" }, "Counted by code, never by the model. An item counts only if the closed matters of two clients show it."),
    table(["What", "Habit", "Closed matters", ""], x.items.map((i) => [names[i.what], `${["headings", "dates", "amounts"].includes(i.what) ? i.slot + ": " : ""}${i.value}`, String(i.matters), i.approved ? "In use" : el("strong", {}, "Waits for you")])),
    el("div", { class: "row gap" }, button("Approve what waits", "do", attempt(async () => { const r = await ask("approve", {}); say(`${r.approved} items approved. The team uses them from the next question on`); again(); }), { disabled: !wait }), el("span", { class: "soft" }, `Fingerprint ${x.print}`)));
  const matter = pick(x.closed), text = el("textarea", { placeholder: "Start with the clause number, then the risk, then the recommendation." }), found = el("div");
  const add = attempt(async () => {
    found.replaceChildren();
    try { const r = await ask("note", { matter: matter.value, text: text.value }); text.value = ""; say(`Added to ${r.matter}`); }
    catch (e) { if (!e.found) throw e; found.append(box(`${e.why}. Take these out:`, "stop", el("ul", {}, e.found.map(([rule, words]) => el("li", {}, `${rule}: `, el("strong", {}, words)))))); }
  });
  place.append(el("h2", { class: "gap" }, "Add a style note"), el("p", { class: "soft" }, "It belongs to one closed matter and goes with it, if that client withdraws."), el("div", { class: "form" }, field("Closed matter", matter), field("Note", text), button("Add the note", "do", add)), found);
}
async function records(place) {
  const x = await ask("records", {}), code = el("input", { placeholder: "First characters" }), one = el("div");
  const open = attempt(async (c) => { const r = await ask("record", { code: c }); one.replaceChildren(...record(r)); one.scrollIntoView({ block: "start", behavior: "smooth" }); });
  code.onkeydown = (e) => { if (e.key === "Enter") open(code.value.trim()); };
  if (x.warning) place.append(box(x.warning, "stop"));
  place.append(el("div", { class: "form" }, field("Audit record", code), button("Open the record", "do", () => open(code.value.trim())), el("span", { class: "soft" }, x.unbroken ? "The log is unbroken." : "THE LOG IS BROKEN.")), one,
    table(["When", "What", "Who", "Matter", "Record"], x.records.map((r) => [at(r.ts), r.outcome.replaceAll("_", " ") + (r.job ? `, ${r.job}` : ""), r.user + (r.by ? `, recorded by ${r.by}` : ""), [r.matter, ...(r.others || [])].filter(Boolean).join(", "), button(r.code, "link", () => open(r.code))])));
}
function record(r) {
  const file = el("input", { type: "file", accept: ".pdf,.txt,.png,.jpg,.jpeg" }), result = el("div");
  file.onchange = attempt(async () => {
    const f = file.files[0];
    if (!f) return;
    const x = await ask(`compare/${r.code}/file${encodeURIComponent((f.name.match(/\.[a-z]+$/i) || [""])[0])}`, f).finally(() => { file.value = ""; });
    result.replaceChildren(box(x.match ? "This file holds the text that was read then." : "This is not the text that was read then.", x.match ? "" : "stop", el("ul", {}, x.documents.map((d) => el("li", {}, `Document ${d.document}: the same text in ${d.same.join(", ")}${d.different.length ? `, different text in ${d.different.join(", ")}` : ""}`)))));
  });
  return [el("h2", { class: "gap" }, `Record ${r.code}`), el("p", {}, `${at(r.time)}. ${r.user} on ${r.matter}: ${r.outcome.replaceAll("_", " ")}${r.job ? `, ${r.job}` : ""}.`),
    el("p", {}, `${r.unbroken && r.unchanged ? "The log is unbroken and this record is unchanged." : "THE LOG OR THIS RECORD WAS CHANGED."} ${r.erased ? "The matter was withdrawn later, and its text was deleted." : ""} ${r.seen ? `The sources were shown at ${at(r.seen)}.` : ""}`),
    r.sources.length ? table(["Source", "Dated", "Fingerprint", "Today"], r.sources.map((s) => [`${s.cited ? "Cited: " : "Read: "}${s.what}${s.name ? ` (${s.name})` : ""}`, el("span", { class: "day" }, s.date || "unknown"), el("code", {}, s.print), s.check])) : null,
    Object.keys(r.state).length ? el("p", { class: "soft gap" }, "State of the system: " + Object.entries(r.state).map(([k, v]) => `${k} ${v}`).join(", ") + ".") : null,
    r.sealed ? box(`Question: ${r.sealed.question}`, "", el("ul", {}, r.sealed.answer.map((a) => el("li", {}, a)))) : null,
    el("div", { class: "form" }, field("Compare with the firm's own copy of a paper", file)), result, el("hr", { class: "gap" })].filter(Boolean);
}

const riskRoom = () => room({ "Withdraw a client": withdraw, People: people, Conflicts: conflicts, Records: records });
async function withdraw(place) {
  const x = await ask("firm", {}), matter = pick([...Object.entries(x.matters).map(([m, t]) => [m, `${m}, ${x.teams[t]}`]), ...x.closed_matters.map((m) => [m, `${m}, closed matter`])], "Choose the matter"), typed = el("input", { placeholder: "Type the number again" }), out = el("div");
  const go = button("Withdraw and delete", "do end", attempt(async () => {
    go.disabled = matter.disabled = typed.disabled = true;
    const start = performance.now(), clock = el("div", { class: "clock" }, "0:00");
    out.replaceChildren(clock, el("p", { class: "soft" }, "The limit is 15 minutes. Running answers end first, then the files, the index, the style and the key are deleted, and the model server empties its memory."));
    timer = setInterval(() => { const s = (performance.now() - start) / 1000; clock.textContent = `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`; }, 200);
    try {
      const r = await ask("withdraw", { matter: matter.value });
      clearInterval(timer);
      out.replaceChildren(el("div", { class: "clock" }, `${r.seconds.toFixed(r.seconds < 1 ? 2 : 1)} s`), el("p", {}, `${matter.value} is gone.${r.backup ? " A new backup was made, and older ones do not open any more." : " No new backup was made."}`), el("pre", {}, r.text), el("div", { class: "row gap" }, button("Withdraw another matter", "plain", again)));
    } catch (e) { clearInterval(timer); out.replaceChildren(); go.disabled = matter.disabled = typed.disabled = false; throw e; }
  }), { disabled: true });
  typed.oninput = matter.onchange = () => { go.disabled = !matter.value || typed.value.trim().toUpperCase() !== matter.value.toUpperCase(); };
  place.append(el("h2", {}, "A client withdraws a matter"), el("p", { class: "soft" }, "This cannot be undone. The matter closes at once for everyone, also for an answer that is being written."), el("div", { class: "form" }, field("Matter", matter), field("To be sure", typed), go), out);
  if (x.withdrawn.length) place.append(el("h2", { class: "gap" }, "Withdrawn before"), ...x.withdrawn.map((m) => el("p", {}, button(`${m}: deletion certificate`, "link", attempt(async () => out.replaceChildren(el("pre", {}, (await ask("certificate", { matter: m })).text)))))));
}
async function people(place) {
  const x = await ask("firm", {}), names = x.people.map((p) => p.user), teams = Object.entries(x.teams);
  const who = pick(names, "Choose"), team = pick(teams, "Choose"), who2 = pick(names, "Choose"), matter = pick(Object.entries(x.matters).map(([m, t]) => [m, `${m}, ${x.teams[t]}`]), "Choose"), who3 = pick(names, "Choose");
  const run = (path, body, words) => attempt(async () => {
    if (Object.values(body()).includes("")) throw new Error("choose first");
    await call(path, body()); say(words()); again();
  });
  const leave = button("End all access", "do end", () => {   // the only button here that needs a second click
    if (leave.sure !== who3.value) { leave.sure = who3.value; leave.textContent = who3.value ? `Really end all access of ${who3.value}?` : "End all access"; return; }
    run("leave", () => ({ user: who3.value }), () => `${who3.value} has no access any more`)();
  });
  place.append(el("div", { class: "form" }, field("A lawyer changes team", who), field("New team", team), button("Move now", "do", run("move", () => ({ user: who.value, team: team.value }), () => `${who.value} is in the new team. The old matters are closed, and the session has ended`))),
    el("div", { class: "form" }, field("Open a matter to", who2), field("Matter", matter), button("Open it", "do", run("grant", () => ({ user: who2.value, matter: matter.value }), () => `${matter.value} is open to ${who2.value}`))),
    el("div", { class: "form" }, field("A lawyer leaves the firm", who3), leave),
    table(["Lawyer", "Team", "Open", "Closed by a conflict"], x.people.map((p) => [p.user, x.teams[p.team], p.matters.join(", ") || "none", p.closed.join(", ")])));
}
async function conflicts(place) {
  const x = await ask("firm", {}), all = Object.keys(x.matters), a = pick(all, "Choose"), b = pick(all, "Choose"), torn = x.people.filter((p) => p.closed.length);
  place.append(el("div", { class: "form" }, field("Matter", a), field("conflicts with", b), button("Record the conflict", "do", attempt(async () => { if (!a.value || !b.value) throw new Error("choose two matters first"); const r = await ask("conflict", { a: a.value, b: b.value }); say(r.closed.length ? `Both are closed to ${r.closed.join(", ")} until you decide` : "Recorded. No lawyer had opened both"); again(); }))));
  if (torn.length) place.append(el("h2", { class: "gap" }, "Waiting for your decision"), ...torn.map((p) => el("div", { class: "row gap" }, el("strong", {}, p.user), "had opened both sides. Give back:", p.closed.map((m) => button(m, "plain", attempt(async () => { const r = await ask("decide", { user: p.user, matter: m }); say(`${p.user} gets ${m} back. ${r.closed.join(", ")} stays closed`); again(); }))))));
  place.append(table(["Matter", "Conflicts with"], x.conflicts));
}
signIn();
