/* Development only: open a page with ?dev in a normal browser to see it with sample data.
   Inside Mozhi (pywebview) this file does nothing. */
"use strict";
(() => {
  if (!/[?&]dev\b/.test(location.search) || window.pywebview) return;
  const settings = {
    first_run_done: true,
    languages: { you_speak: "en", they_speak: "ta" },
    devices: { mic: "Microphone Array", headphones: "AirPods", laptop_speakers: "Realtek" },
    voices: { en: null, ta: null, hi: null },
    translating_tone: true,
    dark_mode: /dark/.test(location.search),
    last_glossary: ["Coimbatore", "Tiruppur", "GST invoice"],
  };
  const voices = [
    { id: "vijay_ta_narration", label: "Vijay · narration" },
    { id: "shubh_enhi_ads", label: "Shubh · bright" },
  ];
  const api = {
    get_state: async () => ({ settings, key_saved: true, key_masked: "sk_…a1b2", voices,
      default_voices: { en: "shubh_enhi_ads", ta: "vijay_ta_narration", hi: "shubh_enhi_ads" },
      in_call: false, last_call: {} }),
    get_live_state: async () => ({ settings, status: "translating", started_ms: Date.now() - 868000,
      warnings: [{ id: "speakers_on", text: "Your laptop speakers are on. The other person's voice may be heard in the room.", action: "mute_speakers", level: "warn" }],
      listening_to: [] }),
    save_settings: async (p) => Object.assign(settings, p),
    list_devices: async () => ({ cable: true,
      outputs: [{ name: "Headphones (Rowdy's AirPods)", bluetooth: true, muted: false }, { name: "Speakers (Realtek(R) Audio)", muted: true }],
      mics: [{ name: "Microphone Array (Intel® Smart Sound Technology)" }] }),
    run_check: async () => ({ blocked: false, checks: [
      { id: "cable", level: "pass", text: "VB-CABLE is installed.", action: "" },
      { id: "headphones", level: "pass", text: "Translations play in Headphones (Rowdy's AirPods).", action: "" },
      { id: "speakers", level: "warn", text: "Your laptop speakers are on. Mute them so the other person isn't heard in the room.", action: "mute_speakers" },
      { id: "key", level: "pass", text: "Sarvam key works.", action: "" } ] }),
  };
  window.pywebview = { api: new Proxy(api, { get: (t, k) => t[k] || (async () => ({ ok: true })) }) };
  window.dispatchEvent(new Event("pywebviewready"));
  if (/live\.html/.test(location.pathname)) {
    setTimeout(() => {
      const now = "14:08";
      window.mozhiEvent({ type: "caption", id: "you-1", side: "you", source_lang: "en", target_lang: "ta", time: now, state: "done",
        source: "Can we confirm the Coimbatore shipment for Friday?", target: "வெள்ளிக்கிழமை கோயம்புத்தூர் அனுப்புதலை உறுதி செய்யலாமா?", note: "" });
      window.mozhiEvent({ type: "caption", id: "them-1", side: "them", source_lang: "ta", target_lang: "en", time: "14:22", state: "done",
        source: "ஆமாம், நாளை காலை பத்து மணிக்கு 1,200 பெட்டிகள் அனுப்புவோம்.", target: "Yes, we will ship 1,200 units tomorrow morning at 10:00 AM.", note: "" });
      window.mozhiEvent({ type: "caption", id: "you-2", side: "you", source_lang: "en", target_lang: "ta", time: "14:23", state: "translating",
        source: "Great, please send the invoice today.", target: "", note: "" });
      window.mozhiEvent({ type: "listening_to", apps: ["Spotify"] });
    }, 300);
  }
})();
