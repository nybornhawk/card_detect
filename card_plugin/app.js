const STANDARD_RANKS = ["3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2"];
const EXTRA_KEYS = ["H_MAIN", "SJ", "BJ"];
const HAND_KEYS = [...STANDARD_RANKS, ...EXTRA_KEYS];
const PLAYERS = ["self", "up", "partner", "down"];
const PLAY_ORDER = ["self", "down", "partner", "up"];
const OPPONENTS = ["up", "partner", "down"];
const PLAYER_NAMES = {
  self: "我",
  up: "上家",
  partner: "对家",
  down: "下家",
};
const TIMELINE_PLAYER_MAP = {
  我: "self",
  上家: "up",
  对家: "partner",
  下家: "down",
};
const STORAGE_KEYS = {
  mainRank: "gd_last_main_rank",
  handJson: "gd_last_hand_json",
  handQuickTxt: "gd_last_hand_quick_txt",
  mainHandTxt: "gd_last_main_hand_txt",
  timelineTxt: "gd_last_timeline_txt",
  eventsJson: "gd_last_events_json",
  updatedAt: "gd_last_updated_at",
  panelEventsHidden: "gd_panel_events_hidden",
  panelVizHidden: "gd_panel_viz_hidden",
};
const LAST_COMPLETED_KEYS = {
  mainRank: "gd_last_completed_main_rank",
  handJson: "gd_last_completed_hand_json",
  handQuickTxt: "gd_last_completed_hand_quick_txt",
  mainHandTxt: "gd_last_completed_main_hand_txt",
  timelineTxt: "gd_last_completed_timeline_txt",
  eventsJson: "gd_last_completed_events_json",
  updatedAt: "gd_last_completed_updated_at",
};
const HIGH_ACE_STRAIGHT_ORDER = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];
const LOW_ACE_STRAIGHT_ORDER = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"];
const ALLOWED_PLAY_TYPES_TEXT = "单张、对子、三不带、三带二、钢板、三连对、顺子、炸弹";

const state = {
  started: false,
  mainRank: "2",
  initialHand: null,
  events: [],
  replayIndex: 0,
  replayPlaying: false,
  replayTimer: null,
  replaySpeedMs: 900,
  handQuickHistory: [],
  handQuickHistoryNav: -1,
  handQuickDraft: "",
  handQuickSuppressInputReset: false,
  lastOutsideByKey: null,
  handStageSingleGapSnapshot: null,
  panelHidden: {
    events: false,
    viz: false,
  },
};

const els = {
  layout: document.querySelector("main.layout"),
  mainRank: document.getElementById("mainRank"),
  handGrid: document.getElementById("handGrid"),
  handQuickInput: document.getElementById("handQuickInput"),
  parseHandBtn: document.getElementById("parseHandBtn"),
  handSummary: document.getElementById("handSummary"),
  calcInitBtn: document.getElementById("calcInitBtn"),
  loadDemoBtn: document.getElementById("loadDemoBtn"),
  resetBtn: document.getElementById("resetBtn"),
  singleGapBox: document.getElementById("singleGapBox"),
  panelRestoreRow: document.getElementById("panelRestoreRow"),
  showEventsPanelBtn: document.getElementById("showEventsPanelBtn"),
  showVizPanelBtn: document.getElementById("showVizPanelBtn"),

  eventsPanel: document.getElementById("eventsPanel"),
  closeEventsPanelBtn: document.getElementById("closeEventsPanelBtn"),
  playForm: document.getElementById("playForm"),
  passForm: document.getElementById("passForm"),
  voidForm: document.getElementById("voidForm"),
  fixForm: document.getElementById("fixForm"),
  playUpInput: document.getElementById("playUpInput"),
  playPartnerInput: document.getElementById("playPartnerInput"),
  playDownInput: document.getElementById("playDownInput"),
  playSelfInput: document.getElementById("playSelfInput"),
  passPlayerSelect: document.getElementById("passPlayerSelect"),
  passNoteInput: document.getElementById("passNoteInput"),
  voidPlayerSelect: document.getElementById("voidPlayerSelect"),
  voidInput: document.getElementById("voidInput"),
  voidNoteInput: document.getElementById("voidNoteInput"),
  fixPlayerSelect: document.getElementById("fixPlayerSelect"),
  fixInput: document.getElementById("fixInput"),
  fixNoteInput: document.getElementById("fixNoteInput"),
  addEventBtn: document.getElementById("addEventBtn"),
  undoBtn: document.getElementById("undoBtn"),
  eventMsg: document.getElementById("eventMsg"),

  boardBody: document.querySelector("#boardTable tbody"),
  jokerBox: document.getElementById("jokerBox"),
  playersBox: document.getElementById("playersBox"),
  closeVizPanelBtn: document.getElementById("closeVizPanelBtn"),
  vizPanel: document.getElementById("vizPanel"),
  handsViz: document.getElementById("handsViz"),
  logList: document.getElementById("logList"),
  replayStartBtn: document.getElementById("replayStartBtn"),
  replayPrevBtn: document.getElementById("replayPrevBtn"),
  replayPlayBtn: document.getElementById("replayPlayBtn"),
  replayNextBtn: document.getElementById("replayNextBtn"),
  replayEndBtn: document.getElementById("replayEndBtn"),
  replaySlider: document.getElementById("replaySlider"),
  replayStatus: document.getElementById("replayStatus"),
  replaySpeedSelect: document.getElementById("replaySpeedSelect"),
  openTimelineImportBtn: document.getElementById("openTimelineImportBtn"),
  timelineImportDialog: document.getElementById("timelineImportDialog"),
  timelineImportTextarea: document.getElementById("timelineImportTextarea"),
  applyTimelineImportBtn: document.getElementById("applyTimelineImportBtn"),
  closeTimelineImportBtn: document.getElementById("closeTimelineImportBtn"),
};

function init() {
  fillMainRankSelect();
  buildHandGrid();
  restorePanelVisibility();
  applyPanelVisibility();
  bindEvents();
  updateHandSummary();
  renderAll();
}

function safeStorageSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch (_) {
    // ignore storage errors
  }
}

function safeStorageGet(key) {
  try {
    return localStorage.getItem(key);
  } catch (_) {
    return null;
  }
}

function restorePanelVisibility() {
  state.panelHidden.events = safeStorageGet(STORAGE_KEYS.panelEventsHidden) === "1";
  state.panelHidden.viz = safeStorageGet(STORAGE_KEYS.panelVizHidden) === "1";
}

function persistPanelVisibility() {
  safeStorageSet(STORAGE_KEYS.panelEventsHidden, state.panelHidden.events ? "1" : "0");
  safeStorageSet(STORAGE_KEYS.panelVizHidden, state.panelHidden.viz ? "1" : "0");
}

function applyPanelVisibility() {
  if (els.layout) {
    els.layout.classList.toggle("panel-events-hidden", state.panelHidden.events);
    els.layout.classList.toggle("panel-viz-hidden", state.panelHidden.viz);
  }
  if (els.eventsPanel) {
    els.eventsPanel.classList.toggle("panel-hidden", state.panelHidden.events);
  }
  if (els.vizPanel) {
    els.vizPanel.classList.toggle("panel-hidden", state.panelHidden.viz);
  }
  if (els.showEventsPanelBtn) {
    els.showEventsPanelBtn.classList.toggle("hidden", !state.panelHidden.events);
  }
  if (els.showVizPanelBtn) {
    els.showVizPanelBtn.classList.toggle("hidden", !state.panelHidden.viz);
  }
}

function setPanelHidden(panelName, hidden) {
  if (panelName !== "events" && panelName !== "viz") return;
  state.panelHidden[panelName] = !!hidden;
  persistPanelVisibility();
  applyPanelVisibility();
}

function handToReadableText(hand, mainRank) {
  const parts = [];
  for (const key of HAND_KEYS) {
    const n = Number(hand[key] || 0);
    if (n <= 0) continue;
    parts.push(`${getKeyLabel(key, mainRank)}x${n}`);
  }
  return parts.join(" ");
}

function handToQuickText(hand) {
  const baseDesc = ["A", "K", "Q", "J", "10", "9", "8", "7", "6", "5", "4", "3", "2"];
  const nonMainDesc = baseDesc.filter((k) => k !== state.mainRank);
  const order = ["BJ", "SJ", "H_MAIN", state.mainRank, ...nonMainDesc];
  const tokenMap = {
    H_MAIN: "H",
    SJ: "Y",
    BJ: "X",
  };
  let out = "";
  for (const key of order) {
    const n = Math.max(0, Math.round(Number(hand[key] || 0)));
    const token = tokenMap[key] || key;
    for (let i = 0; i < n; i += 1) {
      out += token;
    }
  }
  return out;
}

function buildHandStageSingleGapSnapshot() {
  if (!state.initialHand) return null;
  const trackedRanks = getBoardRowKeys(state.mainRank).filter((r) => STANDARD_RANKS.includes(r));
  const singles = trackedRanks.filter((r) => (state.initialHand[r] || 0) === 1);
  const gaps = trackedRanks.filter((r) => (state.initialHand[r] || 0) === 0);
  const outside = {};
  for (const r of trackedRanks) {
    const total = getTotalForKey(r, state.mainRank);
    outside[r] = Math.max(0, total - (state.initialHand[r] || 0));
  }
  return { singles, gaps, outside };
}

function eventToTimelineTextLine(ev) {
  if (ev.type === "play") {
    return `${PLAYER_NAMES[ev.player]}出牌: ${ev.raw || ev.cards.join("")}`;
  }
  if (ev.type === "pass") {
    return `${PLAYER_NAMES[ev.player]}过牌${ev.note ? `: ${ev.note}` : ""}`;
  }
  if (ev.type === "void") {
    return `${PLAYER_NAMES[ev.player]}断牌: ${ev.raw || ev.cards.join("")}`;
  }
  if (ev.type === "fix") {
    return `${PLAYER_NAMES[ev.player]}修正: ${ev.raw || ev.cards.join("")}`;
  }
  return "";
}

function buildTimelineText(events = state.events) {
  return events.map((ev) => eventToTimelineTextLine(ev)).filter(Boolean).join("\n");
}

function persistMainAndHandByKeys(keys, mainRank, hand, quickText = "") {
  const normalized = {};
  for (const key of HAND_KEYS) {
    normalized[key] = Math.max(0, Math.round(Number(hand[key] || 0)));
  }
  safeStorageSet(keys.mainRank, String(mainRank));
  safeStorageSet(keys.handJson, JSON.stringify(normalized));
  const quick = String(quickText || "").trim() || handToQuickText(normalized);
  safeStorageSet(keys.handQuickTxt, quick);
  const txt = `主牌点数: ${mainRank}\n我的手牌: ${handToReadableText(normalized, mainRank)}`;
  safeStorageSet(keys.mainHandTxt, txt);
  if (keys.updatedAt) {
    safeStorageSet(keys.updatedAt, String(Date.now()));
  }
}

function persistTimelineByKeys(keys, events = state.events) {
  safeStorageSet(keys.timelineTxt, buildTimelineText(events));
  safeStorageSet(keys.eventsJson, JSON.stringify(events));
  if (keys.updatedAt) {
    safeStorageSet(keys.updatedAt, String(Date.now()));
  }
}

function getSnapshotUpdatedAt(keys) {
  if (!keys || !keys.updatedAt) return 0;
  const raw = Number(safeStorageGet(keys.updatedAt) || 0);
  return Number.isFinite(raw) ? raw : 0;
}

function persistLastMainAndHand(mainRank, hand, quickText = "") {
  persistMainAndHandByKeys(STORAGE_KEYS, mainRank, hand, quickText);
}

function persistTimelineText(events = state.events) {
  persistTimelineByKeys(STORAGE_KEYS, events);
}

function loadMainAndHandToInputsByKeys(keys) {
  const rank = safeStorageGet(keys.mainRank);
  const handJson = safeStorageGet(keys.handJson);
  if (!rank || !handJson) return;
  if (!STANDARD_RANKS.includes(rank)) return;

  let hand;
  try {
    hand = JSON.parse(handJson);
  } catch (_) {
    return;
  }
  if (!hand || typeof hand !== "object") return;

  state.mainRank = rank;
  if (els.mainRank) {
    els.mainRank.value = rank;
  }
  buildHandGrid();

  const normalized = {};
  for (const key of HAND_KEYS) {
    const raw = Number(hand[key] || 0);
    const max = getTotalForKey(key, rank);
    normalized[key] = Math.max(0, Math.min(max, Math.round(raw)));
  }
  setHandToInputs(normalized);
  const quickStored = String(safeStorageGet(keys.handQuickTxt) || "").trim();
  if (els.handQuickInput) {
    els.handQuickInput.value = quickStored || handToQuickText(normalized);
  }
  return normalized;
}

function normalizeStoredEvents(rawEvents) {
  if (!Array.isArray(rawEvents)) return [];
  const normalized = [];

  for (const ev of rawEvents) {
    if (!ev || typeof ev !== "object") continue;
    const type = String(ev.type || "");
    const player = String(ev.player || "");
    if (!PLAYERS.includes(player)) continue;

    if (type === "play") {
      const cards = Array.isArray(ev.cards) ? ev.cards.filter((k) => HAND_KEYS.includes(k)) : [];
      if (cards.length === 0) continue;
      normalized.push({
        type: "play",
        player,
        cards: cards.slice(),
        raw: String(ev.raw || ""),
        note: String(ev.note || ""),
      });
      continue;
    }

    if (type === "pass") {
      normalized.push({
        type: "pass",
        player,
        note: String(ev.note || ""),
      });
      continue;
    }

    if (type === "void" || type === "fix") {
      const cards = Array.isArray(ev.cards) ? ev.cards.filter((k) => HAND_KEYS.includes(k)) : [];
      if (cards.length === 0) continue;
      normalized.push({
        type,
        player,
        cards: cards.slice(),
        raw: String(ev.raw || ""),
        note: String(ev.note || ""),
      });
    }
  }

  return normalized;
}

function parseStoredTimelineTextToEvents(rawText) {
  const text = String(rawText || "");
  if (!text.trim()) return [];
  const lines = text.split(/\r?\n/);
  const importedEvents = [];
  for (const line of lines) {
    const parsed = parseTimelineImportLine(line);
    if (parsed.kind !== "event") continue;
    if (parsed.eventType === "play") {
      const cards = parseCards(parsed.raw || "", state.mainRank);
      if (cards.length === 0) continue;
      const combo = validatePlayCombo(cards);
      if (!combo.ok) continue;
      importedEvents.push({
        type: "play",
        player: parsed.player,
        cards,
        raw: parsed.raw,
        note: "",
      });
      continue;
    }
    if (parsed.eventType === "pass") {
      importedEvents.push({
        type: "pass",
        player: parsed.player,
        note: parsed.note || "",
      });
      continue;
    }
    if (parsed.eventType === "void" || parsed.eventType === "fix") {
      const cards = parseCards(parsed.raw || "", state.mainRank);
      if (cards.length === 0) continue;
      importedEvents.push({
        type: parsed.eventType,
        player: parsed.player,
        cards,
        raw: parsed.raw,
        note: "",
      });
    }
  }
  return normalizeStoredEvents(importedEvents);
}

function coerceStoredEventsPayload(parsed) {
  if (Array.isArray(parsed)) return parsed;
  if (parsed && typeof parsed === "object") {
    if (Array.isArray(parsed.events)) return parsed.events;
    if (Array.isArray(parsed.timeline)) return parsed.timeline;
    if (Array.isArray(parsed.data)) return parsed.data;
  }
  return [];
}

function restoreLastGameFromStorage(keys = LAST_COMPLETED_KEYS) {
  stopReplayPlayback();
  const hand = loadMainAndHandToInputsByKeys(keys);
  if (!hand) return false;

  const total = sum(Object.values(hand));
  if (total !== 27) return false;

  state.initialHand = { ...hand };
  state.handStageSingleGapSnapshot = buildHandStageSingleGapSnapshot();
  state.started = true;

  const eventsJson = safeStorageGet(keys.eventsJson);
  if (!eventsJson) {
    const timelineTxt = safeStorageGet(keys.timelineTxt) || "";
    const restored = parseStoredTimelineTextToEvents(timelineTxt);
    state.events = restored;
    state.replayIndex = restored.length;
    return true;
  }

  try {
    const parsed = JSON.parse(eventsJson);
    const payload = coerceStoredEventsPayload(parsed);
    let restored = normalizeStoredEvents(payload);
    if (restored.length === 0) {
      const timelineTxt = safeStorageGet(keys.timelineTxt) || "";
      restored = parseStoredTimelineTextToEvents(timelineTxt);
    }
    state.events = restored;
    state.replayIndex = restored.length;
  } catch (_) {
    const timelineTxt = safeStorageGet(keys.timelineTxt) || "";
    const restored = parseStoredTimelineTextToEvents(timelineTxt);
    state.events = restored;
    state.replayIndex = restored.length;
  }
  return true;
}

function fillMainRankSelect() {
  const mainRankOptions = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];
  els.mainRank.innerHTML = mainRankOptions.map((rank) => `<option value="${rank}">${rank}</option>`).join("");
  els.mainRank.value = state.mainRank;
}

function buildHandGrid() {
  els.handGrid.innerHTML = "";
  const keys = [...STANDARD_RANKS, "H_MAIN", "SJ", "BJ"];

  for (const key of keys) {
    const wrapper = document.createElement("div");
    wrapper.className = "rank-card";
    wrapper.dataset.key = key;

    const head = document.createElement("div");
    head.className = "rank-head";

    const name = document.createElement("span");
    name.className = "rank-name";
    name.textContent = getKeyLabel(key, state.mainRank);

    const limit = document.createElement("span");
    limit.className = "rank-limit";
    limit.textContent = `/ ${getTotalForKey(key, state.mainRank)}`;

    head.append(name, limit);

    const counter = document.createElement("div");
    counter.className = "counter";

    const minus = document.createElement("button");
    minus.type = "button";
    minus.textContent = "-";
    minus.addEventListener("click", () => stepHandInput(key, -1));

    const input = document.createElement("input");
    input.type = "number";
    input.min = "0";
    input.max = String(getTotalForKey(key, state.mainRank));
    input.value = "0";
    input.id = `hand-${key}`;
    input.addEventListener("input", () => normalizeHandInput(key));

    const plus = document.createElement("button");
    plus.type = "button";
    plus.textContent = "+";
    plus.addEventListener("click", () => stepHandInput(key, 1));

    counter.append(minus, input, plus);
    wrapper.append(head, counter);
    els.handGrid.appendChild(wrapper);
  }
}

function bindEvents() {
  els.mainRank.addEventListener("change", onMainRankChange);
  els.calcInitBtn.addEventListener("click", startFromCurrentHand);
  els.parseHandBtn.addEventListener("click", fillHandByQuickText);
  els.handQuickInput.addEventListener("keydown", onHandQuickInputKeydown);
  els.handQuickInput.addEventListener("input", onHandQuickInput);
  const playInputBindings = [
    ["up", els.playUpInput],
    ["partner", els.playPartnerInput],
    ["down", els.playDownInput],
    ["self", els.playSelfInput],
  ];
  playInputBindings.forEach(([player, el]) => {
    if (!el) return;
    el.addEventListener("keydown", (e) => onPlayInputKeydown(e, player, el));
  });
  els.loadDemoBtn.addEventListener("click", loadLastGame);
  els.resetBtn.addEventListener("click", resetAll);
  els.addEventBtn.addEventListener("click", onAddEvent);
  els.undoBtn.addEventListener("click", onUndo);

  for (const radio of document.querySelectorAll('input[name="eventType"]')) {
    radio.addEventListener("change", onEventTypeChange);
  }

  if (els.replayStartBtn) {
    els.replayStartBtn.addEventListener("click", () => setReplayIndex(0));
  }
  if (els.replayPrevBtn) {
    els.replayPrevBtn.addEventListener("click", () => setReplayIndex(state.replayIndex - 1));
  }
  if (els.replayNextBtn) {
    els.replayNextBtn.addEventListener("click", () => setReplayIndex(state.replayIndex + 1));
  }
  if (els.replayEndBtn) {
    els.replayEndBtn.addEventListener("click", () => setReplayIndex(state.events.length));
  }
  if (els.replayPlayBtn) {
    els.replayPlayBtn.addEventListener("click", toggleReplayPlayPause);
  }
  if (els.replaySlider) {
    els.replaySlider.addEventListener("input", (e) => {
      const next = Number(e.target.value || 0);
      setReplayIndex(next);
    });
  }
  if (els.replaySpeedSelect) {
    els.replaySpeedSelect.addEventListener("change", () => {
      const ms = Number(els.replaySpeedSelect.value || 900);
      state.replaySpeedMs = Math.max(200, ms);
      if (state.replayPlaying) {
        startReplayPlayback();
      } else {
        renderReplayControls();
      }
    });
  }
  if (els.openTimelineImportBtn) {
    els.openTimelineImportBtn.addEventListener("click", openTimelineImportDialog);
  }
  if (els.applyTimelineImportBtn) {
    els.applyTimelineImportBtn.addEventListener("click", onApplyTimelineImport);
  }
  if (els.closeTimelineImportBtn) {
    els.closeTimelineImportBtn.addEventListener("click", closeTimelineImportDialog);
  }
  if (els.closeEventsPanelBtn) {
    els.closeEventsPanelBtn.addEventListener("click", () => setPanelHidden("events", true));
  }
  if (els.closeVizPanelBtn) {
    els.closeVizPanelBtn.addEventListener("click", () => setPanelHidden("viz", true));
  }
  if (els.showEventsPanelBtn) {
    els.showEventsPanelBtn.addEventListener("click", () => setPanelHidden("events", false));
  }
  if (els.showVizPanelBtn) {
    els.showVizPanelBtn.addEventListener("click", () => setPanelHidden("viz", false));
  }
}

function onHandQuickInputKeydown(e) {
  if (e.key === "Enter") {
    e.preventDefault();
    startFromCurrentHand();
    return;
  }
  if (e.key !== "ArrowUp" && e.key !== "ArrowDown") return;
  if (state.handQuickHistory.length === 0) return;
  e.preventDefault();

  if (state.handQuickHistoryNav === -1) {
    state.handQuickDraft = els.handQuickInput.value;
  }

  if (e.key === "ArrowUp") {
    if (state.handQuickHistoryNav < state.handQuickHistory.length - 1) {
      state.handQuickHistoryNav += 1;
    }
  } else if (state.handQuickHistoryNav > -1) {
    state.handQuickHistoryNav -= 1;
  }

  state.handQuickSuppressInputReset = true;
  if (state.handQuickHistoryNav === -1) {
    els.handQuickInput.value = state.handQuickDraft;
  } else {
    const idx = state.handQuickHistory.length - 1 - state.handQuickHistoryNav;
    els.handQuickInput.value = state.handQuickHistory[idx];
  }
  state.handQuickSuppressInputReset = false;
}

function onHandQuickInput() {
  if (state.handQuickSuppressInputReset) return;
  state.handQuickHistoryNav = -1;
}

function pushHandQuickHistory(raw) {
  const text = (raw || "").trim();
  if (!text) return;

  const last = state.handQuickHistory[state.handQuickHistory.length - 1];
  if (last === text) {
    state.handQuickHistoryNav = -1;
    return;
  }

  state.handQuickHistory.push(text);
  if (state.handQuickHistory.length > 80) {
    state.handQuickHistory.shift();
  }
  state.handQuickHistoryNav = -1;
}

function onPlayInputKeydown(e, player, inputEl) {
  if (e.key !== "Enter") return;
  e.preventDefault();
  const ok = appendPlayEvent(player, inputEl.value.trim());
  if (ok) {
    inputEl.value = "";
  }
}

function appendPlayEvent(player, cardsText, note = "", options = {}) {
  if (!state.started || !state.initialHand) {
    setMsg("请先点击“开始计牌”。", "warn");
    return false;
  }
  const cards = parseCards(cardsText, state.mainRank);
  if (cards.length === 0) {
    setMsg(`${PLAYER_NAMES[player]}出牌串未识别到点数，请检查输入。`, "error");
    return false;
  }
  const combo = validatePlayCombo(cards);
  if (!combo.ok) {
    setMsg(`${PLAYER_NAMES[player]}出牌串牌型不合法（${combo.reason}）。仅支持: ${ALLOWED_PLAY_TYPES_TEXT}。请纠正后重试。`, "error");
    return false;
  }

  state.events.push({
    type: "play",
    player,
    cards,
    raw: cardsText,
    note,
  });
  stopReplayPlayback();
  state.replayIndex = state.events.length;
  if (options.persist !== false) {
    persistTimelineText(state.events);
    persistCompletedLastGameIfReady(state.events);
  }

  if (options.render !== false) {
    renderAll();
  }
  if (options.message !== false) {
    setMsg(`已添加: ${PLAYER_NAMES[player]}出牌 ${cardsText}`, "ok");
  }
  return true;
}

function onMainRankChange() {
  state.mainRank = els.mainRank.value;
  state.started = false;
  state.events = [];
  state.initialHand = null;
  state.handStageSingleGapSnapshot = null;
  resetReplayState(0);
  buildHandGrid();
  updateHandSummary();
  renderAll();
  setMsg("已切换主牌并清空局面，请重新录入手牌后开始计牌。", "warn");
}

function getTotalForKey(key, mainRank) {
  if (key === "SJ" || key === "BJ") return 2;
  if (key === "H_MAIN") return 2;
  if (STANDARD_RANKS.includes(key)) {
    return key === mainRank ? 6 : 8;
  }
  return 0;
}

function getKeyLabel(key, mainRank) {
  if (key === "SJ") return "小王";
  if (key === "BJ") return "大王";
  if (key === "H_MAIN") return `红${mainRank}`;
  if (key === mainRank) return `${key}(主)`;
  return key;
}

function getHandFromInputs() {
  const hand = {};
  for (const key of HAND_KEYS) {
    const input = document.getElementById(`hand-${key}`);
    hand[key] = Number(input?.value || 0);
  }
  return hand;
}

function setHandToInputs(hand) {
  for (const key of HAND_KEYS) {
    const input = document.getElementById(`hand-${key}`);
    if (!input) continue;
    input.value = String(hand[key] || 0);
    input.max = String(getTotalForKey(key, state.mainRank));
  }
  updateHandSummary();
}

function normalizeHandInput(key) {
  const input = document.getElementById(`hand-${key}`);
  if (!input) return;
  const max = getTotalForKey(key, state.mainRank);
  let v = Number(input.value || 0);
  if (!Number.isFinite(v)) v = 0;
  v = Math.max(0, Math.min(max, Math.round(v)));
  input.value = String(v);
  updateHandSummary();
}

function stepHandInput(key, delta) {
  const input = document.getElementById(`hand-${key}`);
  if (!input) return;
  const max = getTotalForKey(key, state.mainRank);
  let v = Number(input.value || 0);
  if (!Number.isFinite(v)) v = 0;
  v = Math.max(0, Math.min(max, v + delta));
  input.value = String(v);
  updateHandSummary();
}

function updateHandSummary() {
  const hand = getHandFromInputs();
  const total = sum(Object.values(hand));
  let msg = `当前共 ${total} 张`;
  if (total === 27) {
    msg += "，可以开始计牌";
  } else if (total < 27) {
    msg += `，还差 ${27 - total} 张`;
  } else {
    msg += `，超出 ${total - 27} 张`;
  }
  els.handSummary.textContent = msg;
}

function fillHandByQuickText() {
  const raw = els.handQuickInput.value.trim();
  if (!raw) {
    setMsg("请先输入手牌串。", "warn");
    return false;
  }

  const tokens = parseCards(raw, state.mainRank);
  if (tokens.length === 0) {
    setMsg("手牌串未识别到点数，请检查输入。", "error");
    return false;
  }
  pushHandQuickHistory(raw);

  const hand = {};
  for (const key of HAND_KEYS) hand[key] = 0;
  for (const tk of tokens) {
    if (!(tk in hand)) continue;
    hand[tk] += 1;
  }

  const overflow = [];
  for (const key of HAND_KEYS) {
    const max = getTotalForKey(key, state.mainRank);
    if (hand[key] > max) {
      overflow.push(`${getKeyLabel(key, state.mainRank)}>${max}`);
      hand[key] = max;
    }
  }

  setHandToInputs(hand);
  const total = sum(Object.values(hand));
  if (overflow.length > 0) {
    setMsg(`已填充手牌，但存在超量并已截断: ${overflow.join("，")}`, "warn");
    return false;
  }
  if (total !== 27) {
    setMsg(`已填充手牌，当前${total}张。请补齐/调整到27张后开始。`, "warn");
    return false;
  }
  setMsg("已按手牌串填充。", "ok");
  return true;
}

function startFromCurrentHand() {
  const quickText = (els.handQuickInput?.value || "").trim();
  if (quickText) {
    const ok = fillHandByQuickText();
    if (!ok) return false;
  }

  const hand = getHandFromInputs();
  const total = sum(Object.values(hand));
  if (total !== 27) {
    setMsg(`手牌总数必须是27张，当前是${total}张。`, "error");
    return false;
  }

  state.initialHand = { ...hand };
  state.handStageSingleGapSnapshot = buildHandStageSingleGapSnapshot();
  state.started = true;
  state.events = [];
  resetReplayState(0);
  persistLastMainAndHand(state.mainRank, state.initialHand, quickText);
  persistTimelineText(state.events);
  renderAll();
  setMsg("已开始计牌。接下来可以逐轮录入出牌与断牌标记。", "ok");
  return true;
}

function resetAll() {
  state.started = false;
  state.mainRank = "2";
  state.events = [];
  state.initialHand = null;
  state.handStageSingleGapSnapshot = null;
  if (els.mainRank) {
    els.mainRank.value = "2";
  }
  if (els.handQuickInput) {
    els.handQuickInput.value = "";
  }
  resetReplayState(0);
  buildHandGrid();
  updateHandSummary();
  renderAll();
  setMsg("已重置。", "ok");
}

function loadLastGame() {
  const completedTs = getSnapshotUpdatedAt(LAST_COMPLETED_KEYS);
  const legacyTs = getSnapshotUpdatedAt(STORAGE_KEYS);
  const candidates = [
    { keys: LAST_COMPLETED_KEYS, kind: "completed", ts: completedTs },
    { keys: STORAGE_KEYS, kind: "legacy", ts: legacyTs },
  ];
  candidates.sort((a, b) => b.ts - a.ts);
  // Backward compatibility:
  // when no timestamp is available in old cache, keep historical preference
  // to completed snapshot first.
  if (completedTs <= 0 && legacyTs <= 0) {
    candidates[0] = { keys: LAST_COMPLETED_KEYS, kind: "completed", ts: 0 };
    candidates[1] = { keys: STORAGE_KEYS, kind: "legacy", ts: 0 };
  }

  for (const candidate of candidates) {
    const ok = restoreLastGameFromStorage(candidate.keys);
    if (!ok) continue;
    state.replayIndex = 0;
    renderAll();
    if (state.events.length > 0) {
      if (candidate.kind === "completed") {
        setMsg(`已加载最后一局（已产生头游和二游），共${state.events.length}条事件。`, "ok");
      } else {
        setMsg(`已加载最近缓存的一局（兼容模式），共${state.events.length}条事件。`, "warn");
      }
    } else if (candidate.kind === "completed") {
      setMsg("已加载最后一局，但事件为空，因此“上一步/下一步”不会变化。", "warn");
    } else {
      setMsg("已加载最近缓存的一局，但事件为空，因此“上一步/下一步”不会变化。", "warn");
    }
    return;
  }

  if (window.location.protocol === "file:") {
    setMsg("当前是 file:// 打开页面，本地缓存与 http://127.0.0.1:8788 相互隔离。建议改用同一地址访问，或先在当前模式完成一局再加载。", "warn");
    return;
  }

  setMsg("未找到可加载的最后一局，请先让某局产生头游和二游后再试。", "warn");
}

function onEventTypeChange() {
  const type = document.querySelector('input[name="eventType"]:checked')?.value;
  els.playForm.classList.toggle("hidden", type !== "play");
  els.passForm.classList.toggle("hidden", type !== "pass");
  els.voidForm.classList.toggle("hidden", type !== "void");
  els.fixForm.classList.toggle("hidden", type !== "fix");
}

function onAddEvent() {
  if (!state.started || !state.initialHand) {
    setMsg("请先点击“开始计牌”。", "warn");
    return;
  }

  const type = document.querySelector('input[name="eventType"]:checked')?.value;

  if (type === "play") {
    const pending = [
      ["up", els.playUpInput?.value?.trim() || ""],
      ["partner", els.playPartnerInput?.value?.trim() || ""],
      ["down", els.playDownInput?.value?.trim() || ""],
      ["self", els.playSelfInput?.value?.trim() || ""],
    ].filter(([, text]) => text);

    if (pending.length === 0) {
      setMsg("请在上/对/下/我的出牌框中输入至少一条，再添加。", "warn");
      return;
    }

    for (const [player, text] of pending) {
      const ok = appendPlayEvent(player, text, "", { render: false, message: false, persist: false });
      if (!ok) return;
    }

    if (els.playUpInput) els.playUpInput.value = "";
    if (els.playPartnerInput) els.playPartnerInput.value = "";
    if (els.playDownInput) els.playDownInput.value = "";
    if (els.playSelfInput) els.playSelfInput.value = "";
  } else if (type === "pass") {
    const player = els.passPlayerSelect.value;
    const note = els.passNoteInput.value.trim();
    state.events.push({
      type: "pass",
      player,
      note,
    });
    els.passNoteInput.value = "";
  } else if (type === "void") {
    const player = els.voidPlayerSelect.value;
    const raw = els.voidInput.value.trim();
    const note = els.voidNoteInput.value.trim();
    const cards = parseCards(raw, state.mainRank);

    if (cards.length === 0) {
      setMsg("未识别到断牌点数，请检查输入。", "error");
      return;
    }

    state.events.push({
      type: "void",
      player,
      cards,
      raw,
      note,
    });

    els.voidInput.value = "";
    els.voidNoteInput.value = "";
  } else {
    const player = els.fixPlayerSelect.value;
    const raw = els.fixInput.value.trim();
    const note = els.fixNoteInput.value.trim();
    const cards = parseCards(raw, state.mainRank);

    if (cards.length === 0) {
      setMsg("未识别到修正点数，请检查输入。", "error");
      return;
    }

    state.events.push({
      type: "fix",
      player,
      cards,
      raw,
      note,
    });

    els.fixInput.value = "";
    els.fixNoteInput.value = "";
  }

  stopReplayPlayback();
  state.replayIndex = state.events.length;
  persistTimelineText(state.events);
  persistCompletedLastGameIfReady(state.events);
  renderAll();
  setMsg(type === "play" ? "出牌事件已添加。" : type === "pass" ? "过牌事件已添加。" : "事件已添加。", "ok");
}

function onUndo() {
  if (state.events.length === 0) {
    setMsg("没有可撤销事件。", "warn");
    return;
  }
  stopReplayPlayback();
  state.events.pop();
  state.replayIndex = Math.min(state.replayIndex, state.events.length);
  persistTimelineText(state.events);
  persistCompletedLastGameIfReady(state.events);
  renderAll();
  setMsg("已撤销上一步。", "ok");
}

function parseTimelineImportLine(rawLine) {
  const normalized = toHalfWidth(String(rawLine || "")).trim();
  if (!normalized) return { kind: "skip" };

  const line = normalized.replace(/^\d+\s*[.)、]\s*/, "").trim();
  if (!line) return { kind: "skip" };
  if (/^(->|→)/.test(line)) return { kind: "skip" };

  const playMatch = line.match(/^(我|上家|对家|下家)\s*出牌\s*[:：]\s*(.+)$/);
  if (playMatch) {
    return {
      kind: "event",
      eventType: "play",
      player: TIMELINE_PLAYER_MAP[playMatch[1]],
      raw: playMatch[2].trim(),
    };
  }

  const passMatch = line.match(/^(我|上家|对家|下家)\s*过牌(?:\s*[:：]\s*(.*))?$/);
  if (passMatch) {
    return {
      kind: "event",
      eventType: "pass",
      player: TIMELINE_PLAYER_MAP[passMatch[1]],
      note: (passMatch[2] || "").trim(),
    };
  }

  const voidMatch = line.match(/^(我|上家|对家|下家)\s*(?:断牌|标记断牌)\s*[:：]\s*(.+)$/);
  if (voidMatch) {
    return {
      kind: "event",
      eventType: "void",
      player: TIMELINE_PLAYER_MAP[voidMatch[1]],
      raw: voidMatch[2].trim(),
    };
  }

  const fixMatch = line.match(/^(我|上家|对家|下家)\s*(?:修正|冲突修正)\s*[:：]\s*(.+)$/);
  if (fixMatch) {
    return {
      kind: "event",
      eventType: "fix",
      player: TIMELINE_PLAYER_MAP[fixMatch[1]],
      raw: fixMatch[2].trim(),
    };
  }

  const legacyVoid = line.match(/^标记断牌\s*[:：]\s*(我|上家|对家|下家)\s*断\s*(.+)$/);
  if (legacyVoid) {
    return {
      kind: "event",
      eventType: "void",
      player: TIMELINE_PLAYER_MAP[legacyVoid[1]],
      raw: legacyVoid[2].trim(),
    };
  }

  const legacyFix = line.match(/^冲突修正\s*[:：]\s*(我|上家|对家|下家)\s*的\s*(.+?)\s*\+\d+$/);
  if (legacyFix) {
    return {
      kind: "event",
      eventType: "fix",
      player: TIMELINE_PLAYER_MAP[legacyFix[1]],
      raw: legacyFix[2].trim(),
    };
  }

  return { kind: "unknown", line };
}

function importTimelineText(raw) {
  if (!state.started || !state.initialHand) {
    setMsg("请先点击“开始计牌”。", "warn");
    return false;
  }
  if (!raw.trim()) {
    setMsg("请先粘贴要导入的时间线文本。", "warn");
    return false;
  }

  const lines = raw.split(/\r?\n/);
  const importedEvents = [];
  let imported = 0;
  let skipped = 0;

  stopReplayPlayback();

  for (let i = 0; i < lines.length; i += 1) {
    const parsed = parseTimelineImportLine(lines[i]);
    if (parsed.kind === "skip") {
      skipped += 1;
      continue;
    }
    if (parsed.kind === "unknown") {
      setMsg(`第${i + 1}行格式无法识别: ${lines[i].trim()}`, "error");
      return false;
    }

    if (parsed.eventType === "play") {
      if (!parsed.raw) {
        setMsg(`第${i + 1}行缺少出牌内容。`, "error");
        return false;
      }

      const cards = parseCards(parsed.raw || "", state.mainRank);
      if (cards.length === 0) {
        setMsg(`第${i + 1}行出牌串无法识别: ${lines[i].trim()}`, "error");
        return false;
      }
      const combo = validatePlayCombo(cards);
      if (!combo.ok) {
        setMsg(`第${i + 1}行出牌串牌型不合法（${combo.reason}）。仅支持: ${ALLOWED_PLAY_TYPES_TEXT}。`, "error");
        return false;
      }
      importedEvents.push({
        type: "play",
        player: parsed.player,
        cards,
        raw: parsed.raw,
        note: "",
      });
      imported += 1;
      continue;
    }

    if (parsed.eventType === "pass") {
      importedEvents.push({
        type: "pass",
        player: parsed.player,
        note: parsed.note || "",
      });
      imported += 1;
      continue;
    }

    if (parsed.eventType === "void" || parsed.eventType === "fix") {
      const cards = parseCards(parsed.raw || "", state.mainRank);
      if (cards.length === 0) {
        setMsg(`第${i + 1}行未识别到点数: ${lines[i].trim()}`, "error");
        return false;
      }
      importedEvents.push({
        type: parsed.eventType,
        player: parsed.player,
        cards,
        raw: parsed.raw,
        note: "",
      });
      imported += 1;
    }
  }

  if (imported === 0) {
    setMsg("未识别到可导入事件。请使用“我/上家/对家/下家 + 出牌/过牌: 内容”格式。", "warn");
    return false;
  }

  state.events = importedEvents;
  state.replayIndex = state.events.length;
  persistTimelineText(state.events);
  persistCompletedLastGameIfReady(state.events);
  renderAll();
  setMsg(`已按文本覆盖时间线，共${imported}条${skipped > 0 ? `，忽略${skipped}行` : ""}。`, "ok");
  return true;
}

function openTimelineImportDialog() {
  if (!els.timelineImportDialog || !els.timelineImportTextarea) return;
  if (els.timelineImportDialog.open) return;
  const lastTimeline = safeStorageGet(STORAGE_KEYS.timelineTxt) || "";
  const fallback = lastTimeline || buildTimelineText(state.events);
  els.timelineImportTextarea.value = fallback;
  if (typeof els.timelineImportDialog.showModal === "function") {
    els.timelineImportDialog.showModal();
  } else {
    els.timelineImportDialog.setAttribute("open", "open");
  }
}

function closeTimelineImportDialog() {
  if (!els.timelineImportDialog) return;
  if (typeof els.timelineImportDialog.close === "function") {
    els.timelineImportDialog.close();
  } else {
    els.timelineImportDialog.removeAttribute("open");
  }
}

function onApplyTimelineImport() {
  if (!els.timelineImportTextarea) return;
  const ok = importTimelineText(els.timelineImportTextarea.value || "");
  if (ok) {
    closeTimelineImportDialog();
  }
}

function clearReplayTimer() {
  if (!state.replayTimer) return;
  clearInterval(state.replayTimer);
  state.replayTimer = null;
}

function stopReplayPlayback() {
  clearReplayTimer();
  state.replayPlaying = false;
}

function resetReplayState(index = 0) {
  stopReplayPlayback();
  state.replayIndex = Math.max(0, Number(index || 0));
}

function clampReplayIndex(index) {
  const max = state.events.length;
  const n = Number(index);
  if (!Number.isFinite(n)) return max;
  return Math.max(0, Math.min(max, Math.round(n)));
}

function setReplayIndex(index) {
  stopReplayPlayback();
  state.replayIndex = clampReplayIndex(index);
  renderAll();
}

function startReplayPlayback() {
  if (!state.started || !state.initialHand) return;
  if (state.events.length === 0) return;

  stopReplayPlayback();
  state.replayPlaying = true;
  if (state.replayIndex >= state.events.length) {
    state.replayIndex = 0;
  }

  const step = () => {
    if (!state.replayPlaying) return;
    if (state.replayIndex >= state.events.length) {
      stopReplayPlayback();
      renderAll();
      return;
    }
    state.replayIndex += 1;
    if (state.replayIndex >= state.events.length) {
      stopReplayPlayback();
    }
    renderAll();
  };

  state.replayTimer = setInterval(step, Math.max(200, state.replaySpeedMs || 900));
  renderAll();
}

function toggleReplayPlayPause() {
  if (state.replayPlaying) {
    stopReplayPlayback();
    renderAll();
    return;
  }
  startReplayPlayback();
}

function parseCards(text, mainRank) {
  if (!text) return [];
  let t = String(text);

  t = toHalfWidth(t).toUpperCase();
  t = t.replace(/十/g, "10");
  t = t.replace(/小王/g, " SJ ");
  t = t.replace(/大王/g, " BJ ");
  t = t.replace(/王牌/g, " BJ ");

  const escapedMain = mainRank === "10" ? "10|T|十" : mainRank;
  const redMainRegex = new RegExp(`(红桃|红|♥|❤)\\s*(${escapedMain})`, "gi");
  t = t.replace(redMainRegex, " HMAIN ");
  const redMainRegexRev = new RegExp(`(${escapedMain})\\s*(红桃|红|♥|❤)`, "gi");
  t = t.replace(redMainRegexRev, " HMAIN ");

  t = t.replace(/[♣♠♦]/g, " ");
  t = t.replace(/[♥❤]/g, " ");
  t = t.replace(/T/g, "10");

  const tokens = [];
  const re = /(HMAIN|SJ|BJ|10|X|Y|H|[1-9JQKA])/g;
  let m;
  while ((m = re.exec(t)) !== null) {
    const tk = m[1];
    if (tk === "HMAIN" || tk === "H") tokens.push("H_MAIN");
    else if (tk === "X") tokens.push("BJ");
    else if (tk === "Y") tokens.push("SJ");
    else if (tk === "1") tokens.push("A");
    else tokens.push(tk);
  }
  return tokens;
}

function toHalfWidth(input) {
  let out = "";
  for (const ch of input) {
    const code = ch.charCodeAt(0);
    if (code >= 65281 && code <= 65374) {
      out += String.fromCharCode(code - 65248);
    } else if (code === 12288) {
      out += " ";
    } else {
      out += ch;
    }
  }
  return out;
}

function countCards(cards) {
  const map = {};
  for (const c of cards) {
    map[c] = (map[c] || 0) + 1;
  }
  return map;
}

function isConsecutiveByOrder(rankKeys, order) {
  if (!rankKeys || rankKeys.length === 0) return false;
  const idx = rankKeys.map((k) => order.indexOf(k)).sort((a, b) => a - b);
  if (idx.some((n) => n < 0)) return false;
  for (let i = 1; i < idx.length; i += 1) {
    if (idx[i] !== idx[i - 1] + 1) return false;
  }
  return true;
}

function hasTopTwoFinish(finishInfo) {
  const infos = Object.values(finishInfo || {});
  const hasFirst = infos.some((it) => Number(it?.rank) === 1);
  const hasSecond = infos.some((it) => Number(it?.rank) === 2);
  return hasFirst && hasSecond;
}

function persistCompletedLastGameIfReady(events = state.events) {
  if (!state.started || !state.initialHand) return false;
  const gs = computeGameState(events.length);
  if (!hasTopTwoFinish(gs.finishInfo)) return false;
  const quickText = (els.handQuickInput?.value || "").trim();
  persistMainAndHandByKeys(LAST_COMPLETED_KEYS, state.mainRank, state.initialHand, quickText);
  persistTimelineByKeys(LAST_COMPLETED_KEYS, events);
  return true;
}

function getWildcardMeta(cards) {
  let wildCount = 0;
  const fixedCounts = {};
  for (const c of cards || []) {
    if (c === "H_MAIN") {
      wildCount += 1;
      continue;
    }
    fixedCounts[c] = (fixedCounts[c] || 0) + 1;
  }
  return { wildCount, fixedCounts, fixedKeys: Object.keys(fixedCounts) };
}

function isJokerKey(key) {
  return key === "SJ" || key === "BJ";
}

function findConsecutiveWindow(fixedCounts, windowLength, perRankLimit) {
  const fixedKeys = Object.keys(fixedCounts || {});
  const orders = [HIGH_ACE_STRAIGHT_ORDER, LOW_ACE_STRAIGHT_ORDER];
  for (const order of orders) {
    if (windowLength > order.length) continue;
    for (let start = 0; start <= order.length - windowLength; start += 1) {
      const window = order.slice(start, start + windowLength);
      const set = new Set(window);
      let ok = true;
      for (const key of fixedKeys) {
        if (!set.has(key) || (fixedCounts[key] || 0) > perRankLimit) {
          ok = false;
          break;
        }
      }
      if (ok) return window;
    }
  }
  return null;
}

function canFormSameRankCombo(cards, targetCount) {
  if (!cards || cards.length !== targetCount) return false;
  const { wildCount, fixedCounts, fixedKeys } = getWildcardMeta(cards);
  const candidateRanks = [...STANDARD_RANKS, "SJ", "BJ"];
  for (const target of candidateRanks) {
    let ok = true;
    for (const key of fixedKeys) {
      if (key !== target) {
        ok = false;
        break;
      }
    }
    if (!ok) continue;

    const need = targetCount - (fixedCounts[target] || 0);
    if (need < 0) continue;
    if (isJokerKey(target) && need > 0) continue; // 红配不能代王
    if (need === wildCount) return true;
  }
  return false;
}

function canFormConsecutiveGroups(cards, groupCount, eachCount) {
  if (!cards || cards.length !== groupCount * eachCount) return false;
  const { fixedCounts, fixedKeys } = getWildcardMeta(cards);
  if (fixedKeys.some((k) => !STANDARD_RANKS.includes(k))) return false;
  return Boolean(findConsecutiveWindow(fixedCounts, groupCount, eachCount));
}

function canFormThreeWithTwo(cards) {
  if (!cards || cards.length !== 5) return false;
  const { wildCount, fixedCounts, fixedKeys } = getWildcardMeta(cards);
  const candidateRanks = [...STANDARD_RANKS, "SJ", "BJ"];

  for (const tripleRank of candidateRanks) {
    for (const pairRank of candidateRanks) {
      if (tripleRank === pairRank) continue;

      let ok = true;
      for (const key of fixedKeys) {
        if (key !== tripleRank && key !== pairRank) {
          ok = false;
          break;
        }
      }
      if (!ok) continue;

      const needTriple = 3 - (fixedCounts[tripleRank] || 0);
      const needPair = 2 - (fixedCounts[pairRank] || 0);
      if (needTriple < 0 || needPair < 0) continue;
      if (isJokerKey(tripleRank) && needTriple > 0) continue; // 红配不能代王
      if (isJokerKey(pairRank) && needPair > 0) continue; // 红配不能代王
      if (needTriple + needPair === wildCount) return true;
    }
  }
  return false;
}

function canFormFourJokersBomb(cards) {
  if (!cards || cards.length !== 4) return false;
  const { wildCount, fixedKeys } = getWildcardMeta(cards);
  if (wildCount > 0) return false;
  return fixedKeys.length > 0 && fixedKeys.every((k) => isJokerKey(k));
}

function canFormSameRankBomb(cards) {
  if (!cards || cards.length < 4) return false;
  const { wildCount, fixedCounts, fixedKeys } = getWildcardMeta(cards);
  if (fixedKeys.some((k) => isJokerKey(k))) return false;

  for (const target of STANDARD_RANKS) {
    let ok = true;
    for (const key of fixedKeys) {
      if (key !== target) {
        ok = false;
        break;
      }
    }
    if (!ok) continue;
    const need = cards.length - (fixedCounts[target] || 0);
    if (need === wildCount) return true;
  }
  return false;
}

function canFormBomb(cards) {
  return canFormFourJokersBomb(cards) || canFormSameRankBomb(cards);
}

function inferBombPointRank(cards) {
  if (!cards || cards.length < 4) return null;
  if (canFormFourJokersBomb(cards)) return null;
  const { wildCount, fixedCounts, fixedKeys } = getWildcardMeta(cards);
  if (fixedKeys.some((k) => isJokerKey(k))) return null;
  for (const target of STANDARD_RANKS) {
    let ok = true;
    for (const key of fixedKeys) {
      if (key !== target) {
        ok = false;
        break;
      }
    }
    if (!ok) continue;
    const need = cards.length - (fixedCounts[target] || 0);
    if (need === wildCount) return target;
  }
  return null;
}

function getStraightRankKeys(cards) {
  if (!cards || cards.length < 5 || cards.length > STANDARD_RANKS.length) return null;
  const { fixedCounts, fixedKeys } = getWildcardMeta(cards);
  if (fixedKeys.some((k) => !STANDARD_RANKS.includes(k))) return null;
  return findConsecutiveWindow(fixedCounts, cards.length, 1);
}

function validatePlayCombo(cards) {
  const n = cards.length;

  if (n === 1) return { ok: true, type: "single" };
  if (n === 2 && canFormSameRankCombo(cards, 2)) return { ok: true, type: "pair" };
  if (n === 3 && canFormSameRankCombo(cards, 3)) return { ok: true, type: "triple" };

  if (n >= 4 && canFormBomb(cards)) return { ok: true, type: "bomb" };

  const straightKeys = getStraightRankKeys(cards);
  if (straightKeys) return { ok: true, type: "straight" };

  if (n === 5 && canFormThreeWithTwo(cards)) {
    return { ok: true, type: "three_with_two" };
  }

  const isSteelPlate = canFormConsecutiveGroups(cards, 2, 3);
  if (isSteelPlate) return { ok: true, type: "steel_plate" };

  const isTriplePairs = canFormConsecutiveGroups(cards, 3, 2);
  if (isTriplePairs) return { ok: true, type: "triple_pairs" };

  if (n === 2) return { ok: false, reason: "2张必须组成对子" };
  if (n === 3) return { ok: false, reason: "3张必须是三不带" };
  if (n === 4) return { ok: false, reason: "4张必须是炸弹（四王或四张同点）" };
  if (n === 5) return { ok: false, reason: "5张必须是三带二、顺子或炸弹" };
  if (n === 6) return { ok: false, reason: "6张必须是钢板、三连对、顺子或炸弹" };
  return { ok: false, reason: `${n}张不属于允许牌型` };
}

function isAutoVoidKey(key, mainRank) {
  if (key === "SJ" || key === "BJ") return false;
  if (key === "H_MAIN") return false;
  if (key === mainRank) return false;
  return STANDARD_RANKS.includes(key);
}

function isTeammate(a, b) {
  if (a === b) return true;
  if ((a === "self" && b === "partner") || (a === "partner" && b === "self")) return true;
  if ((a === "up" && b === "down") || (a === "down" && b === "up")) return true;
  return false;
}

function classifySingleHighKey(key, mainRank) {
  if (key === "BJ") return "BJ";
  if (key === "SJ") return "SJ";
  if (key === mainRank || key === "H_MAIN") return "MAIN";
  return "OTHER";
}

function getPlayersBetweenInTurnCycle(fromPlayer, toPlayer) {
  const fromIdx = PLAY_ORDER.indexOf(fromPlayer);
  const toIdx = PLAY_ORDER.indexOf(toPlayer);
  if (fromIdx < 0 || toIdx < 0) return [];
  const result = [];
  let idx = (fromIdx + 1) % PLAY_ORDER.length;
  while (idx !== toIdx) {
    result.push(PLAY_ORDER[idx]);
    idx = (idx + 1) % PLAY_ORDER.length;
  }
  return result;
}

function applyRuleVoidFromPass(passPlayer, lastSingleLead, mainRank, ruleVoids) {
  if (!lastSingleLead || passPlayer === "self") return;
  const cls = classifySingleHighKey(lastSingleLead.key, mainRank);
  const againstEnemyLead = !isTeammate(lastSingleLead.player, passPlayer);
  if (!againstEnemyLead) return;
  if (cls === "MAIN") {
    ruleVoids[passPlayer].add("SJ");
  } else if (cls === "SJ") {
    ruleVoids[passPlayer].add("BJ");
  }
}

function detectStraightNoVoidKeys(cards) {
  // 顺子出牌不触发“出即断”推断。支持长度>=5的连续单牌。
  const combo = validatePlayCombo(cards);
  if (!combo.ok || combo.type !== "straight") return new Set();
  const straightKeys = getStraightRankKeys(cards);
  if (!straightKeys) return new Set();
  return new Set(straightKeys);
}

function computeGameState(eventLimit = state.events.length) {
  const limit = Math.max(0, Math.min(state.events.length, Number(eventLimit || 0)));
  const totals = {};
  for (const key of HAND_KEYS) {
    totals[key] = getTotalForKey(key, state.mainRank);
  }

  const currentMyHand = { ...state.initialHand };
  const remainingOutside = {};
  const playedTotals = {};
  for (const key of HAND_KEYS) {
    remainingOutside[key] = Math.max(0, totals[key] - (currentMyHand[key] || 0));
    playedTotals[key] = 0;
  }

  const playerCardsLeft = Object.fromEntries(PLAYERS.map((p) => [p, 27]));

  const autoVoids = {
    up: new Set(),
    partner: new Set(),
    down: new Set(),
  };

  const manualVoids = {
    up: new Set(),
    partner: new Set(),
    down: new Set(),
  };

  const ruleVoids = {
    up: new Set(),
    partner: new Set(),
    down: new Set(),
  };

  const fixHolds = {
    up: {},
    partner: {},
    down: {},
  };

  const finishOrder = [];
  const finishInfo = {};

  const finishLabel = (rank) => {
    if (rank === 1) return "上游(头游)";
    if (rank === 2) return "二游";
    if (rank === 3) return "三游";
    return "四游";
  };

  const markFinished = (player, eventIndex) => {
    if (playerCardsLeft[player] !== 0) return;
    if (finishInfo[player]) return;
    const rank = finishOrder.length + 1;
    finishOrder.push(player);
    finishInfo[player] = {
      rank,
      label: finishLabel(rank),
      eventIndex: eventIndex + 1,
    };
    if (player !== "self") {
      for (const key of HAND_KEYS) {
        manualVoids[player].add(key);
      }
    }
  };

  const playRankCounts = {
    up: {},
    partner: {},
    down: {},
  };
  const bombRanksSeen = new Set();

  const warnings = [];
  let lastSingleLead = null;
  let lastPlayPlayer = null;

  const activeEvents = state.events.slice(0, limit);
  for (let i = 0; i < activeEvents.length; i += 1) {
    const ev = activeEvents[i];
    if (ev.type === "play") {
      const combo = validatePlayCombo(ev.cards);
      if (combo.ok && combo.type === "bomb") {
        const bombRank = inferBombPointRank(ev.cards);
        if (bombRank) {
          bombRanksSeen.add(bombRank);
        }
      }
      if (lastPlayPlayer) {
        const impliedPassers = getPlayersBetweenInTurnCycle(lastPlayPlayer, ev.player);
        for (const passer of impliedPassers) {
          applyRuleVoidFromPass(passer, lastSingleLead, state.mainRank, ruleVoids);
        }
      }

      const counts = countCards(ev.cards);
      const straightNoVoidKeys = detectStraightNoVoidKeys(ev.cards);
      const n = ev.cards.length;
      playerCardsLeft[ev.player] = Math.max(0, playerCardsLeft[ev.player] - n);
      markFinished(ev.player, i);

      for (const [key, cnt] of Object.entries(counts)) {
        playedTotals[key] = (playedTotals[key] || 0) + cnt;

        if (ev.player === "self") {
          currentMyHand[key] = (currentMyHand[key] || 0) - cnt;
          if (currentMyHand[key] < 0) {
            warnings.push(`第${i + 1}条事件: 你的${getKeyLabel(key, state.mainRank)}被打成负数，已按0处理。`);
            currentMyHand[key] = 0;
          }
        } else {
          remainingOutside[key] = (remainingOutside[key] || 0) - cnt;
          if (remainingOutside[key] < 0) {
            warnings.push(`第${i + 1}条事件: ${getKeyLabel(key, state.mainRank)}外面剩余出现负数，可能录入多了。`);
            remainingOutside[key] = 0;
          }
          playRankCounts[ev.player][key] = (playRankCounts[ev.player][key] || 0) + cnt;
          if (isAutoVoidKey(key, state.mainRank) && !straightNoVoidKeys.has(key)) {
            autoVoids[ev.player].add(key);
          }
        }
      }
      lastSingleLead = ev.cards.length === 1 ? { player: ev.player, key: ev.cards[0] } : null;
      lastPlayPlayer = ev.player;
    } else if (ev.type === "pass") {
      applyRuleVoidFromPass(ev.player, lastSingleLead, state.mainRank, ruleVoids);
    } else if (ev.type === "void") {
      for (const key of ev.cards) {
        if (ev.player !== "self") {
          manualVoids[ev.player].add(key);
        }
      }
    } else if (ev.type === "fix") {
      const counts = countCards(ev.cards);
      if (ev.player === "self") continue;
      for (const [key, cnt] of Object.entries(counts)) {
        fixHolds[ev.player][key] = (fixHolds[ev.player][key] || 0) + cnt;
      }
    }
  }

  for (const p of OPPONENTS) {
    for (const key of HAND_KEYS) {
      const f = fixHolds[p][key] || 0;
      if (!f) continue;
      if (manualVoids[p].has(key)) {
        warnings.push(`${PLAYER_NAMES[p]}的${getKeyLabel(key, state.mainRank)}同时存在“断牌”和“冲突修正”，将按断牌优先。`);
        fixHolds[p][key] = 0;
      }
    }
  }

  return {
    totals,
    currentMyHand,
    remainingOutside,
    playedTotals,
    playerCardsLeft,
    autoVoids,
    manualVoids,
    ruleVoids,
    fixHolds,
    playRankCounts,
    finishOrder,
    finishInfo,
    bombRanksSeen,
    activeEventCount: limit,
    warnings,
  };
}

function estimateRank(rankKey, remainingOutside, autoVoids, manualVoids, ruleVoids, fixHolds, playerCardsLeft, playRankCounts) {
  const rv = ruleVoids || { up: new Set(), partner: new Set(), down: new Set() };
  const res = {
    up: { lb: 0, ub: 0, void: false, autoCorrect: 0, ruleVoid: false },
    partner: { lb: 0, ub: 0, void: false, autoCorrect: 0, ruleVoid: false },
    down: { lb: 0, ub: 0, void: false, autoCorrect: 0, ruleVoid: false },
    conflict: false,
  };

  const rem = Math.max(0, remainingOutside[rankKey] || 0);

  for (const p of OPPONENTS) {
    const fix = Math.max(0, Math.min(rem, fixHolds[p][rankKey] || 0));
    const manualVoid = manualVoids[p].has(rankKey);
    const autoVoid = autoVoids[p].has(rankKey) && fix === 0;
    const ruleVoid = rv[p].has(rankKey) && fix === 0;
    const isVoid = manualVoid || autoVoid || ruleVoid || playerCardsLeft[p] <= 0;
    res[p].void = isVoid;
    res[p].ruleVoid = !manualVoid && !autoVoid && ruleVoid && playerCardsLeft[p] > 0;
    if (isVoid) {
      res[p].lb = 0;
      res[p].ub = 0;
    } else {
      res[p].lb = Math.min(fix, Math.max(0, playerCardsLeft[p]));
      res[p].ub = Math.max(res[p].lb, Math.min(rem, Math.max(0, playerCardsLeft[p])));
    }
  }

  const tightenBounds = () => {
    for (let t = 0; t < 4; t += 1) {
      for (const p of OPPONENTS) {
        if (res[p].void) continue;

        const others = OPPONENTS.filter((x) => x !== p);
        const sumUbOthers = sum(others.map((o) => res[o].ub));
        const sumLbOthers = sum(others.map((o) => res[o].lb));

        const newLb = Math.max(res[p].lb, rem - sumUbOthers);
        const newUb = Math.min(res[p].ub, rem - sumLbOthers);
        res[p].lb = Math.max(0, newLb);
        res[p].ub = Math.max(0, newUb);

        if (res[p].ub < res[p].lb) {
          res[p].ub = res[p].lb;
        }
      }
    }
  };

  const calcSums = () => ({
    sumLb: sum(OPPONENTS.map((p) => res[p].lb)),
    sumUb: sum(OPPONENTS.map((p) => res[p].ub)),
  });

  tightenBounds();
  let { sumLb, sumUb } = calcSums();

  if (sumUb < rem) {
    const candidates = OPPONENTS
      .filter((p) => (autoVoids[p].has(rankKey) || rv[p].has(rankKey)) && !manualVoids[p].has(rankKey) && playerCardsLeft[p] > 0)
      .sort((a, b) => {
        const cntA = playRankCounts[a][rankKey] || 0;
        const cntB = playRankCounts[b][rankKey] || 0;
        if (cntB !== cntA) return cntB - cntA;
        return (playerCardsLeft[b] || 0) - (playerCardsLeft[a] || 0);
      });

    for (const p of candidates) {
      if (sumUb >= rem) break;
      res[p].void = false;
      res[p].autoCorrect += 1;
      res[p].lb = Math.max(res[p].lb, 1);
      res[p].lb = Math.min(res[p].lb, Math.max(0, playerCardsLeft[p]));
      res[p].ub = Math.max(res[p].lb, Math.min(rem, Math.max(0, playerCardsLeft[p])));
      tightenBounds();
      ({ sumLb, sumUb } = calcSums());
    }
  }

  if (sumLb > rem || sumUb < rem) {
    res.conflict = true;
  }

  return res;
}

function renderAll() {
  if (!state.started || !state.initialHand) {
    renderIdle();
    renderReplayControls();
    return;
  }

  state.replayIndex = clampReplayIndex(state.replayIndex);
  const gs = computeGameState(state.replayIndex);
  renderBoard(gs);
  renderSinglesAndGaps(gs);
  renderJokerBox(gs);
  renderPlayers(gs);
  renderHandsViz(gs);
  renderLog(gs, state.replayIndex);
  renderReplayControls();

  if (gs.warnings.length > 0) {
    setMsg(gs.warnings.join(" "), "warn");
  }
}

function renderIdle() {
  els.boardBody.innerHTML = "";
  els.logList.innerHTML = "";
  els.singleGapBox.innerHTML = "单张: -<br />断牌: -";
  els.playersBox.textContent = "";
  els.jokerBox.textContent = "";
  els.handsViz.innerHTML = "开始计牌后，这里会展示全员4家的余牌可视化（确定值或?）。";
  state.lastOutsideByKey = null;
  state.handStageSingleGapSnapshot = null;
}

function renderReplayControls() {
  if (!els.replayStatus || !els.replaySlider) return;
  const started = !!(state.started && state.initialHand);
  const total = state.events.length;
  const idx = clampReplayIndex(state.replayIndex);

  els.replaySlider.min = "0";
  els.replaySlider.max = String(total);
  els.replaySlider.value = String(idx);
  els.replaySlider.disabled = !started || total === 0;

  if (els.replayStartBtn) els.replayStartBtn.disabled = !started || total === 0 || idx <= 0;
  if (els.replayPrevBtn) els.replayPrevBtn.disabled = !started || total === 0 || idx <= 0;
  if (els.replayNextBtn) els.replayNextBtn.disabled = !started || total === 0 || idx >= total;
  if (els.replayEndBtn) els.replayEndBtn.disabled = !started || total === 0 || idx >= total;
  if (els.replayPlayBtn) {
    els.replayPlayBtn.disabled = !started || total === 0;
    els.replayPlayBtn.textContent = state.replayPlaying ? "暂停" : "播放";
  }

  if (els.replaySpeedSelect) {
    els.replaySpeedSelect.value = String(state.replaySpeedMs);
    els.replaySpeedSelect.disabled = !started;
  }

  if (!started) {
    els.replayStatus.textContent = "开始计牌后可回放。";
    return;
  }
  if (total === 0) {
    els.replayStatus.textContent = "暂无事件，录入后可回放。";
    return;
  }
  const mode = state.replayPlaying ? "播放中" : idx >= total ? "实时位置" : "回看中";
  els.replayStatus.textContent = `回放 ${idx}/${total} · ${mode}`;
}

function renderBoard(gs) {
  const rowKeys = getBoardRowKeys(state.mainRank);
  const prevOutside = state.lastOutsideByKey || {};
  const nextOutside = {};
  els.boardBody.innerHTML = "";

  for (const key of rowKeys) {
    const est = estimateRank(
      key,
      gs.remainingOutside,
      gs.autoVoids,
      gs.manualVoids,
      gs.ruleVoids,
      gs.fixHolds,
      gs.playerCardsLeft,
      gs.playRankCounts
    );
    const tr = document.createElement("tr");

    const outRemain = gs.remainingOutside[key] || 0;
    const myRemain = gs.currentMyHand[key] || 0;
    nextOutside[key] = outRemain;
    const highFireRisk = isHighFireRisk(outRemain, est);
    const hint = inferHintForRank(key, outRemain, est);
    const outClass = outRemain === 0 ? "outside-zero" : "outside-nonzero";
    const myClass = myRemain === 0 ? "self-zero" : "";
    const becameZero = Number(prevOutside[key] || 0) > 0 && outRemain === 0;
    const rankLabel = getKeyLabel(key, state.mainRank);

    tr.innerHTML = `
      <td class="rank-cell">
        <div class="rank-cell-wrap">
          <span class="rank-label">${rankLabel}</span>
          <span class="rank-outside-count">(${outRemain})</span>
        </div>
      </td>
      <td class="${outClass}">${renderOutsideCell(key, outRemain)}</td>
      <td class="${myClass}">${myRemain}</td>
      <td>${formatPlayerRangeCell(est.up)}</td>
      <td>${formatPlayerRangeCell(est.partner)}</td>
      <td>${formatPlayerRangeCell(est.down)}</td>
      <td class="left">${hint}${highFireRisk ? " <span class=\"tag tag-danger\">成火概率极大</span>" : ""}${est.conflict ? " <span class=\"tag tag-danger\">约束冲突</span>" : ""}</td>
    `;
    if (outRemain === 0) {
      tr.classList.add(becameZero ? "row-zero-vanish" : "row-zero-hidden");
    }
    if (key === state.mainRank || key === "SJ" || key === "BJ" || key === "H_MAIN") {
      tr.classList.add("row-main");
    }
    if (outRemain === 8 || outRemain === 7) {
      tr.classList.add("row-hot");
    }
    if (highFireRisk) {
      tr.classList.add("row-fire");
    }

    els.boardBody.appendChild(tr);
  }

  state.lastOutsideByKey = nextOutside;
}

function renderOutsideCell(rankKey, count) {
  const n = Math.max(0, Number(count || 0));
  const shown = Math.min(8, n);
  const extra = Math.max(0, n - shown);
  const cards = [];
  for (let i = 0; i < shown; i += 1) {
    cards.push(renderMiniCard(rankKey, i, n));
  }
  return `
    <div class="outside-cell-wrap">
      <span class="outside-card-stack">${cards.join("")}${extra > 0 ? `<span class="outside-more">+${extra}</span>` : ""}</span>
    </div>
  `;
}

function renderMiniCard(rankKey, idx, count) {
  if (rankKey === "BJ" || rankKey === "SJ") {
    const jokerCls = rankKey === "BJ" ? "joker-red" : "joker-black";
    const cornerText = rankKey === "BJ" ? "R" : "B";
    return `
      <span class="mini-card joker ${jokerCls}" title="${getKeyLabel(rankKey, state.mainRank)}">
        <span class="mini-corner tl">
          <span class="mini-corner-rank">${cornerText}</span>
        </span>
      </span>
    `;
  }

  const rankText = rankKey === "H_MAIN" ? state.mainRank : rankKey;
  const suit = pickSuitForOutside(rankKey, idx, count);
  const suitCls = rankKey === "H_MAIN"
    ? "suit-main"
    : (suit === "♥" || suit === "♦" ? "suit-red" : "suit-black");
  const rankCls = rankText === "10" ? "rank-10" : "";
  return `
    <span class="mini-card ${suitCls} ${rankCls}" title="${getKeyLabel(rankKey, state.mainRank)}">
      <span class="mini-corner tl">
        <span class="mini-corner-rank">${rankText}</span>
        <span class="mini-corner-suit">${suit}</span>
      </span>
    </span>
  `;
}

function pickSuitForOutside(rankKey, idx, count) {
  if (rankKey === "H_MAIN") return "♥";
  const suits = ["♠", "♥", "♦", "♣"];
  const seed = hashOutsideSeed(`${rankKey}:${idx}:${count}`);
  return suits[seed % suits.length];
}

function hashOutsideSeed(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0);
}

function getBoardRowKeys(mainRank) {
  const baseOrder = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];
  const nonMain = baseOrder
    .filter((r) => r !== mainRank)
    .reverse();
  return ["BJ", "SJ", "H_MAIN", mainRank, ...nonMain];
}

function isHighFireRisk(remaining, est) {
  const rem = Number(remaining || 0);
  if (rem < 6) return false;
  return OPPONENTS.some((p) => est[p]?.void);
}

function formatPlayerRangeCell(info) {
  if (info.void) {
    if (info.ruleVoid) {
      return `<span class="tag tag-warn">0(规则推断)</span>`;
    }
    return `<span class="tag tag-ok">0(断)</span>`;
  }
  if (info.autoCorrect > 0 && info.lb === info.ub) {
    return `<span class="tag tag-danger">=${info.lb}(纠偏)</span>`;
  }
  if (info.autoCorrect > 0) {
    return `<span class="tag tag-danger">${info.lb}-${info.ub}(纠偏)</span>`;
  }
  if (info.lb === info.ub) {
    return `<span class="tag tag-warn">=${info.lb}</span>`;
  }
  return `${info.lb}-${info.ub}`;
}

function inferHintForRank(rankKey, remaining, est) {
  const voidPlayers = OPPONENTS.filter((p) => est[p].void);
  const lbPlayers = OPPONENTS.filter((p) => !est[p].void && est[p].lb > 0).map((p) => `${PLAYER_NAMES[p]}至少${est[p].lb}`);
  const autoFixPlayers = OPPONENTS.filter((p) => est[p].autoCorrect > 0).map((p) => `${PLAYER_NAMES[p]}+${est[p].autoCorrect}`);

  const lbHint = lbPlayers.length ? `${lbPlayers.join("，")}` : "";
  const fixHint = autoFixPlayers.length ? `；自动纠偏(${autoFixPlayers.join("，")})` : "";
  if (voidPlayers.length === 0) return `${lbHint}${fixHint}`.replace(/^；/, "");

  const names = voidPlayers.map((p) => PLAYER_NAMES[p]);

  if (voidPlayers.length === 1) {
    return `${names[0]}断${getKeyLabel(rankKey, state.mainRank)}，另外两家合计 ${remaining}${lbHint ? `；${lbHint}` : ""}${fixHint}`;
  }
  if (voidPlayers.length === 2) {
    const left = OPPONENTS.find((p) => !voidPlayers.includes(p));
    return `${names.join("/")}都断${getKeyLabel(rankKey, state.mainRank)}，${PLAYER_NAMES[left]}确定 ${remaining}${lbHint ? `；${lbHint}` : ""}${fixHint}`;
  }
  return `三家都断${getKeyLabel(rankKey, state.mainRank)}${lbHint ? `；${lbHint}` : ""}${fixHint}`;
}

function renderSinglesAndGaps(gs) {
  const snapshot = state.handStageSingleGapSnapshot || buildHandStageSingleGapSnapshot();
  if (!snapshot) {
    els.singleGapBox.innerHTML = "单张: -<br />断牌: -";
    return;
  }
  state.handStageSingleGapSnapshot = snapshot;
  const singles = snapshot.singles;
  const gaps = snapshot.gaps;
  const bombRanksSeen = gs.bombRanksSeen || new Set();

  const renderTag = (rank) => {
    const outsideNow = Math.max(0, Number(gs.remainingOutside[rank] || 0));
    const cls = bombRanksSeen.has(rank) ? "tag-bomb-hit" : riskTagClass(outsideNow);
    return `${rank}<span class="tag ${cls}">外面${outsideNow}</span>`;
  };

  const singleHtml = singles.length
    ? singles
        .map((r) => renderTag(r))
        .join(" ")
    : "无";

  const gapHtml = gaps.length
    ? gaps
        .map((r) => renderTag(r))
        .join(" ")
    : "无";

  els.singleGapBox.innerHTML = `
    单张: ${singleHtml}<br />
    断牌: ${gapHtml}
  `;
}

function riskTagClass(outsideRemain) {
  if (outsideRemain >= 6) return "tag-danger";
  if (outsideRemain >= 4) return "tag-warn";
  return "tag-ok";
}

function renderJokerBox(gs) {
  const sjEst = estimateRank("SJ", gs.remainingOutside, gs.autoVoids, gs.manualVoids, gs.ruleVoids, gs.fixHolds, gs.playerCardsLeft, gs.playRankCounts);
  const bjEst = estimateRank("BJ", gs.remainingOutside, gs.autoVoids, gs.manualVoids, gs.ruleVoids, gs.fixHolds, gs.playerCardsLeft, gs.playRankCounts);

  const partnerSJ = [sjEst.partner.lb, sjEst.partner.ub];
  const partnerBJ = [bjEst.partner.lb, bjEst.partner.ub];
  const oppSJ = [
    Math.max(0, (gs.remainingOutside.SJ || 0) - partnerSJ[1]),
    Math.max(0, (gs.remainingOutside.SJ || 0) - partnerSJ[0]),
  ];
  const oppBJ = [
    Math.max(0, (gs.remainingOutside.BJ || 0) - partnerBJ[1]),
    Math.max(0, (gs.remainingOutside.BJ || 0) - partnerBJ[0]),
  ];

  const partnerTotal = [partnerSJ[0] + partnerBJ[0], partnerSJ[1] + partnerBJ[1]];
  const oppTotal = [oppSJ[0] + oppBJ[0], oppSJ[1] + oppBJ[1]];

  els.jokerBox.innerHTML = `
    <strong>大小王分布推断</strong><br />
    外面小王剩余: ${gs.remainingOutside.SJ || 0}，外面大王剩余: ${gs.remainingOutside.BJ || 0}<br />
    对家可能持有王: ${formatRange(partnerTotal)}，对手(上+下)可能持有王: ${formatRange(oppTotal)}<br />
    <span class="hint">规则推断: 记录“过牌”后，若其面对对手单主牌会推断无小王；面对对手单小王会推断无大王（同盟不压不触发，且有反证会自动撤销）。</span>
  `;
}

function formatRange([lb, ub]) {
  if (lb === ub) return `=${lb}`;
  return `${lb}-${ub}`;
}

function renderPlayers(gs) {
  const playerOrder = ["self", "up", "partner", "down"];
  const cards = playerOrder
    .map((p) => {
      const left = Math.max(0, gs.playerCardsLeft[p] || 0);
      const info = gs.finishInfo[p];
      const rank = Number(info?.rank || 0);
      const leftLevelClass = left <= 7 ? " danger" : (left <= 10 ? " warn" : "");
      const badgeHtml = rank >= 1 && rank <= 4
        ? `<img class="player-rank-badge" src="./${rank}.png" alt="第${rank}名" />`
        : "";
      return `
        <div class="player-slot${info?.label ? " finished" : ""}">
          ${badgeHtml}
          <div class="player-main">${PLAYER_NAMES[p]} (<span class="player-left-num${leftLevelClass}">${left}</span>张)</div>
        </div>
      `;
    })
    .join("");

  els.playersBox.innerHTML = `
    <div class="players-grid players-grid-simple">${cards}</div>
  `;
}

function renderHandsViz(gs) {
  const rankKeys = [...STANDARD_RANKS, "H_MAIN", "SJ", "BJ"];
  const cards = [];
  const vizOrder = ["up", "partner", "down", "self"];

  for (const p of vizOrder) {
    let known = 0;
    const chips = [];

    for (const key of rankKeys) {
      const label = getKeyLabel(key, state.mainRank);
      let val = "0";
      let rangeText = "";
      let chipClass = "viz-chip known";

      if (p === "self") {
        const mine = Math.max(0, gs.currentMyHand[key] || 0);
        known += mine;
        val = String(mine);
      } else {
        const est = estimateRank(
          key,
          gs.remainingOutside,
          gs.autoVoids,
          gs.manualVoids,
          gs.ruleVoids,
          gs.fixHolds,
          gs.playerCardsLeft,
          gs.playRankCounts
        );
        const info = est[p];
        const exact = info.lb === info.ub;
        if (exact) known += info.lb;
        val = exact ? String(info.lb) : "?";
        rangeText = exact ? "" : `${info.lb}-${info.ub}`;
        chipClass = `viz-chip ${exact ? "known" : "unknown"}${info.autoCorrect > 0 ? " autofix" : ""}`;
      }

      chips.push(`<div class="${chipClass}"><span>${label}</span><b>${val}</b>${rangeText ? `<em>${rangeText}</em>` : ""}</div>`);
    }

    const left = Math.max(0, gs.playerCardsLeft[p] || 0);
    const unknown = Math.max(0, left - known);
    const finishTag = gs.finishInfo[p]?.label ? `<span class="tag tag-warn">${gs.finishInfo[p].label}</span>` : "";

    cards.push(`
      <article class="viz-card">
        <div class="viz-head">
          <div class="viz-title">${PLAYER_NAMES[p]}余牌</div>
          ${finishTag}
        </div>
        <div class="viz-meta">剩余 ${left} = 已确定 ${known} + 未确定 ${unknown}?</div>
        <div class="viz-grid">${chips.join("")}</div>
      </article>
    `);
  }

  els.handsViz.innerHTML = cards.join("");
}

function renderLog(gs, replayIndex) {
  els.logList.innerHTML = "";
  const finishByEvent = {};
  for (const p of Object.keys(gs.finishInfo || {})) {
    const info = gs.finishInfo[p];
    if (info?.eventIndex) {
      finishByEvent[info.eventIndex] = { player: p, label: info.label };
    }
  }

  state.events.forEach((ev, idx) => {
    const li = document.createElement("li");
    if (idx >= replayIndex) {
      li.classList.add("log-pending");
    }
    if (idx === replayIndex - 1) {
      li.classList.add("log-current");
    }
    if (ev.type === "play") {
      const cardsText = ev.cards.map((k) => getKeyLabel(k, state.mainRank)).join(" ");
      li.textContent = `${PLAYER_NAMES[ev.player]}出牌: ${ev.raw || cardsText}${ev.note ? ` (${ev.note})` : ""}`;
    } else if (ev.type === "pass") {
      li.textContent = `${PLAYER_NAMES[ev.player]}过牌${ev.note ? ` (${ev.note})` : ""}`;
    } else if (ev.type === "void") {
      const cardsText = ev.cards.map((k) => getKeyLabel(k, state.mainRank)).join("/");
      li.textContent = `标记断牌: ${PLAYER_NAMES[ev.player]} 断 ${cardsText}${ev.note ? ` (${ev.note})` : ""}`;
    } else {
      const cardsText = ev.cards.map((k) => getKeyLabel(k, state.mainRank)).join("/");
      li.textContent = `冲突修正: ${PLAYER_NAMES[ev.player]} 的 ${cardsText} +${ev.cards.length}${ev.note ? ` (${ev.note})` : ""}`;
    }
    els.logList.appendChild(li);

    const finish = finishByEvent[idx + 1];
    if (finish) {
      const liFinish = document.createElement("li");
      liFinish.classList.add("log-finish");
      liFinish.textContent = `    → ${PLAYER_NAMES[finish.player]}本轮出完，成为${finish.label}`;
      els.logList.appendChild(liFinish);
    }
  });
}

function setMsg(msg, level = "ok") {
  els.eventMsg.textContent = msg;
  els.eventMsg.classList.remove("tag-ok", "tag-warn", "tag-danger");
  if (level === "ok") {
    els.eventMsg.classList.add("tag", "tag-ok");
  } else if (level === "warn") {
    els.eventMsg.classList.add("tag", "tag-warn");
  } else {
    els.eventMsg.classList.add("tag", "tag-danger");
  }
}

function sum(arr) {
  return arr.reduce((acc, v) => acc + Number(v || 0), 0);
}

// Bridge helper: allow bridge_client.js to verify whether game really started.
window.__gd_is_started = function () {
  return !!(state.started && state.initialHand);
};

init();



