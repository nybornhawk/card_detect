/* Tally front end — renders the state pushed from Python, sends commands back. */
"use strict";

const SUIT = { S: "♠", H: "♥", C: "♣", D: "♦" };
const SEAT_SHORT = { self: "我", right: "下家", top: "对家", left: "上家" };
const RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];

let bridge = null;
let state = null;
const prevLeft = {};

/* ------------------------------------------------------------ plumbing */

function send(cmd, extra = {}) {
  const msg = JSON.stringify({ cmd, ...extra });
  if (bridge) bridge.command(msg);
  else console.log("[cmd]", msg);
}

function connect() {
  if (window.qt && qt.webChannelTransport) {
    new QWebChannel(qt.webChannelTransport, (ch) => {
      bridge = ch.objects.bridge;
      bridge.state.connect((s) => render(JSON.parse(s)));
      send("ready");
    });
  } else {
    // Opened in a normal browser: preview with demo data.
    const s = document.createElement("script");
    s.src = "mock.js";
    s.onload = () => render(window.MOCK_STATE);
    document.body.appendChild(s);
  }
}

const $ = (id) => document.getElementById(id);
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const pct = (p) => (p == null ? "–" : Math.round(p * 100) + "%");

/* ------------------------------------------------------------ pieces */

function card(c, cls = "") {
  if (c.r === "BJ") return `<span class="c jk b ${cls}">大</span>`;
  if (c.r === "SJ") return `<span class="c jk s ${cls}">小</span>`;
  const red = c.s === "H" || c.s === "D";
  const suit = c.s ? `<span class="s">${SUIT[c.s]}</span>` : "";
  return `<span class="c ${red ? "red" : ""} ${c.w ? "wild" : ""} ${cls}">${c.r}${suit}</span>`;
}
const fan = (cards, cls = "") => `<span class="fan">${cards.map((c) => card(c, cls)).join("")}</span>`;

function heatColor(p) {
  if (p == null || p < 0.04) return "transparent";
  const a = Math.min(1, 0.25 + p);
  return p < 0.35 ? `rgba(245,184,75,${a})` : `rgba(255,93,93,${a})`;
}

function cellLabel(row) {
  if (row.slot === 14) return "大";
  if (row.slot === 13) return "小";
  if (row.slot === 15) return "配";
  return row.label;
}

function counterHTML(rows, place = () => "") {
  return rows
    .map((row, i) => {
      const cls = ["cell"];
      if (row.slot === 14) cls.push("joker-b");
      if (row.slot === 13) cls.push("joker-s");
      if (row.kind === "wild") cls.push("wild");
      if (row.kind === "level") cls.push("level");
      if (row.left === 0) cls.push("zero");
      if (row.bomb != null && row.bomb >= 0.5) cls.push("hot");
      if (row.watch) cls.push("watch");
      const prev = prevLeft[row.slot];
      if (prev != null && prev !== row.left) cls.push("flash");
      const tip =
        `<b>${esc(row.label)}</b> · 共 ${row.total} 张<br>` +
        `外面还剩 <b>${row.left}</b>　我手里 <b>${row.mine}</b>　已出 <b>${row.played}</b>` +
        (row.partner ? `<br>对家手里 <b>${row.partner}</b>` : "") +
        (row.bomb != null ? `<br>对手能用它成炸：<b>${pct(row.bomb)}</b>` : "") +
        (row.watch ? `<br>开局你${row.watch === "empty" ? "一张都没有" : "只有一张"}：重点盯它` : "");
      return `<div class="${cls.join(" ")}" style="${place(i)}" data-tip="${esc(tip)}">
        <span class="rk">${esc(cellLabel(row))}</span>
        <span class="n">${row.left === 0 ? "·" : row.left}</span>
        <span class="me">${row.mine ? "我" + row.mine : ""}</span>
        <span class="heat" style="background:${heatColor(row.bomb)}"></span>
      </div>`;
    })
    .join("");
}

function ring(remaining) {
  const r = 20, C = 2 * Math.PI * r;
  const n = remaining == null ? null : remaining;
  const frac = n == null ? 1 : Math.max(0, Math.min(1, n / 27));
  const cls = n == null ? "" : n === 0 ? "" : n <= 6 ? "danger" : n <= 10 ? "warn" : "";
  return `<div class="ring ${cls}">
    <svg viewBox="0 0 46 46"><circle class="trk" cx="23" cy="23" r="${r}"/>
      <circle class="val" cx="23" cy="23" r="${r}" stroke-dasharray="${C}" stroke-dashoffset="${C * (1 - frac)}"/></svg>
    <div class="num">${n == null ? "?" : n}<small>张</small></div>
  </div>`;
}

function stat(cls, key, p, extra = "") {
  const hi = p != null && p >= 0.5, lo = p != null && p < 0.1;
  const w = p == null ? 0 : Math.round(p * 100);
  return `<span class="stat ${cls} ${hi ? "hi" : ""} ${lo ? "lo" : ""}"><span class="fill" style="width:${w}%"></span>
    <span class="k">${key}</span><b>${pct(p)}</b>${extra}</span>`;
}

function seatHTML(key, s) {
  const role = s.role === "partner" ? "partner" : "opponent";
  const badge = s.finishName ? `<span class="badge finish">${s.finishName}</span>` : "";

  let stats = "";
  let reads = "";
  if (s.reads && s.reads.length && !s.finish)
    reads = `<div class="reads">${s.reads.map((r) => `<span class="read ${r.k}">${esc(r.t)}</span>`).join("")}</div>`;
  if (s.known) {
    stats = `<div class="known">${fan(s.known)}</div>`;
  } else if (s.stats) {
    const st = s.stats;
    const ranks = st.topBombs.length
      ? `<span class="ranks">${st.topBombs.map((b) => `<i>${b.rank}</i>`).join("")}</span>` : "";
    stats = `<div class="stats">
      ${stat("bj", "大王", st.bj)}
      ${stat("sj", "小王", st.sj)}
      ${stat("wild", "配", st.wild)}
      ${stat("bomb", "炸弹", st.bomb, ranks)}
    </div>`;
  }
  const sub = s.role === "partner" ? (s.known ? "队友 · 手牌已公开" : "队友") : "对手";
  return `<div class="seat ${role} ${s.finish ? "done" : ""}">
    ${ring(s.remaining)}
    <div class="seat-main">
      <div class="seat-top"><div class="seat-name"><b>${s.name}</b><span>${sub}</span></div>${badge}</div>
      ${s.finish ? "" : stats}
      ${reads}
    </div>
  </div>`;
}

/* ------------------------------------------------------------ hand matrix */

// Under the counter, one row per seat: what we worked out each one holds, rank by rank.
const SEAT_ROWS = ["right", "top", "left"];
const SURE_TXT = "✓ 纯计数算出来的，一定成立";
// Soft statements carry their probability; in logged deals they came true about 3 times in 4.
const softTxt = (p) => `≈ 推测的，约 <b>${Math.round(p * 100)}%</b>：出过的点数一般不再留、压不住多半是没有`;
const weak = (it) => (!it.sure && it.p < 0.75 ? " weak" : "");

function slotOf(c) {
  return c.r === "BJ" ? 14 : c.r === "SJ" ? 13 : c.w ? 15 : RANKS.indexOf(c.r);
}

function chip(text, cls, tip) {
  return `<span class="hx ${cls}" data-tip="${esc(tip)}">${text}</span>`;
}

function matrixCell(s, row, info) {
  const lab = esc(row.label);
  const name = s.name;
  if (info.known) {
    const n = info.known[row.slot] || 0;
    return n ? chip(n, "sure" + (n >= 4 && row.slot < 13 ? " bomb" : ""), `${name}手里有 <b>${n}</b> 张 ${lab}<br>手牌已公开`) : "";
  }
  if (row.left === 0) return "";
  const pair = info.pairs[row.slot];
  if (pair && pair.seats.includes(info.key)) {
    const names = pair.names.join("+");
    return chip(pair.n, "pair" + (pair.sure ? " sure" : "") + weak(pair),
      `${names} 合计有 <b>${pair.n}</b> 张 ${lab}，第三家没有` + (pair.why ? `<br>${esc(pair.why)}` : "") +
      `<br>${pair.sure ? SURE_TXT : softTxt(pair.p)}`);
  }
  const h = info.holds[row.slot];
  if (h) {
    const why = h.why ? `<br>${esc(h.why)}` : "";
    const how = `<br>${h.sure ? SURE_TXT : softTxt(h.p)}`;
    if (h.kind === "none") return chip("×", "none" + (h.sure ? " sure" : "") + weak(h), `${name}没有 ${lab}${why}${how}`);
    if (h.kind === "exact")
      return chip(h.n, (h.sure ? "sure" : "soft") + (h.n >= 4 && h.slot < 13 ? " bomb" : "") + weak(h),
        `${name}手里有 <b>${h.n}</b> 张 ${lab}（外面共 ${h.total} 张）${why}${how}`);
    return chip("≥" + h.n, (h.sure ? "sure" : "soft") + weak(h), `${name}手里至少有 <b>${h.n}</b> 张 ${lab}（外面共 ${h.total} 张）${why}${how}`);
  }
  const g = info.ghost[row.slot];
  if (g && g.p >= 0.6)
    return chip("~" + Math.max(1, Math.round(g.mean)), "ghost",
      `按随机推算：${name}有 ${lab} 的概率 <b>${pct(g.p)}</b>，平均 <b>${g.mean}</b> 张<br>只是概率，不是推理结论`);
  return "";
}

function matrixHTML(g) {
  const cols = g.counter;
  const out = [`<div class="mx-lab mx-top" style="grid-row:1;grid-column:1"><span class="l1">外面</span><span class="l2">我</span></div>`];
  out.push(counterHTML(cols, (i) => `grid-row:1;grid-column:${i + 2}`));
  const pairs = {};
  for (const p of g.pairs || []) for (const it of p.items) pairs[it.slot] = { ...it, seats: p.seats, names: p.names };
  SEAT_ROWS.forEach((key, r) => {
    const s = g.seats[key];
    const gr = r + 2;
    const n = s.remaining;
    const warn = n == null || s.finish ? "" : n <= 6 ? "danger" : n <= 10 ? "warn" : "";
    const tail = s.finishName ? `<em>${s.finishName}</em>` : `<b class="${warn}">${n == null ? "?" : n}</b>`;
    out.push(`<div class="mx-lab s-${key} ${s.finish ? "done" : ""}" style="grid-row:${gr};grid-column:1">${s.name}${tail}</div>`);
    let known = null;
    if (s.known) { known = {}; for (const c of s.known) known[slotOf(c)] = (known[slotOf(c)] || 0) + 1; }
    const holds = {};
    for (const h of s.holds || []) holds[h.slot] = h;
    const ghost = {};
    if (!s.known) for (const l of s.likely || []) ghost[l.slot] = l;
    const info = { key, known, holds, ghost, pairs };
    cols.forEach((row, i) => {
      const body = s.finish || row.left === 0 ? "" : matrixCell(s, row, info);
      out.push(`<div class="mx-c ${row.left === 0 ? "gone" : ""}" style="grid-row:${gr};grid-column:${i + 2}">${body}</div>`);
    });
  });
  // A line through the cells of the two seats that share a rank between them.
  for (const [slot, p] of Object.entries(pairs)) {
    const ci = cols.findIndex((r) => r.slot === Number(slot));
    const rows = p.seats.map((k) => SEAT_ROWS.indexOf(k) + 2).sort();
    if (ci < 0) continue;
    out.push(`<i class="mx-link ${p.sure ? "sure" : ""}" style="grid-column:${ci + 2};grid-row:${rows[0]} / ${rows[1] + 1}"></i>`);
  }
  return out.join("");
}

/* ------------------------------------------------------------ advice */

const LV_ICON = { good: "✓", warn: "!", danger: "!", info: "·" };

function riskHTML(risk) {
  if (!risk || !risk.length) return "";
  return `<div class="risk">${risk
    .map((r) => {
      const hot = r.natural >= 0.5 ? "hot" : r.natural >= 0.2 ? "warm" : "";
      return `<span class="rk-item ${hot}" data-tip="${esc(`${r.name}能用同样牌型压住：<b>${pct(r.natural)}</b><br>${r.name}有能压住它的炸弹：<b>${pct(r.bomb)}</b>`)}">
        <b>${r.name}</b>能压 ${pct(r.natural)}<i>炸 ${pct(r.bomb)}</i></span>`;
    })
    .join("")}</div>`;
}

function adviceHTML(a) {
  if (!a) return "";
  const head = `<div class="adv-head"><span class="adv-tag ${a.mode}">${{ lead: "领出", follow: "跟牌", wait: "等待", done: "" }[a.mode] || ""}</span><span class="adv-title">${esc(a.headline || "")}</span></div>`;
  if (a.mode === "wait" || a.mode === "done") return `<div class="adv quiet">${head}</div>`;
  let main;
  if (a.pass) main = `<div class="adv-play pass"><span class="pass-word">不出</span></div>`;
  else if (a.play)
    main = `<div class="adv-play">${fan(a.play.cards, "xl")}<span class="adv-label">${esc(a.play.text || a.play.label)}</span></div>`;
  else main = "";
  const reasons = (a.reasons || [])
    .map((r) => `<li class="${r.lv}"><i>${LV_ICON[r.lv] || "·"}</i>${esc(r.t)}</li>`)
    .join("");
  const alt = a.alt
    ? `<div class="adv-alt"><span class="k">备选</span>${fan(a.alt.cards)}<span>${esc(a.alt.text || a.alt.label)}</span><em>${esc(a.alt.why || "")}</em></div>`
    : "";
  return `<div class="adv ${a.pass ? "is-pass" : ""}">${head}${main}<ul class="adv-why">${reasons}</ul>${riskHTML(a.risk)}${alt}${actualHTML()}</div>`;
}

const VERDICT = { same: "和建议一致", differ: "和建议不同", none: "没有建议" };

function playText(act) {
  return act.kind === "pass" ? `<span class="pass-word">不出</span>` : fan(act.cards);
}

function actualHTML() {
  const rv = state && state.review;
  if (!rv || !rv.actual) return "";
  const v = rv.verdict || "none";
  return `<div class="adv-actual"><span class="k">你当时</span>${playText(rv.actual)}<span class="rv-verdict ${v}">${VERDICT[v]}</span></div>`;
}

/* ------------------------------------------------------------ review */

let reviewGames = "";

function reviewBar(rv) {
  const bar = $("review-bar");
  if (!bar.dataset.built) {
    bar.dataset.built = "1";
    bar.innerHTML = `
      <div class="rv-row">
        <select id="rv-game" class="rv-select" title="选择牌局"></select>
        <button class="rv-btn" data-rv="turn-1" title="上一次轮到我（↑）">◀我</button>
        <button class="rv-btn" data-rv="step-1" title="上一手（←）">◀</button>
        <span id="rv-step" class="rv-step"></span>
        <button class="rv-btn" data-rv="step+1" title="下一手（→）">▶</button>
        <button class="rv-btn" data-rv="turn+1" title="下一次轮到我（↓）">我▶</button>
        <button class="rv-btn diff" data-rv="diff-1" title="上一处和建议不同的地方">◀异</button>
        <button class="rv-btn diff" data-rv="diff+1" title="下一处和建议不同的地方">异▶</button>
        <span id="rv-score" class="rv-score"></span>
        <button class="rv-btn" data-cmd="review" title="退出复盘，回到实时记牌">✕</button>
      </div>
      <div class="rv-track"><div id="rv-marks" class="rv-marks"></div><input id="rv-range" class="rv-range" type="range" min="0" value="0"></div>`;
    $("rv-game").addEventListener("change", (e) => send("review_open", { game: Number(e.target.value) }));
    $("rv-range").addEventListener("input", (e) => send("review_seek", { step: Number(e.target.value) }));
  }
  const games = JSON.stringify(rv.games);
  if (games !== reviewGames) {
    reviewGames = games;
    $("rv-game").innerHTML = rv.games
      .map((g, i) => `<option value="${i}">${esc(g.title)} 级${esc(g.level || "?")} ${g.actions}手${g.partial ? " 中途" : ""}</option>`)
      .join("");
  }
  $("rv-game").value = String(rv.game);
  const range = $("rv-range");
  if (rv.game < 0) {
    $("rv-step").innerHTML = "";
    $("rv-marks").innerHTML = "";
    $("rv-score").textContent = "还没有记录的牌局";
    range.max = 0;
    return;
  }
  range.max = rv.steps;
  range.value = rv.step;
  $("rv-step").innerHTML = `<b>${rv.step}</b>/${rv.steps}`;
  $("rv-marks").innerHTML = rv.marks
    .map((m) => `<i class="rv-mark ${m.v}" style="left:${rv.steps ? (m.step / rv.steps) * 100 : 0}%"></i>`)
    .join("");
  const same = rv.marks.filter((m) => m.v === "same").length;
  const differ = rv.marks.filter((m) => m.v === "differ").length;
  const score = $("rv-score");
  score.innerHTML = `<span class="ok">${same}</span> 同 <span class="bad">${differ}</span> 异` +
    (rv.judged < rv.marks.length ? ` · 分析中` : "");
  score.dataset.tip = `轮到你 <b>${rv.marks.length}</b> 次：<b>${same}</b> 次和建议一致，<b>${differ}</b> 次不同`;
  const turns = rv.marks.map((m) => m.step), diffs = rv.marks.filter((m) => m.v === "differ").map((m) => m.step);
  const btn = (k) => bar.querySelector(`[data-rv="${k}"]`);
  btn("step-1").disabled = rv.step <= 0;
  btn("step+1").disabled = rv.step >= rv.steps;
  btn("turn-1").disabled = !turns.some((t) => t < rv.step);
  btn("turn+1").disabled = !turns.some((t) => t > rv.step);
  btn("diff-1").disabled = !diffs.some((t) => t < rv.step);
  btn("diff+1").disabled = !diffs.some((t) => t > rv.step);
}

function reviewMove(what) {
  const rv = state && state.review;
  if (!rv || rv.game < 0) return;
  const dir = what.endsWith("-1") ? -1 : 1;
  let target = null;
  if (what.startsWith("step")) target = rv.step + dir;
  else {
    const pool = rv.marks.filter((m) => what.startsWith("turn") || m.v === "differ").map((m) => m.step);
    const cands = pool.filter((t) => (dir < 0 ? t < rv.step : t > rv.step));
    if (cands.length) target = dir < 0 ? cands[cands.length - 1] : cands[0];
  }
  if (target == null || target < 0 || target > rv.steps) return;
  send("review_seek", { step: target });
}

function planHTML(plan) {
  if (!plan || !plan.atoms || !plan.atoms.length) return `<div class="hand-empty">手牌已出完</div>`;
  return plan.atoms
    .map((p) => {
      const tag = p.bomb ? `<i class="bomb">炸</i>` : p.control ? `<i>控</i>` : "";
      return `<div class="atom ${p.control ? "ctl" : ""} ${p.bomb ? "bmb" : ""}">
        <div class="tags">${tag}<span class="al">${esc(p.label)}</span></div>${fan(p.cards, "lg")}</div>`;
    })
    .join("");
}

function factsHTML(g) {
  const facts = g.facts || [];
  if (!facts.length) return `<div class="hand-empty">还没有可以推出的结论</div>`;
  const recent = g.actionCount - 4;
  return facts
    .map((f) => {
      const who = f.seat ? `<span class="who s-${f.seat}">${SEAT_SHORT[f.seat]}</span>` : `<span class="who s-table">牌桌</span>`;
      const mark = f.sure ? `<span class="sure-mark">✓</span>` : `<span class="likely-mark">≈</span>`;
      return `<div class="fact ${f.at >= recent ? "fresh" : ""} ${f.sure ? "sure" : ""}">${mark}${who}<span class="ft">${esc(f.text)}</span></div>`;
    })
    .join("");
}

function handHTML(hand) {
  if (!hand.count) return `<div class="hand-empty">手牌已出完</div>`;
  const bySlot = {};
  // group the sorted cards by slot, keeping the order of hand.groups
  for (const c of hand.cards) {
    const k = c.r === "BJ" ? 14 : c.r === "SJ" ? 13 : c.w ? 15 : RANKS.indexOf(c.r);
    (bySlot[k] = bySlot[k] || []).push(c);
  }
  return hand.groups
    .map((g) => {
      const cards = bySlot[g.slot] || [];
      const tags = [];
      if (g.bomb) tags.push(`<i class="bomb">炸</i>`);
      if (g.boss3) tags.push(`<i>三大</i>`);
      else if (g.boss2) tags.push(`<i>对大</i>`);
      else if (g.boss1) tags.push(`<i>最大</i>`);
      return `<div class="hand-group"><div class="tags">${tags.join("")}</div>${fan(cards, "lg" + (g.boss1 ? " boss" : ""))}</div>`;
    })
    .join("");
}

function tricksHTML(g) {
  const deleted = new Set(g.deleted || []);
  const offset = g.trickCount - g.tricks.length;
  return g.tricks
    .map((t, i) => ({ t, no: offset + i + 1 }))
    .reverse()
    .map(({ t, no }) => {
      const entries = t.entries
        .map((e) => {
          if (e.kind === "pass") return `<span class="entry pass s-${e.seat}"><span class="who">${SEAT_SHORT[e.seat]}</span>过</span>`;
          return `<span class="entry play s-${e.seat} ${e.bomb ? "bomb" : ""} ${deleted.has(e.id) ? "deleted" : ""}" data-play="${e.id}"
            data-tip="${esc(SEAT_SHORT[e.seat] + " · " + (e.label || "") + "<br>点按" + (deleted.has(e.id) ? "恢复" : "剔除（误识别时）"))}">
            <span class="who">${SEAT_SHORT[e.seat]}</span>${fan(e.cards)}<span class="kind">${esc(e.label || "")}</span></span>`;
        })
        .join("");
      return `<div class="trick"><span class="no">${no}</span><div class="row">${entries}</div></div>`;
    })
    .join("");
}

function stripHTML(g) {
  const opps = ["right", "top", "left"]
    .map((k) => {
      const s = g.seats[k];
      const n = s.remaining;
      const cls = n == null || s.finish ? "" : n <= 6 ? "danger" : n <= 10 ? "warn" : "";
      return `<div class="opp ${cls} ${k === "top" ? "partner" : ""}"><b>${s.finishName ? s.finishName.slice(0, 1) : n == null ? "?" : n}</b><span>${s.name}</span></div>`;
    })
    .join("");
  const a = g.advice;
  let tip = "";
  if (a && (a.mode === "lead" || a.mode === "follow")) {
    const body = a.pass ? `<span class="pass-word">不出</span>` : a.play ? fan(a.play.cards) : "";
    const why = (a.reasons && a.reasons[0] && a.reasons[0].t) || "";
    tip = `<div class="strip-adv ${a.pass ? "is-pass" : ""}" data-tip="${esc(a.headline + "<br>" + why)}"><span class="k">建议</span>${body}</div>`;
  }
  return `<div class="counter">${counterHTML(g.counter)}</div>${tip}<div class="opps">${opps}</div>`;
}

/* ------------------------------------------------------------ render */

function render(s) {
  state = s;
  const shell = $("shell");
  const view = s.view || {};
  shell.classList.toggle("strip-mode", view.mode === "strip");
  shell.classList.toggle("panel-mode", view.mode !== "strip");
  shell.classList.toggle("review-mode", !!view.review);
  $("review-btn").classList.toggle("on", !!view.review);
  $("review-item").textContent = view.review ? "退出复盘，回到实时记牌" : "复盘之前的牌局";
  $("review-bar").hidden = !s.review;
  if (s.review) reviewBar(s.review);
  $("dock-btn").classList.toggle("on", !!view.docked);
  $("exclude-item").textContent = "对截图隐藏本窗口 " + (view.exclude === false ? "✗" : "✓");
  if (view.opacity) {
    document.documentElement.style.setProperty("--alpha", view.opacity);
    $("opacity").value = Math.round(view.opacity * 100);
  }

  const st = s.status || {};
  const dot = $("status-dot");
  dot.className = "dot " + ({ live: "live", replay: "live", offtable: "warn", nowindow: "off" }[st.state] || "off");
  $("status-text").textContent = st.text || "";

  const game = s.snap && s.snap.game;
  shell.classList.toggle("no-game", !game);
  if (!game) {
    $("level-val").textContent = "?";
    $("empty-title").textContent = view.review ? "还没有记录的牌局" : st.state === "nowindow" ? "没找到游戏窗口" : "等待牌局";
    const sub = $("empty-sub");
    sub.dataset.live = sub.dataset.live || sub.innerHTML;
    sub.innerHTML = view.review ? "打完一局后，每一步都会自动记录下来，可以在这里复盘。<br>再点一次右上角的复盘按钮回到实时记牌。" : sub.dataset.live;
    return;
  }

  $("level-val").textContent = game.level || "?";
  $("level-btn").classList.toggle("forced", !!game.levelForced);

  if (view.mode === "strip") {
    $("strip").innerHTML = stripHTML(game);
  } else {
    const left = game.counter.reduce((a, r) => a + r.left, 0);
    const oppBomb = game.inference && game.inference.oppAnyBomb;
    $("counter-meta").innerHTML =
      `外面 <b>${left}</b> 张` + (oppBomb != null ? ` · 对手有炸 <b>${pct(oppBomb)}</b>` : "") +
      (game.partial ? ` · <b style="color:var(--amber)">中途加入</b>` : "");
    $("counter").innerHTML = matrixHTML(game);
    $("seats").innerHTML = ["right", "top", "left"].map((k) => seatHTML(k, game.seats[k])).join("");
    $("advice").innerHTML = adviceHTML(game.advice);
    $("advice").hidden = !game.advice;
    $("hand-count").textContent = game.hand.count;
    const ot = game.hand.outTop;
    $("out-top").innerHTML = ot.single
      ? `外面最大：单<b>${ot.single}</b>` + (ot.pair ? `　对<b>${ot.pair}</b>` : "") + (ot.triple ? `　三张<b>${ot.triple}</b>` : "")
      : "外面已无大牌";
    const plan = game.advice && game.advice.plan;
    $("plan-meta").innerHTML = plan
      ? `<b>${plan.hands}</b> 手 · <b>${plan.controls}</b> 手能控` + (plan.bombs ? ` · <b>${plan.bombs}</b> 炸` : "")
      : "";
    $("plan").innerHTML = plan ? planHTML(plan) : handHTML(game.hand);
    const tips = [...game.warnings.map((t) => ({ level: "danger", text: t })), ...game.tips];
    $("tips").innerHTML = tips.map((t) => `<div class="tip ${t.level}">${esc(t.text)}</div>`).join("");
    $("tips").hidden = tips.length === 0;
    $("facts").innerHTML = factsHTML(game);
    $("tricks").innerHTML = tricksHTML(game);
    $("tricks-meta").textContent = view.review ? "到这一步为止" : "点按误识别的一手可剔除";
  }
  for (const row of game.counter) prevLeft[row.slot] = row.left;
}

/* ------------------------------------------------------------ interaction */

function placePop(pop, anchor) {
  const r = anchor.getBoundingClientRect();
  pop.hidden = false;
  const w = pop.offsetWidth;
  pop.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w)) + "px";
  pop.style.top = r.bottom + 6 + "px";
}

function closePops() {
  $("level-pop").hidden = true;
  $("menu-pop").hidden = true;
}

function openLevel() {
  const cur = state && state.snap && state.snap.game && state.snap.game.level;
  const forced = state && state.snap && state.snap.game && state.snap.game.levelForced;
  $("level-pop").innerHTML =
    `<div class="level-grid">${RANKS.map((r) => `<button data-level="${r}" class="${r === cur ? "sel" : ""}">${r}</button>`).join("")}
     <button class="auto" data-level="">${forced ? "恢复自动识别" : "自动识别（当前）"}</button></div>`;
  placePop($("level-pop"), $("level-btn"));
}

document.addEventListener("mousedown", (e) => {
  if (e.button !== 0) return;
  const grip = e.target.closest("[data-resize]");
  if (grip) { send("resize", { edge: grip.dataset.resize }); e.preventDefault(); return; }
  if (e.target.closest("button, input, .popover")) return;
  if (e.target.closest("[data-drag]") || (state && state.view && state.view.mode === "strip" && e.target.closest(".strip"))) {
    send("drag");
    e.preventDefault();
  }
});

document.addEventListener("click", (e) => {
  const t = e.target;
  const reviewing = !!(state && state.view && state.view.review);
  const rvb = t.closest("[data-rv]");
  if (rvb) { if (!rvb.disabled) reviewMove(rvb.dataset.rv); return; }
  if (reviewing && t.closest("[data-play], #level-btn")) return;
  const lvl = t.closest("[data-level]");
  if (lvl) { send("level", { value: lvl.dataset.level || null }); closePops(); return; }
  if (t.closest("#level-btn")) { const open = !$("level-pop").hidden; closePops(); if (!open) openLevel(); return; }
  if (t.closest("#menu-btn")) { const open = !$("menu-pop").hidden; closePops(); if (!open) placePop($("menu-pop"), $("menu-btn")); return; }
  const cmd = t.closest("[data-cmd]");
  if (cmd) { send(cmd.dataset.cmd); if (cmd.closest(".popover")) closePops(); return; }
  const play = t.closest("[data-play]");
  if (play) { send("toggle_play", { id: Number(play.dataset.play) }); return; }
  if (!t.closest(".popover")) closePops();
});

$("opacity").addEventListener("input", (e) => {
  const v = Number(e.target.value) / 100;
  document.documentElement.style.setProperty("--alpha", v);
  send("opacity", { value: v });
});

// Tooltips
const tip = $("tooltip");
document.addEventListener("mouseover", (e) => {
  const el = e.target.closest("[data-tip]");
  if (!el) { tip.hidden = true; return; }
  tip.innerHTML = el.dataset.tip;
  tip.hidden = false;
  const r = el.getBoundingClientRect();
  const w = tip.offsetWidth, h = tip.offsetHeight;
  let x = r.left + r.width / 2 - w / 2;
  x = Math.max(6, Math.min(window.innerWidth - w - 6, x));
  let y = r.bottom + 6;
  if (y + h > window.innerHeight - 6) y = r.top - h - 6;
  tip.style.left = x + "px";
  tip.style.top = y + "px";
});
document.addEventListener("mouseleave", () => (tip.hidden = true));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closePops();
  const rv = state && state.review;
  if (!rv || e.target.closest("select, input")) return;
  const keys = { ArrowLeft: "step-1", ArrowRight: "step+1", ArrowUp: "turn-1", ArrowDown: "turn+1" };
  if (keys[e.key]) { reviewMove(keys[e.key]); e.preventDefault(); }
  else if (e.key === "Home") send("review_seek", { step: 0 });
  else if (e.key === "End") send("review_seek", { step: rv.steps });
});

connect();
