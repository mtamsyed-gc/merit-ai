/* All functions (FM-1.0): the window that shows everything the page can do, by stage of the work: what it is for, what it
   gives, how to run it, when it can run and where. The entries are function_map.json; whether one can run now is read from
   the page's state on every poll. The same prerequisites hold the Run buttons of the cards (index.html, prereq).
   Loaded before the cards: MeritMap.load() reads the entries, MeritMap.create() draws the window. */
(function () {
  "use strict";
  const { $, $$, el, pill, store } = GC;

  // ---- what must be there before a function can run: "" = it can run now, else what to do first
  const W = (P, d) => (((P.workflows || {}).list || []).find((w) => w.dir === d) || {}).present || [];
  const has = (P, d, table) => W(P, d).some((n) => n.split(".")[0] === table);     // the step's own table, not a file it shares
  const kept = (P) => !!((P.outputs || {}).previous_run || (P.outputs || {}).baseline);
  const I = (P, k) => (P.intake || {})[k] || {};
  const stoch = (P, k) => { const s = ((P.stoch || {}).steps || {})[k] || {}; return s.present && !s.stopped; };
  const READY = {
    any: () => "",
    fresh: (P) => (kept(P) ? "A previous run is already in this folder: it is never written over" : has(P, "02_Premium", "dim_life") ? "Only for a new folder: this one already has a run" : ""),
    files: (P) => (P.info && !P.info.n_files ? "Paste the raw files under 01_Info_Supplied first" : ""),
    profile: (P) => (I(P, "profile").present ? "" : "Run 01 Intake profile first"),
    values: (P) => READY.profile(P) || (I(P, "values").present ? "" : "Run 02 Intake values first"),
    apply: (P) => { const a = I(P, "apply"); return !a.present || a.dry_run ? "Run 04 Intake apply first" : a.stops ? "The last Intake apply stopped: fix what it names and apply again" : ""; },
    premium: (P) => (has(P, "02_Premium", "dim_life") ? "" : "Run 02 Premium first"),
    claims: (P) => (has(P, "03_Claims", "fact_claims") ? "" : "Run 03 Claims first"),
    extracting: (P) => READY.apply(P) || READY.claims(P),
    extract: (P) => READY.claims(P) || (W(P, "04_Extract").length ? "" : "Run 04 Extract first"),
    run: (P) => (has(P, "02_Premium", "dim_life") ? "" : "Run the steps first"),
    tables: (P) => (kept(P) || !READY.run(P) || (I(P, "apply").present && !I(P, "apply").dry_run) ? "" : "Run 04 Intake apply first"),
    previous: (P) => READY.run(P) || ((P.outputs || {}).previous_run ? "" : "No previous run yet: Intake apply keeps one from the second run on"),
    baseline: (P) => READY.run(P) || ((P.outputs || {}).baseline ? "" : "Freeze a baseline first"),
    // NATIVE takes the severity typed in the workbook; a step whose run stopped left nothing to go on with
    fitted: (P) => READY.claims(P) || ((P.stoch || {}).severity_source === "NATIVE" || stoch(P, "fit") ? "" : "Run Fit severity first"),
    simulated: (P) => READY.claims(P) || (stoch(P, "run") ? "" : "Run stochastics first"),
    review: (P) => (P.dev_review_pending ? "" : "Nothing waits for an answer"),
  };
  const ready = (key, P) => (P && READY[key] ? READY[key](P) : "");

  let MAP = { version: "", groups: [], functions: [] };
  const byAction = {};
  async function load(url) {
    try { MAP = await (await fetch(url)).json(); } catch (e) { console.warn("function_map.json", e); return null; }
    for (const f of MAP.functions) for (const a of [...(f.actions || []), ...(f.id.startsWith("tb_") ? [f.id] : [])]) byAction[a] = f;
    return MAP;
  }
  // what the Run button of an action still needs
  const needs = (aid, P) => (byAction[aid] ? ready(byAction[aid].after, P) : "");

  const STATE = {                                 // state -> [pill, its word]
    run: ["running", "running"], ready: ["info", "can run now"], open: ["info", "can open now"], done: ["ok", "done"], again: ["stale", "run it again"],
    look: ["flag", "look at it"], stop: ["stop", "stopped"], wait: ["none", "not yet"], past: ["none", "not needed now"], admin: ["none", "admin"] };
  const ICON = { run: "▸", ready: "▸", open: "·", done: "✓", again: "↻", look: "!", stop: "✕", wait: "○", past: "–", admin: "A" };
  const STAGE_OF = { checks: "checks" };          // functions whose state is not the state of an action

  function create(X) {
    // X: {M, goCard, admin, junior: () => bool, fullView: () => void, state: () => S, prompts}
    const tools = Object.fromEntries((((X.M || {}).toolbox || {}).tools || []).map((t) => [t.id, t]));
    const fns = MAP.functions.map((f) => {
      const t = f.tool && tools[f.tool], acts = f.actions || (f.id.startsWith("tb_") ? [f.id] : []);
      const a = acts.map((k) => X.M.actions[k]).filter(Boolean);
      const cmds = [...(f.double ? [f.double] : []), ...a.map((x) => x.launcher || "").filter((x) => /\.cmd$/.test(x))];
      return Object.assign({ acts }, f, f.title ? {} : { title: t ? t.title : f.id, why: t ? t.what : "", gives: t && t.writes ? t.writes : "What it finds, on screen and saved in 05_Checks\\Toolbox." },
        { cmds, minutes: a.length && a[0].minutes ? a[0].minutes : "" });
    });
    const cardOf = (f) => document.getElementById(f.card);
    const hidden = (f) => { const c = cardOf(f); return X.junior() && (f.admin || (c && c.closest(".jr-hide"))); };
    const placeOf = (f) => {
      const c = cardOf(f), sec = c && c.closest("section.sec"), h = sec && $(".sec-title", sec), t = c && $("h3", c);
      if (!c) return f.admin ? "Admin" : "";
      const name = [...h.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join("").trim();
      return name + " › " + ($(".head .num", c) ? $(".head .num", c).textContent + " " : "") + t.textContent;
    };
    function stateOf(f) {
      const S = X.state(), P = (S && S.plugin) || null;
      if (f.admin && !X.admin) return ["admin", "For the tool owner and a trained sub-admin"];
      if (!P) return ["open", ""];
      const st = f.acts.map((a) => (P.stages || {})[a]).concat(STAGE_OF[f.id] ? (P.stages || {})[STAGE_OF[f.id]] : []).filter(Boolean);
      if (st.includes("running") || f.acts.includes(((S.run || {}).running && S.run.action) || "-")) return ["run", ""];
      const why = ready(f.after, P), book = f.card === "card-wb-" + f.workbook && (P.workbook_files || {})[f.workbook];
      if (f.after === "fresh" && why) return [kept(P) ? "done" : "past", why];
      if (why) return ["wait", why];
      if (book && !book.exists) return ["wait", "The workbook is not in 02_Inputs yet", "Not in 02_Inputs yet"];
      if (f.id === "review") return ["look", "A run waits for your answer"];
      if (!f.acts.length && !st.length) return ["open", ""];
      const x = f.id.startsWith("tb_") && (P.toolbox || {})[f.tool];
      if (x && x.look && !x.old) return ["look", "The file is written, with issues to read in what it printed"];
      if (!(x && x.look) && f.acts.some((a) => (P.last_stop || {})[a])) return ["stop", "Its last run stopped: the card says what to do"];
      if (x && x.exit) return ["stop", "Its last run stopped: the card says what to do"];
      if (x) return x.old ? ["again", "The run is newer than its last answer of " + GC.fmtWhen(x.when)] : ["done", "Last run " + GC.fmtWhen(x.when)];
      const w = st.includes("stop") ? "stop" : st.includes("flag") ? "look" : st.includes("stale") ? "again" : st.includes("ok") || st.includes("info") ? "done" : "ready";
      return [w, w === "again" ? "Something it reads changed since its last run" : w === "look" ? "It ran, with findings to review" : ""];
    }

    let dlg = null, sel = null, chosen = false, filter = "all", q = "", sig = "";
    const match = (f) => !q || [f.title, f.why, f.gives, f.how, f.when, f.tool || "", f.id].join(" ").toLowerCase().includes(q);
    const passes = (s) => filter === "all" || (filter === "now" ? ["ready", "again", "look", "stop", "run", "open", "done"].includes(s) : s === "wait");
    const nextFn = () => {                          // the next step of a run, as the simplified view reads it
      const J = ((X.state() || {}).plugin || {}).junior, n = J && (J.steps || []).find((s) => s.state === "next");
      return n && fns.find((f) => f.card === n.card);
    };

    function tile(f, s) {
      const wait = ["wait", "admin", "past"].includes(s[0]);
      return el("button", { class: "fm-tile fm-" + s[0] + (sel === f.id ? " on" : ""), type: "button", dataset: { fn: f.id }, "aria-pressed": String(sel === f.id), onclick: () => { chosen = true; pick(f.id); }, ondblclick: () => go(f) },
        el("span", { class: "fm-ic", "aria-hidden": "true" }, ICON[s[0]]),
        el("span", { class: "fm-tx" }, el("b", {}, f.title), el("span", { class: "fm-why" }, f.why),
          el("span", { class: "fm-when" }, wait ? (s[0] === "admin" ? "Admin" : s[0] === "past" ? "Not needed now" : s[2] || f.when) : STATE[s[0]][1].replace(/^./, (x) => x.toUpperCase()))));
    }
    function detail() {
      const box = $("#fm-detail");
      if (!box) return;
      const f = fns.find((x) => x.id === sel);
      if (!f) { box.replaceChildren(el("p", { class: "muted" }, "Choose a function to see what it is for, how to run it and when.")); return; }
      const s = stateOf(f), locked = f.admin && !X.admin, place = placeOf(f);
      const row = (k, v) => (v ? [el("dt", {}, k), el("dd", {}, v)] : []);
      box.replaceChildren(el("h3", {}, f.title), el("div", {}, pill(STATE[s[0]][0], STATE[s[0]][1])),
        el("p", {}, f.why),
        s[1] ? el("p", { class: "fm-first" }, s[1] + ".") : "",
        el("dl", {}, ...row("What you get", f.gives), ...row("How to run it", f.how), ...row("When", f.when + "."), ...row("Where on the page", place),
          ...row("Time", f.minutes ? "About " + f.minutes + " min" : ""), ...row("Or double-click", f.cmds.length ? el("span", {}, f.cmds.map((c) => el("code", {}, c))) : "")),
        el("div", { class: "gc-row" }, el("button", { class: "btn primary", type: "button", id: "fm-go", onclick: () => go(f) }, locked ? "Show Admin and open it" : "Open its card")));
    }
    function pick(id) {
      sel = id;
      $$(".fm-tile", dlg).forEach((b) => { const on = b.dataset.fn === id; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
      detail();
    }
    function go(f) {
      close();
      if (f.admin && !X.admin) { store.set("admin", true); location.hash = "#" + f.card; location.reload(); return; }
      X.goCard(f.card);
    }
    function draw() {
      if (!dlg) return;
      const seen = fns.filter((f) => !hidden(f)), st = Object.fromEntries(seen.map((f) => [f.id, stateOf(f)]));
      const now = JSON.stringify([st, filter, q, X.junior()]);
      if (now === sig) return;
      sig = now;
      const shown = seen.filter((f) => match(f) && passes(st[f.id][0]));
      const count = (g) => seen.filter((f) => f.group === g.id), can = (l) => l.filter((f) => !["wait", "admin", "past"].includes(st[f.id][0])).length;
      $("#fm-strip").replaceChildren(...MAP.groups.filter((g) => count(g).length).map((g, i) => { const l = count(g), n = can(l), all = l.filter((f) => st[f.id][0] !== "past").length;
        return el("button", { type: "button", class: "fm-stage" + (n ? "" : " fm-later"), dataset: { group: g.id }, onclick: () => { const h = document.getElementById("fm-g-" + g.id); if (h) h.scrollIntoView({ block: "start" }); } },
          el("span", { class: "n", "aria-hidden": "true" }, i + 1), el("span", {}, el("b", {}, g.title), el("small", {}, n === all ? "all " + n + " ready" : n + " of " + all + " ready"))); }));
      const secs = MAP.groups.map((g) => [g, shown.filter((f) => f.group === g.id)]).filter(([, l]) => l.length);
      const top = $("#fm-list").scrollTop, focus = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.fn;
      $("#fm-list").replaceChildren(...(secs.length ? secs.map(([g, l]) => el("section", { class: "fm-group", id: "fm-g-" + g.id }, el("h3", {}, g.title, el("span", {}, g.what)), el("div", { class: "fm-grid" }, l.map((f) => tile(f, st[f.id])))))
        : [el("p", { class: "muted" }, "No function matches. Clear the search or choose All.")]),
        X.junior() ? el("p", { class: "small muted", id: "fm-more" }, "The simplified view shows the functions of a monthly run. ", el("button", { class: "btn sm", type: "button", onclick: () => { X.fullView(); sig = ""; draw(); } }, "Show all " + fns.length + " in the Full view")) : "");
      $("#fm-list").scrollTop = top;
      if (focus) { const b = $$(".fm-tile", dlg).find((x) => x.dataset.fn === focus); if (b) b.focus(); }
      $$(".fm-filter button", dlg).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.f === filter)));
      const nx = nextFn();
      $("#fm-next").replaceChildren(...(nx && !hidden(nx) ? ["Next step: ", el("button", { class: "btn sm primary", type: "button", onclick: () => { chosen = true; pick(nx.id); } }, nx.title)] : []));
      if (!chosen || !seen.some((f) => f.id === sel)) sel = (nx && !hidden(nx) ? nx : seen[0] || {}).id;
      pick(sel);
    }
    function close() { if (dlg) dlg.close(); }
    function open() {
      if (dlg) return;
      const search = el("input", { type: "search", id: "fm-q", placeholder: "Find a function, such as snapshot or gate", "aria-label": "Find a function", oninput: (e) => { q = e.target.value.trim().toLowerCase(); draw(); } });
      const keep = el("input", { type: "checkbox", id: "fm-keep", checked: store.get("merit.map.start", null) === true ? "" : null, onchange: (e) => store.set("merit.map.start", e.target.checked) });
      const fl = (v, t) => el("button", { type: "button", dataset: { f: v }, onclick: () => { filter = v; draw(); } }, t);
      dlg = el("dialog", { class: "gc fm", id: "fm", "aria-labelledby": "fm-t" },
        el("div", { class: "hd" }, el("div", {}, el("span", { id: "fm-t" }, "Everything Merit AI can do"), el("small", {}, "Pick a function to see what it is for, how to run it and when. Its card has the button.")), el("button", { class: "btn sm", type: "button", id: "fm-close", onclick: close }, "Close")),
        el("nav", { id: "fm-strip", "aria-label": "Stages of the work" }),
        el("div", { class: "fm-bar" }, search, el("div", { class: "fm-filter", role: "group", "aria-label": "Show" }, fl("all", "All"), fl("now", "Ready now"), fl("wait", "Not yet")), el("span", { id: "fm-next", class: "small" })),
        el("div", { class: "fm-main" }, el("div", { id: "fm-list", tabindex: "-1" }), el("aside", { id: "fm-detail", "aria-live": "polite" })),
        el("div", { class: "ft" }, el("label", { class: "small", for: "fm-keep" }, keep, " Show this window when the page opens"), el("span", { class: "spacer" }), el("span", { class: "small muted" }, "Open it any time: All functions, at the top of the page")));
      dlg.addEventListener("close", () => { dlg.remove(); dlg = null; sig = ""; q = ""; chosen = false; });
      dlg.addEventListener("click", (e) => { if (e.target === dlg) close(); });
      document.body.append(dlg);
      dlg.showModal();
      draw();
      search.focus();
    }
    // the first visit opens it once; after that, only when its box is ticked
    function start() {
      const v = store.get("merit.map.start", null);
      if (v === null) store.set("merit.map.start", false);
      if ((v === null || v === true) && !location.hash) open();
    }
    // the purpose at the top of the cards whose own text does not say it
    function addLines() {
      for (const f of fns) {
        const c = f.line && cardOf(f);
        if (c && c.body && !$(".fm-line", c)) c.insertBefore(el("p", { class: "fm-line" }, f.why), c.body);
      }
    }
    const index = () => fns.filter((f) => !f.admin || X.admin).map((f) => ({ type: "function", label: f.title, anchor: f.card, keywords: [f.why, f.gives, f.when].join(" ") }));
    return { open, close, start, draw, addLines, index, count: fns.length };
  }

  window.MeritMap = { load, create, needs, ready, READY, STATE };
})();
