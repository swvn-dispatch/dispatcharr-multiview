# Dispatcharr Multiview

> Dispatcharr plugin that combines multiple channel streams into a single tiled MPEG-TS output. Define named layouts, pick your channels, and each layout appears as a standard M3U channel you can open in any player.

Requires Dispatcharr 0.34.0 or later with plugin settings saves that preserve plugin-managed keys. Older Dispatcharr installations can use an earlier Multiview release. Some early 0.34 development images overwrite those keys and are not supported.

## Support

This project is maintained in my spare time. If it's saved you some headaches, a tip is always appreciated.

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/sethwv)

---

> **Before any stream will play:** open the plugin settings page and run the **Install PyAV** action. This downloads the media engine the compositor depends on. Streams return a 503 until installation completes. A successful installation reloads the plugin to refresh its settings and may interrupt active streams. PyAV is stored in durable plugin data. After the first successful install, the plugin remembers your consent and checks for the required version in the background at startup. Previously installed versions are retained when the required version changes.

---

## Dashboard

A mobile-friendly PWA is served at `http://<host>:9292/dash/`. Log in with your Dispatcharr credentials to edit all plugin settings and manage active streams without opening the Dispatcharr admin UI.

**Disabled by default.** Enable it via the **Web Dashboard** setting on the plugin settings page, then reload the plugin (or restart Dispatcharr) for the change to take effect.

- **Settings** auto-save as you change them.
- **Active Multiviews** button (top bar) shows running streams; per-layout reload and per-channel reconnect are available.
- The plugin settings pane includes **Reload All Active Multiviews** for reloading every running compositor without opening the dashboard.
- **Refresh** regenerates the M3U and EPG and triggers a Dispatcharr sync.
- Click the logo (top-left) for links to this repo and Ko-fi support.

Add `9292:9292` to your `docker-compose.yml` ports to expose the dashboard.

The dashboard SPA (`src/dash/ui/`) is React + Mantine, and shares its theme, header bar, login screen, confirm modal, and settings-panel components with the `source-switch` plugin's dashboard via a separate package, `@swvn-dispatch/dispatch-ui-kit`. See [that package's README](https://github.com/swvn-dispatch/plugins/blob/main/ui-kit/README.md) for the component list and local-testing instructions.

```bash
cd src/dash/ui
npm install   # needs a personal GitHub Packages PAT — see ui-kit README
npm run dev
```

---

## How it works

Each `/stream/{n}` request spawns a dedicated Python worker process with no gevent overhead, giving the compositor real OS threads and full CPU parallelism:

- Each source channel is decoded in its own thread using PyAV. Frames are scaled and selected against a source-PTS clock at the configured output frame rate.
- Software profiles composite tile frames onto a numpy YUV420p canvas. Hardware profiles automatically use matching FFmpeg CUDA, QSV, or VAAPI composition filters when available, then encode CBR MPEG-TS for the plugin's gevent server to stream.
- Source channels are fetched through Dispatcharr's local streaming endpoint so a stream-serving worker manages ownership and cleanup. They appear in stream stats and respect stream profiles. Dispatcharr's client buffer settings control the starting position and recovery. The local request must be permitted by Dispatcharr's stream network access rules. Redirect-mode source channels are not supported.
- A per-channel PTS rate limiter ensures playback stays at realtime regardless of how fast the host machine or source proxy delivers packets. Audio is aligned to the video PTS clock at startup and the audio buffer is flushed on reconnect to keep lip-sync stable.

### Network access for source channels

Multiview requests source channels from Dispatcharr at `127.0.0.1` on `DISPATCHARR_PORT` (default `9191`). The default Streaming Access policy permits this. If you restrict the allowlist, add `127.0.0.1/32` under **Settings > Network Access > Streaming Access** without removing your existing allowed networks. Multiview does not change network settings. Its settings page warns when Dispatcharr's configured policy blocks loopback; reload the plugin to refresh the warning. A 403 in the Multiview logs can also indicate a blocked local request. Custom proxy configurations may require additional troubleshooting.

### Startup failures

Multiview waits up to 30 seconds for MPEG-TS output before returning a successful stream response. Empty, invalid, or timed-out startup output returns HTTP 503 with a `Retry-After` header. Only one worker may start or run for a layout at a time.

Failed starts and streams that end within their first 30 seconds trigger per-layout retry delays of 5 seconds, then 10 seconds. After three consecutive failures, the layout enters a 120-second cooldown. Requests during these delays do not start workers or open source channels, even if the player ignores `Retry-After`. The next request after cooldown can try again; Multiview does not retry on its own. A stream lasting at least 30 seconds clears the failure history when it ends. Normal player disconnects and manual reloads do not count as failures.

Worker cleanup closes its tile requests and stops any remaining encoder processes. Logs include the exit status before a forced kill, the final exit status, and a bounded tail of worker stderr for failed streams. These protections limit the impact of a startup failure; they do not repair a broken GPU driver or encoder configuration.

## Configuration

**Global settings** apply to all layouts:

| Setting | Description |
|---|---|
| Output Resolution | 480p / 720p / 1080p / 4K (3840×2160) |
| Output Frame Rate | 24 / 25 / 30 / 50 / 60 fps |
| Output Bitrate (kbps) | CBR target. 8000 is a good baseline for 1080p; 12000-16000 for noticeably sharper tiles. |
| Encoder Preset | ultrafast (lowest CPU) through slow (highest quality). Ultrafast recommended for live use. |
| Auto-Refresh Interval | Hours between automatic M3U and EPG regeneration. 0 = manual only. |
| Live Multiview Reload | Manual by default. Poll active multiviews every 15s, 30s, 60s, 2m, or 5m and reload only those whose regex matches or stream-affecting settings changed. Reloads briefly interrupt players while Dispatcharr reconnects. |

**Per-layout settings:**

| Setting | Description |
|---|---|
| Name | Shown in the M3U playlist |
| Layout Style | Auto Grid, Featured, or Top Featured (see below) |
| Channel Selection | Classic (dropdowns) or Regex (dynamic match) |
| Channels | Classic layouts use one table row per tile; regex layouts use a maximum match count. Max 4 recommended. |
| Audio Source | Single channel or All Channels (one AC3 track per tile) |
| EPG fields | Title, subtitle, categories for the guide entry |

**Layout styles:**

- **Auto Grid:** tiles arranged in a square-ish grid sized from channel count.
- **Featured:** channel 1 fills the left portion (at least 60% of width); remaining channels stack on the right.
- **Top Featured:** channel 1 fills a full-width strip across the top (at least 60% of height); remaining channels sit in a row at the bottom.

**Channel selection modes:**

- **Classic:** add one row per channel in the native settings table, in tile order. The dashboard retains its channel controls. Native table rows cannot currently be reordered, so change the selected channels to rearrange them. Reload the plugin after changing rows to refresh native audio and EPG channel options; this interrupts active streams.
- **Regex:** enter a pattern (e.g. `TSN\s*\d` or `^CA \|`) matched case-insensitively against channel names. Channels are sorted by channel number. The channel count setting becomes the maximum number of matches to tile.

**Audio source:**

- **Single channel:** one AC3 audio track from the selected tile.
- **All channels:** one AC3 track per tile. Players that support multi-track audio (VLC, Infuse, mpv) can switch between them via the Audio Track menu. Duplicate track labels (e.g. three TSN channels) are auto-numbered: `ts1`, `ts2`, `ts3`.
- **Audio Track Labels:** enabled by default. Generated title and language labels identify multiview audio tracks in compatible players. Disabling them omits generated labels; source metadata cannot be preserved because audio is decoded to raw PCM before it is re-encoded for output.

After saving settings, click **Regenerate M3U** to write `multiview.m3u`, create or update the M3U account, and rebuild EPG data. The Auto-Refresh Interval controls how often this happens automatically.

The refresh runs in the background. Dispatcharr's M3U refresh must succeed before the EPG refresh starts. Requests received during a refresh are combined into a follow-up run. If a known task takes too long, Multiview keeps checking it and resumes automatically after it finishes. If task submission has an uncertain outcome, Multiview stops further refreshes to avoid overlapping work and records the reason in its logs.

**Gather Diagnostics** collects two minutes of per-tile timing and presentation counts from currently running multiviews without restarting playback. The report includes totals and one-second intervals. Open the plugin's **Tasks**, select **View history**, and choose **Download output** for the JSON report. Tile indices are zero-based and follow layout order. The report includes channel names but excludes source URLs and credentials; review it before sharing. If a stream stops during sampling, the report marks it incomplete.

Queue depth is measured after each presentation decision. Enqueue lead compares a frame's PTS to the tile's presentation clock when scaling completes; a negative value means the frame arrived after its target. Encoder pipe write time includes all write time, not just time spent blocked.

## Hardware acceleration

Selecting NVIDIA NVENC, Intel QSV, or Intel/AMD VAAPI automatically attempts GPU tile composition as well as GPU encoding. There is no extra setting. The worker validates the selected device and FFmpeg's required hardware filters at startup. If either is unavailable, it logs the reason and keeps the stream running with the CPU compositor.

With a hardware encoder selected, PyAV also attempts hardware source decoding when the device is supported. The log reports each tile's selected decode path, including a warning when hardware setup falls back to software. A successful hardware container open does not by itself verify that frames are being decoded on the GPU. Source reconnect handling, PTS scheduling, and audio processing remain on the CPU. A custom layout background image also uses the CPU compositor for now, so its letterbox padding remains correct. Check the worker log for `compositor=cuda`, `compositor=qsv`, `compositor=vaapi`, or a CPU fallback reason.

4K output has four times the pixel workload of 1080p. In a four-tile grid, each tile receives a 1920×1080 region. Use capable hardware, hardware encoding/composition where available, and enough output bitrate for the source material.

## Notes

- 4 channels per layout is the recommended maximum; higher counts may not initialise reliably on all hardware.
- Tiles show a channel logo on a black background while the source is connecting or reconnecting. The logo is pulled from Dispatcharr's channel record.
- If a tile's presentation queue stays full while decoded frames are discarded and no frames are displayed, Multiview requests a tile reconnect. This resets its video and audio timing through the normal recovery path and may briefly interrupt that tile.
- EPG categories are comma-separated tags (e.g. `Sports, News`) written to the XMLTV `<category>` field. EPG apps use these for colour coding.
