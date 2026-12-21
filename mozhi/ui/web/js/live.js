/* Compact live-call window: status, timer, captions, warnings, read-back cards, Pause, End. */
"use strict";

const L = {
  paused: false,
  status: "",
  started: null,
  warnings: {},
  captions: new Map(), // id -> element
  data: new Map(), // id -> caption event (for re-rendering)
  catching: new Set(),
  readbacks: {}, // card id -> card
  intro: { played: false, auto: true },
};
const MAX_CAPTIONS = 60;

const STATUS = {
  starting: { text: "Starting…", filled: false, icon: "" },
  listening: { text: "Listening", filled: false, icon: "mic" },
  translating: { text: "Translating…", filled: true, kolam: true },
  paused: { text: "Paused", filled: false, icon: "pause" },
  offline: { text: "Offline", filled: false, icon: "wifiOff" },
  headphones: { text: "No headphones", filled: false, icon: "headphones" },
  capped: { text: "Cost limit", filled: false, icon: "alert" },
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
  $("#pause").disabled = status === "headphones";
  renderIntro();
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

function renderCost(inr) {
  const el = $("#cost");
  el.textContent = rupees(inr);
  el.title = "What this call has cost so far (Sarvam)";
}

function renderWarnings() {
  const box = $("#warnings");
  const items = Object.entries(L.warnings).sort((a, b) => (a[1].level === "block" ? -1 : 0) - (b[1].level === "block" ? -1 : 0));
  box.innerHTML = items
    .map(([id, w]) => {
      const ic = id === "offline" ? "wifiOff" : id.startsWith("headphones") ? "headphones" : id === "speakers_on" ? "volume" : "alert";
      const action =
        w.action === "mute_speakers" ? `<button class="btn small" data-mute>Mute</button>` : w.action === "lift_cap" ? `<button class="btn small" data-lift>Keep translating</button>` : "";
      return `<div class="banner ${w.level === "block" ? "block" : ""}" data-id="${esc(id)}">${icon(ic)}<span class="spacer">${esc(w.text)}</span>${action}</div>`;
    })
    .join("");
  for (const b of $$("[data-mute]", box)) b.onclick = () => Mozhi.call("mute_speakers");
  for (const b of $$("[data-lift]", box)) b.onclick = () => Mozhi.call("lift_cap");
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

/* ---- the consent line (F22) ---- */

function renderIntro() {
  const el = $("#intro-bar");
  const blocked = ["paused", "offline", "headphones", "capped", "starting"].includes(L.status);
  if (L.intro.played) {
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");
  const text = L.intro.auto ? "Mozhi tells them a translator is on the call when they first speak." : "Tell them a translator is on the call.";
  el.innerHTML = `${icon("speak")}<span class="spacer">${text}</span><button class="btn small" id="play-intro" ${blocked ? "disabled" : ""}>${L.intro.auto ? "Say it now" : "Play intro"}</button>`;
  $("#play-intro").onclick = () => {
    $("#play-intro").disabled = true;
    Mozhi.call("play_intro");
  };
}

/* ---- captions ---- */

function readbackNote(c) {
  const card = L.readbacks[c.id];
  if (!card) return "";
  if (card.side === "you") {
    if (card.state === "confirmed") return `<p class="cap-rb ok">${icon("check")}They confirmed ${esc(card.values.join(", "))}</p>`;
    if (card.state === "asked") return `<p class="cap-rb">Asked them to confirm ${esc(card.values.join(", "))}</p>`;
    return "";
  }
  if (card.state === "confirmed") return `<p class="cap-rb ok">${icon("check")}You confirmed ${esc(card.values.join(", "))}</p>`;
  return "";
}

function captionHtml(c) {
  const who = c.side === "you" ? "You" : c.side === "mozhi" ? "Mozhi" : "Them";
  const state = c.state === "listening" ? `<span class="cap-state label">listening…</span>` : c.state === "translating" ? `<span class="cap-state">${KOLAM}</span>` : "";
  const target = c.target ? withNumberChips(c.target, c.mismatch) : "";
  const flag =
    c.state === "done" && c.side !== "mozhi" && c.target
      ? `<button class="flag-btn ${c.flagged ? "on" : ""}" data-flag="${esc(c.id)}" aria-pressed="${!!c.flagged}" title="${c.flagged ? "Flagged as a bad translation" : "Flag a bad translation"}" aria-label="Flag this turn">${icon("flag")}</button>`
      : "";
  const mismatch = (c.mismatch || [])
    .map((m) => `<p class="cap-warn">${icon("alert")}Check the number: they said ${esc(m.source || "—")}, the translation says ${esc(m.target || "nothing")}.</p>`)
    .join("");
  return `
    <div class="cap-head"><span class="cap-who">${who}</span><span class="cap-time">${esc(c.time)}</span>${state}${flag}</div>
    ${c.side === "mozhi" ? `<p class="cap-src label">${esc(c.source)}</p>` : `<p class="cap-src ${langClass(c.source_lang)}">${esc(c.source) || "…"}</p>`}
    <p class="cap-tgt ${langClass(c.target_lang)}">${target}</p>
    ${mismatch}${readbackNote(c)}
    ${c.note ? `<p class="cap-note">${esc(c.note)}</p>` : ""}`;
}

function drawCaption(id) {
  const el = L.captions.get(id);
  const c = L.data.get(id);
  if (!el || !c) return;
  el.innerHTML = captionHtml(c);
  const f = $("[data-flag]", el);
  if (f) {
    f.onclick = () => {
      const want = !c.flagged;
      c.flagged = want;
      drawCaption(id);
      Mozhi.call("flag_turn", c.side, c.turn, want);
    };
  }
}

function onCaption(c) {
  const box = $("#captions");
  const nearBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  let el = L.captions.get(c.id);
  if (c.state === "empty") {
    if (el) el.remove();
    L.captions.delete(c.id);
    L.data.delete(c.id);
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
      L.data.delete(firstId);
    }
  }
  const prev = L.data.get(c.id);
  if (prev && prev.flagged && !c.flagged && c.state !== "done") c.flagged = true;
  L.data.set(c.id, c);
  el.classList.toggle("partial", c.state === "listening");
  drawCaption(c.id);
  if (nearBottom) box.scrollTop = box.scrollHeight;
}

function onCatching(side, active) {
  if (active) L.catching.add(side);
  else L.catching.delete(side);
  const el = $("#catching");
  el.classList.toggle("hidden", L.catching.size === 0);
  el.textContent = "Catching up…";
}

/* ---- number read-back (F11) ---- */

function onReadback(card) {
  L.readbacks[card.id] = card;
  drawCaption(card.id);
  renderCard();
}

function renderCard() {
  const box = $("#readback");
  // The newest card for a number they said that the host hasn't answered yet.
  const card = Object.values(L.readbacks)
    .filter((c) => c.side === "them" && c.state === "pending")
    .sort((a, b) => b.created - a.created)[0];
  if (!card) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.classList.remove("hidden");
  const changed = (card.mismatch || []).length ? `<p class="rb-note">${icon("alert")}The translation may have changed a number.</p>` : "";
  box.innerHTML = `
    <div class="rb-head"><span>Did they say</span><span class="label rb-tag">Check number</span></div>
    <p class="rb-values num">${card.values.map(esc).join("<br>")}</p>
    ${changed}
    <div class="row rb-actions">
      <button class="btn small primary" id="rb-correct">${icon("check")}Correct</button>
      <button class="btn small" id="rb-repeat" ${card.can_repeat ? "" : "disabled"}>${card.can_repeat ? "Repeat" : "Ask in your own words"}</button>
    </div>`;
  $("#rb-correct").onclick = () => {
    card.state = "confirmed";
    renderCard();
    drawCaption(card.id);
    Mozhi.call("readback", card.id, "correct");
  };
  $("#rb-repeat").onclick = () => {
    $("#rb-repeat").disabled = true;
    Mozhi.call("readback", card.id, "repeat");
  };
}

/* ---- events ---- */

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
    case "readback":
      onReadback(ev);
      break;
    case "intro":
      L.intro = { played: !!ev.played, auto: ev.auto !== false };
      renderIntro();
      break;
    case "flagged": {
      const c = L.data.get(`${ev.side}-${ev.turn}`);
      if (c) {
        c.flagged = ev.flagged;
        drawCaption(c.id);
      }
      break;
    }
    case "cost":
      renderCost(ev.inr);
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
  L.intro = { played: !!st.intro_played, auto: st.consent !== "self" };
  for (const w of st.warnings || []) L.warnings[w.id] = w;
  renderWarnings();
  renderListening(st.listening_to);
  renderCost(st.cost || 0);
  if (st.status) setStatus(st.status);
  renderPause();
  renderIntro();
  renderTimer();
  setInterval(renderTimer, 1000);
})();
