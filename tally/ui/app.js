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

function counterHTML(rows) {
  return rows
    .map((row) => {
      const cls = ["cell"];
      if (row.slot === 14) cls.push("joker-b");
      if (row.slot === 13) cls.push("joker-s");
      if (row.kind === "wild") cls.push("wild");
      if (row.kind === "level") cls.push("level");
      if (row.left === 0) cls.push("zero");
      if (row.bomb != null && row.bomb >= 0.5) cls.push("hot");
      const prev = prevLeft[row.slot];
      if (prev != null && prev !== row.left) cls.push("flash");
      const tip =
        `<b>${esc(row.label)}</b> · 共 ${row.total} 张<br>` +
        `外面还剩 <b>${row.left}</b>　我手里 <b>${row.mine}</b>　已出 <b>${row.played}</b>` +
        (row.partner ? `<br>对家手里 <b>${row.partner}</b>` : "") +
        (row.bomb != null ? `<br>对手能用它成炸：<b>${pct(row.bomb)}</b>` : "");
      return `<div class="${cls.join(" ")}" data-tip="${esc(tip)}">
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
  let badge = "";
  if (s.finishName) badge = `<span class="badge finish">${s.finishName}</span>`;
  else if (s.last && s.last.kind === "pass") badge = `<span class="badge pass">不出</span>`;
  let last = "";
  if (s.last && s.last.kind === "play")
    last = `<div class="last">${fan(s.last.cards)}<span class="lbl">${esc(s.last.label || "")}</span></div>`;
  else last = `<div class="last"><span class="lbl">${s.playedCount ? "" : "还没出牌"}</span></div>`;

  let stats = "";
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
      ${s.finish ? "" : last}
      ${s.finish ? "" : stats}
    </div>
  </div>`;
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
  return `<div class="counter">${counterHTML(g.counter)}</div><div class="opps">${opps}</div>`;
}

/* ------------------------------------------------------------ render */

function render(s) {
  state = s;
  const shell = $("shell");
  const view = s.view || {};
  shell.classList.toggle("strip-mode", view.mode === "strip");
  shell.classList.toggle("panel-mode", view.mode !== "strip");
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
    $("empty-title").textContent = st.state === "nowindow" ? "没找到游戏窗口" : "等待牌局";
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
    $("counter").innerHTML = counterHTML(game.counter);
    $("seats").innerHTML = ["right", "top", "left"].map((k) => seatHTML(k, game.seats[k])).join("");
    $("hand-count").textContent = game.hand.count;
    const ot = game.hand.outTop;
    $("out-top").innerHTML = ot.single
      ? `外面最大 单<b>${ot.single}</b>` + (ot.pair ? ` 对<b>${ot.pair}</b>` : "") + (ot.triple ? ` 三<b>${ot.triple}</b>` : "")
      : "外面已无大牌";
    $("hand").innerHTML = handHTML(game.hand);
    const tips = [...game.warnings.map((t) => ({ level: "danger", text: t })), ...game.tips];
    $("tips").innerHTML = tips.map((t) => `<div class="tip ${t.level}">${esc(t.text)}</div>`).join("");
    $("tips").hidden = tips.length === 0;
    $("tricks").innerHTML = tricksHTML(game);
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
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePops(); });

connect();
