# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users
One primary user, Ace, who runs Jhacvis on their own Mac and reaches it from their iPad and iPhone over Tailscale. Situations: at the Mac all day (a glanceable dashboard beside work), an iPad used as a standing or desk display with voice, an iPhone on the move, and in the car with Waze and Spotify where targets must be large and reading minimal. Their job is to stay on top of Slack, Jira, email and calendar, offload drafting and lookups to an assistant, and stay in control of anything that goes out.

## Product Purpose
Jhacvis is a personal chief-of-staff assistant: it reads Slack, Jira, Gmail and Calendar, briefs the user each morning, alerts them to new DMs and mentions (spoken in a Fish Audio voice), drafts replies, controls music (Spotify) and navigation (Waze), and remembers what it learns to save time and tokens. Success is the user acting faster with less checking, never being surprised by an outward action.

## Positioning
A private, local-first assistant that runs on the user's own Mac, remembers their preferences and shortcuts, and always asks before anything outward-facing. It is not a cloud dashboard others can use.

## Operating Context
A local web server on the Mac serves one interface to Mac, iPad and iPhone browsers. Background jobs (morning brief, urgent watch, meeting prep, day wrap-up, Slack alerts) run on a schedule and notify by Mac notification and voice. Permissions are tiered: reads auto-allow, drafts and outward actions ask, and an Emergency stop cancels everything.

## Capabilities and Constraints
Chat with scoped Slack and Jira tabs; today's brief, alerts, system overview and connected services; Go (navigation with Waze, Spotify, favorite places, trip insights, trips); Memory and Activity (permission audit) views; voice in and out; approval cards; mute for Slack alerts. One codebase serves three layouts (desktop/iPad landscape, iPad portrait, iPhone) from a single `webui.html`. Metric units only. The user is addressed as "Sir Ace".

## Brand Commitments
Name J.H.A.C.V.I.S / Jhacvis. The orb is the assistant's living presence and shows its state (listening, thinking, executing, needs you). Approval flow and Emergency stop must stay obvious and one tap away. Every panel (Today, Alerts, Overview, Services, Chat, Go, Memory, Activity) stays reachable. Fish Audio voice and the "Sir Ace" greeting are kept.

## Evidence on Hand
The current implementation in `webui.html` (dark HUD with neon-glass panels), screenshots the user shared, and the live data the app already shows. No testimonials, customers or benchmarks exist and none should be invented.

## Product Principles
1. Glanceable first: the most important thing right now (needs-you, newest alert, state) is readable in under two seconds on every device.
2. The user stays in control: approvals and Emergency stop are never hidden, never ambiguous.
3. One design, three postures: desk, standing display, pocket and car are designed deliberately, not shrunk or stretched.
4. Quiet by default, vivid when it matters: motion and color carry meaning (state, urgency), not decoration.
5. Everything reachable, nothing cramped.

## Accessibility & Inclusion
Large touch targets for car and phone use, visible keyboard focus, readable small text (11px minimum), reduced-motion respected, contrast of at least 4.5:1 for body text.
