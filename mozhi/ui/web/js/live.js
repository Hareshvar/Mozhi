/* Compact live-call window: status, timer, captions, warnings, Pause, End. */
"use strict";

const L = { paused: false, status: "", started: null, warnings: {}, captions: new Map(), catching: new Set() };
const MAX_CAPTIONS = 60;

const STATUS = {
  starting: { text: "Starting…", filled: false, icon: "" },
  listening: { text: "Listening", filled: false, icon: "mic" },
  translating: { text: "Translating…", filled: true, kolam: true },
  paused: { text: "Paused", filled: false, icon: "pause" },
  offline: { text: "Offline", filled: false, icon: "wifiOff" },
  headphones: { text: "No headphones", filled: false, icon: "headphones" },
};

function setStatus(status) {
  L.status = status;
  const s = STATUS[status] || STATUS.listening;
  const pill = $("#status");
  pill.className = `pill ${s.filled ? "filled pulse" : ""}`;
  pill.innerHTML = `${s.kolam ? KOLAM : s.icon ? icon(s.icon) : ""}<span>${s.text}</span>`;
  const paused = status === "paused";
  if (paused !== L.paused) {
    L.paused = paused;
    renderPause();
  }
  const pauseBtn = $("#pause");
  pauseBtn.disabled = status === "headphones";
}

function renderPause() {
  const b = $("#pause");
  b.classList.toggle("paused", L.paused);
  b.innerHTML = icon(L.paused ? "play" : "pause");
  b.setAttribute("aria-label", L.paused ? "Resume translation" : "Pause translation");
  $("#pair").textContent = L.paused ? "Translation paused" : L.pairText || "";
}

function renderTimer() {
  if (!L.started) return;
  const s = Math.max(0, Math.floor((Date.now() - L.started) / 1000));
  const h = Math.floor(s / 3600);
  const mm = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
  const ss = String(s % 60).padStart(2, "0");
  $("#timer").textContent = h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

function renderWarnings() {
  const box = $("#warnings");
  const items = Object.entries(L.warnings).sort((a, b) => (a[1].level === "block" ? -1 : 0) - (b[1].level === "block" ? -1 : 0));
  box.innerHTML = items
    .map(([id, w]) => {
      const ic = id === "offline" ? "wifiOff" : id.startsWith("headphones") ? "headphones" : id === "speakers_on" ? "volume" : "alert";
      const action = w.action === "mute_speakers" ? `<button class="btn small" data-mute>Mute</button>` : "";
      return `<div class="banner ${w.level === "block" ? "block" : ""}" data-id="${esc(id)}">${icon(ic)}<span class="spacer">${esc(w.text)}</span>${action}</div>`;
    })
    .join("");
  for (const b of $$("[data-mute]", box)) b.onclick = () => Mozhi.call("mute_speakers");
}

function renderListening(apps) {
  const el = $("#listening");
  if (!apps || !apps.length) {
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = `${icon("ear")}<span>Also hearing: ${esc(apps.join(", "))}. Close them if you can.</span>`;
}

function captionHtml(c) {
  const who = c.side === "you" ? "You" : "Them";
  const state =
    c.state === "listening" ? `<span class="cap-state label">listening…</span>` : c.state === "translating" ? `<span class="cap-state">${KOLAM}</span>` : "";
  const target = c.target ? withNumberChips(c.target) : "";
  return `
    <div class="cap-head"><span class="cap-who">${who}</span><span class="cap-time">${esc(c.time)}</span>${state}</div>
    <p class="cap-src ${langClass(c.source_lang)}">${esc(c.source) || "…"}</p>
    <p class="cap-tgt ${langClass(c.target_lang)}">${target}</p>
    ${c.note ? `<p class="cap-note">${esc(c.note)}</p>` : ""}`;
}

function onCaption(c) {
  const box = $("#captions");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  let el = L.captions.get(c.id);
  if (c.state === "empty") {
    if (el) el.remove();
    L.captions.delete(c.id);
    return;
  }
  if (!el) {
    el = document.createElement("article");
    el.className = `olai cap ${c.side}`;
    box.appendChild(el);
    L.captions.set(c.id, el);
    $("#intro")?.remove();
    const all = [...L.captions.values()];
    all.slice(0, -2).forEach((x) => x.classList.add("old"));
    if (all.length > MAX_CAPTIONS) {
      const [firstId, firstEl] = L.captions.entries().next().value;
      firstEl.remove();
      L.captions.delete(firstId);
    }
  }
  el.classList.toggle("partial", c.state === "listening");
  el.innerHTML = captionHtml(c);
  if (nearBottom) box.scrollTop = box.scrollHeight;
}

function onCatching(side, active) {
  if (active) L.catching.add(side);
  else L.catching.delete(side);
  const el = $("#catching");
  el.classList.toggle("hidden", L.catching.size === 0);
  el.textContent = "Catching up…";
}

Mozhi.on((ev) => {
  switch (ev.type) {
    case "status":
      setStatus(ev.status);
      break;
    case "started":
      L.started = L.started || Date.now();
      break;
    case "warning":
      L.warnings[ev.id] = ev;
      renderWarnings();
      break;
    case "warning_cleared":
      delete L.warnings[ev.id];
      renderWarnings();
      break;
    case "listening_to":
      renderListening(ev.apps);
      break;
    case "caption":
      onCaption(ev);
      break;
    case "catching_up":
      onCatching(ev.side, ev.active);
      break;
  }
});

$("#pause").onclick = () => {
  const want = !L.paused;
  L.paused = want; // show it at once; the status event confirms
  renderPause();
  setStatus(want ? "paused" : "listening");
  Mozhi.call(want ? "pause" : "resume");
};
$("#end").onclick = () => {
  $("#end").disabled = true;
  $("#end").textContent = "Ending…";
  Mozhi.call("end_call");
};

(async () => {
  renderPause();
  setStatus("starting");
  const st = await Mozhi.call("get_live_state");
  applyTheme(st.settings);
  const langs = st.settings.languages;
  L.pairText = `${LANG_SHORT[langs.you_speak]} ↔ ${LANG_SHORT[langs.they_speak]}`;
  L.started = st.started_ms || Date.now();
  for (const w of st.warnings || []) L.warnings[w.id] = w;
  renderWarnings();
  renderListening(st.listening_to);
  if (st.status) setStatus(st.status);
  renderPause();
  renderTimer();
  setInterval(renderTimer, 1000);
})();
