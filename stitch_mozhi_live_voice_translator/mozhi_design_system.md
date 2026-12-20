---
version: alpha
name: Mozhi
description: Minimal two-colour desktop UI for Mozhi, a live call translator for English, Hindi and Tamil. Old palm-leaf manuscript browns on parchment, modern type, quiet Indian patterns (kolam dots, olai strips).
colors:
  ink: "#4A2E1A"
  parchment: "#F4EADB"
  ink-80: "#6B4A33"
  ink-60: "#8C6D55"
  ink-30: "#C9B49C"
  ink-10: "#E8DAC5"
  parchment-deep: "#EADCC6"
  light:
    background: "#F4EADB"
    surface: "#FBF5EC"
    text: "#4A2E1A"
    text-muted: "#8C6D55"
    border: "#C9B49C"
    accent: "#4A2E1A"
    on-accent: "#F4EADB"
  dark:
    background: "#2A1A0F"
    surface: "#3A2516"
    text: "#F4EADB"
    text-muted: "#C9B49C"
    border: "#6B4A33"
    accent: "#F4EADB"
    on-accent: "#2A1A0F"
typography:
  display:
    fontFamily: Anek Latin
    fontSize: 40px
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: -0.01em
  headline:
    fontFamily: Anek Latin
    fontSize: 24px
    fontWeight: 600
    lineHeight: 1.25
  title:
    fontFamily: Inter
    fontSize: 16px
    fontWeight: 600
    lineHeight: 1.4
  body:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.55
  label:
    fontFamily: Inter
    fontSize: 12px
    fontWeight: 500
    lineHeight: 1.3
    letterSpacing: 0.04em
  caption-tamil:
    fontFamily: Anek Tamil
    fontSize: 18px
    fontWeight: 500
    lineHeight: 1.6
  caption-hindi:
    fontFamily: Anek Devanagari
    fontSize: 18px
    fontWeight: 500
    lineHeight: 1.6
  caption-english:
    fontFamily: Inter
    fontSize: 17px
    fontWeight: 400
    lineHeight: 1.6
  number:
    fontFamily: JetBrains Mono
    fontSize: 16px
    fontWeight: 600
    lineHeight: 1.4
rounded:
  sm: 6px
  md: 12px
  lg: 20px
  pill: 999px
spacing:
  base: 8px
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 40px
motion:
  state-change:
    duration: 150ms
    delay: 0ms
    timingFunction: ease-out
  caption-in:
    duration: 220ms
    delay: 0ms
    timingFunction: ease-out
  kolam-loader:
    duration: 1600ms
    delay: 0ms
    timingFunction: ease-in-out
components:
  button-primary:
    backgroundColor: "{colors.light.accent}"
    textColor: "{colors.light.on-accent}"
    typography: "{typography.title}"
    rounded: "{rounded.pill}"
    padding: 12px 24px
  button-secondary:
    backgroundColor: transparent
    textColor: "{colors.ink}"
    borderColor: "{colors.ink-30}"
    typography: "{typography.title}"
    rounded: "{rounded.pill}"
    padding: 12px 24px
  card:
    backgroundColor: "{colors.light.surface}"
    borderColor: "{colors.ink-30}"
    rounded: "{rounded.md}"
    padding: 16px
  olai-caption-strip:
    backgroundColor: "{colors.parchment-deep}"
    borderColor: "{colors.ink-30}"
    rounded: "{rounded.lg}"
    padding: 16px 24px
  status-pill:
    backgroundColor: "{colors.ink-10}"
    textColor: "{colors.ink}"
    typography: "{typography.label}"
    rounded: "{rounded.pill}"
    padding: 4px 12px
  number-chip:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.parchment}"
    typography: "{typography.number}"
    rounded: "{rounded.sm}"
    padding: 2px 8px
---

# Design System: Mozhi

## Overview

Mozhi (மொழி, "language" in Tamil) is a desktop app that sits beside a Google Meet, Zoom or Teams call and translates speech between English, Hindi and Tamil. The person using it is in the middle of a work call, so the UI has to be calm, readable at a glance and never in the way.

The look is taken from **old palm-leaf manuscripts (olai chuvadi)**: dark brown ink on warm, aged leaf. It uses only **two colours**, ink brown and parchment, plus lighter tints of the same brown. There are no other hues anywhere in the product.

Mood words: quiet, warm, crafted, trustworthy, modern. Think "a well-made notebook", not "a temple" or "a festival". Indian roots should be felt in the details (patterns, script, proportions), never as decoration that competes with the captions.

Density: low. Big captions, lots of breathing room, one main action per screen.

## Colors

The whole palette is two colours and their tints.

- **Ink (#4A2E1A):** the brown of manuscript ink. Used for text, icons, primary buttons, active states and borders on focus.
- **Parchment (#F4EADB):** the colour of aged palm leaf and paper. The main background.
- **Ink tints** (ink-80 #6B4A33, ink-60 #8C6D55, ink-30 #C9B49C, ink-10 #E8DAC5) are for muted text, borders, dividers, hover states and the subtle kolam pattern.
- **Parchment deep (#EADCC6)** and **surface (#FBF5EC)** separate cards and caption strips from the background.

Dark mode simply flips the pair: deep brown background (#2A1A0F) with parchment text. Still only two colours.

Status is never shown with red or green. It's shown with fill vs. outline, icons and words. For example, "Translating…" is a filled ink pill and "Paused" is an outlined pill.

Contrast: ink on parchment is well above 4.5:1. Muted text must use ink-60 or darker, never ink-30.

## Typography

Modern fonts, with an Indian type family for the Indian scripts.

- **Anek** (Anek Latin, Anek Tamil, Anek Devanagari) is a modern Indian type family designed to look consistent across Latin, Tamil and Devanagari. It's used for the logo, headings and all Tamil and Hindi captions, so the three languages look like one family.
- **Inter** is used for UI text, buttons, labels and English captions.
- **JetBrains Mono** is used only for numbers that matter (quantities, prices, dates) inside captions and summaries, so they stand out and are easy to check.

Rules:
- Captions are the biggest text on the call screen (17–18px). Everything else is smaller.
- Tamil and Hindi need a taller line height (1.6) so marks above and below letters don't collide.
- The logo is the word "Mozhi" in Anek Latin semibold with "மொழி" set smaller beside or under it.
- Labels are in sentence case. Avoid all caps, except for very short tags like "LIVE".

## Layout

- The main window is designed at **1280 × 800**. There's also a **compact mode at 380 × 640** that floats beside the call window.
- 8px base grid. Page padding is 24px in compact mode and 40px in the full window.
- Use one column in compact mode. In the full window, use a left rail (240px) for navigation and a main area for content.
- Keep one primary action per screen, placed bottom-right in the full window and full-width at the bottom in compact mode.
- Plenty of empty space. If a screen feels busy, remove something rather than shrinking it.

## Elevation & Depth

Flat, like paper. No heavy shadows and no gradients.

- Cards use a 1px ink-30 border on the surface colour.
- The floating compact window may use one soft shadow (0 8px 24px with ink at 12% opacity) so it separates from the call app behind it.
- Use a subtle paper grain texture (2–3% opacity noise) on the background only. Never put it on cards or captions.

## Shapes

- Medium corners (12px) on cards, large (20px) on caption strips, and pill shapes on buttons and status tags.
- **Olai strip:** the signature shape. A long horizontal card with rounded ends and two small hollow circles near the left edge, like the string holes on a palm-leaf manuscript. It's used for each caption line and for summary items.
- Icons are a simple 1.5px outline style (Lucide or Phosphor), drawn in ink.

## Indian patterns

Use these sparingly, as texture. They should never be decoration that competes with content.

- **Kolam dot grid:** a faint grid of dots (ink-30, about 8% opacity) in empty areas such as the onboarding background or empty states. On the onboarding screen, one continuous kolam line may loop around the dots.
- **Kolam loader:** while a translation is being prepared, a single line traces a small kolam loop around 3×3 dots, then fades. This replaces a spinner.
- **Olai binding holes:** the two small circles on caption strips and summary cards
- **Thin border rule:** a hairline double rule (two 1px lines, 3px apart) as a section divider, inspired by manuscript margins

Avoid: temple motifs, gods, paisley overload, mandalas, saffron/green/flag colours, festive rangoli colours.

## Motion & Micro-interaction

- New captions slide up 8px and fade in (220ms ease-out). Old captions move up and fade to ink-60.
- The "Translating…" pill pulses gently (opacity 70% → 100%) while waiting.
- The kolam loader takes 1.6s per loop.
- Button hover: the background darkens slightly. Press: scale to 98%.
- Don't use bouncy or playful motion. The user is on a work call.

## Voice & Content Strategy

- Plain, short, friendly English. Talk like a helpful colleague, not a robot.
- Examples: "You're live. Speak normally and pause after each sentence." / "Did they say 1,200 units?" / "Translation paused."
- Language names are shown in their own script next to English: Tamil (தமிழ்), Hindi (हिन्दी), English.
- Use no jargon in the UI. Say "microphone" and "speaker", not "audio device" or "VB-Cable" (except inside the setup guide).

## Components

- **Primary button:** ink pill with parchment text. Example: "Start translating".
- **Secondary button:** outlined pill with ink text.
- **Language pair picker:** two large cards side by side, "You speak" and "They speak", each showing the language name in its own script in Anek. A swap icon sits between them.
- **Olai caption strip:** one per spoken turn. The original text sits on top in ink-60 at a smaller size, and the translation underneath in ink at 18px. The speaker label ("You" / "Them") is a small pill on the left, next to the binding holes. Important numbers appear as ink number chips.
- **Number read-back card:** a highlighted olai strip with the number in a large mono font and two buttons, "Correct" and "Repeat".
- **Status pill:** shows Live, Translating…, Paused or Offline. Filled vs. outlined, not coloured.
- **Pause button:** a large round ink button with a pause icon, always visible on the call screen.
- **Glossary chips:** outlined pills that can be removed, with an "+ Add word" chip at the end.
- **Summary card:** an olai strip for each decision or action item, with owner and date. A toggle switches between English and Tamil/Hindi, and there's a "Copy for WhatsApp" button.
- **Setup step card:** a numbered card with an illustration slot, a short instruction and a "Test sound" button.

### Component Kit files

Styled HTML sticker sheets in `components/`, with `<!-- COMPONENT: name -->`
comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Chip** → `@components/chip.html` — `chip-action`, `chip-input`, `chip-with-icon`
- **Typography** → `@components/typography.html` — `typography-display`, `typography-body`, `typography-label`

## Screens to generate

1. **Welcome and setup** (full window): the logo, one line ("Speak your language. Be heard in theirs."), and a 4-step setup checklist: install audio cables, choose voices, set up your call app, test sound. Kolam dot background.
2. **Before the call** (full window): language pair picker, voice choice for each side, glossary chips for this call, and a short "Set Meet's microphone to Mozhi Mic" reminder with a thumbnail. Primary button: "Start translating".
3. **Live call** (compact 380 × 640): status pill and timer at the top, scrolling olai caption strips in the middle, number read-back card when needed, and a pause button plus "End" at the bottom.
4. **After the call** (full window): call length and language pair at the top, summary cards (decisions, numbers, action items) with an English / தமிழ் toggle, and "Copy for WhatsApp" and "Save transcript" buttons.
5. **Settings** (full window): voices, glossary, audio devices, a dark mode toggle, and privacy ("Transcripts are saved only on this laptop").

## Do's and Don'ts

**Do**
- Keep strictly to ink and parchment and their tints
- Make captions the hero of the call screen
- Show Tamil and Hindi in their own scripts with Anek fonts
- Use kolam and olai details quietly, as texture
- Leave lots of empty space

**Don't**
- Add any other colour, including for errors or success
- Use gradients, glassmorphism, neon or heavy shadows
- Use clip-art Indian motifs (temples, diyas, elephants, paisley-heavy borders)
- Put the paper texture behind text blocks
- Crowd the compact window. If something doesn't fit, it goes in the full window.
