# J.A.R.V.I.S. design system (v3, release 0.20.0)

This file is the design reference report, the chosen direction and the documentation of the design system that lives in
`jarvis_core/static/style.css` (tokens + components) and `jarvis_core/static/app.js` (shell, palette, states).

## 1. What was wrong with the previous UI (0.19.0 and earlier)

Found by screenshotting every screen (8 sections, 26 sub-pages, English and Arabic, desktop and phone):

| Problem | Where |
| --- | --- |
| Settings had 10 sub-tabs that wrapped onto two rows; System had 6; hard to scan | Settings, System |
| Everything was a same-weight bordered card - no hierarchy, "generic admin dashboard" feel | all screens |
| Gradients on buttons, logo and progress bars; blue-violet gradient background | shell, Talk |
| No way to jump anywhere quickly: no search, no shortcuts, no breadcrumb, no recents | shell |
| The sidebar could not be collapsed and had one flat list of 8 items | shell |
| Loading showed nothing, empty states were a bare grey word, errors were a red line | all screens |
| Grid tiles on phones pushed the page wider than the screen (hidden by `overflow-x:hidden`) | System > Overview, Usage |
| Arabic: the logo dots and breadcrumb separators were in the wrong order | shell |

## 2. Research (what was actually consulted)

Consulted online in this work: Linear's own write-ups of its redesigns (calmer sidebar, "don't compete for attention
you haven't earned", fewer borders, keyboard-first command menu), Raycast's manual (keyboard model, action panel,
Ctrl/Cmd+K), Superhuman's article on command palettes (central, synonyms, shows shortcuts), and the RTL guidance from
Mozilla Firefox, Google Material, Microsoft, Adobe Spectrum, Workday and Wikimedia (logical CSS properties, what to
mirror: direction icons, sidebars, breadcrumbs; what not: numbers, media icons, checks, charts).

Not consulted in this work: Apple macOS, Stripe, Vercel, Notion, GitHub, ChatGPT/Claude interfaces, Dribbble, Behance,
Awwwards, Figma Community. They are not claimed as references.

Takeaways that were applied: one accent colour, muted inactive navigation, sections in the sidebar, a command palette
that lists every page and action with its shortcut, Escape closes every overlay, `g` + letter go-to shortcuts, and
CSS logical properties so Arabic mirrors from the same stylesheet instead of a second one.

## 3. Direction: "calm command center"

* Graphite surfaces, one accent ("arc blue" `#4cb8ff` dark / `#0a64d0` light). Amber is reserved for things waiting on
  the user (approvals, warnings), red for danger, green for healthy.
* No gradients on controls, no glow except the assistant orb (the single identity element), no glassmorphism except a
  light blur behind overlays.
* The J.A.R.V.I.S. mark is three concentric rings with a core - the same shape the orb animates.
* Information density is moderate: sections are separated by space first, borders second, shadows last.

## 4. Design tokens (style.css `:root`)

| Group | Tokens |
| --- | --- |
| Colour | `--bg --side --panel --panel2 --line --line2 --text --muted --accent --accent2 --on-accent --ok --warn --bad --gray --hover --chip --tint --tint-line --input --code` |
| Spacing | `--s1..--s6` = 4, 8, 12, 16, 24, 32 px |
| Radius | `--r-sm 8`, `--r 10`, `--r-lg 14` |
| Type | `--fs-sm 13`, `--fs 14.5`, `--fs-lg 16`, `--fs-h 22`; Segoe UI Variable / Segoe UI (Latin), Noto Sans Arabic / Segoe UI / Tahoma (Arabic), Cascadia Mono for code; tabular numbers |
| Motion | `--t .16s`, `--ease cubic-bezier(.2,.7,.2,1)`; everything is disabled by `prefers-reduced-motion` |
| Layout | sidebar 248 px (68 px collapsed), content max 1240 px, secondary nav 200 px, breakpoints 1000 px (tablet) and 860 px (phone) |

Light theme overrides the colour tokens only (`html[data-theme=light]`). The choice is stored in the browser.

## 5. Components

Buttons (default, `.primary`, `.danger`, `.ghost`, `.sm`, `.icon-btn`), inputs/selects/textareas with a 3 px focus ring,
`.panel` card, `.badge` status chips (`b-live`, `b-partial`, `b-offline`, ...), tables (sticky-free, hover row, scroll
on phones), `.bar` meters, `kbd`, toast, tabs (secondary nav), and these new pieces:

| Component | How it works |
| --- | --- |
| Grouped sidebar | Assistant (Talk, Reminders, Memory) / Automation (Agents, Projects, Approvals) / Control (System, Settings). Collapses to a 68 px icon rail (`Ctrl/Cmd+B`), remembered. Bottom tab bar on phones. |
| Breadcrumb + title | `J.A.R.V.I.S. > Section > Page`, the last item is the page title and `aria-current`. Talk (home) has none. |
| Secondary nav | Vertical list on the left (right in Arabic) on desktop; scrolling strip below 1000 px. |
| Command palette | `Ctrl/Cmd+K` or the Search button. Native `<dialog>` (focus trap, Esc, inert page). Lists Recent, every page and sub-page, and actions (stop/resume tools, theme, language, sidebar, shortcuts, sign out). Typing 3+ letters also searches memory through the existing read-only `/api/memory?q=` and opens the Memory screen with that search. ARIA combobox/listbox. |
| Shortcuts dialog | `?` - lists all shortcuts. `g` then `t r m a p o y s` goes to Talk, Reminders, Memory, Agents, Projects, Approvals (o), System (y), Settings. Ignored while typing. |
| Loading state | Skeleton blocks, shown only if a screen takes longer than 140 ms and only when the view is empty (no flash on quick reloads). |
| Empty state | A muted one-line "None." / "No ... yet." is rendered as a dashed empty box automatically (`p.muted.empty`). |
| Error state | `.errbox` with the real error text and a "Try again" button; announced with `role=alert`. |
| Page transition | 180 ms fade-up, only when moving to a different page. |

## 6. Screens covered

Every screen goes through the same shell, tokens and components, so all of these were restyled together:
Login; Talk (voice/chat); Reminders, Calendar, Briefing; Memory (Memories, Documents & search, Files, Personalization);
Agents (agents + workflows); Projects; Approvals (approvals, tools); System (Overview/command center, Monitoring,
Backups, Activity log, Usage & cost, Roadmap); Settings (AI providers, Voice, Allowed folders, Computer control,
Desktop control, Windows & PowerShell, Email, Browser, Screen understanding, Integrations).

Items on the requested list that do not exist as separate screens (and were therefore not invented): a dedicated
Security Guardian screen (the audit log, approvals and STOP button cover it), Remote Command Center (Integrations),
Voice Assistant (Talk + Settings > Voice), Application Manager (Settings > Computer control), Browser Automation
(Settings > Browser).

## 7. Arabic / English

* Direction comes from `<html dir>`; layout uses logical properties (`inline-start/end`, `border-inline-*`), so the
  sidebar, secondary nav, toasts, breadcrumbs and chat bubbles mirror without a second stylesheet.
* Mirrored: the sidebar side, collapse chevron, breadcrumb separator, nav active marker. Not mirrored: numbers, the
  Latin brand name (isolated LTR), shortcut keys, code.
* Arabic uses a taller line height (1.75), no letter-spacing, no uppercase transform.
* Known gap: backend-provided text (the ~88 tool descriptions in Approvals, capability notes in System > Overview, Roadmap rows, audit codes) is English in Arabic mode; it is not machine-translated on purpose.
  it is not machine-translated on purpose.

## 8. Verification

See `CHANGELOG.md` 0.20.0 for the exact results. Headless Chrome was used to load every one of the 34 screens in English
and Arabic at 390, 820 and 1366 px, checking for horizontal overflow (by measuring element boxes, not `scrollWidth`) and
JavaScript errors, and screenshots were reviewed. Not verified: real Windows fonts/rendering on the user's PC, screen
readers, touch devices, and Safari/Firefox.
