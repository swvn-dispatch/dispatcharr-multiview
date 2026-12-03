# Multiview plugin pages migration

This document describes the experimental `feat/plugin-pages` branch and its
differences from the original Multiview project. It is a migration record,
not a claim that the experiment is ready for production. The original `dev`
checkout remains separate from this branch's worktree.

## Goal and scope

Replace the separate web dashboard with pages inside Dispatcharr, remove the
standalone dashboard and its `@swvn-dispatch/dispatch-ui-kit` dependency, and
retain the Multiview streaming backend. Native Dispatcharr plugin configuration
continues to manage global settings. Plugin pages provide layout and channel
configuration, custom style editing, and active stream controls. The legacy
HTTP API remains available for existing integrations.

The experiment is maintained on the `feat/plugin-pages` branch. Run
`./package.sh` from the repository root to create an installable ZIP. This
document is not included in that ZIP, which contains files from `src/`.

## Dispatcharr requirements

The experiment requires a Dispatcharr build containing:

1. Plugin frontend contract 1, including sandboxed iframe rendering, local JSX
   modules, the `ui.request()`, `ui.runAction()`, and `ui.notify()` bridge, and plugin sidebar
   navigation.
2. The plugin-scoped page command bridge and worker handler.
3. The `dynamic_fields` manifest opt-in and `ui.downloadFile()` bridge for
   refreshed native configuration and file exports.

The manifest still says `min_dispatcharr_version: v0.34.0`, but that version
number alone does not guarantee these experimental features. An older build may
ignore the frontend, lack the command bridge, or fail to refresh style
options. Use a build containing the relevant plugin-page changes.

Enable Multiview and acknowledge the inferred `plugin_frontend` capability.
Pages are available to administrators for enabled plugins. Plugin Python still
runs as trusted server-side code. The iframe isolates browser storage, cookies,
and the host DOM, but it does not isolate Python or make an untrusted plugin
safe to install.

## Before and after

| Area | Original project | Experimental copy |
| --- | --- | --- |
| Dashboard | Separate React/Mantine PWA on the Multiview HTTP service | Raw JSX pages hosted inside Dispatcharr |
| Authentication | Separate dashboard login, tokens, and dashboard HTTP API | Existing Dispatcharr authentication and plugin command bridge |
| Configuration | Dashboard controls plus native plugin settings | Native global settings; layouts and channels use the plugin page |
| Custom styles | Dashboard style builder | Plugin page with a simplified interactive style editor |
| Active streams | Dashboard modal with polling and stream controls | Plugin page with polling and stream controls |
| Build | Vite dashboard build with npm dependencies and GitHub Packages access | No dashboard build or UI-kit package; Dispatcharr compiles the raw JSX |
| Legacy API | Dashboard-associated API, disabled by default | Existing API handlers remain, disabled by default for new installs; dashboard assets removed |

## Manifest and page contract

`src/plugin.json` keeps manifest version 2 and declares:

- `frontend.entry`: `ui/App.jsx`.
- `layouts`: the **Layouts** page.
- `styles`: the **Style Editor** page.
- `streams`: the **Active Multiviews** page.
- `backup`: the **Backup & Restore** page.
- `dynamic_fields: true`: requests fresh dynamic native configuration fields
  when Dispatcharr lists the plugin.
- A `handle_ui_request` method for page commands. These are not manifest actions.

The entry receives `{ page, ui }`. `React` and Mantine are supplied by the
host. The page imports only plugin-local JSX and JavaScript modules; it does
not import packages from npm at runtime. The plugin frontend capability is
inferred from the manifest's frontend declaration.

## Frontend files

- `src/ui/App.jsx` chooses the current page, calls the command bridge, reports
  errors, and renders active streams.
- `src/ui/LayoutEditor.jsx` implements layout and channel editing.
- `src/ui/StyleEditor.jsx` implements the custom style list and editor.
- `src/ui/StylePreview.jsx` renders the layout and style card previews.
- `src/ui/BackupPage.jsx` provides backup export and confirmed restore.
- `src/ui/styleResolve.js` contains the existing pure geometry resolution
  logic used for the editor preview.

The host renders pages in an opaque-origin iframe. The frontend does not use a
Dispatcharr token or call the old HTTP dashboard API directly. Actions are
still subject to Dispatcharr's authentication, authorization, and declared
frontend capability checks. Declared actions remain separately available.

### Layouts page

The Layouts page displays compact preview cards with an Edit view for each
layout. It adds, removes, and reorders layouts and edits their settings.
It uses the existing dashboard-compatible field projection to provide classic
channel selectors, regex settings, style selection, audio, and EPG fields.
Style selection uses a compact dropdown with a preview computed by the
compositor's geometry code for the layout's channel count. Custom styles that
cannot cover that count show the Auto Grid fallback. Classic channels use
addable and removable rows, with arrow buttons for reordering. Reordering and
removing rows preserve the selected audio row identity when possible. Row edits
include a stable row ID so a stale page cannot remove or change a different
channel after another client reorders rows. Updates are computed and applied under the
existing settings database row lock. Changes to layout order queue the existing
M3U and EPG regeneration action; if queuing fails, the page reports that the
layout was saved but regeneration needs attention.

Native plugin configuration no longer exposes the layout count or per-layout
fields. The public `build_plugin_fields()` default and its `dashboard=True`
projection remain available, so legacy API consumers continue to receive the
original layout field metadata.

### Custom style editor

The editor can add, name, edit, and remove custom styles. It supports static
tiles, automatic rows, and automatic grids. Elements can be moved and resized
on a canvas or adjusted numerically, reordered, and configured with alignment,
row direction, and an optional maximum tile count. A preview resolves a chosen
channel count using the shared geometry logic. Edits are saved explicitly;
canceling leaves the stored style unchanged.

The style command validates element types, geometry, alignment, maximum counts,
and basic size limits before saving. Existing style-level metadata, including
an existing `background_image` reference, is preserved when a style is edited.
A style with no elements is not offered as a selectable layout style by the
Layouts page.

This editor is a simplified replacement, not a feature-identical port. It does
not include the original snapping controls, background image upload, or
background image management. The editor can import a single style or a style
registry and export individual styles as JSON. Embedded background images are
not imported or exported; attempting to import a style with one is rejected.
Existing background references are retained when editing a saved style.

### Backup and restore

The Backup & Restore page exports the previous dashboard's nested JSON shape
and accepts both that shape and its legacy flat backup shape. Restoring requires
confirmation and replaces the existing layout and style registry. Layout IDs
are regenerated and settings are written under the configuration row lock.
The restore queues M3U and EPG regeneration and reports a failure to queue it.

Channel IDs are specific to a Dispatcharr installation. Missing IDs are cleared
when the channel catalog is available, but matching numeric IDs can refer to
different channels on another installation, so review every restored selection.
Background files are not bundled. References in a backup are retained and may
not resolve on another installation. Backups can also include sensitive plugin
settings and the legacy API enablement setting; review files before sharing or
restoring them.

### Active multiviews

The page lists active layouts and their channels. It can request a layout
reload or a specific channel reconnect. It refreshes every 5 seconds while
the browser tab is visible, refreshes when the tab becomes visible again, and
clears its timer on unmount. A local in-flight guard avoids overlapping page
snapshot requests. A reload or reconnect is a request, not proof that playback
has recovered.

Polling uses a synchronous, read-only plugin command. Each request goes through
the plugin worker, so this is not a server push subscription and does not
create a new task subscription system. A worker timeout does not cancel work
already running on the server.

## Backend changes

`src/page_actions.py` implements the narrow operations used by the pages:

| Command | Purpose |
| --- | --- |
| `layouts.list` | Return the existing layout field projection and values. |
| `layouts.edit` | Add, remove, reorder, or update a layout or reorder channels. |
| `styles.list` | Return custom styles and their stored order. |
| `styles.edit` | Add, save, or remove a custom style. |
| `styles.import` | Validate and import style JSON with new IDs. |
| `streams.list` | Request an active stream snapshot from the service. |
| `streams.command` | Request a layout reload or channel reconnect. |
| `backup.export` | Export settings, layouts, and styles in the dashboard backup format. |
| `backup.restore` | Validate and restore a current or legacy backup. |

`src/__init__.py` dispatches these commands from `handle_ui_request` to `page_actions.py`. `styles.edit`
uses the existing configuration storage functions and returns the existing
`_dispatcharr.refresh: ui` directive after a successful change. Dispatcharr then
fetches plugin metadata again. With `dynamic_fields: true`, the plugin's
`get_fields()` runs using current saved settings without restarting the service.
The Layouts page independently fetches current style options when it loads.
The Dispatcharr refresh behavior is opt-in for each plugin; other plugins
continue using their cached discovery-time fields.

The Multiview service lives in a different process from the plugin command
worker. `src/server.py` therefore has a narrow `/internal/page-streams`
endpoint used by the two stream commands over loopback. It accepts only the
supported commands and validates layout IDs and channel indices. The route is
loopback-only, accepts JSON POST requests, and rejects requests carrying an
`Origin` header. It is not a general browser-facing API or broker.

The streaming service, compositor, M3U and EPG generation, native settings,
PyAV installation, existing diagnostics, and existing visible plugin actions
remain in the experimental source. Existing saved settings are not
intentionally reset by this migration. Testing an upgrade against a real
installation is still necessary before relying on that behavior.

## Removed dashboard and dependency changes

- Removed the static PWA assets and React/Vite dashboard source. The original
  `src/dash/api.py` handlers are retained for API compatibility.
- Removed dashboard asset serving while retaining the original `/api/` and
  configured mounted API paths behind the existing `dash_enabled` setting.
- Native settings label `dash_enabled` as **Legacy API Access** and retain the
  mount-path setting. The default remains disabled, and existing stored values
  preserve their meaning. The `dashboard=True` field projection keeps the old
  field metadata for legacy API clients.
- Removed the dashboard build from `package.sh`.
- Removed the GitHub Packages Node setup and registry token from the copied
  release workflows.
- Replaced the dashboard documentation in `README.md` with plugin-page usage.
- The experiment no longer needs `@swvn-dispatch/dispatch-ui-kit`, the old
  dashboard npm dependencies, or a GitHub Packages PAT to package the plugin.

The service still listens for internal streaming and control traffic. Removing
the dashboard does not mean the plugin no longer needs its managed service,
`network_listener` capability, PyAV, or other declared backend capabilities.

## Data, compatibility, and operational caveats

- Custom styles continue to use `multiview_custom_layouts` and
  `multiview_custom_layouts_order`. Existing style background references are
  retained when saving a style, but background management is absent.
- Use the Layouts page to create and edit Multiview layouts and select a
  custom style. Regenerate the M3U and EPG when appropriate.
- The legacy API preserves origin/main token behavior, which accepts valid
  access tokens without a separate administrator-role check. It is disabled
  by default; expose it only to trusted clients and networks.
- Style list updates read and write the existing settings registry. Concurrent
  edits from multiple clients have not been verified end to end; back up
  plugin settings before experimenting on important data.
- The experiment does not reproduce the PWA's separate login, offline/PWA
  behavior, drag-and-drop layout ordering, or the full
  original style-builder feature set.
- Commands are callable through the authenticated plugin command API; they
  must not be treated as private endpoints or a security boundary.
- The copied `package.sh` packages `src/` directly and no longer builds the
  dashboard.

## Validation performed

- The experimental Python unit suite exercises the page operations, settings
  locking, legacy API routes, background path safety, and existing backend code.
- A headless Chromium fixture loaded the real plugin iframe runtime with mocked
  command responses, opened the custom editor, saved a style with two elements,
  edited a layout, and verified that the active-stream page refreshed on its timer.
- Dispatcharr's installer accepted an earlier experimental ZIP. The latest
  layout and legacy API changes still require live installation testing.
- Focused Dispatcharr tests cover opt-in dynamic field rebuilding, the cached
  fallback, manifest field policies, and the plugin command bridge.
- Full integration with a live Dispatcharr database, Redis, Celery worker,
  managed Multiview service, and real streams has not been verified in this
  environment. PostgreSQL and Redis were unavailable during validation.

Before deploying beyond an experiment, verify installation and upgrades on a
suitable test instance, acknowledge capabilities, create and select a custom
style, save configuration, and exercise live reload and channel reconnect with
real streams. Verify existing styles and backgrounds, multiple workers,
concurrent edits, and failure handling as well.
