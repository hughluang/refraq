# refraq UI: Console Dashboard

## 1. Purpose

This document defines the visual, structural, and interaction rules for the **Management Console** home dashboard (`/console`) and its observation windows: the 12-column coordinate grid, the shared window frame (`WidgetFrame`), typographic and numeric hierarchy, exception-only semantic coloring, the closed set of five content archetypes, container-query density tiers, and the separation between view mode and edit mode.

It does not define **Console Navigation**, paged Offset Page collection tables, or record authoring forms. It does not define which **Permission**s authorize a domain read endpoint.

Related boundaries:

- `docs/ui-console-layout.md`
- `docs/ui-console-interaction.md`
- `docs/ui-console-record-form.md`
- `docs/business-management-console.md`
- `docs/api-contracts-console.md`
- `docs/business-service-health.md` (the `metadata_mcp_health` window and `/console/services/metadata` use the archetypes in §5)

## 2. Canvas Frame And Grid Geometry

1. **Page shell.** Console home renders inside `PageChrome` with `fill={false}`. The `PageChrome` content region (`data-page-scroll`) is the sole vertical scroller for the dashboard canvas. Windows and the grid container never compute `100vh - N`.
2. **Page heading.** The page title is the resolved **Site Branding** product mark (`h1`, visual token `h2`), matching `docs/ui-console-layout.md`. The dashboard (`dashboard`, `/console`, `dashboard:read`) is the only module in Workbench (`workbench`). It has no horizontal module links or grid of module shortcut cards. Use the sidebar to switch workspaces or the command palette to open a module directly.
3. **Desktop 12-column coordinate grid.** At the `md` breakpoint (`62em`) and wider, the canvas is a 12-column CSS Grid (`grid-template-columns: repeat(12, minmax(0, 1fr))`) with `gap: var(--mantine-spacing-md)` and fixed row unit `--dashboard-row-height: 5.25rem` (`grid-auto-rows: var(--dashboard-row-height)`). Each placed window occupies `grid-column: (x + 1) / span w` and `grid-row: (y + 1) / span h`, with `0 <= x < 12`, `x + w <= 12`, and zero overlapping rectangles.
4. **Responsive collapse.** Between `sm` (`48em`) and `< md`, windows flow in a 6-column grid where widths `w <= 6` span 3 or 6 columns proportionally and `w > 6` span all 6 columns. Below `sm`, the canvas collapses to a single-column vertical stack (`grid-template-columns: minmax(0, 1fr)`) with intrinsic row height, ordered deterministically by `(y ASC, x ASC, id ASC)`.

## 3. Window Frame Anatomy

Every dashboard window renders inside one shared container (`WidgetFrame`, `frontend/src/components/observation/WidgetFrame.tsx`). Domain window modules supply data and archetype props; they do not render their own outer card chrome.

### 3.1 Outer Surface

- `border: 1px solid var(--mantine-color-default-border)`
- `border-radius: var(--mantine-radius-sm)`
- `background: var(--mantine-color-default)`
- `display: flex; flex-direction: column; min-width: 0; min-height: 0; overflow: hidden`
- No drop shadow in resting view mode. Elevation (`box-shadow: var(--mantine-shadow-sm)`) applies only to the window actively dragged or resized in edit mode.

### 3.2 Header Row

The header row has a fixed minimum height of `2.5rem`, `padding: var(--mantine-spacing-xs) var(--mantine-spacing-md)`, and `border-block-end: 1px solid var(--mantine-color-default-border)`.

1. **Title cluster (left).** Renders the window title (`font-size: var(--mantine-font-size-sm)`, `font-weight: 600`, single-line ellipsis) followed by an optional scope qualifier (`font-size: var(--mantine-font-size-xs)`, `color: var(--mantine-color-dimmed)`) naming the bound **Source**, **Business Entity**, **Data Channel**, or **Business Domain**. Do not place decorative module icons in front of every window title.
2. **Utility cluster (right, view mode).** Holds at most two compact controls: an optional `StatusBadge` (including the freshness marker from `docs/ui-console-interaction.md` §7 when background refresh fails) and at most one subtle `ConsoleLink` (`font-size: var(--mantine-font-size-xs)`) that opens the full module view or filtered collection.
3. **Edit cluster (right, edit mode).** Replaces view-mode navigation links with the drag handle, an optional Configure action (`ActionIcon` `size="sm"` opening `FormDialog` for parameterized windows), and a Remove action (`ActionIcon` `size="sm"`).

### 3.3 Body And Frame States

The window body sets `flex: 1; min-height: 0; container-type: inline-size`. Every window resolves to one of five mutually exclusive body states:

| State | Condition | Presentation |
| --- | --- | --- |
| `loading` | Initial fetch with no cached data | Geometry-matched skeleton matching the window's primary archetype; header stays visible |
| `unloaded` | Initial fetch failed with no data to retain | Centered clickable `StatusBadge` (`status.unloaded`) that retries that window's query without failing sibling windows |
| `unconfigured` | Multi-instance window requires a target (`table_name`, `channel_id`, `source_id`) not yet chosen | One-sentence prompt and a secondary button that opens the window's `FormDialog` |
| `empty` | Query succeeded with zero items or zero active anomalies | Quiet neutral confirmation line (`--mantine-color-dimmed`); never uses danger or warning color |
| `ready` | Data present (including stale data retained across a refresh) | One or two composed archetypes from §5 |

## 4. Typography, Numerals, And Semantic Color

### 4.1 Tabular Numerals And Type Scale

The dashboard root sets `font-variant-numeric: tabular-nums` so counts, percentages, durations, and timestamps align vertically and never shift horizontal layout on refresh.

| Role | Token | Size / Weight / Line-Height | Usage |
| --- | --- | --- | --- |
| Hero KPI reading | `headings.sizes.h2` | `26px` / `600` / `1.35` | Single-metric `kpi_only` window or primary headline total |
| Partition metric | `fontSizes.xl` | `20px` / `600` / `1.4` | `StatStrip` cell value |
| Primary row text & window title | `fontSizes.sm` | `14px` / `400` (`600` title) / `1.45` | `SignalList` subject link, `DataPeek` cell, window heading |
| Label, unit, & secondary meta | `fontSizes.xs` | `12px` / `400` / `1.4` | Metric caption, unit suffix, timestamp, axis tick (`--mantine-color-dimmed`) |

Labels use natural sentence case (or natural Chinese phrasing in `zh-CN`). Tracked all-caps eyebrow labels (`text-transform: uppercase; letter-spacing: ...`) are not used inside windows.

### 4.2 Exception-Only Semantic Color

Color on an operational surface carries signal only when routine states stay quiet:

1. **Nominal and healthy states stay neutral.** Counts, labels, borders, and healthy endpoint or service readings (`Serving`, `Ready`, `Vector`) use `--mantine-color-text`, `--mantine-color-dimmed`, and `--mantine-color-default-border`. Do not paint healthy numbers green or wrap every nominal service reading in a colored badge.
2. **Semantic tones mark exceptions and active work.**
   - `--refraq-tone-danger`: a Data Channel whose Channel Monitoring status is `unhealthy`, failed **Job** or **Source** collection run, unreachable API or **MCP endpoint**, broken mirror link, delivery fault, or exceeded capacity ceiling. A historical channel failure that has recovered does not keep this tone.
   - `--refraq-tone-warning`: a Data Channel whose Channel Monitoring status is `attention`, delayed recovery, stale Source collection or mirror, lexical search fallback when vector indexing is degraded, pending **Business Entity** Profile View compilation (`ENTITY_ACCESS_PENDING`) or combination-cap breach, expiring **User PAT**, pending federated identity awaiting claim, or storage approaching threshold (`>= 80%`).
   - `--refraq-tone-running`: actively executing **Job**, **Channel Run**, Source collection, Profile View regeneration, or indexing pass.
   - `--refraq-tone-info` / `--mantine-primary-color-filled`: neutral throughput/utilization series, request-rate lines, and interactive focus rings.
3. **Zero color literals.** Stylesheets and components consume only `productTheme.ts` CSS variables (`--mantine-color-*`, `--refraq-tone-*`), preserving parity across light and dark schemes (`frontend/src/compositionRules.test.ts`).

## 5. Content Archetypes

Domain windows compose only the following five shared primitives under `frontend/src/components/observation/`. Custom per-window layouts outside this set are forbidden.

| Archetype | Purpose | Structural Rules |
| --- | --- | --- |
| `StatStrip` | 1 to 4 headline metrics | CSS Grid partitioned by `1px solid var(--mantine-color-default-border)` hairline dividers (`HostPage` `.overviewGroup` pattern). Never renders nested bordered cards or shaded boxes inside the window |
| `SignalList` | Actionable exceptions, recent runs, audit events, or recent visits | Single-line rows (`2.125rem` row height) separated by `1px` hairlines: 6px semantic dot (or module icon for recent visits), truncated primary `ConsoleLink`, and right-aligned reason or relative/formatted instant. Slices rows to fit the window's grid height `h` and renders a footer link when truncated; never scrolls internally |
| `MeterList` | Capacity ceilings, semantic coverage, or domain/status shares | Label on the left, tabular value/ratio on the right, and a `6px` flat bar track (`--refraq-tone-neutral-muted`) with threshold-aware fill. No rounded gauge rings or 3D gradients |
| `TrendChart` | Bounded time-series telemetry (host occupancy, mirror throughput, service health) | Responsive inline SVG line chart (`stroke-width: 1.75`), gap breaks at missing intervals (`v: null`), compact legend, pointer readout, and zero entry animation |
| `DataPeek` | Authorized **Business Entity** row preview (`entity:data_read`) | Read-only compact grid (`TABLE_DENSITY`, at most 5 columns). The only archetype permitted to use a bounded vertical scrollport inside a window body |

When a window combines two archetypes (for example `StatStrip` above `SignalList`, or `StatStrip` above `TrendChart`), a `1px solid var(--mantine-color-default-border)` horizontal divider separates them with zero outer margin gap.

## 6. Container Density Tiers

Because operators resize windows freely across 12 columns, responsive adaptation inside a window binds to the window body's inline container size (`@container`), never `@media` viewport breakpoints:

| Tier | Inline Container Width | Adaptation Rule |
| --- | --- | --- |
| `compact` | `< 22rem` (typically `w = 3..4`) | `StatStrip` stacks at most 2 cells; `SignalList` hides secondary timestamps/reasons and keeps status dot + primary link; `TrendChart` hides Y-axis secondary labels; `DataPeek` shows at most 2 key columns |
| `standard` | `22rem` to `< 38rem` (typically `w = 5..7`) | `StatStrip` renders up to 3–4 cells in a 2×2 or 1×4 hairline grid; `SignalList` shows full single-line metadata; `DataPeek` shows up to 4 columns |
| `wide` | `>= 38rem` (typically `w = 8..12`) | `StatStrip` renders 4 inline cells; composite windows may place summary metrics beside `TrendChart` or expand `DataPeek` to 5 columns |

## 7. View Mode And Edit Mode

1. **Header action clusters.** Console home uses `HeaderActions` in `PageChrome`:
   - **View mode (`standard` cluster):** `Refresh` (`variant="default"`) and `Customize` (`variant="light"`). No primary filled button is shown in resting view mode.
   - **Edit mode:** `Add window` (`variant="default"`, opens `WindowPickerDrawer`), `Reset layout` (`variant="subtle"`, `confirm` safety class via `ConfirmActionModal`), `Cancel` (`variant="default"`), and `Save layout` (`HeaderAction` `primary` filled button, bound to `useConsoleMutation`).
2. **Unsaved leave guard.** Entering edit mode and mutating placement, size, window membership, or window `config` marks the page dirty in `LeaveGuardProvider` (`docs/business-management-console.md` §4). Saving or cancelling clears the guard.
3. **Visual cues in edit mode.** Edit mode reveals a subtle 12-column dashed track background (`1px dashed var(--mantine-color-default-border)`) behind the windows, a grab cursor on each window header, east/south/southeast resize handles, and a live `w × h` pill while resizing. Collision resolution pushes overlapping items downward and compacts vertical gaps deterministically.
4. **Keyboard accessibility.** In edit mode, each window's move and resize controls are keyboard-focusable: arrow keys move `x` and `y` by 1 grid unit (`Shift` + arrow keys resize `w` and `h` within `[min, max]`), announced via a polite live region.
5. **Window picker drawer.** Opens on the right (`Drawer`), grouped into the permitted catalog categories, with a search input and an `Added` / instance-count indicator per window definition.

## 8. Forbidden

1. Rendering a grid of **Console Navigation** module shortcuts on Console home.
2. Nesting bordered or shadowed cards inside a `WidgetFrame` (use `1px` hairline dividers instead).
3. Coloring nominal or zero-error counts green, or attaching colored pills to non-exceptional rows.
4. Hard-coding hex, `rgb()`, or `hsl()` colors in dashboard stylesheets or TSX files.
5. Using tracked all-caps eyebrow labels inside windows.
6. Allowing horizontal scrollbars inside any window, or vertical scrollbars inside `StatStrip`, `SignalList`, `MeterList`, or `TrendChart`.
7. Creating bespoke per-module card layouts outside the five archetypes in §5.
8. Triggering multiple uncached N+1 list fetches from a single window instead of binding to a shared query key or a dedicated facets/signals read.
9. Showing drag handles, resize corners, grid guide tracks, or per-window Configure/Remove icons in resting view mode.
10. Sizing window layouts from `@media` viewport width instead of `@container` inline width.
11. Failing the entire Console home page when an individual domain window's read fails.
12. Animating numeric counters, chart paths, or polling refetches (`docs/ui-console-interaction.md` §9).

## 9. Non-Goals

- Third-party widget marketplaces, custom SQL/chart-builder workbenches, or arbitrary iframe embeds.
- Per-User color palettes, custom fonts, or skinning overrides outside the browser light/dark scheme.
- Replacing dedicated module workbenches (such as full log tailing on `/console/jobs` or full Offset Page browsing on `/console/entities/:id`).

## 10. References

- `docs/ui-console-layout.md`
- `docs/ui-console-interaction.md`
- `docs/ui-console-record-form.md`
- `docs/business-management-console.md`
- `docs/api-contracts-console.md`
