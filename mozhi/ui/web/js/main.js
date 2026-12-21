/* Main window: Setup guide, Before the call, Settings (Architecture.md §9, §10.3). */
"use strict";

const S = {
  state: null, // from get_state
  devices: null, // from list_devices
  check: null, // from run_check
  step: 0,
  appTab: "meet",
  ticks: {}, // setup steps the host confirmed by hand
  tests: {}, // sound test results
  busy: {},
  glossary: [],
  timer: null,
};

/* ---------------------------------------------------------------- helpers */

function fillIcons(root = document) {
  for (const el of $$("[data-icon]", root)) {
    el.outerHTML = icon(el.dataset.icon);
  }
}

async function refreshState() {
  S.state = await Mozhi.call("get_state");
  applyTheme(S.state.settings);
  return S.state;
}

async function refreshDevices() {
  S.devices = await Mozhi.call("list_devices");
  return S.devices;
}

async function save(partial) {
  const settings = await Mozhi.call("save_settings", partial);
  S.state.settings = settings;
  applyTheme(settings);
  return settings;
}

function settings() {
  return S.state.settings;
}

function deviceSelect(id, list, current, placeholder) {
  const names = list.map((d) => d.name);
  const known = current && names.some((n) => n.toLowerCase().includes(current.toLowerCase()));
  const options = [...list]
    .sort((a, b) => (a.handsfree ? 1 : 0) - (b.handsfree ? 1 : 0)) // hands-free mics last
    .map((d) => {
      const sel = current && d.name.toLowerCase().includes(current.toLowerCase()) ? " selected" : "";
      const tag = d.handsfree ? " · Bluetooth hands-free (not recommended)" : d.bluetooth ? " · Bluetooth" : "";
      return `<option value="${esc(d.name)}"${sel}>${esc(d.name)}${tag}</option>`;
    })
    .join("");
  const missing = current && !known ? `<option value="${esc(current)}" selected>${esc(current)} (not connected)</option>` : "";
  return `<select class="field" id="${id}"><option value="">${esc(placeholder)}</option>${missing}${options}</select>`;
}

function busyButton(btn, on, text) {
  if (!btn) return;
  if (on) {
    btn.dataset.text = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `${KOLAM}<span>${esc(text || "Working…")}</span>`;
  } else {
    btn.disabled = false;
    if (btn.dataset.text) btn.innerHTML = btn.dataset.text;
  }
}

function setNav(view) {
  for (const a of $$(".rail nav a")) {
    if (a.dataset.view === view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
}

function stopTimer() {
  if (S.timer) clearInterval(S.timer);
  S.timer = null;
}

/* ---------------------------------------------------------------- router */

async function route() {
  stopTimer();
  const view = (location.hash || "").slice(1) || (settings().first_run_done ? "before" : "setup");
  setNav(view);
  if (view === "setup") await renderSetup();
  else if (view === "settings") await renderSettings();
  else await renderBefore();
  $("#view").focus();
}

/* ---------------------------------------------------------------- setup guide */

const STEPS = [
  { id: "key", title: "Your Sarvam API key" },
  { id: "cable", title: "Install VB-CABLE" },
  { id: "headphones", title: "Your headphones" },
  { id: "mic", title: "Your microphone" },
  { id: "apps", title: "Set up your call app" },
  { id: "speakers", title: "Mute the laptop speakers" },
  { id: "calm", title: "During calls" },
  { id: "voices", title: "Voices" },
  { id: "test", title: "30-second sound test" },
];

function stepDone(id) {
  const st = settings();
  const dev = S.devices || { outputs: [], mics: [] };
  switch (id) {
    case "key":
      return S.state.key_saved;
    case "cable":
      return !!dev.cable;
    case "headphones":
      return !!st.devices.headphones;
    case "mic":
      return !!st.devices.mic;
    case "speakers": {
      const sp = dev.outputs.find((d) => st.devices.laptop_speakers && d.name.toLowerCase().includes(st.devices.laptop_speakers.toLowerCase()));
      return !!(sp && sp.muted);
    }
    case "voices":
      return true;
    case "test":
      return !!(S.tests.mic?.ok && S.tests.cable?.ok && S.tests.phones === "headphones");
    default:
      return !!S.ticks[id];
  }
}

async function renderSetup() {
  if (!S.devices) await refreshDevices();
  const done = STEPS.filter((s) => stepDone(s.id)).length;
  const step = STEPS[S.step];
  $("#view").innerHTML = `
    <div class="view-inner">
      <header class="setup-hero">
        <h1>Speak your language. Be heard in theirs.</h1>
        <p class="muted">A quiet translator for English, Hindi (हिन्दी) and Tamil (தமிழ்) that sits beside Google Meet, Zoom or Teams. Setup takes about ten minutes.</p>
      </header>
      <div class="rule"></div>
      <div class="section-head">
        <div class="steps-nav" role="tablist" aria-label="Setup steps">
          ${STEPS.map((s, i) => `<button class="step-dot ${stepDone(s.id) ? "done" : ""}" ${i === S.step ? 'aria-current="step"' : ""} data-step="${i}" title="${esc(s.title)}">${stepDone(s.id) && i !== S.step ? icon("check") : i + 1}</button>`).join("")}
        </div>
        <span class="label muted">${done} of ${STEPS.length} ready</span>
      </div>
      <article class="card step-card" id="step">
        <span class="label step-label">Step ${S.step + 1} of ${STEPS.length}${stepDone(step.id) ? " · Done" : ""}</span>
        <h2>${esc(step.title)}</h2>
        ${stepBody(step.id)}
      </article>
    </div>
    <div class="action-bar">
      ${S.step > 0 ? '<button class="btn" id="prev">Back</button>' : ""}
      ${S.step < STEPS.length - 1 ? '<button class="btn primary" id="next">Next</button>' : '<button class="btn primary" id="finish">Finish setup</button>'}
    </div>`;
  for (const b of $$(".step-dot")) b.onclick = () => { S.step = +b.dataset.step; renderSetup(); };
  if ($("#prev")) $("#prev").onclick = () => { S.step--; renderSetup(); };
  if ($("#next")) $("#next").onclick = () => { S.step++; renderSetup(); };
  if ($("#finish")) $("#finish").onclick = finishSetup;
  wireStep(step.id);
}

function stepBody(id) {
  const st = settings();
  const dev = S.devices;
  switch (id) {
    case "key":
      return `
        <p>Mozhi uses Sarvam AI to understand and speak. Paste your API key from the Sarvam dashboard. It's stored encrypted on this laptop only.</p>
        <div class="row">
          <input class="field" id="key" type="password" autocomplete="off" spellcheck="false" placeholder="${S.state.key_saved ? `Saved: ${esc(S.state.key_masked)}` : "sk_…"}">
          <button class="btn primary" id="save-key">Save and check</button>
        </div>
        <div class="row"><button class="btn quiet small" data-url="https://dashboard.sarvam.ai">${icon("external")}Get a key from Sarvam</button></div>
        <p class="status-line" id="key-status">${S.state.key_saved ? `${icon("check")} Key saved (${esc(S.state.key_masked)}).` : ""}</p>`;
    case "cable":
      return `
        <p>VB-CABLE is a free virtual cable. Mozhi plays your translated voice into it, and your call app uses it as its microphone.</p>
        <ol>
          <li>Download VB-CABLE and unzip it.</li>
          <li>Right-click <b>VBCABLE_Setup_x64.exe</b> and choose <b>Run as administrator</b>, then <b>Install Driver</b>.</li>
          <li>Restart your laptop.</li>
        </ol>
        <div class="row">
          <button class="btn" data-url="https://vb-audio.com/Cable/">${icon("external")}Download VB-CABLE</button>
          <button class="btn quiet" id="recheck">Check again</button>
        </div>
        <p class="status-line">${dev.cable ? `${icon("check")} VB-CABLE found: CABLE Input and CABLE Output are ready.` : `${KOLAM} Waiting for VB-CABLE…`}</p>`;
    case "headphones": {
      const out = dev.outputs.find((d) => st.devices.headphones && d.name.toLowerCase().includes(st.devices.headphones.toLowerCase()));
      return `
        <p>You hear the other person's translation in your headphones. Connect Bluetooth or USB headphones and pick them here.</p>
        <label class="stack"><span class="label">Headphones</span>${deviceSelect("pick-headphones", dev.outputs, st.devices.headphones, "Choose headphones")}</label>
        <p class="note">With wired headphones (the 3.5 mm jack) you'll hear the other person faintly under the translation. Bluetooth or USB headphones let you hear only the translation.</p>
        ${out && !out.bluetooth ? `<p class="inline-warning">${icon("alert")}If these are the laptop's own speakers or a wired jack, Mozhi will use its wired-headphone mode.</p>` : ""}
        <div class="row"><button class="btn quiet small" id="refresh-devices">Refresh the list</button></div>`;
    }
    case "mic": {
      const mic = dev.mics.find((d) => st.devices.mic && d.name.toLowerCase().includes(st.devices.mic.toLowerCase()));
      return `
        <p>Mozhi listens to you on this microphone. The laptop's built-in mic or a USB headset mic works best.</p>
        <label class="stack"><span class="label">Microphone</span>${deviceSelect("pick-mic", dev.mics, st.devices.mic, "Choose a microphone")}</label>
        ${mic && mic.handsfree ? `<p class="inline-warning">${icon("alert")}This is a Bluetooth headset mic. It lowers the sound quality of your headphones. Use the laptop's built-in mic instead.</p>` : '<p class="note">Don\'t use a Bluetooth headset mic: it switches your headphones to low-quality sound.</p>'}`;
    }
    case "apps":
      return `
        <p>Your call app should hear Mozhi, not your real microphone. Do this once in each app you use.</p>
        <div class="tabs" role="tablist">
          ${["meet", "zoom", "teams"].map((t) => `<button class="btn small" role="tab" aria-selected="${S.appTab === t}" data-tab="${t}">${{ meet: "Google Meet", zoom: "Zoom", teams: "Teams" }[t]}</button>`).join("")}
        </div>
        ${appSteps(S.appTab)}
        <p class="note">During a call, use Mozhi's Pause, not the call app's mute. If the call app is muted, the other person hears nothing.</p>
        <label class="row"><span class="toggle"><input type="checkbox" id="tick-apps" ${S.ticks.apps ? "checked" : ""}><span></span></span>I've set up my call app</label>`;
    case "speakers": {
      const sp = dev.outputs.find((d) => st.devices.laptop_speakers && d.name.toLowerCase().includes(st.devices.laptop_speakers.toLowerCase()));
      return `
        <p>Your call app plays the other person into the laptop speakers. Mozhi listens there and plays the translation in your headphones. Mute the speakers at the device so the room stays quiet. Don't mute the call app itself.</p>
        <label class="stack"><span class="label">Laptop speakers</span>${deviceSelect("pick-speakers", dev.outputs, st.devices.laptop_speakers, "Choose the laptop speakers")}</label>
        <div class="row">
          <button class="btn" id="mute-now" ${sp ? "" : "disabled"}>${icon("speakerOff")}Mute the laptop speakers</button>
          <span class="status-line">${sp ? (sp.muted ? `${icon("check")} Muted` : "Not muted yet") : ""}</span>
        </div>`;
    }
    case "calm":
      return `
        <ul>
          <li>Close music and video apps. Mozhi hears every app's sound, not just the call.</li>
          <li>Turn on <b>Do not disturb</b> so notification sounds don't get translated.</li>
          <li>Close other browser tabs that play sound.</li>
        </ul>
        <div class="row"><button class="btn" data-url="ms-settings:notifications">${icon("external")}Open notification settings</button></div>
        <label class="row"><span class="toggle"><input type="checkbox" id="tick-calm" ${S.ticks.calm ? "checked" : ""}><span></span></span>Got it</label>`;
    case "voices":
      return `
        <p>Pick the voice Mozhi uses for each language. You can change them later in Settings.</p>
        ${voiceRows()}`;
    case "test":
      return `
        <p>Three quick checks. Put your headphones on.</p>
        <p class="status-line">${testSummary()}</p>
        <div>
          <div class="test-row">
            <div><b>${testMark(S.tests.mic?.ok)}Say one sentence</b><p class="result ${S.tests.mic?.ok ? "ok" : ""}" id="r-mic">${testText("mic")}</p></div>
            <button class="btn" id="t-mic">${icon("mic")}Record 5 seconds</button>
          </div>
          <div class="test-row">
            <div><b>${testMark(S.tests.cable?.ok)}Check the call line</b><p class="result ${S.tests.cable?.ok ? "ok" : ""}" id="r-cable">${testText("cable")}</p></div>
            <button class="btn" id="t-cable">${icon("volume")}Check</button>
          </div>
          <div class="test-row">
            <div><b>${testMark(S.tests.phones === "headphones")}Hear Mozhi in your headphones</b><p class="result ${S.tests.phones === "headphones" ? "ok" : ""}" id="r-phones">${testText("phones")}</p>
              <div class="row ${S.tests.phonesPlayed ? "" : "hidden"}" id="heard" style="margin-top:8px">
                <button class="btn small heard-choice" data-heard="headphones" aria-pressed="${S.tests.phones === "headphones"}">In my headphones</button>
                <button class="btn small heard-choice" data-heard="speakers" aria-pressed="${S.tests.phones === "speakers"}">From the laptop</button>
              </div>
            </div>
            <button class="btn" id="t-phones">${icon("headphones")}Play</button>
          </div>
        </div>`;
  }
  return "";
}

function appSteps(tab) {
  const steps = {
    meet: [
      "In a Meet call, click <b>More options (⋮)</b> → <b>Settings</b> → <b>Audio</b>.",
      "Microphone: <b>CABLE Output (VB-Audio Virtual Cable)</b>.",
      "Speaker: <b>your laptop speakers</b>. Not your headphones, and not CABLE Input.",
    ],
    zoom: [
      "Open Zoom → <b>Settings</b> → <b>Audio</b>.",
      "Speaker: <b>your laptop speakers</b>. Microphone: <b>CABLE Output</b>.",
      "Turn off <b>Automatically adjust microphone volume</b>, and set background noise suppression to <b>Low</b>.",
    ],
    teams: [
      "Open Teams → <b>Settings</b> → <b>Devices</b>, and choose <b>Custom setup</b>.",
      "Speaker: <b>your laptop speakers</b>. Microphone: <b>CABLE Output</b>.",
      "Set noise suppression to <b>Low</b>.",
    ],
  }[tab];
  return `<ol>${steps.map((s) => `<li>${s}</li>`).join("")}</ol>`;
}

function testText(kind) {
  const t = S.tests[kind];
  if (kind === "mic") {
    if (!t) return "Mozhi shows what it heard.";
    if (t.ok) return `Heard: <span class="heard">“${esc(t.text)}”</span>`;
    return t.reason === "quiet" ? "Mozhi heard almost nothing. Check the microphone and try again." : esc(t.reason || "No words heard. Try again, a little louder.");
  }
  if (kind === "cable") {
    if (!t) return "Mozhi plays a short tone into the call line and checks it arrives.";
    return t.ok ? `The call line works (${t.level_db} dB).` : esc(t.reason || "The tone didn't arrive. Is VB-CABLE installed?");
  }
  if (kind === "phones") {
    if (S.tests.phones === "headphones") return "All set: you heard Mozhi in your headphones.";
    if (S.tests.phones === "speakers") return "Mozhi is playing to the laptop speakers. Go back to step 3 and choose your headphones.";
    if (S.tests.phonesError) return esc(S.tests.phonesError);
    return S.tests.phonesPlayed ? "Where did you hear it?" : "Mozhi says one line. Tell it where you heard it.";
  }
  return "";
}

function testMark(ok) {
  return ok ? `<span class="mark pass test-mark">${icon("check")}</span>` : '<span class="mark test-mark"></span>';
}

function testSummary() {
  const left = [];
  if (!S.tests.mic?.ok) left.push("say one sentence");
  if (!S.tests.cable?.ok) left.push("check the call line");
  if (S.tests.phones !== "headphones") left.push("hear Mozhi in your headphones");
  if (!left.length) return `${icon("check")} All three checks passed. Click Finish setup.`;
  return `${3 - left.length} of 3 done. Still to do: ${left.join(", ")}.`;
}

function voiceRows() {
  const st = settings();
  const defaults = S.state.default_voices;
  return `<div class="kv">${["en", "ta", "hi"]
    .map((lang) => {
      const current = st.voices[lang] || defaults[lang];
      const opts = S.state.voices.map((v) => `<option value="${v.id}" ${v.id === current ? "selected" : ""}>${esc(v.label)}</option>`).join("");
      return `<label class="row"><span class="${langClass(lang)}" style="width:140px">${esc(LANG_NAMES[lang])}</span>
        <select class="field" data-voice="${lang}" style="max-width:280px">${opts}</select>
        <button class="btn small" data-preview="${lang}">${icon("play")}Preview</button></label>`;
    })
    .join("")}</div>`;
}

function wireVoices(root = document) {
  for (const sel of $$("[data-voice]", root)) {
    sel.onchange = () => save({ voices: { [sel.dataset.voice]: sel.value } });
  }
  for (const b of $$("[data-preview]", root)) {
    b.onclick = async () => {
      const lang = b.dataset.preview;
      const voice = $(`[data-voice="${lang}"]`).value;
      busyButton(b, true, "Playing…");
      const r = await Mozhi.call("preview_voice", lang, voice);
      busyButton(b, false);
      if (!r.ok) alert(r.reason || "Couldn't play the preview.");
    };
  }
}

function wireUrls(root = document) {
  for (const b of $$("[data-url]", root)) b.onclick = () => Mozhi.call("open_url", b.dataset.url);
}

function wireStep(id) {
  wireUrls();
  wireVoices();
  if (id === "key") {
    $("#save-key").onclick = async () => {
      const btn = $("#save-key");
      busyButton(btn, true, "Checking…");
      const r = await Mozhi.call("save_api_key", $("#key").value);
      busyButton(btn, false);
      const msg = {
        ok: "Key saved.",
        missing: "Paste your key first.",
        refused: "Sarvam refused this key. Check you copied all of it.",
        no_credits: "This key has no credits left. Top up in the Sarvam dashboard.",
        unreachable: "Can't reach Sarvam. Check your internet connection.",
      }[r.status] || "Couldn't check the key.";
      $("#key").value = "";
      if (r.ok) {
        await refreshState();
        renderSetup();
      } else $("#key-status").innerHTML = `${icon("alert")} ${esc(msg)}`;
    };
  }
  if (id === "cable") {
    $("#recheck").onclick = async () => { await refreshDevices(); renderSetup(); };
    if (!S.devices.cable) {
      S.timer = setInterval(async () => {
        await refreshDevices();
        if (S.devices.cable) { stopTimer(); renderSetup(); }
      }, 3000);
    }
  }
  if (id === "headphones") {
    $("#pick-headphones").onchange = async (e) => { await save({ devices: { headphones: e.target.value || null } }); renderSetup(); };
    $("#refresh-devices").onclick = async () => { await refreshDevices(); renderSetup(); };
  }
  if (id === "mic") $("#pick-mic").onchange = async (e) => { await save({ devices: { mic: e.target.value || null } }); renderSetup(); };
  if (id === "apps") {
    for (const b of $$("[data-tab]")) b.onclick = () => { S.appTab = b.dataset.tab; renderSetup(); };
    $("#tick-apps").onchange = (e) => { S.ticks.apps = e.target.checked; renderSetup(); };
  }
  if (id === "speakers") {
    $("#pick-speakers").onchange = async (e) => { await save({ devices: { laptop_speakers: e.target.value || null } }); renderSetup(); };
    $("#mute-now").onclick = async () => {
      const r = await Mozhi.call("mute_laptop_speakers");
      if (!r.ok) alert(r.reason);
      await refreshDevices();
      renderSetup();
    };
  }
  if (id === "calm") $("#tick-calm").onchange = (e) => { S.ticks.calm = e.target.checked; renderSetup(); };
  if (id === "test") {
    $("#t-mic").onclick = async () => {
      const b = $("#t-mic");
      busyButton(b, true, "Listening… say a sentence");
      S.tests.mic = await Mozhi.call("test_mic");
      busyButton(b, false);
      renderSetup();
    };
    $("#t-cable").onclick = async () => {
      const b = $("#t-cable");
      busyButton(b, true, "Checking…");
      S.tests.cable = await Mozhi.call("test_cable");
      busyButton(b, false);
      renderSetup();
    };
    $("#t-phones").onclick = async () => {
      const b = $("#t-phones");
      busyButton(b, true, "Playing…");
      const r = await Mozhi.call("test_headphones");
      busyButton(b, false);
      S.tests.phonesPlayed = !!r.ok;
      S.tests.phonesError = r.ok ? "" : r.reason;
      renderSetup();
    };
    for (const b of $$("[data-heard]")) b.onclick = () => { S.tests.phones = b.dataset.heard; renderSetup(); };
  }
}

async function finishSetup() {
  await save({ first_run_done: true });
  location.hash = "#before";
}

/* ---------------------------------------------------------------- before the call */

async function renderBefore() {
  const st = settings();
  const { you_speak: you, they_speak: they } = st.languages;
  S.glossary = S.glossary.length ? S.glossary : [...(st.last_glossary || [])];
  const last = S.state.last_call || {};
  $("#view").innerHTML = `
    <div class="view-inner">
      <header class="page-head">
        <div>
          <h1>Before the call</h1>
          <p>Choose your languages, then start Mozhi. A small window opens beside your call.</p>
        </div>
      </header>
      ${last.folder ? `<div class="banner">${icon("folder")}<span class="spacer">${last.fatal ? esc(last.fatal) + " " : ""}Your last call's transcript is saved on this laptop.</span><button class="btn small" id="open-last">Open folder</button></div>` : ""}
      <section>
        <div class="section-head"><h2>Language pair</h2></div>
        <div class="pair">
          ${langCard("you", "You speak", you, "Voice they hear", st.voices[they] || S.state.default_voices[they])}
          <button class="btn swap" id="swap" aria-label="Swap languages">${icon("swap")}</button>
          ${langCard("they", "They speak", they, "Voice you hear", st.voices[you] || S.state.default_voices[you])}
        </div>
      </section>
      <section class="card">
        <div class="section-head"><h2>Glossary for this call</h2><span class="label muted">Names, places and terms to keep exact</span></div>
        <div class="chips" id="chips"></div>
        <p class="note" style="margin-top:12px">Saved with this call. Mozhi will start keeping these words exact in a coming update.</p>
      </section>
      <section class="card">
        <div class="section-head"><h2>Ready to go?</h2><button class="btn small quiet" id="recheck">Check again</button></div>
        <div id="check">${checkList()}</div>
        <p class="note" style="margin-top:12px">Remember: in your call app, the microphone is <b>CABLE Output</b> and the speaker is your <b>laptop speakers</b>.</p>
      </section>
    </div>
    <div class="action-bar">
      <button class="btn primary" id="start">Start translating</button>
    </div>`;
  if ($("#open-last")) $("#open-last").onclick = () => Mozhi.call("open_folder", last.folder);
  for (const b of $$("[data-lang]")) {
    b.onclick = () => setLang(b.dataset.side, b.dataset.lang);
  }
  $("#swap").onclick = () => save({ languages: { you_speak: they, they_speak: you } }).then(renderBefore);
  renderChips();
  $("#recheck").onclick = runCheck;
  $("#start").onclick = startCall;
  if (!S.check) runCheck();
  else updateStart();
}

function langCard(side, title, code, voiceLabel, voice) {
  const voiceName = (S.state.voices.find((v) => v.id === voice) || {}).label || voice;
  return `<article class="card lang-card">
    <div class="row"><span class="label muted">${title}</span></div>
    <p class="big ${langClass(code)}">${esc(LANG_SHORT[code])}</p>
    <div class="lang-options">
      ${["en", "ta", "hi"].map((c) => `<button class="btn small ${langClass(c)}" data-side="${side}" data-lang="${c}" aria-pressed="${c === code}">${esc(LANG_NAMES[c])}</button>`).join("")}
    </div>
    <div class="row label muted"><span>${voiceLabel}</span><span class="spacer"></span><span>${esc(voiceName)}</span></div>
  </article>`;
}

async function setLang(side, code) {
  const { you_speak: you, they_speak: they } = settings().languages;
  let next = side === "you" ? { you_speak: code, they_speak: they } : { you_speak: you, they_speak: code };
  if (next.you_speak === next.they_speak) {
    // must differ: swap rather than refuse
    next = side === "you" ? { you_speak: code, they_speak: you } : { you_speak: they, they_speak: code };
  }
  await save({ languages: next });
  S.check = null;
  renderBefore();
}

function renderChips() {
  const box = $("#chips");
  box.innerHTML =
    S.glossary.map((w, i) => `<span class="chip">${esc(w)}<button aria-label="Remove ${esc(w)}" data-rm="${i}">${icon("x")}</button></span>`).join("") +
    '<input class="chip-input" id="add-word" placeholder="+ Add word" maxlength="60">';
  for (const b of $$("[data-rm]", box)) b.onclick = () => { S.glossary.splice(+b.dataset.rm, 1); renderChips(); };
  $("#add-word").onkeydown = (e) => {
    const v = e.target.value.trim();
    if (e.key === "Enter" && v) {
      if (!S.glossary.includes(v)) S.glossary.push(v);
      renderChips();
      $("#add-word").focus();
    }
  };
}

function checkList() {
  if (!S.check) return `<p class="loading">${KOLAM} Checking your setup…</p>`;
  const order = { block: 0, warn: 1, pass: 2 };
  const items = [...S.check.checks].sort((a, b) => order[a.level] - order[b.level]);
  return `<ul class="checks">${items
    .map((c) => {
      const mark = c.level === "pass" ? icon("check") : c.level === "warn" ? icon("alert") : icon("x");
      return `<li><span class="mark ${c.level}">${mark}</span><span class="spacer">${esc(c.text)}</span>${actionButton(c.action)}</li>`;
    })
    .join("")}</ul>`;
}

function actionButton(action) {
  if (!action) return "";
  if (action === "mute_speakers") return '<button class="btn small" data-act="mute">Mute</button>';
  if (action.startsWith("setup:")) {
    const step = { key: 0, cable: 1, apps: 4 }[action.slice(6)] ?? 0;
    return `<button class="btn small" data-act="setup" data-step="${step}">Open setup</button>`;
  }
  if (action.startsWith("settings")) return '<button class="btn small" data-act="settings">Settings</button>';
  return "";
}

function wireCheckActions() {
  for (const b of $$("[data-act]")) {
    b.onclick = async () => {
      if (b.dataset.act === "mute") {
        await Mozhi.call("mute_laptop_speakers");
        runCheck();
      } else if (b.dataset.act === "setup") {
        S.step = +b.dataset.step;
        location.hash = "#setup";
      } else location.hash = "#settings";
    };
  }
}

async function runCheck() {
  S.check = null;
  if ($("#check")) $("#check").innerHTML = checkList();
  updateStart();
  const result = await Mozhi.call("run_check");
  S.check = result && result.checks ? result : { checks: [{ id: "error", level: "block", text: "The check failed. Try again.", action: "" }], blocked: true };
  if ($("#check")) {
    $("#check").innerHTML = checkList();
    wireCheckActions();
  }
  updateStart();
}

function updateStart() {
  const b = $("#start");
  if (!b) return;
  b.disabled = !S.check || S.check.blocked;
  b.title = S.check && S.check.blocked ? "Fix the items marked above first" : "";
}

async function startCall() {
  const b = $("#start");
  busyButton(b, true, "Starting…");
  await runCheck();
  if (S.check.blocked) {
    busyButton(b, false);
    updateStart();
    return;
  }
  const r = await Mozhi.call("start_call", S.glossary);
  busyButton(b, false);
  if (!r.ok) alert(r.reason || "Mozhi couldn't start the call.");
}

/* ---------------------------------------------------------------- settings */

async function renderSettings() {
  await refreshDevices();
  const st = settings();
  const dev = S.devices;
  $("#view").innerHTML = `
    <div class="view-inner">
      <header class="page-head"><div><h1>Settings</h1><p>Devices, voices, your Sarvam key and privacy.</p></div></header>
      <section class="card">
        <div class="section-head"><h2>Audio devices</h2><button class="btn small quiet" id="refresh">Refresh</button></div>
        <div class="grid-2">
          <label class="stack"><span class="label">Microphone (you)</span>${deviceSelect("s-mic", dev.mics, st.devices.mic, "Choose a microphone")}</label>
          <label class="stack"><span class="label">Headphones (translation)</span>${deviceSelect("s-headphones", dev.outputs, st.devices.headphones, "Choose headphones")}</label>
          <label class="stack"><span class="label">Laptop speakers (muted during calls)</span>${deviceSelect("s-speakers", dev.outputs, st.devices.laptop_speakers, "Choose the laptop speakers")}</label>
          <div class="stack"><span class="label">Call line</span><p class="status-line">${dev.cable ? `${icon("check")} VB-CABLE ready` : `${icon("alert")} VB-CABLE not found`}</p></div>
        </div>
      </section>
      <section class="card">
        <div class="section-head"><h2>Voices</h2></div>
        ${voiceRows()}
      </section>
      <section class="card">
        <div class="section-head"><h2>During calls</h2></div>
        <div class="kv">
          <label class="row"><span class="toggle"><input type="checkbox" id="s-tone" ${st.translating_tone ? "checked" : ""}><span></span></span>
            <span><b>“Translating…” tone</b><br><span class="note">A soft beep tells the other person a translation is coming.</span></span></label>
          <label class="row"><span class="toggle"><input type="checkbox" id="s-defaults" ${st.switch_default_devices !== false ? "checked" : ""}><span></span></span>
            <span><b>Point call apps at the right devices</b><br><span class="note">During a call, Windows' default speaker becomes the laptop speakers and its default microphone becomes CABLE Output, so a call app set to "Default" just works. Your defaults come back when the call ends.</span></span></label>
          <label class="row"><span class="toggle"><input type="checkbox" id="s-dark" ${st.dark_mode ? "checked" : ""}><span></span></span>
            <span><b>Dark mode</b><br><span class="note">Deep ink background with parchment text.</span></span></label>
        </div>
      </section>
      <section class="card">
        <div class="section-head"><h2>Sarvam API key</h2></div>
        <p class="status-line">${S.state.key_saved ? `${icon("check")} Saved: ${esc(S.state.key_masked)}` : "No key saved."}${S.state.key_from_env ? " (from the developer .env file)" : ""}</p>
        <div class="row" style="margin-top:8px">
          <input class="field" id="s-key" type="password" autocomplete="off" spellcheck="false" placeholder="Paste a new key to replace it">
          <button class="btn" id="s-save-key">Save and check</button>
        </div>
        <p class="status-line note" id="s-key-status"></p>
      </section>
      <section class="card">
        <div class="section-head"><h2>Privacy</h2></div>
        <p>Transcripts are saved only on this laptop, in your Mozhi folder. Mozhi never saves audio. Your voice and the other person's are sent to Sarvam AI to be translated, and nowhere else. Your API key is stored encrypted for your Windows account.</p>
      </section>
      <div class="row"><button class="btn" id="open-setup">${icon("guide")}Open the setup guide</button></div>
    </div>`;
  $("#refresh").onclick = renderSettings;
  $("#s-mic").onchange = (e) => save({ devices: { mic: e.target.value || null } });
  $("#s-headphones").onchange = (e) => save({ devices: { headphones: e.target.value || null } });
  $("#s-speakers").onchange = (e) => save({ devices: { laptop_speakers: e.target.value || null } });
  $("#s-tone").onchange = (e) => save({ translating_tone: e.target.checked });
  $("#s-dark").onchange = (e) => save({ dark_mode: e.target.checked });
  $("#s-defaults").onchange = (e) => save({ switch_default_devices: e.target.checked });
  $("#s-save-key").onclick = async () => {
    const b = $("#s-save-key");
    busyButton(b, true, "Checking…");
    const r = await Mozhi.call("save_api_key", $("#s-key").value);
    busyButton(b, false);
    $("#s-key").value = "";
    if (r.ok) {
      await refreshState();
      renderSettings();
    } else $("#s-key-status").textContent = r.status === "refused" ? "Sarvam refused this key." : r.status === "unreachable" ? "Can't reach Sarvam right now." : "Couldn't save the key.";
  };
  $("#open-setup").onclick = () => { S.step = 0; location.hash = "#setup"; };
  wireVoices();
}

/* ---------------------------------------------------------------- events from Python */

Mozhi.on(async (ev) => {
  if (ev.type === "ended") {
    await refreshState();
    S.check = null;
    if ((location.hash || "#before") === "#before") renderBefore();
    if (ev.error) alert(`The call couldn't start: ${ev.error}`);
  }
});

/* ---------------------------------------------------------------- start */

window.addEventListener("hashchange", route);
(async () => {
  fillIcons();
  await refreshState();
  await route();
})();
