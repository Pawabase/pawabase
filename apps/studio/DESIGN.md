# Pawabase Cloud web: design system

Studio and the dashboard are styled with **Tailwind CSS only**. There is one stylesheet, `src/index.css`, and no other `.css` files of
our own (React Flow's library stylesheet is the one import from a package). Do not add CSS files.

## Where things live

| What | Where |
|---|---|
| Tailwind, design tokens (`@theme`), light theme, bare-element defaults, keyframes | `src/index.css` |
| Shared components with named variants | `src/ui/` (exported from `src/ui/index.js`) |
| Dashboard-only frames (app bar, public pages, sign-in frame) | `src/components/Shell.jsx`, `Public.jsx`, `AuthFrame.jsx` |
| Studio frame (top bar, sidebar, page column) | `src/studio/components/Layout.jsx`, `TopBar.jsx` |

`src/studio/components/ui.jsx` and `src/components/ui.jsx` re-export `src/ui` so older imports keep working; the dashboard's version
only changes `PageHead` (in the page column, not a full-width bar) and `when` (dates after a day).

## Tokens

Use the token names, never raw colours or `var(--…)` in class strings when a utility exists.

- **Surfaces**: `canvas` (page: plain near-black in dark) · `chrome` (top bar, sidebar) · `surface` (a card's tray) · `panel` (the raised panel inside a tray) · `raised` (heads) · `float` (menus, popovers) · `control` (a secondary button's face) · `sunken` (wells, tracks) · `field` (inputs)
- **Lines**: `line` (hairline) · `line-strong` (control and divider borders) · `edge` (the outline round trays) · `line-hover` · `field-line` · `field-line-hover`
- **Shadows**: `shadow-panel` (the only raised surface) · `shadow-button` / `shadow-button-primary` · `shadow-nav` (the chosen sidebar link) · `shadow-float` · `shadow-sheet`; `shadow-tray` is none on purpose
- **Text**: `fg` · `muted` · `faint`
- **Brand**: `brand` · `brand-hover` · `brand-press` · `brand-fg` (orange text) · `brand-soft` · `brand-line` · `on-brand`
- **Status**: `ok` · `warn` · `danger` · `info`, each with `-soft`. Status colours mean a state, never decoration.
- **Chart series**: `series-1` … `series-6`, for telling kinds apart in a chart; identity only.
- **Washes**: `hover` · `press` · `overlay`
- **Radius**: `rounded-chip` (6) · `rounded-control` (8) · `rounded-card` (10)
- **Sizes**: `h-control` (32) · `h-control-sm` (28) · `h-row` (44) · `h-bar` (52, the top bar)
- **Spacing**: `gutter` (24, 16 on narrow screens) · `inset` (18, inside containers) · `inset-y` (16) · `section` (24, between dashboard regions)
- **Type**: `text-2xs` 11 · `text-caption` 11.5 · `text-xs` 12 · `text-ui-sm` 12.5 · `text-ui` 13 · `text-body` 13.5 · `text-base` 14 · `text-heading` 15 · `text-title` 16
- **Motion**: `ease-smooth` (the landing page's curve) and `animate-enter` / `fade` / `drop` / `lift` / `sheet` / `settle` / `roll` / `grow` / `breathe`; the page loader (`PageLoader`) draws the mark in dots with `gather` / `ripple` / `orbit`

Dark is the default; light is `:root[data-theme="light"]`, with a `light:` variant for the rare piece that differs.

## Components (`src/ui`)

| Component | Variants and notes |
|---|---|
| `Button`, `buttonClass()` | `variant`: primary (the page's main action) · secondary (default) · ghost · danger · link. `size`: md · sm · lg · icon · icon-sm. Primary and secondary are Clerk's: a solid face, a hairline ring, a light top edge and a gloss that brightens on hover |
| `Card`, `Section` | after Clerk's: a flat tray carrying the head (title, description, actions; or `head` for a card's own tabs), and the body on a raised panel inside it; `flush`/`bleed` for a table or list edge to edge. A Card with no head is the panel alone (a tray round a bare panel reads as a doubled border), so every table card gets a title. Inside a `Section`, `Field` or `Sheet`, `Segmented` renders as radio options |
| `PageHead`, `PageBody`, `Toolbar` | Studio: `PageHead` is a full-width bar; the page column pads its regions in by the gutter (so a settings column's `mx-auto` centres it), 16px apart, fading up in turn; `data-bleed` regions reach out to the full width |
| `Tabs`, `PageTabs`, `SideMenu`, `Segmented` | one indicator slides to the chosen item (`useInk`) |
| `Field`, `Input`, `PasswordField` (show/hide eye), `Textarea`, `SearchInput`, `Select`, `Switch`, `Choices`, `TagInput`, `KeyValue`, `JsonInput` | bare `<input>`/`<select>`/`<textarea>` also get the field look from the base layer |
| `Badge`, `Status`, `ProjectState` | `tone`: neutral · ok · warn · danger · info · brand · outline; states still moving pulse; a state change plays its entrance |
| `Alert`, `ErrorNote` | `tone`: info · ok · warn · error |
| `Table` (+ `th`, `td`, `tr` classes) | sorting, paging, CSV export; `framed` for a page's main list |
| `Dialog`/`Modal`, `Sheet`, `Popover`, `MenuHead`/`MenuList`/`MenuEntry`/`MenuAction`/`MenuFoot`, `ToastProvider`, `SaveBar` | two dialogs, nothing docks to the side. **Small** (`Modal`, `Dialog`, `Sheet size="small"`): a centred box for a short form or a question, a flat tray with the head and buttons and the form on a raised panel. **Big** (`Sheet`, `Modal size="large"`/`wide`/with tabs): full width, rising from the bottom and stopping short of the top, a grab handle, the Pawabase mark and a divider before the title, Esc beside close. Its body is one centred 720px column (fields and sections stay compact; head, tabs and footer line up with it); `wide` uses the full 1180px column for records with tables and timelines (a request trace, a row, history). A container inside a panel draws flat (`Nested`) so frames never stack |
| `Empty`, `EmptyState` (icon drawn in dots), `Skeleton`, `Spinner`, `Loading`, `Tile`, `Figure(s)`, `IconTile` (`tone="brand"`: orange icon in a bordered square), `CopyText`, `CodeBlock`, `IdChip`, `Sparkline` (pixel-drawn line over a dotted area, a dot on the latest value), `Ticker` | |
| `DotGlyph` (`src/ui/texture.jsx`) | an icon drawn in lit orange dots, as the website draws its shield; for empty states |
| `Avatar`, `UpgradeButton` (`src/ui/bar.jsx`); `BarFrame`, `BarBrand`, `AccountCluster`, `crumbButton` (`src/components/Bar.jsx`) | the one top bar: the dashboard and Studio share the frame, brand, breadcrumb pills and account cluster. `AccountCluster` is an orange `UpgradeButton` (a soft pass of light, a flickering bolt) for managers of a Free-plan organization, then the profile menu: initials, first name and a chevron (with a dot when something needs attention), opening name, email, plan and role, an upgrade card, Notifications (Studio's advisor), Account, Organization, an Appearance switch (Light / Dark) and Sign out. The theme and the advisor bell are no longer separate bar buttons, and neither is the terminal (⌘J or the dock) |
| `PlanetLoader`, `DotSpinner`, `DotProgress` (`src/ui/loader.jsx`) | the one loader, in dots: the planet gathering itself (`PageLoader` at 96px; `Skeleton`/`Loading` at 44px for any region), nine chasing dots for anything small (`Spinner`; a `Button` shows it while `busy` or disabled with a "Saving…" label, in place of its icon), and the dotted strip under Studio's top bar while a page loads |
| `LiveMark`, `celebrate(message)` / `Fireworks`, `SetupCells` (`src/ui/loader.jsx`, `src/ui/celebrate.jsx`) | the top bars' logo, which every 20 s on one page-wide beat (and on hover) dissolves into dots that fly back together; dot fireworks for a moment worth marking (a project becoming ready): two-shell bursts with splits and glitter, then the dots gather into the planet over the message and break apart; a small field of dots, like an activity graph, filling in a wave, for something still being set up (a new project's service address) |

## Rules

- Add a variant to a component in `src/ui` rather than restyling it in a page; pages use utilities for layout.
- Parent-styles-children utilities (`[&_b]:…`) are for markup a page generates in a loop; prefer putting classes on the element.
- `@utility` in `index.css` is only for HTML we do not write: the email being edited (`mail-sheet`, ProseMirror) and React Flow's canvas (`flow-theme`).
- Motion: things enter by fading up a few pixels; a change of state moves; nothing bounces or lifts on hover; reduced motion turns it off.
- A dashboard's main view is one rounded board whose regions (figures, chart, lists) join on hairlines inside it; a separate concern (API keys) is its own rounded card below, 16px apart. Figures carry a `Sparkline` and their change on the previous period.
- The Studio guide (`Tour.jsx`) uses the same language: a plain dimmed backdrop (no dots over the page; the user found them too busy), a pulsing dashed spotlight halo, a mono step counter with dotted progress and a dotted step icon, and the planet on its guide list; finishing every guide fires the fireworks.
- The Studio frame (top bar, sidebar, terminal, guide) is mounted once (`StudioFrame` in Layout.jsx, rendered by entry.jsx); each page's `<Layout>` only publishes its title/crumbs/subnav and portals its content into the frame slot, so a page change swaps the content and never rebuilds the chrome.
- Anything loading uses the dot loaders above, never grey bars or a spinning ring.
- Fills are flat, never gradients. Chart areas are dotted in the series colour; empty states may use a `DotGlyph`.
- Colour: orange is the one accent (primary actions, focus); the chosen tab's underline is white, as Clerk's; selection and hover are neutral washes.
- Depth: only the panel inside a tray is raised (outline, light top edge, short shadow). Trays, page regions and the frame carry no shadow.
- The sidebar is 272px: plain-word links, faint icons, the chosen page a raised pill (`shadow-nav`); a page's own pages hang off a line, the chosen one marked by a short white bar on it.

## Typography roles

Pages name a role, never numbers. Roles bundle size, weight, leading and tracking (defined in `src/index.css`).

| Role | Class | Use |
|---|---|---|
| Hero | `type-hero` (38) | marketing only |
| Display | `type-display` (28) | landing greetings |
| Page title | `type-page-title` (22) | one per page |
| Section title | `type-section-title` (16) | card and panel titles |
| Heading | `type-heading` (15) | sub-headings, dialog titles |
| Body | `type-body` (13.5) | reading text |
| UI | `type-ui` (13) | rows, cells, inputs |
| Label | `type-label` (13/550) | form labels, column headers |
| Button | `type-button` (13/550) · `type-button-sm` (12.5/550) | every button; `Button` applies it, nothing else sets a button's text |
| Caption | `type-caption` (11.5, muted) | hints, meta |
| Overline | `type-overline` (10, caps) | rare group labels |
| Mono | `type-mono` (12.5) | ids, code, values |

Raw sizes (`text-[13px]`) and radii (`rounded-[7px]`) are not allowed: use the token names (`text-ui`, `rounded-control`). `rounded-hair` (3) is for tiny bars and dots.

## Enforcement

`npm run check:ui` counts raw font sizes, radii, shadows, colours, hand-rolled `<button>`/`<table>` and arbitrary weights. Existing debt is frozen in `scripts/ui-baseline.json`; new debt fails. When you fix debt, run `node scripts/check-ui.mjs --update` so the baseline only shrinks.
