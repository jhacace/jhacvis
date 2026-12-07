---
name: Jhacvis
description: A calm Stark-hologram HUD for one person's day, with departures-board row discipline and a split-flap flip.
colors:
  void-navy: "#02070d"
  plate-glass: "rgba(5, 17, 30, 0.80)"
  plate-glass-raised: "rgba(9, 27, 44, 0.88)"
  hairline: "rgba(120, 215, 255, 0.30)"
  hairline-bright: "rgba(150, 232, 255, 0.80)"
  hairline-faint: "rgba(120, 215, 255, 0.15)"
  jarvis-cyan: "#4fd8ff"
  ice-cyan: "#bff2ff"
  cyan-deep: "#2aa6e0"
  hologram-white: "#e3f3fa"
  mist-blue: "#8fb3c9"
  reactor-gold: "#ffb81c"
  ok-green: "#34d399"
  critical-red: "#ff5a4e"
typography:
  display:
    fontFamily: "Barlow Condensed, Arial Narrow, system-ui, sans-serif"
    fontSize: "clamp(30px, 4.4vw, 56px)"
    fontWeight: 700
    letterSpacing: "0.06em"
  headline:
    fontFamily: "Barlow Condensed, Arial Narrow, system-ui, sans-serif"
    fontSize: "22px"
    fontWeight: 600
    letterSpacing: "0.06em"
  title:
    fontFamily: "Barlow Condensed, Arial Narrow, system-ui, sans-serif"
    fontSize: "17px"
    fontWeight: 700
    letterSpacing: "0.22em"
  body:
    fontFamily: "Barlow, -apple-system, BlinkMacSystemFont, SF Pro Text, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "0.005em"
  small-body:
    fontFamily: "Barlow, -apple-system, BlinkMacSystemFont, SF Pro Text, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Barlow Condensed, Arial Narrow, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    letterSpacing: "0.14em"
  instrument:
    fontFamily: "Barlow Condensed, Arial Narrow, system-ui, sans-serif"
    fontSize: "26px"
    fontWeight: 600
    letterSpacing: "0.04em"
rounded:
  tail: "3px"
  control: "6px"
  field: "8px"
  plate: "10px"
  round: "50%"
spacing:
  gap-tight: "6px"
  gap: "10px"
  gap-plate: "16px"
  gap-desktop: "18px"
  pad-plate: "16px"
components:
  plate:
    backgroundColor: "{colors.plate-glass}"
    textColor: "{colors.hologram-white}"
    rounded: "{rounded.plate}"
    padding: "{spacing.pad-plate}"
  button-control:
    backgroundColor: "rgba(79, 216, 255, 0.06)"
    textColor: "{colors.ice-cyan}"
    typography: "{typography.label}"
    rounded: "{rounded.control}"
    padding: "8px 12px"
  button-control-active:
    backgroundColor: "rgba(79, 216, 255, 0.20)"
    textColor: "#ffffff"
  button-talk:
    backgroundColor: "rgba(79, 216, 255, 0.14)"
    textColor: "#ffffff"
    rounded: "{rounded.field}"
  button-stop:
    backgroundColor: "rgba(255, 90, 78, 0.14)"
    textColor: "#ffd9d5"
    rounded: "{rounded.control}"
  message-assistant:
    backgroundColor: "rgba(8, 26, 43, 0.88)"
    textColor: "{colors.hologram-white}"
    rounded: "{rounded.plate}"
  message-user:
    backgroundColor: "rgba(255, 184, 28, 0.10)"
    textColor: "#fff3d6"
    rounded: "{rounded.plate}"
  alert-attention:
    backgroundColor: "rgba(255, 184, 28, 0.06)"
    textColor: "{colors.hologram-white}"
    rounded: "{rounded.plate}"
  alert-critical:
    backgroundColor: "rgba(255, 90, 78, 0.08)"
    textColor: "#ffd9d5"
    rounded: "{rounded.plate}"
  field-input:
    backgroundColor: "rgba(4, 14, 25, 0.7)"
    textColor: "{colors.hologram-white}"
    rounded: "{rounded.field}"
  instrument-tile:
    backgroundColor: "rgba(79, 216, 255, 0.05)"
    textColor: "{colors.ice-cyan}"
    typography: "{typography.instrument}"
    rounded: "{rounded.control}"
---

# Design System: Jhacvis

## Overview

**Creative North Star: "The Stark Hologram"**

Jhacvis is JARVIS made real for one person's day: a calm holographic HUD on a deep navy-black ground that shows what needs Sir Ace first. Translucent plates carry 1px ice-cyan hairlines and small HUD corner brackets. Cyan is the assistant and plain information. Gold means "look at this". Red means critical, and it also marks Stop. Condensed uppercase type handles labels, headers and numerals, so the screen reads like instruments, not like a web page. Barlow carries every sentence meant for reading.

The system borrows a departures board's discipline: strict rows, tabular numerals, and one authored motion, a split-flap flip on values that change. It is dense but breathable, and quiet by default. Color and motion carry meaning (state, urgency), never decoration. One codebase serves three postures (desk and iPad landscape, iPad portrait, iPhone) from one stylesheet.

**Key Characteristics:**
- Dark navy ground with a faint 26px cyan grid and soft radial washes behind the plates.
- Plates are hairline-bordered glass with corner brackets and an offset soft shadow, not a glow.
- Cyan = Jarvis and info, gold = needs attention, green = ok, red = critical and Stop.
- Barlow Condensed uppercase for labels, headers and numerals; Barlow for reading text.
- Controls are outlined and fill only when active.
- One motion: the 280 ms split-flap flip, instant under reduced motion.

## Colors

A near-black navy ground, a single cool cyan family for the assistant, and one warm gold that exists only to pull the eye.

### Primary
- **Jarvis Cyan** (see `jarvis-cyan`): the assistant's color. Bracket strokes, the Talk control border, active tab outlines, the caret, focus-adjacent accents, info alert icons, the orb ring.
- **Ice Cyan** (`ice-cyan`): panel headers, control text, clock and counter numerals, focus ring. Readable cyan for type.

### Secondary
- **Reactor Gold** (`reactor-gold`): "needs you". Needs-you list, attention alerts (border, tint, icon), the muted-bell state, the `alerts` state word, and the user's own chat bubbles.

### Tertiary
- **Critical Red** (`critical-red`): critical alerts, the Emergency stop, emergency plate brackets and border. Never decorative.
- **Ok Green** (`ok-green`): healthy status and live voice (`#talk.live`).

### Neutral
- **Void Navy** (`void-navy`): page ground.
- **Plate Glass** / **Plate Glass Raised** (`plate-glass`, `plate-glass-raised`): translucent plate fills.
- **Hairlines** (`hairline`, `hairline-bright`, `hairline-faint`): plate edge, hover/active edge, and inner dividers.
- **Hologram White** (`hologram-white`): body text. **Mist Blue** (`mist-blue`): secondary text and timestamps.

### Named Rules
**The Gold Means Look Rule.** Gold marks only what needs Sir Ace; if everything is gold, nothing is. Reserve it for needs-you, attention alerts and the muted state.
**The Red Is Critical Rule.** Red is for critical alerts and Stop. It never decorates, and attention that is not critical stays gold.
**The Cyan Is Jarvis Rule.** Cyan is the assistant's voice and neutral information; it is never a warning.

## Typography

**Display / Label / Numeral Font:** Barlow Condensed (500/600/700, with Arial Narrow fallback), self-hosted woff2.
**Body Font:** Barlow (400/500/600, with the Apple system stack as fallback), self-hosted woff2.

**Character:** Condensed caps give a stenciled, instrument-panel voice; Barlow keeps sentences calm and legible. Numerals are tabular so counters and clocks do not jitter.

### Hierarchy
- **Display** (700, clamp(30px, 4.4vw, 56px), 0.06em tracking): the wordmark title block on the orb pane.
- **Headline** (600, 22px, 0.06em): clock and date numerals (`#d2`).
- **Title** (700, 17px, 0.22em, uppercase): the orb state word and logo; the logo wordmark runs 20px with 0.34em tracking.
- **Body** (400, 15px, 1.5): chat messages and the input field (16px on coarse pointers to avoid iOS zoom).
- **Label** (600, 12px, 0.14em, uppercase): panel headers (13px, 0.16em, Ice Cyan), tabs, chips, buttons, tags, dock labels.
- **Instrument** (600, 26px, 0.04em): counters in overview tiles; favorites titles run 16px.

### Named Rules
**The Twelve Pixel Floor Rule.** Functional labels are 12px or larger on every layout. Condensed type runs small, so never go under it. (See drift note: a few 11px labels ship.)
**The One Voice Rule.** Anything that is a label, header or number is condensed caps; anything a person reads as a sentence is Barlow. Never mix the roles.

## Layout

One `webui.html`, three postures chosen by a class set from screen size and pointer type: `tab` (width 700 or more and height 520 or more, covering desktop and iPad landscape), `pt` (portrait), `mob` (narrower than 700 or shorter than 520, the iPhone).

- **Desktop / iPad landscape (`tab`, 1100px and up):** a three-column command center on the grid `minmax(340px,.72fr) minmax(0,1.15fr) minmax(320px,.62fr)`, 18px gaps and 16px 22px padding. Rows: top bar, content, then the bottom row. The orb pane sits on the left, the selected tab fills the large page area, and the dock tab bar sits bottom right. The default Chat page is a dashboard: orb, conversation, then Today, Alerts and system info in the third column. Every panel stays reachable by dock tab.
- **iPad portrait (below 1100px, not `mob`):** the same stylesheet collapses to a scrolling page with two columns where space allows; every panel visible, no hiding behind tabs. Touch targets rise to 44px.
- **iPhone (`mob`, below 700px):** a single column in the order top bar, orb and state, alerts and Today, chat, overview, memory, activity, then the bottom bar. The orb stage is 300px, the log `min(46vh, 380px)`. The top bar compresses its logo tracking and status word at 430px and 350px; Stop always stays in the top bar.
- **Rhythm:** gaps of 6, 10 and 16px (18px on large desktop); plate padding about 16px. Fixed grid: a 26px cyan grid at 4% opacity sits behind everything, under radial washes.
- **Touch:** on coarse pointers buttons are at least 44px tall; the input is 16px.

## Elevation & Depth

Hybrid, mostly tonal: depth comes from translucent glass stacked on the grid plus one offset soft shadow, `0 18px 38px -20px rgba(0,0,0,.85)`, with a 1px inner top highlight (`inset 0 1px 0 rgba(190,242,255,.06)`) and a faint `backdrop-filter: blur(10px)`. There are no glow halos on plates. Active controls change fill and border, not shadow.

### Shadow Vocabulary
- **Plate** (`box-shadow: 0 18px 38px -20px rgba(0,0,0,.85), inset 0 1px 0 rgba(190,242,255,.06)`): every panel, top bar and bottom bar.
- **Talk** (`box-shadow: 0 12px 26px -14px rgba(79,216,255,.6)`): the primary Talk control only.

### Named Rules
**The Offset Not Glow Rule.** Plates sit above the grid by an offset shadow, never by a glowing aura. Light comes from hairlines and brackets.

## Shapes

Small, engineered radii with hard HUD brackets. Controls are 6px, fields and Talk are 8px, plates and chat bubbles are 10px, and a bubble's tail corner drops to 3px. Round (50%) is only for circular media controls and the orb. Every plate, the top bar and the bottom bar carry corner brackets: eight 2px strokes, 12px long (10px on the bars), inset at -1px in Jarvis Cyan, turning red on an emergency plate. Pills (99px) survive only on the Spotify chips and slider.

## Components

### Plates
Translucent hologram panels. Hairline border `hairline`, 10px radius, `plate-glass` fill, corner brackets via a pseudo-element, a header row (`.ph`) with a 15px stroke icon, condensed caps title in Ice Cyan, and an optional right-aligned small Barlow note or flip counter. A faint cyan gradient washes the top 28%.

### Buttons and controls
- **Shape:** 6px radius, 1px hairline border, condensed caps at 12.5px with 0.12em tracking.
- **Default:** a 6% cyan tint and Ice Cyan text; filled only when active (20% cyan tint, solid Jarvis Cyan border, white text).
- **Hover:** tint rises to 14% and the border to the bright hairline.
- **Talk (primary):** 8px radius, 14% cyan tint, Jarvis Cyan border, 15px / 0.2em / 700 caps, the single offset-cyan shadow; turns green while live.
- **Stop (critical):** 6px radius, 14% red tint, solid red border, pale-red text, 700 weight, flat (no gradient or shadow); 26% tint on hover. Always in reach: top bar and bottom bar.
- **Focus:** a 2px Ice Cyan outline with 2 to 3px offset on every focusable control.

### Chat messages
Assistant on a `plate-glass-raised`-like plate with a hairline border and a 3px bottom-left tail; the user in a gold-tinted bubble (10% gold, 42% gold border, pale-gold text) with a 3px bottom-right tail. Timestamps are condensed caps.

### Alerts and needs
Attention alerts: gold border (40%), 6% gold tint, gold icon; critical: red border (50%), 8% red tint, red icon, pale-red title; info: hairline border, no fill, cyan icon. Needs-you items read gold.

### Navigation and dock
Tabs and the dock are condensed caps buttons; the active tab gets a 16% to 20% cyan tint with a Jarvis Cyan inset outline. The dock is a hairline plate with 7px-radius buttons.

### Instrument tiles
6px-radius tiles with a 5% cyan tint, a condensed 12px caps caption and a 26px Ice Cyan numeral with tabular figures.

### Split-flap flip (signature)
A state word, clock minute or counter that changes rotates in on X from -88 degrees to 0 over 280 ms with `cubic-bezier(0.16, 1, 0.3, 1)` and an opacity ramp (20% to 100%), `perspective(400px)`, centered origin. Applied by a MutationObserver on the orb state word (`#corest`), the status word (`#sysst`), the clock minute (`#d2`, not every second), the sub-state (`#tsub`) and counters for exchanges, ops, trips, alerts and needs (`#exc #opc #tripc #alc #ndc`). It fires once per value change, never on idle. Under `prefers-reduced-motion` it is instant, and all other animation is disabled too.

## Do's and Don'ts

### Do:
- **Do** keep every plate as hairline glass with corner brackets and an offset soft shadow.
- **Do** use gold only for what needs Sir Ace, red only for critical and Stop, cyan for the assistant and information.
- **Do** set labels, headers and numerals in Barlow Condensed uppercase and sentences in Barlow, with tabular numerals on anything that counts.
- **Do** keep Stop and approvals one tap away on every layout, and 44px tall on coarse pointers.
- **Do** make any new changing value flip with the existing `flap` animation, and keep it instant under reduced motion.
- **Do** keep new labels at 12px or larger.

### Don't:
- **Don't** wrap plates in glow halos or heavy neon; depth is an offset shadow plus hairlines.
- **Don't** introduce new motion beyond the flip; no looping or decorative animation.
- **Don't** use red for anything non-critical or gold for decoration.
- **Don't** fill controls at rest; they are outlined and fill only when active.
- **Don't** hide a panel behind a tab on iPad portrait or iPhone; stack it.
