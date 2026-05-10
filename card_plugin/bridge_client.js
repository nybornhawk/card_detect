(function () {
  const MAX_BUFFERED = 3000;

  const bridge = {
    source: null,
    started: false,
    initDone: false,
    lastSeq: 0,
    queue: [],
    appliedPlayKeys: new Set(),
  };

  function setBridgeMsg(message, level) {
    if (typeof window.setMsg === "function") {
      window.setMsg(`[自动桥接] ${message}`, level || "ok");
      return;
    }
    console.log(`[auto-bridge] ${message}`);
  }

  function isValidMainRank(rank) {
    return ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"].includes(rank);
  }

  function safeCloseSource() {
    if (!bridge.source) return;
    try {
      bridge.source.close();
    } catch (_) {
      // ignore
    }
    bridge.source = null;
  }

  function ensureGameStarted(mainRank, handQuick) {
    if (bridge.initDone) return true;
    if (!isValidMainRank(mainRank)) {
      setBridgeMsg(`主牌非法，忽略 init: ${mainRank}`, "warn");
      return false;
    }
    const mainRankEl = document.getElementById("mainRank");
    const handInputEl = document.getElementById("handQuickInput");
    if (!mainRankEl || !handInputEl) {
      setBridgeMsg("页面缺少主牌或手牌输入框，无法自动初始化。", "error");
      return false;
    }
    mainRankEl.value = mainRank;
    if (typeof mainRankEl.dispatchEvent === "function") {
      mainRankEl.dispatchEvent(new Event("change"));
    }
    handInputEl.value = handQuick || "";
    if (typeof window.startFromCurrentHand === "function") {
      window.startFromCurrentHand();
      bridge.initDone = true;
      setBridgeMsg(`已自动开始计牌（主牌=${mainRank}，手牌${handQuick ? "已填充" : "为空"}）。`, "ok");
      return true;
    }
    setBridgeMsg("未找到 startFromCurrentHand，无法自动开始计牌。", "error");
    return false;
  }

  function playEventKey(payload) {
    const raw = payload.raw || {};
    if (raw.event_id !== undefined && raw.event_id !== null) {
      return `eid:${raw.event_id}`;
    }
    return `${payload.player}|${payload.cardsText}|${raw.frame_id || ""}|${raw.ts || ""}`;
  }

  function appendPlay(player, cardsText, payload) {
    if (typeof window.appendPlayEvent !== "function") {
      setBridgeMsg("未找到 appendPlayEvent，无法自动录入出牌。", "error");
      return false;
    }
    const key = playEventKey(payload);
    if (bridge.appliedPlayKeys.has(key)) return true;
    const ok = window.appendPlayEvent(player, cardsText, "", { message: false });
    if (!ok) return false;
    bridge.appliedPlayKeys.add(key);
    if (bridge.appliedPlayKeys.size > MAX_BUFFERED) {
      const first = bridge.appliedPlayKeys.values().next().value;
      if (first) bridge.appliedPlayKeys.delete(first);
    }
    return true;
  }

  function consume(payload) {
    const seq = Number(payload.seq || 0);
    if (seq > 0) {
      bridge.lastSeq = Math.max(bridge.lastSeq, seq);
    }
    if (payload.kind === "warning") {
      setBridgeMsg(payload.message || "识别侧告警", "warn");
      return;
    }
    if (payload.kind === "init") {
      ensureGameStarted(payload.mainRank || "", payload.handQuick || "");
      flushQueue();
      return;
    }
    if (payload.kind === "play") {
      if (!bridge.initDone) {
        bridge.queue.push(payload);
        return;
      }
      const ok = appendPlay(payload.player, payload.cardsText || "", payload);
      if (!ok) {
        setBridgeMsg(`自动录入失败: ${payload.player} ${payload.cardsText || ""}`, "warn");
      }
    }
  }

  function flushQueue() {
    if (!bridge.initDone) return;
    if (bridge.queue.length === 0) return;
    const queued = bridge.queue.slice();
    bridge.queue = [];
    for (const payload of queued) {
      consume(payload);
    }
  }

  async function loadState() {
    const res = await fetch("/api/state", { cache: "no-store" });
    if (!res.ok) {
      throw new Error(`state status=${res.status}`);
    }
    const data = await res.json();
    const events = Array.isArray(data.events) ? data.events : [];
    for (const ev of events) {
      consume(ev);
    }
  }

  function startSSE() {
    safeCloseSource();
    const since = Number(bridge.lastSeq || 0);
    const source = new EventSource(`/api/events?since=${since}`);
    bridge.source = source;

    source.addEventListener("bridge", (ev) => {
      try {
        const payload = JSON.parse(ev.data || "{}");
        consume(payload);
      } catch (_) {
        // ignore parse error
      }
    });

    source.onerror = () => {
      setBridgeMsg("连接中断，3秒后自动重连。", "warn");
      safeCloseSource();
      setTimeout(() => {
        if (bridge.started) startSSE();
      }, 3000);
    };
  }

  async function startBridgeClient() {
    if (bridge.started) return;
    bridge.started = true;
    try {
      await loadState();
      startSSE();
      setBridgeMsg("已连接桥接服务，等待识别事件。", "ok");
      flushQueue();
    } catch (err) {
      bridge.started = false;
      const msg = err instanceof Error ? err.message : String(err || "");
      console.debug(`[auto-bridge] bridge service unavailable: ${msg}`);
    }
  }

  if (!/^https?:$/.test(window.location.protocol)) {
    return;
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", startBridgeClient, { once: true });
  } else {
    startBridgeClient();
  }
})();
