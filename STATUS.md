# Jhacvis: status and next steps

Last updated: 2026-12-05. Open this folder in VS Code: `code ~/jarvis`.
Tests: `.venv/bin/python -m unittest discover -s tests -t . -v` (113 pass).

## Setup
- Python venv: `~/jarvis/.venv` (Python 3.14). Run things with `.venv/bin/python`.
- Brain: `claude-agent-sdk`, using your Claude Code login. **No API key needed.**
- Installed: claude-agent-sdk, mlx-whisper, httpx, numpy. ffmpeg comes from Homebrew.

## Layout
| File | Purpose |
|---|---|
| `jhacvis.py` | REPL. Flags: `--voice` (push-to-talk), `--hands-free` (wake word "Jhacvis"), `--resume`. Commands: `/memory`, `/prune [days]`, `/restore <name>`, `/audit`, `/forget-session`, `/quit`. |
| `policy.py` | Tiered permission policy shared by REPL and unattended jobs: READ, INTERNAL, DRAFT, OUTWARD, UNKNOWN (fails closed). Audit log: `logs/audit.jsonl`. |
| `memory_tools.py` | `remember` / `recall` / `forget` as in-process tools, confined to `memory/`. Updating a name replaces the entry. Pruning (`stale`/`archive`/`restore`/`reconcile`) is user-driven only, not a tool. |
| `agents.py` | Subagents: `inbox-triage`, `researcher`, `scheduler`, `drafter`. |
| `voice.py` | Mic capture, STT (Groq or local Whisper), TTS (`say`), plus hands-free: `Endpointer`, `listen_utterance`, `strip_wake`, queued speech. |
| `proactive.py` | Unattended read-only jobs: `brief`, `watch`, `prep`, `wrap`. `--speak` reads aloud. |
| `launchd/*.plist`, `install_schedule.sh` | Schedules (see below). Plists use `__JHACVIS_HOME__` / `__HOME__` placeholders; the installer fills them in. **Installed** (all four loaded in launchd; `.err` logs empty as of 2026-12-05). |
| `mac_tools.py` | Mac presence tools (`mcp__mac__*`): `get_frontmost_app`, `get_browser_tab` (free); `see_screen`, `do_open_url`, `do_open_app`, `do_type`, `do_key` (always ask). Not registered in unattended jobs. |
| `menubar.py` | Menu-bar app: global hotkey, Ask box, native approval dialogs (default Deny), background-jobs switch. Run: `.venv/bin/python menubar.py`. |
| `webui.py`, `webui.html` | Local web command center (`.venv/bin/python webui.py`, opens your browser). Three-reference HUD design: system overview + health ring (real Mac CPU/memory/disk/battery/uptime), Services (from the audit log), Today (latest briefs), Alerts (disk/battery/CPU, stale memory, 'unavailable' lines from the brief), animated orb that reflects real state (idle/listening/thinking/executing/needs you), Command console with formatted replies, Current operations (live tool calls), Needs you (pending approvals), Quick actions, Emergency stop, Talk to Jhacvis (push-to-talk on the Mac mic), Speak responses toggle, Memory and Activity tabs. Approvals: modal plus panel; OUTWARD never gets Always; no answer in 5 min = Deny. Binds to 127.0.0.1 only, per-launch token cookie, Host and Origin checks on every request. Port via `JHACVIS_PORT` (default 8765). |
| `tests/test_core.py` | Policy, unattended gate, memory, endpointer, wake word, quiet hours, Mac tools, menubar gate. |

## Schedules (installed)
| Job | When | What |
|---|---|---|
| `brief` | weekdays 07:30, weekends 09:00 | Morning brief, saved to `briefs/` |
| `watch` | hourly, skipped 22:00-07:00 | Urgent items, notifies only on new ones |
| `prep` | every 30 min, weekdays, skipped in quiet hours | Prep note for meetings starting in 10-40 min |
| `wrap` | weekdays 17:30 | End-of-day wrap-up, saved to `briefs/` |

Each run that reaches the agent is a full session, so cost scales with frequency. Quiet-hour and weekend runs exit before calling the agent.

## Done
- **Web UI (looked at in a real browser 2026-12-05):** chat, formatted replies, live tool calls, services and system stats verified. Not yet exercised by hand: the Talk button (push-to-talk), Emergency stop mid-task, the approval modal for a real outward action, the Memory/Activity tabs. Emergency stop cancels the task and the next message starts a fresh conversation (context is lost). The waveform is a state indicator, not a live audio level. Voice input goes through Groq if `GROQ_API_KEY` is set (audio leaves the Mac); set `JHACVIS_STT=local` to keep it on-device. Not built: chat history across restarts, starting the server at login.
- **Memory pruning (unit-tested):** age = file mtime; `recall` hits refresh it. `/prune [days]` (default 90) repairs index drift, lists stale memories and archives them to `memory/archive/` only after a `y`. `/restore <name>` undoes it. Nothing is deleted or auto-archived, and the agent has no prune tool. Not yet tried in a live REPL.
- **Brain (tested live):** REPL answers over your Claude login, loads connectors, memory index, subagents, and resumes sessions.
- **Policy (unit-tested):** classified ~30 real tool names. Outward-facing actions ask by typing only, never by voice. Unattended runs allow reads and `recall` only; they cannot `remember`, so untrusted email or Slack text can't write to memory.
- **Hands-free (unit-tested logic only):** endpointing, wake word (must open the sentence, optional "hey/ok"), 45 s wake-free follow-up window. The mic is deliberately deaf while Jhacvis speaks, so there is no true barge-in. Say "stop" between replies to hush.
- **Voice push-to-talk:** TTS to Whisper round trip works; mic opens.
- **Hands-free (tried live 2026-12-05):** it heard "what time is it?" and answered. Fixes it needed:
  - **Wrong mic:** the default input was a quiet device. `JHACVIS_MIC=":2"` (MacBook Pro Microphone) is set in `~/.zshenv`. Device numbers shift when headsets change; list them with `ffmpeg -f avfoundation -list_devices true -i ""`. Launchd jobs don't read `~/.zshenv` (they don't use the mic).
  - **Detector too deaf:** quiet speech never reached the old fixed 350 threshold. Now an utterance starts above `JHACVIS_MIN_RMS` (default 120) and keeps going while above 1.6x the room-noise floor.
  - **Wake word:** fuzzy match plus aliases (see Pending). Not verified: whether Whisper keeps "Jhacvis" in the transcript, and whether the spoken reply was audible. A long pause between the wake word and the command still splits them; the 45 s follow-up window covers that.
- **Fish Audio voice (unit-tested with mocks; no live call yet):** opt-in. Set `FISH_API_KEY` and `JHACVIS_FISH_VOICE` (a voice id from your Fish library) in `~/.zshenv`; optional `JHACVIS_FISH_SPEED`. **Free only:** the model is `s3-pro-free` ($0, fair-use limits, no data-retention guarantees); any non-`-free` `JHACVIS_FISH_MODEL` is ignored unless `JHACVIS_FISH_ALLOW_PAID=1`. **Everything Jhacvis says is sent to Fish Audio**, including brief/watch text with mail and calendar details when `--speak` is used. `JHACVIS_TTS=local` forces `say`. Any Fish error (bad key, 402 out of credit, network) falls back to `say`. Adds a second or so of latency per reply.
- **Voice (fallback):** default is macOS `Daniel` (British male, closest built-in to the film character) at 175 wpm. Override with `JHACVIS_VOICE` / `JHACVIS_RATE`; `say -v '?'` lists voices. No true voice cloning.
- **Groq STT:** used when `GROQ_API_KEY` is set, falls back to local on any error. Fallback tested; a real call is not.
- **Proactive:** `brief` and `watch` ran on real accounts earlier. `prep` and `wrap` are new and have not run against live accounts.

## Pending

### Needs your action
1. **Google Calendar** not authorized, so brief/watch/prep can't see your schedule. Fix in claude.ai connector settings.
2. **Gmail** returns an insufficient-scope error. Re-authorize with the right scopes.
3. **Atlassian** is on the deprecated V1 endpoint. Official connector: remove and re-add from the directory. Custom: recreate at `https://mcp.atlassian.com/v2/mcp`. Admin-managed: ask them to switch.
4. **Groq key (optional):** `export GROQ_API_KEY=...` in `~/.zshenv`. Never paste it into chat or commit it. Use `JHACVIS_STT=local` for always-listening so every utterance doesn't hit the free tier or leave your machine.
5. **Schedules:** installed (undo: `./install_schedule.sh uninstall`). `brief` and `wrap` have produced real output; `prep` has only hit quiet hours; `watch` has not been checked by hand. Without Calendar/Gmail auth (items 1-2) their output is thin.
6. **Permissions** (see Layer 4), then try `.venv/bin/python menubar.py` and press Ctrl+Option+Space, and `.venv/bin/python jhacvis.py --hands-free`.

### Needs your input on a real mic
- Tune the loudness threshold in `Endpointer` (`max(floor*3, 350)`) and check that Whisper hears "Jhacvis" reliably. Mishearings are now tolerated (fuzzy match, split words like "jack vis", alias "jarvis", Whisper spelling hint); real-mic accuracy is untested. Tune with `JHACVIS_WAKE_FUZZ` (default 0.78, higher = stricter) and `JHACVIS_WAKE_ALIASES` (comma list).

### Layer 4: Mac presence (built; GUI and hotkey untested by hand)
- Tested live: `Brain` answers; `get_frontmost_app` ran without a prompt; `do_open_url` raised one approval and was denied, nothing opened. Unit-tested: tiers, AppleScript quoting, key parsing, http(s)-only URLs, approval gate (Always never applies to outward actions).
- Not tested by a human: the menu-bar icon and menu, the hotkey, spoken replies from the hotkey path, the native dialog appearance, `see_screen`, `do_type`, `do_key`.
- Permissions (System Settings > Privacy & Security, for the app that launches it: Terminal/VS Code/iTerm): **Microphone**, **Accessibility + Input Monitoring** (hotkey, typing), **Screen Recording** (`see_screen`), **Notifications**. Without Accessibility the hotkey is off but the menu and Ask box still work.
- Hotkey default Ctrl+Option+Space; override with `JHACVIS_HOTKEY='<cmd>+<shift>+j'`. Press again to cancel.
- Not built: mouse clicks (no safe built-in), launching the menu-bar app at login, a Chrome-DOM-level browser tool (Claude in Chrome lives only in Claude Code sessions, not in Jhacvis's SDK connectors).

### Remote access from iPhone/iPad (private, over Tailscale; set up on this Mac 2026-12-05, free Personal plan only)
- **Vercel (`jhacvis.vercel.app`) is only a signed-in launcher, never your data:** `public/index.html` is a hand-written sign-in page (3 steps: Tailscale + Google, paste your private `.ts.net` address once, open). The address is saved only in the visitor's browser; only `https://*.ts.net` addresses are accepted, so it can't redirect anywhere else. The sample-data demo lives at `/demo/` (built by `make_demo.py` into `public/demo/`). Real data can't live on Vercel (it only hosts files); it stays on this Mac.
- **How it works:** `tailscale serve` publishes the local web UI to your private tailnet (`https://<mac>.<tailnet>.ts.net`). Tailscale signs you in with Google and Serve adds your verified login in `Tailscale-User-Login` (it strips client-supplied copies; Funnel/public traffic has no such header and is not used).
- **Allowlist:** `state/webui_users.json` (private, gitignored), e.g. `{"you@gmail.com": "admin"}`. Roles: `admin` (full), `viewer` (read-only). Missing/invalid file = nobody gets in. Your admin login is already set there.
- **Sign-in (no dialog on the Mac):** the Google login Tailscale verifies, plus the allowlist, IS the sign-in. A new phone/iPad is registered automatically, shows up in the Activity tab (revocable) and triggers a quiet notification banner on the Mac, never a question. The device cookie is `SameSite=Lax` so it still arrives when you come from the Vercel launcher (it used to be Strict, which made every launcher visit look like a new device and pop a dialog each time). Trade-off: anyone who can sign in to your tailnet as your Google account can open Jhacvis; sending/posting/deleting still needs a Yes on the Mac itself. Set `JHACVIS_DEVICE_APPROVAL=1` to go back to a Mac dialog for every NEW device (one dialog per device, however often the page reloads). Revoking is weak in the default mode (a revoked browser that clears its cookie can register again); to truly lock someone out, remove their login from `state/webui_users.json`.
- **Sign-in screens and Sign out:** browsers see friendly screens (Sign in with Tailscale first / account not allowed / waiting for approval / not approved); API calls get plain text. The top bar shows who is signed in with a Sign out button (the Activity tab has the same on phones). Signing out forgets the device, so it must be approved on the Mac again; locally it clears the saved token cookie.
- **Remote limits:** remote sessions cannot use the Mac mic/speakers, cannot run push-to-talk, and outward-facing actions (send, post, delete...) can only be approved by a dialog on the Mac, never from the remote page.
- **Setup (you do this):** (1) install Tailscale on the Mac, iPhone and iPad; sign in with your Google account on all three; on the Mac enable CLI integration and, in the Tailscale admin console, turn on HTTPS certificates (the first `tailscale serve` walks you through it). (2) Start the UI: `.venv/bin/python webui.py`. (3) `./tailscale_serve.sh on` and open the printed URL on your phone. (4) Approve the device on the Mac. `./tailscale_serve.sh off` turns it off.
- **State:** Tailscale (free Personal plan, signed in with the admin Google account) is installed on the Mac and the iPhone; Serve is on (`./tailscale_serve.sh status` shows the private URL, `off` turns it off). Remote rules verified with simulated requests (no identity, unlisted login, wrong host, local without token all refused). **Not yet tried from a real phone:** the first sign-in, the Mac approval dialog, and the iPad (needs the app + same account). Never add a payment method: nothing here needs a paid plan.
- **Not verified live:** the Host header Tailscale Serve forwards (docs don't say). If the page says "bad host", set `JHACVIS_TS_HOST` to the name shown by `./tailscale_serve.sh status`. The Mac must be awake with the server running; the login job now starts it automatically.
- **Phone/iPad layout:** tab bar, safe-area padding, 44 px touch targets, no iOS zoom-on-type, always-visible Stop. "This device" toggle in Overview shows what the browser allows (iOS Safari hides battery, memory and CPU load).

### Voice on iPhone and iPad (the device's own microphone and speaker)
- **Talk button on every device.** On the Mac it uses the Mac's microphone and speakers as before. On an iPhone/iPad it uses the browser's built-in speech recognition (live captions while you speak; the audio goes to Apple's or Google's recognizer, not to Jhacvis), then sends the sentence. The reply is read aloud on that device, sentence by sentence as it is written: with your Fish voice if it is set up (the Mac fetches the audio, `/api/tts`, admin only), otherwise with the device's own voice (it prefers a British male voice like Daniel). Replies to something you SPOKE are read aloud even if the speaker switch is off; the switch controls typed questions.
- **If it is silent:** check the side switch and volume; iPhone needs Settings > General > Keyboard > Enable Dictation for speech recognition; the first tap on the page unlocks audio. Not verified on real devices.
- The Mac's speakers never talk because of a phone's request.

### Realtime-feeling voice (built; speech paths tested by unit tests and live text streaming, not yet by ear)
- **Faster end of speech:** an utterance ends after 0.6 s of quiet (was 0.9). `JHACVIS_HANG` to tune.
- **Live captions:** while you talk, a caption of what you have said so far appears (web UI Talk button and hands-free terminal), using local Whisper about once a second. `JHACVIS_PARTIALS=off` disables it.
- **Streams as it writes:** the web page shows the reply typing live; with voice on, each sentence is spoken as soon as it is complete, and the next sentence's audio (Fish) is fetched while the current one plays, so there is no gap.
- **Interrupt it:** `JHACVIS_BARGE_IN=1` lets you talk over Jhacvis to stop it (hands-free mode). Use HEADPHONES: with speakers its own voice echoes into the mic. Off by default; the mic stays deaf while it speaks.
- **Still not true speech-to-speech:** Claude receives your words as text, so there is still transcription and thinking time. Realistic first-sound target is a second or two after you stop talking; Claude's own thinking time is the main remaining delay. Not verified by ear: caption quality, gap-free sentence playback with Fish, barge-in threshold on your mic.

### Backup AIs: Gemini, then Groq, then OpenRouter (all free, live-tested 2026-12-05)
- **Free only, by rule:** the chain is Gemini, then Groq (OpenAI's open `gpt-oss-120b` model, hosted free by Groq), then OpenRouter's free router. A provider is used only if its key is in `~/.zshenv`. No paid provider exists in the code (OpenAI/ChatGPT was removed; Mistral was removed because its account asked for billing). OpenRouter is limited to `:free` models. `JHACVIS_FALLBACKS="groq,gemini"` changes the order or subset. The answer is labelled with who gave it.
- If Claude is unavailable (outage, rate limit, billing or auth error) before it has said anything, the web UI and the terminal answer with Gemini instead, tagged "BACKUP · GEMINI (chat only)". Nothing is ever replaced once Claude has started answering.
- **Chat only, by design:** no tools, connectors, approvals or memory. Only the last 8 chat messages are sent to Google, never memory, briefs, calendar or email. Each use is logged in the audit as `gemini_fallback`.
- Setup: `GEMINI_API_KEY` in `~/.zshenv` (set). `JHACVIS_FALLBACK=off` disables it; `JHACVIS_GEMINI_MODEL` (default `gemini-3.5-flash-lite`).
- **Privacy note:** on Google's free tier, content may be used to improve their products. A paid key avoids that.
- Uses Google's newer Interactions API (`/v1beta/interactions`); Google changes this API often, so if the backup starts failing check `fallback.py` first.

### Layout (rebalanced 2026-12-05)
- Mac with a mouse and a window 1100 px or wider: a four-column dashboard that fits the screen, equal tops and bottoms. **Every touch device (iPad in either direction, iPhone) and anything narrower than 1100 px gets one scrolling page with every panel visible**, no tabs: 1 column on a phone, 2 on an iPad upright, 3 on an iPad sideways; top bar and Talk bar pinned; quick actions are chips under the chat log. The layout is chosen in `<head>` (class `scroll`) from screen width and pointer type, so it cannot flash. Checked by measuring 6 dashboard sizes and 10 scrolling sizes including 320 px phones; sideways iPad forced via the class (desktop Chrome cannot fake touch).

### Always on (installed 2026-12-05)
- `./install_webui.sh` installs a login job (`com.jhacvis.web`): the web server starts at login, **restarts itself within seconds if it stops** (tested by killing it), and holds a sleep-prevention assertion (`caffeinate -is`) while it runs. `./install_webui.sh status` shows its state; `./install_webui.sh uninstall` removes it and the keep-awake with it. Logs: `logs/web.log`, `logs/web.err`. It reads `~/.zshenv` itself, so keys and settings load; it never opens a browser tab.
- **Still needed for the phone to reach it:** the Mac awake and on power (a MacBook ALWAYS sleeps when the lid is closed, unless it is plugged in with an external display), Tailscale running (set Tailscale > Settings > Launch at login), and Wi-Fi or Ethernet. Turning the Mac off, sleeping it or unplugging the network ends access until it is back.
- The Mac-microphone Talk button may need a one-time macOS microphone permission for the login job (a prompt appears the first time). Phones use their own microphone.

### Directions and Waze (built; free, no keys, no accounts)
- **Directions panel:** type a place and see the streets to follow, turn by turn, with distance and time, starting from your location (asked only when you press Go) or from a place you type. Data: OpenStreetMap (Nominatim for places, the public OSRM router for the route), via `routing.py`, called by the server (your start and destination are sent to those services; cached, and rate-limited to their polite-use rules). **No live traffic**: times are free-flow estimates. "Follow me" highlights the next turn from your GPS. **Start in Waze** opens the Waze app on the device you are holding for live traffic, and Home / Work open your own saved Waze places.
- **Chat and voice:** "directions to X" or "how do I get to X" opens the Directions panel (instant, no AI); "navigate to X" hands over to Waze; Claude's `get_directions` tool answers "from A to B" questions (read-only).
- **Why no Waze map or route data:** Waze has no public API for traffic, ETAs or routes, and nothing can control or mirror the app. The embedded Waze map was removed: it was small, and on a phone it captured swipes so the page would not scroll.

### Spotify inside Jhacvis (in-page player, search)
- **Standalone:** the Spotify card can make the page itself a Spotify device ("Jhacvis · iPad", via Spotify's Web Playback SDK, needs Premium) so music plays from Jhacvis with no other Spotify app open. Tap **Play music in this page** once (the tap is what lets an iPhone/iPad make sound), then use the search box (a ▶ plays a result) or ask in chat/voice: "play X" uses the page's player whenever no other app is awake. Needs one extra permission (`streaming`): if the card says so, press **Connect again** once on the Mac.
- **Not verified on real devices:** iOS Safari's support for Spotify's player; audio may pause when the screen locks or Safari goes to the background. If the browser refuses, the card says so and the Open Spotify button still works.
- The page asks the server for a short-lived playback token (`/api/spotify/token`, admin only, never cached). Allowed in the page's security policy: Spotify's player script and frame only.

### Spotify on iPhone and iPad
- Spotify only lists apps that are **open and awake** (Spotify Connect). Connected-but-idle used to look like "not detected". The card now says so, offers **Open Spotify** (opens the installed app on the device you are holding) and **Check again**, refreshes the moment you come back to the page, lists your other devices with **Play here** (marking the one that probably is this device), and shows the playing device in the card header.

### Spotify (built; needs your Client ID; not yet connected, so untested against the real service)
- **What it is:** a "Spotify" card (album art, progress, previous/play-pause/next, volume, "play on" device picker) that remote-controls the Spotify app on whichever device is playing (iPhone, iPad, Mac, speakers) via Spotify Connect. It does not play audio itself, so the Spotify app must be open on a device. Chat/voice too: "play Bohemian Rhapsody", "pause", "volume 30", "what's playing" (see Instant lane). Needs **Premium**; uses your own subscription.
- **Setup (you):** 1) developer.spotify.com/dashboard > Create app (free). Redirect URI exactly `http://127.0.0.1:8765/api/spotify/callback` (Spotify rejects `localhost`); tick "Web API". 2) Paste the Client ID into `SPOTIFY_CLIENT_ID` in `~/.zshenv`, open a new terminal, restart `webui.py`. 3) Open Jhacvis **on the Mac**, Actions panel > Connect Spotify, approve. Phones/iPads then just use the card (they can't start the sign-in).
- **Safety:** PKCE sign-in (no client secret anywhere); tokens in `state/spotify_tokens.json` (0600, gitignored); sign-in return protected by a single-use state; only playback read/modify scopes (cannot touch library, playlists, follows or account); album art only from i.scdn.co; chat playback tools ask once per session (tier DRAFT) and are denied in unattended jobs.
- **Limits (from Spotify's docs):** development-mode apps work only while the app owner has Premium, up to 5 users. Not verified: setting volume on iPhones (the volume slider appears only if the device reports it), and an in-page player (Web Playback SDK) is not built.

### Instant lane (no AI used)
- `quick.py` handles clear whole-sentence commands directly, exactly like pressing the button, with **no Claude or Gemini call and so no AI usage**: pause/play/next/previous, "volume 30", "turn it up/down", "what's playing", "play <song>" (plays the top Spotify result), "navigate home/work", "navigate to <place>". Replies are tagged "INSTANT · NO AI USED". Ambiguous single words ("next", "pause") count only when Spotify is connected; anything that is not a clear command goes to the AI as before ("play something relaxing", "what is the next meeting").
- **What uses AI usage:** only requests that need thinking. The buttons, the Waze map and the Home/Work/Navigate controls never do. Speech-to-text uses Groq's free tier (or local Whisper) and the voice uses Fish's free tier, neither of which are Claude usage.

### Improvements
- Better TTS than `say` (Daniel Enhanced/Premium via System Settings > Accessibility > Spoken Content > System Voice > Manage Voices, or a neural TTS service); a larger local Whisper model.
- Subagent tool calls go through the same gate; confirm that in a live run with `/audit`.

## Safety notes
- Anything outward-facing must stay behind typed approval interactively and be denied unattended.
- `.gitignore` exists (venv, briefs, state, logs, memory, keys). There is no git repo yet.

- **Live driving map (MapLibre GL 4.7.1 from jsDelivr + OpenFreeMap tiles; free, no key, no account; written 2026-12-10, not yet tried on a road):** one map for the whole drive in the Jhacvis panel: 3D tilt, heading-up, arrow in the lower third, smooth glide, speed, arrival time, Re-center after a drag, off-route reroute (60 m, 4 fixes, 25 s cooldown, free OSM route). Voice at 1 km / 500 m / 80 m. **No live-traffic colours** (Google's data is paid); the Maps button opens the Google Maps app for traffic. If the library or tiles cannot load (offline), the old embedded Google map is used.

- **Places the free map does not know (2026-12-10):** a Google Maps link (Share > Copy link, incl. maps.app.goo.gl) or plain coordinates pasted into any destination box, the "Pick where to drive" card, or chat starts the live drive map at the link's exact pin. Only coordinates written in the link are read (short links: redirects followed inside Google hosts only); nothing is scraped or searched on Google. A typed place the free search cannot find shows the closest known places with distances to pick from. The Google embedded map is no longer used for drives (it cannot follow you).

- **Showing a place or coordinates (2026-12-10):** a map of a place, decimal or degrees-minutes-seconds coordinates, or a Google link is drawn on the free map (pin, Drive here, Maps link to Google) instead of Google's embedded map, which led to blocked `mapclient=embed` pages. Satellite view, directions views and places the free search cannot find still use the Google embed.

- **In QA / In Prod panels on the Today page (2026-12-11):** two panels listing every ticket in the team's QA queue and in Prod with their testers, from the user's own JQL in `state/brief_qa.json` (`count_jql` = In QA, `prod_jql` = In Prod; private, git-ignored). `proactive.py qa` (launchd job `com.jhacvis.qa`, every 30 min, 07:00-21:00, read-only Haiku, a few thousand tokens per run) writes `state/qa_board.json`; `/api/qa` serves it; each panel's Refresh runs it now. Layouts checked: Mac/iPad landscape (In QA beside In Prod, between Today/Alerts and Meetings/Overview/Services), iPad portrait (same, taller), iPhone (one column: Today, Alerts, In QA, In Prod, Meetings...). Hidden on the Chat page. The first run finds the Tester field id and caches it.

- **Top banner is a status strip (2026-12-11):** the scrolling ticker is gone. When idle it rotates one line every 6.5 s (next meeting, weather, alerts, tickets, Mac health, date, tips) with a live dot, a slide-in flash and a progress sweep; a meeting that is on or within 30 min, or a drive, takes it over. It shows the current or next meeting (live countdown, progress bar while in progress, amber pulse in the last 5 minutes), or, while driving, the next turn with its distance and street (tap it to open the drive map; ETA on wide screens), and nothing else (no count chips: alerts have their panel and slide-in toast, QA/Prod show their own counts). Weather stays in the header chip (iPad/Mac) and the date line (iPhone). Motion is off under prefers-reduced-motion. Go page: Navigation now comes first and Spotify second on every device.

- **Discord (2026-12-11):** read-only, through your own bot (the Discord application "Jhacvis", token in `DISCORD_BOT_TOKEN` in `~/.zshenv`, or `state/discord_token`). It sees only the servers it was invited to (View Channels + Read Message History; no posting). `discord_watch.py` (launchd `com.jhacvis.discord`, every 2 min, zero Claude tokens) alerts on messages that mention you or reply to you (first run only sets a baseline; muted/quiet hours: silent entry in Alerts); "you" = the owner of the Discord application. `discord_tools.py` gives the agent `get_discord_servers`, `get_discord_messages` (channel, limit, around, server) and `get_discord_mentions`, all READ. A Discord tab sits beside Slack and Jira (only when the token is set); tapping a Discord alert opens it there. **Not possible:** your private DMs with other people (bot accounts cannot see them; reading them needs your own user token, which Discord forbids).

- **Orb designs (2026-12-11):** the Jhacvis screen has a design picker (the cube button, top-right of the orb; choice kept per device in `jhacvis_orb`). Eleven designs, each built from parts that assemble and disassemble: Iron Man arc reactors (Mark II palladium, Mark I cave, Mark VI new-element prism, Mark 50 nano, Stark Tower, Proof of Heart) plus Gyro Sphere, Hex Armor, Morph Cloud, Tesseract and the Classic HUD. Idle builds, holds, breaks apart and rebuilds (~20 s cycle); listening holds it built; thinking ~half-exploded, working ~two-thirds, waiting ~80%. Palette is a cyan + magenta duotone that glides between states; `orbFx` (ripples, equaliser, neural links, sparks, heartbeat) draws over every design. Reduced motion: static, built.
