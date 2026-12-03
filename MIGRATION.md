# Multiview plugin pages migration

This document describes the experimental copy in `multiview-plugin-pages` and
its differences from the original Multiview project. It is a migration record,
not a claim that the experiment is ready for production. The original project
at `/Users/seth/Development/multiview` was not modified.

## Goal and scope

Replace the separate web dashboard with pages inside Dispatcharr, remove the
standalone dashboard and its `@swvn-dispatch/dispatch-ui-kit` dependency, and
retain the Multiview streaming backend. Native Dispatcharr plugin configuration
continues to manage global settings and Multiview layouts. Plugin pages provide
custom style editing and active stream controls.

The installable experimental ZIP is in Downloads as
`multiview-plugin-pages-experiment.zip`. This document is in the source folder,
not in that ZIP, which contains the plugin files from `src/`.

## Dispatcharr requirements

The experiment requires a Dispatcharr build containing:

1. Plugin frontend contract 1, including sandboxed iframe rendering, local JSX
   modules, the `ui.runAction()` and `ui.notify()` bridge, and plugin sidebar
   navigation.
2. Hidden action metadata support, so page-only actions do not appear as
   buttons in the native Overview. Hiding is presentation only, not access
   control.
3. The `dynamic_fields` manifest opt-in, which makes saved custom styles appear
   in the native configuration without reloading the plugin service.

The manifest still says `min_dispatcharr_version: v0.34.0`, but that version
number alone does not guarantee these experimental features. An older build may
ignore the frontend, expose the hidden actions, or fail to refresh style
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
| Authentication | Separate dashboard login, tokens, and dashboard HTTP API | Existing Dispatcharr authentication and declared action bridge |
| Configuration | Dashboard controls plus native plugin settings | Native plugin settings for global settings, layout definitions, and channel selection |
| Custom styles | Dashboard style builder | Plugin page with a simplified interactive style editor |
| Active streams | Dashboard modal with polling and stream controls | Plugin page with polling and stream controls |
| Build | Vite dashboard build with npm dependencies and GitHub Packages access | No dashboard build or UI-kit package; Dispatcharr compiles the raw JSX |
| Dashboard exposure | Optional dashboard mount and public port mapping | Dashboard routes removed; port 9292 remains for the internal stream service |

## Manifest and page contract

`src/plugin.json` keeps manifest version 2 and declares:

- `frontend.entry`: `ui/App.jsx`.
- `styles`: the **Layout Editor** page.
- `streams`: the **Active Multiviews** page.
- `dynamic_fields: true`: requests fresh dynamic native configuration fields
  when Dispatcharr lists the plugin.
- Four hidden page actions: `page_data`, `page_style`, `page_streams`, and
  `page_stream_command`.

The entry receives `{ page, ui }`. `React` and Mantine are supplied by the
host. The page imports only plugin-local JSX and JavaScript modules; it does
not import packages from npm at runtime. The plugin frontend capability is
inferred from the manifest's frontend declaration.

## Frontend files

- `src/ui/App.jsx` chooses the current page, calls the action bridge, reports
  errors, and renders active streams.
- `src/ui/StyleEditor.jsx` implements the custom style list and editor.
- `src/ui/styleResolve.js` contains the existing pure geometry resolution
  logic used for the editor preview.

The host renders pages in an opaque-origin iframe. The frontend does not use a
Dispatcharr token or call the old HTTP dashboard API directly. Actions are
still subject to Dispatcharr's authentication, authorization, and declared
manifest action checks.

### Custom layout editor

The editor can add, name, edit, and remove custom styles. It supports static
tiles, automatic rows, and automatic grids. Elements can be moved and resized
on a canvas or adjusted numerically, reordered, and configured with alignment,
row direction, and an optional maximum tile count. A preview resolves a chosen
channel count using the shared geometry logic. Edits are saved explicitly;
canceling leaves the stored style unchanged.

The style action validates element types, geometry, alignment, maximum counts,
and basic size limits before saving. Existing style-level metadata, including
an existing `background_image` reference, is preserved when a style is edited.
A style with no elements is not offered as a selectable layout style by the
native configuration.

This editor is a simplified replacement, not a feature-identical port. It does
not include the original snapping controls, built-in style previews, style
import/export, background image upload, or background image management. The
experiment preserves existing background references but does not provide a way
to add, replace, preview, or remove them in the editor.

### Active multiviews

The page lists active layouts and their channels. It can request a layout
reload or a specific channel reconnect. It refreshes every 30 seconds while
the browser tab is visible, refreshes when the tab becomes visible again, and
clears its timer on unmount. A local in-flight guard avoids overlapping page
snapshot requests. A reload or reconnect is a request, not proof that playback
has recovered.

Polling uses a synchronous, read-only plugin action. Each request goes through
the plugin worker, so this is not a server push subscription and does not
create a new task subscription system. A worker timeout does not cancel work
already running on the server.

## Backend changes

`src/page_actions.py` implements the narrow operations used by the pages:

| Action | Purpose |
| --- | --- |
| `page_data` | Return custom styles and their stored order. |
| `page_style` | Add, save, or remove a custom style. |
| `page_streams` | Request an active stream snapshot from the service. |
| `page_stream_command` | Request a layout reload or channel reconnect. |

`src/__init__.py` dispatches these actions to `page_actions.py`. `page_style`
uses the existing configuration storage functions and returns the existing
`_dispatcharr.refresh: ui` directive after a successful change. Dispatcharr then
fetches plugin metadata again. With `dynamic_fields: true`, the plugin's
`get_fields()` runs using current saved settings, allowing the native layout
style selector to include saved custom styles without restarting the service.
The Dispatcharr refresh behavior is opt-in for each plugin; other plugins
continue using their cached discovery-time fields.

The Multiview service lives in a different process from the plugin action
worker. `src/server.py` therefore has a narrow `/internal/page-streams`
endpoint used by the two stream actions over loopback. It accepts only the
supported commands and validates layout IDs and channel indices. The route is
loopback-only, accepts JSON POST requests, and rejects requests carrying an
`Origin` header. It is not a general browser-facing API or broker.

The streaming service, compositor, M3U and EPG generation, native settings,
PyAV installation, existing diagnostics, and existing visible plugin actions
remain in the experimental source. Existing saved settings are not
intentionally reset by this migration. Testing an upgrade against a real
installation is still necessary before relying on that behavior.

## Removed dashboard and dependency changes

- Removed `src/dash/`, including its standalone API, authentication handlers,
  static assets, and React/Vite dashboard source.
- Removed dashboard and API route handling from the Multiview service.
- Removed the dashboard enable and mount-path fields from native configuration.
  Previously saved values are not explicitly deleted from the settings record.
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
- Use the native settings page to create and edit Multiview layouts and select
  the resulting custom style. Regenerate the M3U and EPG when appropriate.
- Style list updates read and write the existing settings registry. Concurrent
  edits from multiple clients have not been verified end to end; back up
  plugin settings before experimenting on important data.
- The experiment does not reproduce the PWA's separate login, offline/PWA
  behavior, backup import/export, drag-and-drop layout ordering, or the full
  original style-builder feature set.
- Hidden actions are callable through the authenticated plugin action API;
  they must not be treated as private endpoints or a security boundary.
- The copied `package.sh` packages `src/` directly and no longer builds the
  dashboard. The Downloads ZIP was also rebuilt directly from `src/`.

## Validation performed

- The experimental Python unit suite passed 184 tests, with 7 skipped, after
  the page and polling changes.
- A headless Chromium fixture loaded the real plugin iframe runtime with mocked
  action responses, opened the custom editor, saved a style with two elements,
  and verified that the active-stream page refreshed on its timer.
- Dispatcharr's installer accepted an earlier build of the experimental ZIP;
  the latest ZIP was rebuilt from the current source and checked for archive
  integrity.
- Focused Dispatcharr tests cover opt-in dynamic field rebuilding, the cached
  fallback, manifest field policies, and the existing action bridge.
- Full integration with a live Dispatcharr database, Redis, Celery worker,
  managed Multiview service, and real streams has not been verified in this
  environment. PostgreSQL and Redis were unavailable during validation.

Before deploying beyond an experiment, verify installation and upgrades on a
suitable test instance, acknowledge capabilities, create and select a custom
style, save configuration, and exercise live reload and channel reconnect with
real streams. Verify existing styles and backgrounds, multiple workers,
concurrent edits, and failure handling as well.
