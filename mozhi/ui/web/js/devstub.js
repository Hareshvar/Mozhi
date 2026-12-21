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
    readback: true,
    readback_every_number: false,
    summary: true,
    consent_line: true,
    cost_cap: { per_call_inr: 50, per_month_inr: null },
    dark_mode: /dark/.test(location.search),
    last_glossary: ["Coimbatore", "Tiruppur", "GST invoice"],
  };
  const voices = [
    { id: "vijay_ta_narration", label: "Vijay · narration", gender: "male", made_for: "ta" },
    { id: "aravind_ta_ads", label: "Aravind · bright", gender: "male", made_for: "ta" },
    { id: "shubh_enhi_ads", label: "Shubh · bright", gender: "male", made_for: "en hi" },
    { id: "simran_en_conversation", label: "Simran · conversational", gender: "female", made_for: "en" },
    { id: "ritu_hi_conversation", label: "Ritu · conversational", gender: "female", made_for: "hi" },
    { id: "kavitha_te_conversation", label: "Kavitha · conversational", gender: "female", made_for: "te" },
  ];
  const glossary = [
    { term: "SKU", say_as: "S K U", heard_as: ["எஸ்கேயு"] },
    { term: "MHE", say_as: "", heard_as: [] },
    { term: "Murugan Steels", say_as: "", heard_as: [] },
  ];
  const turns = [
    { key: "mozhi-1", speaker: "mozhi", time: "14:05:02", source_lang: "ta", target_lang: "ta", source: "", target: "வணக்கம். இந்த அழைப்பை மொழி என்ற AI மொழிபெயர்ப்பாளர் மொழிபெயர்க்கிறது.", announcement: "consent" },
    { key: "you-2", speaker: "you", time: "14:05:20", source_lang: "en", target_lang: "ta", source: "Can we confirm 1,200 units from Coimbatore for Friday?", target: "Friday-க்கு Coimbatore-ல இருந்து 1,200 units confirm பண்ணலாமா? ", readback: { values: ["1,200 units", "Fri, 25 Dec"], state: "confirmed" } },
    { key: "them-1", speaker: "them", time: "14:05:31", source_lang: "ta", target_lang: "en", source: "ஆமாம், ஒரு பீஸ் 485 ரூபாய், மொத்தம் ஐந்து லட்சத்து எண்பத்து இரண்டாயிரம்.", target: "Yes, ₹485 per piece, total 5,80,000.", numbers: { mismatch: [{ source: "5,82,000", target: "5,80,000", target_text: "5,80,000" }] }, readback: { values: ["₹485", "5,80,000", "5,82,000"], state: "not_confirmed" }, flagged: true },
  ];
  const summary = {
    decisions: [{ text: "Confirmed dispatch of 1,200 cotton units from Coimbatore to Chennai on Friday morning.", text_other: "வெள்ளிக்கிழமை காலை கோயம்புத்தூரிலிருந்து சென்னைக்கு 1,200 units அனுப்ப உறுதி செய்யப்பட்டது." }],
    numbers: [
      { label: "Units to dispatch", label_other: "அனுப்ப வேண்டிய units", value: "1,200 units", confirmed: true },
      { label: "Unit price", label_other: "ஒரு பீஸ் விலை", value: "₹485", confirmed: false },
      { label: "Total before GST", label_other: "GST-க்கு முன் மொத்தம்", value: "₹5,82,000", confirmed: false, check: false },
      { label: "Said on the call, not confirmed", label_other: "அழைப்பில் சொன்னது, உறுதி செய்யப்படவில்லை", value: "5,80,000", confirmed: false, from_readback: true },
    ],
    action_items: [{ text: "Send the revised GST proforma invoice before 17:00.", text_other: "17:00-க்கு முன்னாடி revised GST proforma invoice அனுப்பணும்.", owner: "host", due: "2026-12-24" }],
  };
  const calls = [
    { id: "2026-12-21_1405", started: "2026-12-21T14:05:00", minutes: 24.3, you_speak: "en", they_speak: "ta", turns: 38, flagged: 1, cost_inr: 41.2, has_summary: true },
    { id: "2026-12-20_2154", started: "2026-12-20T21:54:00", minutes: 2.1, you_speak: "en", they_speak: "ta", turns: 23, flagged: 0, cost_inr: 3.8, has_summary: false },
  ];
  const api = {
    get_state: async () => ({ settings, key_saved: true, key_masked: "sk_…a1b2", voices, glossary, month_cost: 45.0,
      default_voices: { en: "shubh_enhi_ads", ta: "vijay_ta_narration", hi: "shubh_enhi_ads" },
      in_call: false, last_call: {} }),
    get_live_state: async () => ({ settings, status: "translating", started_ms: Date.now() - 868000, intro_played: false, consent: "mozhi", cost: 6.4,
      warnings: [{ id: "speakers_on", text: "Your laptop speakers are on. The other person's voice may be heard in the room.", action: "mute_speakers", level: "warn" }],
      listening_to: [] }),
    save_settings: async (p) => Object.assign(settings, p),
    save_glossary: async (items) => items,
    list_calls: async () => calls,
    get_call: async (id) => ({ id, started: "2026-12-21T14:05:00", minutes: 24.3, you_speak: "en", they_speak: "ta", cost_inr: 41.2, turns,
      summary: /nosum/.test(location.search) ? null : summary, summarizing: /working/.test(location.search) }),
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
      window.mozhiEvent({ type: "caption", id: "you-1", side: "you", turn: 1, source_lang: "en", target_lang: "ta", time: now, state: "done",
        source: "Can we confirm the Coimbatore shipment for Friday?", target: "வெள்ளிக்கிழமை கோயம்புத்தூர் அனுப்புதலை உறுதி செய்யலாமா?", note: "" });
      window.mozhiEvent({ type: "readback", id: "you-1", side: "you", turn: 1, values: ["Fri, 25 Dec"], state: "confirmed", created: 1 });
      window.mozhiEvent({ type: "caption", id: "them-1", side: "them", turn: 1, source_lang: "ta", target_lang: "en", time: "14:22", state: "done", flagged: true,
        source: "ஆமாம், நாளை காலை பத்து மணிக்கு 1,200 பெட்டிகள் அனுப்புவோம். மொத்தம் 5,82,000.", target: "Yes, we will ship 1,200 boxes tomorrow at 10:00 AM. Total 5,80,000.",
        mismatch: [{ source: "5,82,000", target: "5,80,000", target_text: "5,80,000" }], note: "" });
      window.mozhiEvent({ type: "readback", id: "them-1", side: "them", turn: 1, values: ["1,200 boxes", "Tue, 22 Dec", "5,80,000", "5,82,000"], state: "pending", can_repeat: true, created: 2,
        mismatch: [{ source: "5,82,000", target: "5,80,000" }] });
      window.mozhiEvent({ type: "caption", id: "you-2", side: "you", turn: 2, source_lang: "en", target_lang: "ta", time: "14:23", state: "translating",
        source: "Great, please send the invoice today.", target: "", note: "" });
      if (/cap/.test(location.search)) window.mozhiEvent({ type: "warning", id: "cost_cap", text: "You've reached your ₹50 per-call limit. Mozhi has stopped translating: you're both hearing each other untranslated.", action: "lift_cap", level: "block" });
    }, 300);
  }
})();
