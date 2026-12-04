# Dispatcharr Multiview

> Dispatcharr plugin that combines multiple channel streams into a single tiled MPEG-TS output. Define named layouts, pick your channels, and each layout appears as a standard M3U channel you can open in any player.

Requires Dispatcharr 0.34.0 or later with plugin settings saves that preserve plugin-managed keys. Older Dispatcharr installations can use an earlier Multiview release. Some early 0.34 development images overwrite those keys and are not supported.

## Support

This project is maintained in my spare time. If it's saved you some headaches, a tip is always appreciated.

[![ko-fi](https://ko-fi.com/img/githubbutton_sm.svg)](https://ko-fi.com/sethwv)

---

> **Before any stream will play:** open the plugin settings page and run the **Install PyAV** action. This downloads the media engine the compositor depends on. Streams return a 503 until installation completes. A successful installation reloads the plugin to refresh its settings and may interrupt active streams. PyAV is stored in durable plugin data. After the first successful install, the plugin remembers your consent and checks for the required version in the background at startup. Previously installed versions are retained when the required version changes.

---

## Plugin pages (experimental)

This experimental version uses Dispatcharr plugin pages instead of a separate
web dashboard. It requires a Dispatcharr build with plugin UI contract 1.
Enable the plugin and acknowledge its plugin frontend capability. Use the
Layouts, Style Editor, Active Multiviews, and Backup & Restore pages in the plugin sidebar. Use
native plugin configuration for global settings. Active
multiviews refresh every 5 seconds while the page is visible. After
changing layouts, regenerate the M3U and EPG.

The style editor supports custom static tiles, rows, grids, positioning,
resizing, alignment, ordering, and a channel-count preview. Configuration
Style import and export support JSON files without embedded background images.
Backup and restore accept current and legacy Multiview JSON backups. Background
image files are not included in backups or style exports, and style files with
embedded images are not imported. Existing saved image references are preserved,
and the API retains its existing background endpoints.
No separate dashboard port or login is needed; the stream service still uses
port 9292 internally.

### API access

Enable **API Access** in native settings to use the `/api/` endpoints on port
9292. Access is disabled by default. The `/dash/api/` compatibility path and
any previously configured custom API mount path also work. The mount path is
no longer shown in native settings. The standalone dashboard is not restored.

Send an active Dispatcharr administrator's user API key in the `X-API-Key`
header or as `Authorization: ApiKey <key>`. Dispatcharr's API key validation,
failed-attempt limits, and UI network-access rules apply. Existing JWT bearer
tokens remain supported for compatibility and grant full API access without
an additional administrator-role check. Enable and expose this API only for
trusted clients and networks, and use HTTPS through a trusted reverse proxy for
remote access. For example:

```bash
curl -H "X-API-Key: $DISPATCHARR_API_KEY" http://localhost:9292/api/streams
```

Read configuration, channels, fields, and streams with `GET /api/config`,
`/api/channels`, `/api/fields`, and `/api/streams`. Regenerate the M3U and EPG
with `POST /api/refresh`, or restart active streams with `POST /api/streams/restart`.

---

## How it works

Each `/stream/{n}` request spawns a dedicated Python worker process with no gevent overhead, giving the compositor real OS threads and full CPU parallelism:

- Each source channel is decoded in its own thread using PyAV. Frames are scaled and selected against a source-PTS clock at the configured output frame rate.
- Software profiles composite tile frames onto a numpy YUV420p canvas. Hardware profiles automatically use matching FFmpeg CUDA, QSV, or VAAPI composition filters when available, then encode CBR MPEG-TS for the plugin's gevent server to stream.
- Source channels are fetched through Dispatcharr's internal live proxy so they appear in stream stats and respect stream profiles.
- A per-channel PTS rate limiter ensures playback stays at realtime regardless of how fast the host machine or source proxy delivers packets. Audio is aligned to the video PTS clock at startup and the audio buffer is flushed on reconnect to keep lip-sync stable.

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
| Channels | Classic layouts use one selector per tile; regex layouts use a maximum match count. Max 4 recommended. |
| Audio Source | Single channel or All Channels (one AC3 track per tile) |
| EPG fields | Title, subtitle, categories for the guide entry |

**Layout styles:**

- **Auto Grid:** tiles arranged in a square-ish grid sized from channel count.
- **Featured:** channel 1 fills the left portion (at least 60% of width); remaining channels stack on the right.
- **Top Featured:** channel 1 fills a full-width strip across the top (at least 60% of height); remaining channels sit in a row at the bottom.

**Channel selection modes:**

- **Classic:** open a layout card and add or remove channel rows in tile order. Use the arrows to reorder them. Audio and EPG options refresh with the saved layout.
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
- EPG categories are comma-separated tags (e.g. `Sports, News`) written to the XMLTV `<category>` field. EPG apps use these for colour coding.
