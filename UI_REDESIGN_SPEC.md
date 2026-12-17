# Campus Answers: UI redesign spec

Version 1.0, 17 Dec 2026. Source of truth for redesigning every page of Local_Database_QA.
Reference design: "Student home, royal gradient" artboard (https://claude.ai/artifact/FcXQ7J4cMVkTqACGKy2YRS#artboard-Royal).

Rule zero: if this file does not say how to draw something, do not invent a new look. Build it from the
components in section 5 and the page pattern in section 6. If no component fits, stop and add one to this
file first.

---

## 1. Scope

- Restyle only. Routes, form field `name`s, permission checks and JSON APIs stay the same.
  New routes are allowed only where this file marks a page **NEW**.
- Every page in `templates/` is covered: shared pages (section 7), student (8), placement officer (9),
  developer (10), view-as mode (11), errors (12).
- Role names in code: `student`, `placement` (shown as "Placement officer"), `developer`.
- App name shown in the UI: **Campus Answers**. Never show "Local DB QA", model names, "RAG", "k-NN",
  "vector", "scope", "zero-trust" or "impersonation" to student or officer. Developer pages may use
  technical words.

## 2. Files and code rules

| Item | Rule |
|---|---|
| CSS | One file `static/css/app.css` holds tokens and all components. `static/css/query.css` is folded into it and deleted. |
| Inline styles | None. `style=""` is allowed only for a runtime width (progress bar fill) set from data. |
| Layout shell | `templates/base.html` holds sidebar, top bar, bottom nav, flash area, `{% block content %}`. Pages never draw their own nav. |
| Nav data | One list per role in Python (`src/nav.py`, **NEW**): `label`, `icon`, `endpoint`, `permission`, `primary` (true = in bottom bar). base.html loops it. No hard-coded nav links in templates. |
| Icons | Inline SVG sprite `templates/_icons.html`, 24×24 viewBox, `stroke="currentColor"`, `stroke-width="2"`, `fill="none"`, round caps and joins. Vendored, no icon CDN. No emoji anywhere. |
| Fonts | Manrope 400/500/600/700/800 as `.woff2` in `static/vendor/fonts/`, loaded by `@font-face` with `font-display: swap`. No Google Fonts link (app must work offline). Fallback `system-ui, "Segoe UI", sans-serif`. |
| JS | Plain JS. No new framework. Existing `query.js`, `trust.js`, `safe_html.js`, `voice.js`, `marked.min.js` stay. |
| Class names | Lowercase, hyphen, block-element style: `.card`, `.card__head`, `.btn--primary`. One class sets one thing; do not stack two classes that both set `padding` or `margin`. |

## 3. Design tokens

Put these in `:root` in `app.css`. Use only tokens in components. A raw hex outside `:root` is a bug.

### 3.1 Color

| Token | Hex | Use |
|---|---|---|
| `--royal-900` | `#2C2A72` | Gradient start, primary button, active text |
| `--royal-700` | `#2F3290` | Active nav text, avatar text |
| `--royal-600` | `#3B3F9E` | Links, chip text |
| `--royal-500` | `#4A56B8` | Gradient middle, progress fill, focus ring base |
| `--teal-500` | `#3F7FA8` | Gradient end |
| `--royal-100` | `#ECEEFB` | Active nav background, info chip background |
| `--royal-50` | `#F5F6FB` | Table head background, hover row |
| `--bg` | `#ECEEF7` | Page background |
| `--surface` | `#FFFFFF` | Cards, sidebar, top bar pills |
| `--line` | `#E6E8F2` | Borders, dividers, table lines |
| `--ink` | `#1D1E3A` | Main text, headings |
| `--ink-2` | `#4A4D6B` | Nav text, secondary text on white |
| `--muted` | `#5A5D7A` | Labels, help text, table head text (passes 4.5:1 on white and on `--royal-50`) |
| `--on-royal` | `#FFFFFF` | Text on gradient |
| `--on-royal-2` | `#D6DBFF` | Small text on gradient |
| `--chip-line-on-royal` | `#8F9BE0` | Outline of chips on gradient |
| `--ok-700` | `#155C3E` | Verdict title, pass on tint |
| `--ok-600` | `#1F7A54` | Pass text, success icon fill, "Works offline" |
| `--ok-50` | `#E9F6F0` | Success tint |
| `--warn-700` | `#8A5200` | Warning text |
| `--warn-50` | `#FDF1DC` | Warning tint |
| `--warn-line` | `#E8B65A` | Warning banner border |
| `--bad-700` | `#A1263A` | Fail text, delete button |
| `--bad-50` | `#FCECEF` | Fail tint |
| `--violet-700` | `#5B3A96` | Ticket and "in review" chip text |
| `--violet-50` | `#F3EEFB` | Ticket chip background |
| `--sky-700` | `#2C6A90` | Date and deadline chip text |
| `--sky-50` | `#EAF3F9` | Date chip background |

Gradients (only these two exist):

- `--grad-hero: linear-gradient(120deg, #2C2A72 0%, #4A56B8 55%, #3F7FA8 100%);` Page hero, sidebar help card (at 160deg), logo tile (at 135deg).
- `--grad-bar: linear-gradient(90deg, #2C2A72, #4A56B8);` Full progress fills. Partial fills use `#4A56B8 → #3F7FA8`.

Color meaning is fixed:

- Green = passed, eligible, checked, success.
- Amber = not sure, partly met, needs action, low trust.
- Red = failed, not eligible, delete, error. Red is never used for decoration.
- Violet = tickets.
- Sky = dates and deadlines.
- Royal = brand, navigation, neutral info.

Every status also has a word or icon. Color is never the only signal.

### 3.2 Type

One family: Manrope. Numbers in tables and stats use `font-variant-numeric: tabular-nums`.

| Token | Size / line height | Weight | Use |
|---|---|---|---|
| `--t-display` | 30px / 1.25 | 700 | Hero heading only (one per page) |
| `--t-h1` | 24px / 1.25 | 800 | Page title in top bar |
| `--t-stat` | 28px / 1.2 | 800 | Stat card value |
| `--t-verdict` | 20px / 1.3 | 800 | Verdict title |
| `--t-h2` | 18px / 1.35 | 700 | Card title |
| `--t-body` | 15px / 1.5 | 400 | Body, table cells, inputs |
| `--t-small` | 14px / 1.45 | 500 | Help text, nav, chips, links in card footers |
| `--t-tiny` | 13px / 1.4 | 600 | Badges, table head |

- Smallest text anywhere: 13px. Nothing below.
- Inputs use 16px on phones (stops iOS zoom).
- No ALL CAPS. Sentence case for every label, button and heading.
- Body text max width 72ch.
- Phone (<640px): `--t-display` 24px, `--t-h1` 20px, `--t-stat` 24px. Others unchanged.

### 3.3 Space, size, shape

Spacing scale (only these): `4, 8, 12, 16, 20, 24, 32, 40` px as `--s-1 … --s-8`.

| Thing | Value |
|---|---|
| Page outer padding | 24px desktop, 16px phone |
| Gap between page blocks | 24px desktop, 16px phone |
| Card padding | 24px desktop, 16px phone |
| Gap inside a card | 20px between groups, 8px label to value |
| Hero padding | 32px desktop, 20px phone |
| Radius: hero, sidebar | 24px |
| Radius: card, stat card | 20px |
| Radius: verdict box, inner panels, input group | 16px |
| Radius: button, nav item, input | 12px |
| Radius: chips, badges, avatars | 999px |
| Border | 1px `--line` |
| Shadow | None on cards. Only menus and dialogs: `0 8px 24px rgba(29,30,58,.12)` |
| Touch target | Min 44×44px for buttons, nav items, icon buttons; chips min 36px tall |
| Focus ring | `outline: 2px solid var(--royal-500); outline-offset: 2px` on `:focus-visible`, every interactive element |
| Content max width | 1392px, centered |

Balance rules:

- Cards in one row have equal height (`align-items: stretch`). If one card is shorter, add real content or
  move its footer link to the bottom with `margin-top: auto`. Never leave a blank half card.
- Every grid row uses the same gap as the block gap (24px). No one-off margins.
- Stat cards always come in a row of 4 on desktop. If a page has only 2 or 3 facts, use a stat row of
  that many, full width, equal columns.
- Left edges line up: page title, hero, cards and table all start on the same x.

### 3.4 Motion

- Only on user action: menu open, dialog open, row expand, toast in. 150ms ease-out, opacity plus 4px move.
- No page-load animations, no hover lifts.
- `@media (prefers-reduced-motion: reduce)`: all durations 0.
- The answer stream shows text as it arrives. The progress steps (5.12) change state with no animation.

## 4. App shell and navigation

### 4.1 Breakpoints

| Name | Width | Navigation |
|---|---|---|
| Phone | < 640px | Bottom nav bar + "More" sheet. Top bar compact. |
| Tablet | 640–1023px | Icon rail on the left (72px wide, icons with 12px labels under). |
| Desktop | ≥ 1024px | Full sidebar (264px). |

### 4.2 Answer to "menu at the bottom, scrollable"

Yes to a bottom menu on phones. No to a sideways-scrolling one. Reasons:

- Items past the edge are hidden, so people do not know they exist.
- Sideways swipe fights with the browser's back swipe on phones.
- Officer and developer have 9–11 pages. A scrolling strip that long is slow to use.

So the rule is: **fixed bottom bar, max 5 slots, no scroll. Slot 5 is "More" when the role has more
than 5 pages.** "More" opens a bottom sheet with the rest as a list. Desktop and tablet keep the side menu.

### 4.3 Sidebar (desktop)

Order top to bottom, 24px gaps:

1. **Logo row.** 36px tile, radius 10px, `--grad-hero` at 135deg, white database icon 20px. Then
   "Campus Answers", 18px, 800, `--ink`, `white-space: nowrap`. Links to role home.
2. **Primary nav.** Items from `src/nav.py` (each also has `short_label` for rail and bottom nav). Each item: 44px min height, padding 12px 16px, radius 12px,
   icon 20px + 12px gap + label 15px 500 `--ink-2`.
   - Hover: background `--royal-50`.
   - Active: background `--royal-100`, text `--royal-700`, weight 700, `aria-current="page"`.
   - Count badge (tickets only): right side, violet badge (5.6), only when count > 0.
3. **Help card** (pushed down with `margin-top: auto`). Radius 20px, padding 20px, `--grad-hero` at 160deg.
   Title 15px 700 white, one line of 14px `--on-royal-2`, one white button (radius 10px, text `--royal-900`).
   Content per role in sections 8–10.
4. **Footer nav.** Top border `--line`, padding-top 16px. "Settings", "Log out". Same item style as nav.
   "Log out" is a POST form button styled as a nav item.

Sidebar box: `--surface`, radius 24px, padding 24px 16px, full height of the content column
(`align-items: stretch` on the shell row), not sticky, scrolls with the page.

### 4.4 Icon rail (tablet)

72px wide, `--surface`, radius 24px. Logo tile only (no text). Each nav item stacks icon over 13px label,
64px tall. Rail and bottom nav use `short_label` from `src/nav.py` (max 9 letters: "Circulars", "Accounts", "Recycle", "Activity", "Danger"). Help card hidden. Settings and Log out at bottom.

### 4.5 Bottom nav (phone)

- `position: fixed; bottom: 0; left: 0; right: 0;` height 64px plus `env(safe-area-inset-bottom)`.
- Background `--surface`, top border `--line`. 5 equal slots (`grid-template-columns: repeat(N, 1fr)`).
- Slot: icon 24px over label 13px/600 (13px is the floor; no smaller label).
  Inactive `--ink-2`; active `--royal-700` with a 32×4px `--royal-500` bar above the icon.
- Page content gets `padding-bottom: 88px` so nothing hides under the bar.
- The bar hides when the on-screen keyboard is open (input focused) and comes back on blur.
- "More" sheet: slides from bottom, radius 24px top corners, max height 70vh, scroll inside. Grab handle
  40×4px. List items 52px tall, icon + label + chevron. Footer rows: Settings, Log out. Closes on
  backdrop tap, Escape, or item tap. Focus moves into the sheet and returns to "More" on close.

### 4.6 Top bar

One row, wraps on small widths, 16px gap, sits inside the content column (not full width).

| Part | Desktop | Phone |
|---|---|---|
| Title block | h1 page title (`--t-h1`) + 14px `--muted` subline | Title only, 20px |
| Offline pill | White pill, lock icon, "Works offline", `--ok-600`, 14px 600 | Lock icon only, `aria-label="Works offline"` |
| Notifications | 44px white circle icon button, `aria-label="Notifications"`; dot `--bad-700` 8px when unread | Same |
| User chip | White pill: 36px avatar (initials, `--royal-100` bg, `--royal-700` text) + name 14px 700 + role line 13px `--muted` | Avatar only |

The user chip opens a menu: My profile (student only), Settings, Change password, Log out.

Page title and subline per page are listed in sections 7–12. Home pages use "Good morning/afternoon/evening, {first name}"
with the date as subline (`Thursday, 17 December 2026`). All other pages: page name as title, one plain
sentence as subline saying what the page is for.

### 4.7 Flash messages

Shown at the top of the content column, under the top bar. Use the banner component (5.9) with the kind
that matches the Flask category: `success` → ok, `warning` → warn, `error`/`danger` → bad, other → info.
Close button 44px, `aria-label="Dismiss"`. Auto-hide only success, after 6s.

## 5. Components

Each component lists its exact parts. Use these names as CSS classes.

### 5.1 Card `.card`
`--surface`, radius 20px, padding 24px, no border, no shadow. Optional parts:
- `.card__head`: flex, space-between, center, wrap, 8px gap. Left: h2 (`--t-h2`). Right: one meta line
  (14px `--muted`) **or** one link (14px 600) **or** one small button. Never two.
- `.card__body`: flex column, 20px gap.
- `.card__foot`: one link or button row, `margin-top: auto`.
Cards never nest inside cards. Use an inner panel (radius 16px, `--royal-50` or a tint) instead.

### 5.2 Hero `.hero`
`--grad-hero`, radius 24px, padding 32px, white text, flex column 16px gap. Parts in order:
1. Context line, 14px `--on-royal-2` (example: "Placement year 2026–27").
2. Heading `--t-display`, max width 640px.
3. Main action: input group (5.8) on white, max width 760px, or one white button.
4. Optional suggestion chips (5.5, on-royal style). Max 4. Wrap.
One hero per page, and only on home pages and the developer debug page. Other pages start with the top bar.

### 5.3 Stat card `.stat`
Card with padding 24px, flex column 16px gap.
- Row 1: 44px round icon (tint background + matching 700 text color) on the left, one badge on the right.
- Row 2: label 14px `--muted`, then value `--t-stat`.
A stat never repeats a number shown elsewhere on the same page.

### 5.4 Buttons `.btn`
Min height 44px, padding 10px 24px, radius 12px, 15px 700. Kinds:
- `--primary`: `--royal-900` bg, white text. Hover `--royal-700`.
- `--secondary`: white bg, 1px `--line`, `--ink` text. Hover `--royal-50`.
- `--on-royal`: white bg, `--royal-900` text (only on gradient).
- `--danger`: `--bad-700` bg, white. Only for delete, reset, restore over data.
- `--ghost`: no bg, `--royal-600` text. Hover underline.
- `--small`: min height 36px, padding 8px 16px, 14px.
Icon-only buttons: 44×44, round, need `aria-label`.
One primary button per card. Button text says what happens: "Save student", "Create backup",
"Restore this backup", never "Submit" or "OK".
Disabled: 50% opacity, `cursor: not-allowed`, `aria-disabled="true"`.
Busy: label swaps to "Saving…" etc., button disabled.

### 5.5 Chip `.chip` (clickable suggestion or filter)
Min height 36px, padding 8px 16px, radius 999px, 14px 500.
- Default: 1px `--line`, white bg, `--ink-2` text. Selected: `--royal-100` bg, `--royal-700` text, `aria-pressed="true"`.
- On-royal: 1px `--chip-line-on-royal`, transparent bg, white text.
Chips are `<button type="button">`.

### 5.6 Badge `.badge` (status, not clickable)
Padding 4px 12px, radius 999px, `--t-tiny`. Tint background + 700 text color from 3.1.
Optional 8px dot before text for "in progress" states only.
Fixed words: Eligible, Not eligible, Partly met, Checked, Not sure, Writing answer, Open, In review,
Resolved, Closed, Active, Disabled, Public, Internal, Placed, Not placed, High, Medium, Low.

### 5.7 Tables `.table`
- Real `<table>`, `<th scope="col">`, first cell `<th scope="row">`.
- `border-collapse: separate; border-spacing: 0`. Lines on cells, bottom only, `--line`. No line under last row.
- Head: `--royal-50` bg, `--t-tiny` 600 `--muted`, padding 14px 24px.
- Cells: padding 14px 24px, 15px. Numbers right aligned, tabular.
- Inside a card (rule tables): no head bg, padding 12px 0, last column right aligned (`.table--plain`).
- Full-width data tables sit in a card with `padding: 0; overflow: hidden`; the card head keeps 24px padding.
- Row hover `--royal-50` only if the row is clickable; whole row is then a link (`<a>` in first cell, row click mirrors it).
- Phone (<640px): tables with > 3 columns turn into a stacked list. Each row becomes a block: first cell as
  title (15px 700), other cells as "Label: value" lines (14px), action buttons at the bottom right.
  Do this with `data-label` on each `<td>` and CSS. Never sideways scroll on phone except the developer log tables, which get `overflow-x: auto`.
- Empty table: one row, full width, empty state (5.14).
- More than 25 rows: pager under the table: "Showing 1–25 of 312", Previous / Next secondary small buttons.

### 5.8 Forms
- Label above field, 14px 600 `--ink`, 8px gap. Never placeholder-only. Search-style single inputs may hide
  the label visually but keep it in the DOM.
- Field: min height 44px, padding 10px 14px, 1px `--line`, radius 12px, white, 15px (16px on phone).
  Focus: border `--royal-500` + focus ring.
- Help text under field: 14px `--muted`. Error under field: 14px `--bad-700` with icon, field border `--bad-700`,
  `aria-invalid="true"`, `aria-describedby` to the error.
- Required: "(required)" after the label text in `--muted`. No asterisks.
- Layout: 2 columns ≥ 1024px (`repeat(2, minmax(0,1fr))`, 20px gap), 1 column below.
  Long fields (textarea, notes) span both columns.
- Actions row at the end: primary right, secondary left of it, 12px gap. Phone: full-width, primary on top.
- Input group (hero ask box): white box radius 16px, padding 8px, input with no border + primary button inside.
- Select: same as field, native `<select>`, custom chevron icon.
- File input: drop zone, 1px dashed `--line`, radius 16px, 32px padding, icon + "Drop files here or choose files" + allowed types line.
- Password fields: show/hide eye button (44px) inside the field.

### 5.9 Banner `.banner` (page or card message)
Flex row, 16px gap, padding 16px 20px, radius 16px, 1px border. Icon 24px, then title (15px 700) + one line
(14px), then at most one button on the right. Kinds:
- ok: `--ok-50` bg, border `--ok-600` at 30%, text `--ok-700`, check icon.
- warn: `--warn-50` bg, border `--warn-line`, text `--warn-700`, triangle icon.
- bad: `--bad-50` bg, border `--bad-700` at 30%, text `--bad-700`, x-circle icon.
- info: `--royal-50` bg, border `--line`, text `--royal-700`, info icon.
Role `status` for ok/info, `alert` for bad and warn.

### 5.10 Verdict box (eligibility and claim checks)
Inner panel radius 16px, padding 16px 20px, tint by result. 44px round icon (solid 600 color, white mark),
title `--t-verdict` in 700 color, one 14px line. Titles are fixed:
- "Yes, you are eligible" / "No, not eligible yet" / "Partly met" (student).
- "{n} students eligible" (officer, company view).
- Claim check: "Supported by the files" / "Not supported" / "Files don't say".
Always followed by the rule table (5.11).

### 5.11 Rule table
`.table--plain` with columns: Rule 36%, Needed 28%, You (or Student) 18%, Result 18%.
Result cell: "Pass" `--ok-600` 700, "Fail" `--bad-700` 700, "No data" `--warn-700` 700. Under the table: link
"Open the drive circular" to the source document page. Footer meta in card head: "Checked by rules in 0.4 s".
This view never calls the LLM.

### 5.12 Answer card (free-text answers)
Card. Head: the question as h2; right side "Stop" small secondary button while streaming, else meta "Answered in 6.2 s".
Body in order:
1. Progress steps (only while working): 4 equal columns, each a 4px bar + 14px label. Steps:
   "Finding files", "Reading {n} files", "Writing answer", "Checking facts". Done = `--ok-600` bar,
   current = `--royal-500` bar + label 700 `--ink`, waiting = `--line` bar + `--muted` label. `aria-live="polite"`.
2. Trust banner (after check):
   - Trust ≥ 70%: none. Small ok badge "Checked" in the head.
   - 50–69%: warn banner "Check this answer", line "Some parts are not in the files.", button "See sources".
   - < 50% or contradiction: warn banner "This answer may be wrong", line "The files do not say this clearly. Check the source or ask the placement office.", button "See sources". Answer text turns `--muted`.
   - Abstain: info banner "The files don't have this", line "Ask the placement office or raise a ticket.", button "Raise a ticket".
3. Answer text: 15px/1.6, max 72ch. Markdown: bold is real bold (never a code pill), lists with 8px gap,
   no headings bigger than 18px.
4. Sources: "Sources" 14px 600, then a list of links "{file title}, page {n}". Max 3 shown, "Show all {n}" ghost button.
5. Actions row (after done): "Copy" and "Raise a ticket about this" ghost small buttons.

### 5.13 Progress bar (match bars)
Label row (name 14px 600 left, "{a} of {b} rules" right, ok or warn color), then 8px track `--bg` radius 4px,
fill `--grad-bar` (full) or partial gradient. Optional 14px `--muted` reason line under it.

### 5.14 Empty state
Centered in its card, 32px padding: 48px icon in a `--royal-100` circle, title 15px 700, one 14px `--muted`
line saying what to do, one button if there is an action. Example: "No tickets yet" / "When you report a
problem, it shows up here." / "Raise a ticket".

### 5.15 Loading
Skeleton blocks in `--royal-50`, radius matching the real element, same size as final content. No spinners
except inside a busy button (16px).

### 5.16 Dialog
Use for every destructive confirm. Max width 480px, radius 20px, padding 24px, shadow from 3.3, backdrop
`rgba(29,30,58,.45)`. Title h2, one paragraph saying exactly what will change, typed confirm field when the
action wipes data, then actions: secondary "Cancel" + danger button naming the action. `<dialog>` element,
focus trapped, Escape closes. Phone: becomes a bottom sheet.

### 5.17 Tabs
Segmented control: `--royal-50` track radius 12px, padding 4px. Tab buttons 40px min height, 14px 600.
Selected: white bg, `--royal-700`. `role="tablist"`, arrow-key moves. Max 4 tabs; more = use a select.

### 5.18 Detail list (profile fields)
`<dl>` grid, 2 columns ≥ 640px, 1 column below, 16px row gap, 24px column gap. `<dt>` 13px 600 `--muted`,
`<dd>` 15px `--ink`, margin 0. Missing value shows "Not added" in `--muted`, never "—" or "None".

### 5.19 Timeline (ticket thread)
Vertical list, 20px gap. Each entry: 36px avatar, name 14px 700 + role badge + time 13px `--muted`, then message
15px. Internal notes: `--warn-50` panel with "Internal note" badge, visible only to staff.

## 6. Page pattern

Every page follows this order. Skip parts that do not apply; do not reorder.

1. Top bar (4.6).
2. Flash messages (4.7).
3. View-as banner if active (section 11).
4. Hero (home pages only) or nothing.
5. Stat row (only if the page has 2–4 key numbers not shown below).
6. Main row: primary card (flex 999 1 480px) + side card (flex 1 1 300px), stretch. Or one full-width card.
7. Full-width table card.
8. Nothing after the table. No footer text on pages.

Grids:
- Stat row: `repeat(auto-fit, minmax(200px, 1fr))`, gap 24px.
- Main row: flex wrap, gap 24px; side card drops below at < 1024px.
- Forms inside cards: see 5.8.

No-repeat rule: one fact appears once per page. If a number is in the stat row, the table below must not
also have a summary row with it. Profile fields live only on the profile page.

## 7. Shared pages (all roles)

### 7.1 Login `/login` (`login.html`)
No shell. Full page `--bg`. Centered card max width 440px, padding 32px.
- Top of card: logo tile 48px + "Campus Answers" 22px 800. Under it 14px `--muted`: "Sign in with the account your college gave you."
- Fields: "Username", "Password" (with show/hide). Names stay `username`, `password`.
- Primary button full width: "Sign in".
- Under the button: offline pill (4.6) centered, so judges see it first.
- Error (bad credentials): bad banner above fields: "Wrong username or password." Never say which one.
- Locked/disabled account: bad banner "This account is turned off. Ask the placement office."
- Phone: card fills width with 16px margin, no shadow.
- Remove the "Role-Based Authentication" heading.

### 7.2 Change password `/change_password` (`change_password.html`)
- Forced first login: no sidebar, centered card like login, title "Set a new password", line
  "You are signing in for the first time. Pick a password only you know."
- Normal: inside shell, title "Change password", single card max width 560px.
- Fields: "Current password", "New password", "Type the new password again". Names unchanged.
- Live checklist under new password (14px, check icon turns `--ok-600` when met): at least 8 characters,
  a number, a letter, not the same as the old one.
- Button: "Save new password". Success flash: "Password changed."

### 7.3 Settings `/settings` (`settings.html`)
Title "Settings", subline "Your account and this device."
Cards, stacked full width:
1. "Account": detail list (username, role, last sign-in) + secondary button "Change password".
2. "Display": text size select (Normal / Large; Large scales `--t-body` to 17px), stored in `localStorage`.
3. Student only: "Your data": line "Download everything the app keeps about you as a JSON file." + secondary
   button "Download my data" → `/profile/my_data`.
4. Developer only: link card to "API docs" (`/docs`) and "System info" (`/system_info`).

### 7.4 Tickets list `/tickets` (`tickets/list.html`)
Title "Tickets", subline per role:
student "Report a wrong record or a problem. The placement office replies here." /
officer "Questions and fixes from students and staff." / developer "System problems sent to the developer team."
- Stat row (officer and developer only): Open, In review, Resolved this week, High priority. Student: no stat row.
- Primary action in card head: "New ticket" primary small button. Opens a dialog with fields:
  Title, Category (select), Priority (select: High, Medium, Low), Send to (select `target_role`, staff only),
  Student ID (officer only), Details (textarea). Names unchanged.
- Filter chips above the table: All, Open, In review, Resolved, Closed (single select).
- Table columns: Ticket (#id + title, title is the row link) 40%, Category 15%, Priority 12%, Status 15%,
  Updated 18%. Officer/developer add "From" after Ticket. Remove "Target Team" column for students.
- Priority badge: High = bad, Medium = warn, Low = info. Status badge colors: Open = info, In review = violet,
  Resolved = ok, Closed = neutral (`--royal-50`/`--muted`).
- Empty state: see 5.14 example.
- Demo data rule: no ticket titled "Audit Test…" may exist in the demo DB.

### 7.5 Ticket detail `/tickets/<id>` (`tickets/view.html`)
Title "Ticket #{id}", subline = ticket title.
Main row: primary card "Conversation" (timeline 5.19, reply form at bottom: textarea "Your reply",
staff-only checkbox "Internal note (students can't see this)", button "Send reply"); side card "Details"
(detail list: Status badge, Priority badge, Category, From, Sent to, Opened, Last update).
Staff only, under details in the same side card: "Update status" select + "Resolution note" textarea +
primary "Save status". Student sees status read-only.

### 7.6 API docs `/docs` (`api_docs.html`)
Developer and officer only in nav (developer: More sheet). Swagger UI stays vendored. Wrap it in one full-width
card. Override Swagger's top bar colors to `--royal-900`, font to Manrope. Title "API docs", subline
"The /api/v1 endpoints other college systems can call."

### 7.7 System info `/system_info` (`system_info.html`)
Developer only. Title "System info". Table card: Model 30%, Job 40% (column renamed from "Capabilities"),
Status 30% (badge Active / Missing). Plus a stat row: RAM in use, Documents indexed, Records tables, Uptime.

## 8. Student pages

Bottom nav (5 slots, no More): Home, Drives, Circulars, Tickets, Profile.
Sidebar order: Home, My profile, Drives, Circulars, Tickets. Footer: Settings, Log out.
Help card: title "Something wrong in your record?", line "Tell the placement office. They fix it and reply here.",
button "Report a mistake" → opens the profile discrepancy form (8.2).

### 8.1 Home `/` (`index.html`, student branch)
Follows the reference artboard exactly.
- Top bar: "Good morning, {first name}", date subline.
- Hero: context "Placement year {yyyy–yy}", heading "Ask about drives, rules or your own record",
  input placeholder "For example: am I eligible for the Infosys drive?", button "Ask",
  chips: 3 most-asked questions from the last 7 days (fallback: "Attendance rule", "Backlog policy", "Interview dress code").
- No mode tabs, no model picker, no top-k select, no source checkboxes for students. Hidden fields keep defaults.
- Stat row (4): Drives open (this month), You are eligible for ({n} drives, badge "{n} of {m}"),
  Closest deadline (date, badge company name), Open tickets (count, badge "In review" if any).
  Never CGPA or backlogs here (they appear in the rule table and profile).
- Main row:
  - Primary: the latest answer card. Eligibility questions render as verdict + rule table (5.10, 5.11).
    Other questions render as answer card (5.12). Before any question today: empty state "Ask your first
    question" / "Answers come only from your college's files and your own record."
  - Side: "How you match each drive": one progress bar (5.13) per open or upcoming drive, max 5, sorted by
    deadline; partly met rows show the reason line. Footer link "See all drives".
- Table card "Your recent questions": Question 46%, Answered by 18% ("Rule check" or "Your files"),
  Time 14%, Status 22% (Writing answer / Checked / Not sure, check source / Files don't say). Row click
  reopens that answer in the primary card. Max 5 rows, "See all" link.

### 8.2 My profile `/profile` (`profile.html`)
Title "My profile", subline "What the placement office has on record for you."
- Main row:
  - Primary card "Record": detail list (5.18) of exactly these 10 fields, in this order: Roll no, Name,
    Department, Batch, CGPA, Active backlogs, 10th mark, 12th mark, Attendance, Placement status.
    Labels come from one field map in `src/config.py` (**NEW**: `STUDENT_FIELDS`, label + order + hidden).
    Never show `id`, `updated_at`, `deleted_at`, duplicate columns, or raw column names.
    Placement status shows "Placed at {company}" or "Not placed yet", once.
  - Side card "Report a mistake": field select "Which field is wrong?" (the same 10 labels), textarea
    "What is the correct value, and what proves it?", primary "Send to placement office".
    Hidden inputs `category`, `priority` unchanged. Under it, list of this student's open record tickets
    (title + status badge), or nothing.
- No stat row (would repeat the record).
- Footer link in the record card: "Download my data" → `/profile/my_data`.

### 8.3 Drives **NEW** `/drives` (`drives.html`)
Data from `/api/v1/match/student/<student_id>` (the same matcher as eligibility answers).
Title "Drives", subline "Every drive this year and how you match."
- Filter chips: All, Eligible, Partly met, Not eligible, Closed.
- Card grid `repeat(auto-fill, minmax(300px, 1fr))`, gap 24px. Drive card: company name h2, badge
  (Eligible / Partly met / Not eligible / Closed), deadline line with sky badge, progress bar (5.13),
  "See rules" secondary small button opening a dialog with the rule table (5.11) for that drive.
- Empty: "No drives yet" / "New drives show up here when the placement office adds them."

### 8.4 Circulars `/documents` (`documents.html`, student view)
Title "Circulars", subline "Notices and rules shared by the placement office."
- Search field above the list (filters by title, client side).
- Table card: Title 55% (link opens `/documents/view/<file>`), Type 15% (PDF, Word, Sheet), Added 15%, Pages 15%.
- Students see only Public files. No upload, delete, visibility or chunk columns.
- File titles: shown from a clean title (strip `sample_public_`, underscores, extension). Full name in `title` attr.

### 8.5 Tickets: see 7.4 and 7.5.

## 9. Placement officer pages

Bottom nav: Home, Students, Matcher, Tickets, More.
More sheet: Circulars and files, Accounts, Recycle bin, Activity log, API docs.
Sidebar order: Home, Students, Matcher, Circulars and files, Accounts, Tickets, Recycle bin, Activity log.
Footer: Settings, Log out.
Help card: title "Add this year's students", line "Import a CSV from the college office.", button
"Import students" → Accounts page import card.

### 9.1 Home `/` (placement branch)
- Top bar greeting.
- Hero: context "Placement year {yyyy–yy}", heading "Ask about any student, drive or circular",
  placeholder "For example: how many CSE students have no backlogs?", button "Ask".
  Below the input: tabs (5.17) "Ask", "Check a claim", "Search only" (maps to hidden `mode`).
  Model and top-k selects are removed for officers.
- Stat row: Students on record, Eligible for at least one drive (from the matcher, same rules as students),
  Placed so far, Open tickets. "Drive eligible" must come from the matcher, never a separate count.
- Main row: primary = latest answer card (5.12; SQL-based answers show a small "From student records" badge
  in the head and a collapsed "Show the query" ghost button); side = "Drives this month": list of drives
  with eligible count, deadline badge, link to matcher pre-filtered.
- Table card "Recent questions": same columns as student home, plus "Asked by" for shared logins.

### 9.2 Students `/admin/students` (`admin_students.html`)
Title "Students", subline "Add, fix or remove student records."
- Card head actions: primary "Add student" (opens dialog form), secondary "Export CSV" (`/admin/students/export`).
- Filter row: search (name or roll no), Department select, Status chips (All, Placed, Not placed, Has backlogs).
- Table card: Roll no 14%, Name 24%, Department 16%, CGPA 10% (right), Backlogs 10% (right), Status 14% (badge),
  Actions 12% ("Edit" ghost, "Delete" ghost in `--bad-700`).
  CGPA cell color: ≥ 7.5 ok text, 6–7.49 warn text, < 6 bad text, plus the number (color is extra, not the signal).
- Add/Edit dialog: fields in this order with these labels: "Roll no (required)", "Full name (required)",
  "Department", "CGPA (0 to 10)", "Active backlogs", "Placement status", "Placed at (company)" (shown only when
  status = Placed). Field names unchanged. Button "Save student".
- Delete: dialog "Move {name} to the recycle bin?", line "You can restore it for 30 days.", danger "Move to recycle bin".

### 9.3 Matcher `/matcher` (`matcher.html`)
Title "Matcher", subline "See who fits a drive, or which drives fit a student."
- Tabs: "By company" | "By student".
- By company: Company select + primary "Find eligible students". Result: verdict box "{n} students eligible"
  + rule card (the company's rules as a plain list) + table: Student 30%, Fit 20% (progress bar mini, 6px),
  Rules met 15%, Skill gaps 35% (chips, non-clickable look = badges).
- By student: Roll no input + primary "Find eligible drives". Result: one row per company with verdict badge,
  rules met, skill gaps.
- Export button in result card head: "Export CSV".

### 9.4 Circulars and files `/documents` (officer view)
Title "Circulars and files", subline "Upload notices and data. Choose who can see each file."
- Upload card (top): drop zone (5.8), Visibility select ("Public: students and staff", "Internal: staff only"),
  primary "Upload". Accepted types line: "PDF, Word, Excel, CSV. Max 25 MB each."
- Table card: Name 40%, Kind 12% (Document / Data table), Size 14% ("12 pages" or "312 rows"),
  Visibility 14% (badge Public/Internal), Actions 20% ("Make internal"/"Make public" ghost, "Delete" ghost red).
- Remove "Total Chunks" for officers (developer index page has it).
- Delete confirm: dialog, "Move {file} to the recycle bin?".

### 9.5 Accounts `/admin/users` (`admin_users.html`)
Title "Accounts", subline "Student and staff sign-ins."
- Main row: primary "Import students" card (drop zone for CSV, help line "Columns: roll no, name, department…",
  primary "Import"); side "Create one account" card (Username, Role select, Student ID shown only when
  role = Student, Initial password with generate button). Buttons: "Create account".
- After import: ok banner "{n} accounts created" + table of temporary passwords with "Copy all" button and
  warn line "Give these out once. Students must change them at first sign-in."
- Table card "All accounts": Username 24%, Role 14% (badge), Student ID 14%, Status 14% (Active/Disabled),
  Must change password 14% (Yes/No), Created 20%. Remove the internal "ID" column.

### 9.6 Recycle bin `/admin/recycle_bin` (`recycle_bin.html`)
Title "Recycle bin", subline "Deleted items stay here for 30 days."
Two table cards stacked: "Students" (Roll no, Name, Deleted, By, Days left (badge: ≤ 5 days = warn), Restore)
and "Files" (File, Visibility, Deleted, By, Days left, Restore). "Restore" is a secondary small button.
Empty state per card.

### 9.7 Activity log `/audit_logs` (`audit_logs.html`)
Officer sees own portal only. Title "Activity log", subline "Who did what, and when."
Filters: date range, user search, action select. Table: Time 18%, User 16%, Role 12% (badge), Action 22%
(plain words: "Asked a question", "Edited a student", "Uploaded a file"), Details 32% (one line, ellipsis,
full text in an expand row). Remove Endpoint and IP columns for officers.

## 10. Developer pages

Rule: no student names, records or document contents anywhere. Show counts, file names and masked text only
(as today).
Bottom nav: Dashboard, Debug, Eval, Tickets, More.
More sheet: Index, Logs, Users, Config, Backups, Danger zone, API docs, System info.
Sidebar order: Dashboard, Debug, Eval, Index, Logs, Users, Config, Backups, Tickets, Danger zone (last, with
`--bad-700` icon). Footer: Settings, Log out.
Help card: title "See what a user sees", line "Open the app as the demo student or officer.", button
"View as…" → opens a menu with "Demo student" / "Demo officer".

### 10.1 Dashboard `/dev` (`dev/dashboard.html`)
Title "Developer dashboard", subline "Health of this install."
- Stat row: RAM in use (MB of limit, badge ok/warn at 80%), Avg answer time (last 50), Documents indexed,
  Open dev tickets.
- Main row: primary "Services" card: table Service 40% / Status 30% (badge) / Detail 30% for Ollama, embedder,
  NLI checker, Whisper, database. Side "View as" card: two secondary buttons "View as demo student",
  "View as demo officer" (forms unchanged).
- Table card "Recent errors": Time, Endpoint, Message (masked), Count.

### 10.2 Debug `/dev/debug` (`dev/debug.html`)
Title "Query debugger", subline "Run a question and see each step. Answers are masked."
- Hero (allowed here): heading "Trace a question", input group with question + Role select ("As student",
  "As officer") + "Run".
- Three cards in order, full width: "Route" (detail list: route chosen, confidence, time per stage as a
  horizontal stacked bar with legend), "Top chunks" (table: Source 22%, Page 8%, BM25 10%, Dense 10%,
  Text (masked) 50%; developer tables may scroll sideways on phone), "Answer and fact check" (answer card 5.12
  with trust number shown).

### 10.3 Eval `/dev/eval` (`dev/eval.html`)
Title "Evaluation", subline "Run the test questions against the live pipeline."
- Form card: Split select (Dev, Test), Limit number, primary "Run evaluation". Busy state shows progress steps.
- Stat row from last run: Accuracy, Precision at 3, Hallucination rate (lower is better; warn if > 0.10),
  Abstain correct (x of y), Median time.
- Table card "Last run: {time} ({split})": ID 10%, Type 14%, Route 14%, Result 14% (Pass/Fail badge),
  Seconds 10% (right), How 38%. Filter chips: All, Failed only.

### 10.4 Index `/dev/index` (`dev/index.html`)
Title "Search index", subline "What is indexed. Names and counts only."
- Card head primary: "Rebuild index" → confirm dialog ("Rebuilding takes about {n} minutes. A backup is made first.").
- Two table cards: "Documents ({n})": File 40%, Visibility 15%, Chunks 15% (right), Size 15% (right), Source 15%.
  "Records tables ({n})": Table 30%, Rows 15% (right), Columns 55% (chips "name (type)").

### 10.5 Logs `/dev/logs` (`dev/logs.html`)
Title "Logs", subline "Masked request and action log."
Filters: level chips (All, Errors, Warnings), user search, date. Table (scrolls sideways on phone):
Time, User, Role, Action, Endpoint (monospace 13px allowed here only), Status (badge), Detail.

### 10.6 Users `/dev/users` (`dev/users.html`)
Title "Staff accounts", subline "Officers and developers. Students show as a count only."
- Stat row (3): Students (count), Officers, Developers.
- Side-by-side: primary table card "Staff": Username 28%, Role 16% (badge), Status 16%, Last sign-in 20%,
  Actions 20% (Role select + "Save" small, "Turn off"/"Turn on" ghost). Side card "Add a placement officer":
  Username, Password, "Create officer".
- Turning off the last developer is blocked: bad banner "At least one developer must stay active."

### 10.7 Config `/dev/config` (`dev/config.html`)
Title "Config", subline "Settings read at start-up. Secrets are hidden."
Cards grouped by area (Models, Retrieval, Trust check, Paths, Security). Each card is a detail list; secret
values show "Set" / "Not set" badges, never the value.

### 10.8 Backups `/dev/backups` (`dev/backups.html`)
Title "Backups", subline "Saved copies of accounts, records and the index. 10 most recent are kept."
- Main row: primary "Create backup" card (Reason field, primary "Create backup"); side "Restore" card
  (Backup select, Reason, Password, typed confirm "RESTORE", danger "Restore this backup", warn banner
  "Restoring replaces current data and rolls back the activity log to that time.").
- Table card "Backups ({n})": Time 20%, Who 14%, Reason 30%, Size 12% (right), Hash 24% (first 12 chars, monospace).

### 10.9 Danger zone `/dev/danger` (`dev/danger.html`)
Title "Danger zone", subline "Wipes data. A backup is taken first."
One card with bad banner at top "This deletes all documents, the index and imported records."
Fields: Password, typed confirm "RESET". Danger button "Reset database". Confirm dialog repeats the warning.

### 10.10 Tickets, API docs, System info: see 7.4–7.7.

## 11. View-as mode (developer)

When `session.view_as` is set:
- Shell shows the target role's nav (student or officer subset from `VIEW_AS_PLACEMENT_PERMISSIONS`).
- A sticky banner (info kind, but `--royal-900` bg and white text) sits at the top of the content column,
  above the top bar: "You are viewing the app as the demo {student|officer}. Changes are real." + white button
  "Stop viewing" (POST `/dev/view_as/stop`).
- User chip shows the demo account with a small "Viewing as" badge.
- Phone: banner stays at the top, 1 line, button text "Stop".

## 12. Error pages (`errors/403.html`, `404.html`, `500.html`)
No sidebar if signed out; shell if signed in. Centered card max width 520px, 48px icon in tint circle.
- 403: title "You don't have access to this page", line "Your role can't open it. Go back home or ask the
  placement office.", primary "Go home".
- 404: title "This page doesn't exist", line "Check the address, or go back home.", primary "Go home".
- 500: title "Something broke on our side", line "Try again. If it keeps happening, raise a ticket for the
  developer team.", primary "Try again" (reload), secondary "Raise a ticket".
No error codes in big type; show "Error 404" as 13px `--muted` under the title.

## 13. Words (copy rules)

- Plain verbs, sentence case, no jargon for student/officer (see section 1 list).
- Button = action + object: "Save student", "Upload files", "Create backup". The toast uses the past tense
  of the same words: "Student saved", "Files uploaded", "Backup created".
- Errors say what happened and what to do. No "Oops", no "Sorry".
- Dates: `22 Dec` in lists, `Thursday, 17 December 2026` in the top bar, `22 Dec 2026, 9:40 AM` in logs.
  Times in local time.
- Numbers: CGPA one decimal (`8.2`), percents whole (`91%`), money `₹25,000`.
- Placeholders start with "For example:".

## 14. Accessibility checklist (every page must pass)

- Text contrast ≥ 4.5:1 (large ≥ 3:1). The tokens in 3.1 pass when used as listed; do not put `--muted` on tints.
- Every input has a `<label>`. Every icon-only button has `aria-label`. Decorative SVG `aria-hidden="true"`.
- Headings in order: one h1 (top bar title), h2 for cards, h3 inside cards.
- Keyboard: Tab reaches everything in visual order; focus ring always visible; Escape closes menus,
  sheets, dialogs.
- `aria-live="polite"` on the answer area and progress steps; `role="alert"` on error banners.
- Landmarks: `<nav aria-label="Main">`, `<main>`, `<header>`.
- Zoom to 200% without sideways scroll (except developer log tables).
- Touch targets ≥ 44px (chips 36px allowed).

## 15. Responsive checklist per page

Test every page at 375×812, 768×1024, 1366×768, 1440×900:
- 375: bottom nav, 1-column everything, stat cards 2 per row (`minmax(150px,1fr)`), tables stacked (5.7),
  hero padding 20px, forms full width.
- 768: icon rail, stat cards 2 per row, main row stacks (side card under primary), tables normal.
- 1366/1440: full sidebar, 4 stat cards in a row, main row side by side.
- No text cut off, no overlap, no horizontal page scroll, bottom nav never covers content.

## 16. Build order and done criteria

1. Tokens, fonts, icons, `app.css` components, `src/nav.py`, base.html shell (desktop, tablet, phone nav).
2. Login, change password, errors.
3. Student pages (8.1 to 8.4) incl. `STUDENT_FIELDS` and `/drives`.
4. Officer pages (9.1 to 9.7).
5. Developer pages (10.1 to 10.9) and view-as banner.
6. Tickets and settings.
7. Clean demo data (no test tickets, clean file names, no stray student files).

A page is done when: it matches this file; all existing tests pass; the T01–T27 manual cases still pass;
it passes sections 14 and 15; and no raw hex, inline style or font size below 13px is in its template.
Commit one page group per commit, safety tag before each group (`pre-ui-<group>`), no push.
