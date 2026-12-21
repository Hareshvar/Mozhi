/* Shared helpers for both windows: the Python bridge, icons, text helpers. */
"use strict";

const ICONS = {
  pause: '<path d="M9 5v14M15 5v14"/>',
  play: '<path d="M8 5l11 7-11 7z"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17.5v.01"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  headphones: '<path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4" height="6" rx="1.5"/><rect x="17" y="14" width="4" height="6" rx="1.5"/>',
  speakerOff: '<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M17 9l4 6M21 9l-4 6"/>',
  volume: '<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M16.5 9a4 4 0 0 1 0 6"/>',
  wifiOff: '<path d="M3 3l18 18"/><path d="M5 12.5a10 10 0 0 1 4-2.4M12.5 9a10 10 0 0 1 6.5 3.5M8.5 16a5 5 0 0 1 7 0"/><path d="M12 19.5v.01"/>',
  sliders: '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/>',
  call: '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a1 1 0 0 1-1 1A16 16 0 0 1 4 5a1 1 0 0 1 1-1z"/>',
  swap: '<path d="M5 8h14l-3-3M19 16H5l3 3"/>',
  guide: '<path d="M5 4h10a4 4 0 0 1 4 4v12H9a4 4 0 0 1-4-4z"/><path d="M9 9h6M9 13h4"/>',
  lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  ear: '<path d="M7 9a5 5 0 0 1 10 0c0 3-3 4-3 7a3 3 0 0 1-5.5 1.5"/><path d="M10 9a2 2 0 0 1 4 0"/>',
  flag: '<path d="M6 21V4"/><path d="M6 4h11l-2.5 4L17 12H6"/>',
  history: '<path d="M4 12a8 8 0 1 0 2.4-5.7L4 8.5"/><path d="M4 4v4.5h4.5"/><path d="M12 8v4.5l3 2"/>',
  copy: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>',
  save: '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5"/><path d="M5 19h14"/>',
  trash: '<path d="M5 7h14M10 7V5h4v2M7 7l1 13h8l1-13"/>',
  refresh: '<path d="M19 12a7 7 0 1 1-2-4.9"/><path d="M19 4v4h-4"/>',
  speak: '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>',
  edit: '<path d="M5 19h4L19 9l-4-4L5 15z"/>',
  card: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18"/>',
};

function icon(name, cls = "") {
  return `<svg class="icon ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}

const KOLAM =
  '<svg class="kolam" viewBox="0 0 14 14" aria-hidden="true">' +
  [3, 7, 11].map((y) => [3, 7, 11].map((x) => `<circle cx="${x}" cy="${y}" r="0.8"/>`).join("")).join("") +
  '<path d="M7 1.5C9.5 1.5 9.5 5.5 7 5.5S4.5 1.5 7 1.5ZM7 8.5c2.5 0 2.5 4 0 4s-2.5-4 0-4Z"/></svg>';

const LANG_NAMES = { en: "English", ta: "Tamil (தமிழ்)", hi: "Hindi (हिन्दी)" };
const LANG_SHORT = { en: "English", ta: "தமிழ்", hi: "हिन्दी" };

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function langClass(code) {
  return code === "ta" ? "lang-ta" : code === "hi" ? "lang-hi" : "";
}

/* Numbers that matter (quantities, prices, times) become mono chips.
   A number the translation changed gets an outlined chip (`mismatch` from the number check).
   Lakh-sized numbers show the international form on hover (NUM-02). */
function withNumberChips(text, mismatch = []) {
  const flagged = new Set((mismatch || []).map((m) => m.target_text).filter(Boolean).join(" ").match(/\d[\d,.:]*\d|\d/g) || []);
  return esc(text).replace(/\d[\d,.:]*\d|\d/g, (n) => {
    const plain = Number(n.replace(/,/g, ""));
    const title = !n.includes(":") && plain >= 100000 ? ` title="${plain.toLocaleString("en-US")}"` : "";
    const warn = flagged.has(n) ? " warn" : "";
    return `<span class="numchip num${warn}"${title}>${n}</span>`;
  });
}

function rupees(v) {
  const n = Number(v || 0);
  return `₹${n < 10 ? n.toFixed(2) : n.toFixed(0)}`;
}

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

/* The Python bridge (pywebview). */
const Mozhi = {
  ready: new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) resolve();
    else window.addEventListener("pywebviewready", () => resolve());
  }),
  async call(name, ...args) {
    await this.ready;
    try {
      return await window.pywebview.api[name](...args);
    } catch (err) {
      console.error(name, err);
      return { ok: false, reason: String(err && err.message ? err.message : err) };
    }
  },
  handlers: [],
  on(fn) {
    this.handlers.push(fn);
  },
};

window.mozhiEvent = (event) => {
  for (const fn of Mozhi.handlers) {
    try {
      fn(event);
    } catch (err) {
      console.error(err);
    }
  }
};

function applyTheme(settings) {
  document.body.classList.toggle("dark", !!(settings && settings.dark_mode));
}
