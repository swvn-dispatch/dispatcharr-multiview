"""Multiview streaming server.

Routes (gevent pywsgi on the plugin port):

  GET /health                      Health check
  GET /stream/{n}                  Final multiview output for layout n (1-based).
                                   Builds a compositor.Compositor: one ffmpeg
                                   decoder per child -> numpy canvas -> one
                                   encoder -> MPEG-TS.
  GET /internal/realsrc/{channel_id}
                                   Live channel TS from Dispatcharr's proxy (see
                                   dispatcharr.live_stream); read by each tile's
                                   decoder and audio process.

The multiview output is itself a Dispatcharr channel, so Dispatcharr's live proxy
is the single client of /stream/{n} and fans out downstream; no client-sharing
logic is needed here.
"""

import importlib.util
import json
import logging
import math
import os
import re
import signal
import subprocess
import sys
import types
import time
import uuid
from collections import deque
from contextvars import copy_context
from urllib.parse import parse_qs

from . import config as _mvconfig
from . import dispatcharr as _dispatcharr
from . import layouts as _layouts
from . import storage as _storage
from .parameters import resolve_preset
from .regex_order import regex_sort_key

logger = logging.getLogger(__name__)

_FPS_CHOICES = {"24", "25", "30", "50", "60", "30000/1001", "60000/1001"}
TILE_HOLD_SECONDS = 15


def fps_string(settings: dict) -> str:
    v = str(settings.get("output_fps") or "30")
    return v if v in _FPS_CHOICES else "30"


def _parse_resolution(settings: dict) -> tuple:
    try:
        w, h = (int(x) for x in (settings.get("output_resolution") or "1920x1080").split("x"))
        return w, h
    except Exception:
        return 1920, 1080

CHUNK_SIZE = 65536
STARTUP_TIMEOUT = 30
STARTUP_PACKETS = 3
STABLE_STREAM_SECONDS = 30
FAILURE_BACKOFF_SECONDS = 5
CIRCUIT_FAILURES = 3
CIRCUIT_COOLDOWN_SECONDS = 120
EXIT_GRACE_SECONDS = 0.5
KILL_WAIT_SECONDS = 2
STDERR_DRAIN_SECONDS = 0.5
_WORKER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "compositor_worker.py")

_server_instance = None
_dash_api = None
_LIVE_RELOAD_INTERVALS = {"15": 15, "30": 30, "60": 60, "120": 120, "300": 300}
_native_subprocess = None


class _ClosingIterator:
    """Run cleanup even when a WSGI response is closed before first iteration."""

    def __init__(self, iterable, cleanup):
        self._iterator = iter(iterable)
        self._cleanup = cleanup
        self._closed = False

    def __iter__(self):
        return self

    def __next__(self):
        if self._closed:
            raise StopIteration
        try:
            return next(self._iterator)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            close = getattr(self._iterator, "close", None)
            if close:
                close()
        finally:
            self._cleanup()


class _StartupFailure(Exception):
    pass


def _wait_compositor(proc, timeout):
    """Keep expected wait timeouts out of gevent's thread-pool error logger."""
    try:
        return proc.wait(timeout=timeout)
    except (subprocess.TimeoutExpired,
            getattr(_native_subprocess, "TimeoutExpired", subprocess.TimeoutExpired)):
        # The private subprocess module has its own exception classes.
        return None


def _load_dash_api():
    """Load src/dash/api.py using the same file-path loader as other submodules."""
    global _dash_api
    if _dash_api is not None:
        return _dash_api
    import importlib.util
    import sys
    # Derive a stable module name from this module's own name
    parent = __name__.rsplit(".", 1)[0] if "." in __name__ else __name__
    mod_name = f"{parent}.dash_api"
    if mod_name in sys.modules:
        _dash_api = sys.modules[mod_name]
        return _dash_api
    api_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dash", "api.py")
    spec = importlib.util.spec_from_file_location(mod_name, api_path)
    mod = importlib.util.module_from_spec(spec)
    mod.__builtins__ = __builtins__
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    _dash_api = mod
    return _dash_api


def _python_exe() -> str:
    """Path to a real python interpreter for the worker process.

    sys.executable is unreliable inside Dispatcharr's plugin host (it can resolve
    to a non-python launcher), so prefer python3/python on PATH.
    """
    import shutil
    cand = sys.executable
    if cand and os.path.basename(cand).startswith("python"):
        return cand
    for name in ("python3", "python"):
        found = shutil.which(name)
        if found:
            return found
    return cand or "python3"


def _start_compositor(cmd, env):
    """Start a child without gevent's default-loop-only child watcher."""
    from gevent import monkey
    from gevent.fileobject import FileObjectPosix

    # Load a separate copy: gevent patches both Popen and private module globals
    # used by the original class. Avoid patched posix_spawn child watchers too.
    global _native_subprocess
    if _native_subprocess is None:
        spec = importlib.util.spec_from_file_location("_multiview_subprocess", subprocess.__file__)
        native = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(native)
        native._USE_POSIX_SPAWN = False
        # Patched os.close defers pipe closure until the hub runs, but Popen
        # immediately blocks on its exec-error pipe. Use real close only in
        # this private module, before any of its pipes have gevent watchers.
        native_os = types.ModuleType("_multiview_os")
        native_os.__dict__.update(vars(os))
        native_os.close = monkey.get_original("os", "close")
        native_os.waitpid = monkey.get_original("os", "waitpid")
        native.os = native_os
        _native_subprocess = native
    proc = _native_subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=env, bufsize=0,
                                   start_new_session=True)
    try:
        proc.stdin = FileObjectPosix(proc.stdin, mode="wb")
        proc.stdout = FileObjectPosix(proc.stdout, mode="rb")
        proc.stderr = FileObjectPosix(proc.stderr, mode="rb")
    except Exception:
        try:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            from gevent import get_hub
            get_hub().threadpool.apply(_wait_compositor, (proc, KILL_WAIT_SECONDS))
        finally:
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                pipe.close()
        raise
    return proc


def get_server():
    return _server_instance


def set_server(s):
    global _server_instance
    _server_instance = s


def _settings() -> dict:
    return _mvconfig.load_settings()

def _close_db_connections():
    """Release ORM connections opened by this standalone WSGI server."""
    try:
        from django.db import close_old_connections
        close_old_connections()
    except Exception:
        pass


def _live_reload_interval_secs(settings: dict) -> int | None:
    """Return the configured active-stream reload interval, or None for manual."""
    return _LIVE_RELOAD_INTERVALS.get(str(settings.get("live_reload_interval", "manual")))


def _live_reload_signature(cfg: dict) -> dict:
    """Return the worker settings that require a compositor restart to apply.

    Tile names, language labels, and logos are metadata for the current worker.
    They may be supplied by storage backends with changing URLs or labels, but
    do not change which stream is decoded or how the canvas is rendered.
    """
    signature = dict(cfg)
    signature["tiles"] = [
        {key: value for key, value in tile.items() if key not in {"logo", "name", "lang"}}
        for tile in cfg.get("tiles", [])
    ]
    return signature


def _normalized_dash_path() -> str:
    """Return the configured mount path, normalized to e.g. '/dash' (no trailing slash).

    Unlike force-fallback, this always returns a non-empty path -- this
    server also handles /stream/* and /internal/realsrc/* for the actual
    multiview output, so an empty (root-mount) dash_path isn't supported
    here; it would make the dashboard's catch-all static serving swallow
    those routes. Falls back to the default if configured as empty/"/".
    """
    raw = (_settings().get("dash_path") or "/dash").strip()
    if not raw.startswith("/"):
        raw = "/" + raw
    raw = raw.rstrip("/")
    return raw or "/dash"


# --- audio track labeling (unchanged; see lessons OLD notes) ------------------

def _lang_code(name: str) -> str:
    name = re.sub(r'^[A-Z0-9]{2,5}\s*[|–—-]\s*', '', name)
    clean = "".join(c for c in name if c.isalnum() or c == " ").strip()
    words = clean.split()
    if len(words) <= 1:
        return ((words[0] if words else "unk") + "   ")[:3].lower()
    parts = [w if (w.isupper() and len(w) >= 2) else w[0] for w in words]
    return ("".join(parts) + "   ")[:3].lower()


def _deduplicate_lang_codes(names: list) -> list:
    raw = [_lang_code(n) for n in names]
    counts: dict = {}
    for c in raw:
        counts[c] = counts.get(c, 0) + 1
    seen: dict = {}
    result = []
    for code in raw:
        if counts[code] > 1:
            seen[code] = seen.get(code, 0) + 1
            result.append(code[:2] + str(seen[code]))
        else:
            result.append(code)
    return result


def _channel_logo(ch) -> "str | None":
    """URL or path for the channel's logo, passable to av.open()."""
    try:
        if getattr(ch, "logo_id", None) is not None:
            url = ch.logo.url
            if url and isinstance(url, str):
                return url
    except Exception:
        pass
    return None


class MultiviewServer:
    def __init__(self, host: str, port: int, data_dir: str, dispatch_task=None):
        self.host = host
        self.port = port
        self.data_dir = data_dir
        self.storage = _storage
        self.dispatch_task = dispatch_task
        self._service_context = None
        self._server = None
        self.running = False
        self._active_procs: dict = {}  # proc -> layout_n
        self._diagnostic_sample = None
        self._layout_workers = {}  # layout -> reservation token, held through cleanup
        self._worker_sources = {}  # reservation token -> tile request greenlets
        self._layout_failures = {}

    # ------------------------------------------------------------------ WSGI

    def _loopback_only(self, loopback, start_response):
        if not loopback:
            start_response("403 Forbidden", [("Content-Type", "text/plain")])
            return [b"Forbidden\n"]
        return None

    def wsgi_app(self, environ, start_response):
        if self._service_context is None:
            return self._wsgi_app(environ, start_response)
        context = self._service_context.copy()
        response = context.run(self._wsgi_app, environ, start_response)

        def contextual_response():
            iterator = context.run(iter, response)
            while True:
                try:
                    chunk = context.run(next, iterator)
                except StopIteration:
                    return
                yield chunk

        def close_response():
            close = getattr(response, "close", None)
            if close:
                context.run(close)

        return _ClosingIterator(contextual_response(), close_response)

    def _wsgi_app(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        loopback = environ.get("REMOTE_ADDR", "") in ("127.0.0.1", "::1")

        remote = environ.get("REMOTE_ADDR", "")
        loopback = remote in ("127.0.0.1", "::1")

        if path == "/health":
            if deny := self._loopback_only(loopback, start_response):
                return deny
            start_response("200 OK", [("Content-Type", "text/plain")])
            return [b"OK\n"]

        try:
            return self._route(path, loopback, environ, start_response)
        finally:
            # Everything below here can touch Django's ORM (settings, channel
            # lookups, plugin config) outside of Django's own request cycle,
            # which never runs Django's usual request_finished cleanup. Do it
            # ourselves so connections don't accumulate and eventually go stale.
            _close_db_connections()

    def _route(self, path, loopback, environ, start_response):
        # Checked first, unconditionally, so a dash_path that happens to
        # collide with these reserved prefixes can't shadow the plugin's
        # actual streaming endpoints (see _normalized_dash_path's docstring).
        if path == "/internal/diagnostics" or path.startswith("/internal/diagnostics/"):
            if deny := self._loopback_only(loopback, start_response):
                return deny
            method = environ.get("REQUEST_METHOD")
            if path == "/internal/diagnostics" and method == "POST":
                if environ.get("HTTP_ORIGIN") or environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
                    start_response("403 Forbidden", [("Content-Type", "text/plain")])
                    return [b"Forbidden\n"]
                status, data = self.start_diagnostic_sample()
            elif path.startswith("/internal/diagnostics/") and method == "GET":
                status, data = self.diagnostic_sample_status(path.rsplit("/", 1)[-1])
            else:
                status, data = "405 Method Not Allowed", {"error": "method not allowed"}
            start_response(status, [("Content-Type", "application/json"), ("Cache-Control", "no-store")])
            return [json.dumps(data).encode()]
        if path == "/internal/reload":
            if deny := self._loopback_only(loopback, start_response):
                return deny
            if environ.get("REQUEST_METHOD") != "POST":
                start_response("405 Method Not Allowed", [("Content-Type", "text/plain"), ("Allow", "POST")])
                return [b"Method Not Allowed\n"]
            if environ.get("HTTP_ORIGIN") or environ.get("CONTENT_TYPE", "").split(";", 1)[0].strip().lower() != "application/json":
                start_response("403 Forbidden", [("Content-Type", "text/plain")])
                return [b"Forbidden\n"]
            body = json.dumps({"count": self.kill_active_streams()}).encode("utf-8")
            start_response("200 OK", [("Content-Type", "application/json")])
            return [body]

        if path.startswith("/stream/"):
            if deny := self._loopback_only(loopback, start_response):
                return deny
            try:
                layout_id = path.split("/")[2]
            except IndexError:
                start_response("400 Bad Request", [("Content-Type", "text/plain")])
                return [b"Invalid stream index\n"]
            if not layout_id:
                start_response("400 Bad Request", [("Content-Type", "text/plain")])
                return [b"Invalid stream index\n"]
            return self._serve_stream(layout_id, start_response)

        if path.startswith("/internal/realsrc/"):
            if deny := self._loopback_only(loopback, start_response):
                return deny
            raw_id = path[len("/internal/realsrc/"):]
            token = parse_qs(environ.get("QUERY_STRING", "")).get("worker", [None])[0]
            if token is not None:
                return self._serve_worker_source(raw_id, token, start_response)
            return self._serve_realsrc(raw_id, start_response)

        dash_path = _normalized_dash_path()
        is_dash_path = path == dash_path or path.startswith(dash_path + "/") or path.startswith("/api/")
        if is_dash_path and _settings().get("dash_enabled", "disabled") != "enabled":
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [b"Not Found\n"]

        # Redirect the bare mount root (no trailing slash) so the browser's
        # location bar ends in "/" -- the SPA build uses relative asset paths,
        # which resolve against the current document's directory.
        if path == dash_path:
            start_response("302 Found", [("Location", dash_path + "/")])
            return [b""]

        if path.startswith(dash_path + "/api/"):
            return self._handle_api(path[len(dash_path):], environ, start_response)

        if path.startswith(dash_path + "/"):
            sub = path[len(dash_path):] or "/"
            return _load_dash_api().serve_static(dash_path, sub, start_response)

        if path.startswith("/api/"):
            return self._handle_api(path, environ, start_response)

        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"Not Found\n"]

    # --------------------------------------------------------------- handlers

    def _handle_api(self, path, environ, start_response):
        api = _load_dash_api()
        api._server = self  # inject current server so handlers can call kill_active_streams etc.
        if path == "/api/auth/token":
            return api.handle_auth_token(environ, start_response)
        if path == "/api/auth/refresh":
            return api.handle_auth_refresh(environ, start_response)
        if path == "/api/config":
            return api.handle_config(environ, start_response)
        if path == "/api/channels":
            return api.handle_channels(environ, start_response)
        if path == "/api/fields":
            return api.handle_fields(environ, start_response)
        if path == "/api/refresh":
            return api.handle_refresh(environ, start_response)
        if path == "/api/streams":
            return api.handle_streams_list(environ, start_response)
        if path == "/api/streams/restart":
            return api.handle_streams_restart(environ, start_response)
        if path == "/api/styles/preview":
            return api.handle_styles_preview(environ, start_response)
        if path == "/api/styles/background":
            return api.handle_style_background(environ, start_response)
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"Not Found\n"]

    def _serve_stream(self, layout_id: str, start_response):
        retry = self._retry_after(layout_id)
        if retry:
            return self._stream_unavailable(start_response, "Layout is cooling down after worker failures", retry)
        if layout_id in self._layout_workers:
            return self._stream_unavailable(start_response, "Layout already has a starting or active worker", 1)

        # This server runs on one gevent hub. Reserve before any ORM, pipe, or
        # network operation can yield to another request for the same layout.
        token = uuid.uuid4().hex
        self._layout_workers[layout_id] = token
        self._worker_sources[token] = set()
        handed_off = False
        try:
            response, proc = self._launch_stream(layout_id, token, start_response)
            handed_off = proc is not None
            return response
        finally:
            if not handed_off:
                self._release_layout(layout_id, token)

    def _stream_unavailable(self, start_response, reason, retry):
        start_response("503 Service Unavailable", [
            ("Content-Type", "text/plain"), ("Cache-Control", "no-store"),
            ("Retry-After", str(retry)),
        ])
        return [(f"{reason}. Retry in {retry}s; see Multiview worker logs.\n").encode()]

    def _retry_after(self, layout_id):
        state = self._layout_failures.get(layout_id)
        return max(0, math.ceil(state[1] - time.monotonic())) if state else 0

    def _record_worker_failure(self, layout_id):
        failures = min(CIRCUIT_FAILURES, self._layout_failures.get(layout_id, (0, 0))[0] + 1)
        delay = (CIRCUIT_COOLDOWN_SECONDS if failures >= CIRCUIT_FAILURES
                 else FAILURE_BACKOFF_SECONDS * 2 ** (failures - 1))
        self._layout_failures[layout_id] = (failures, time.monotonic() + delay)
        logger.warning("Multiview layout %s failed (%s consecutive failures); retry blocked for %ss",
                       layout_id, failures, delay)
        return delay

    def _release_layout(self, layout_id, token):
        self._close_worker_sources(token)
        if self._layout_workers.get(layout_id) == token:
            self._layout_workers.pop(layout_id, None)

    def _close_worker_sources(self, token):
        # Remove the token before yielding so late HTTP requests cannot join
        # while existing source generators run their client-removal finally blocks.
        sources = self._worker_sources.pop(token, set())
        if not sources:
            return
        import gevent

        for source in sources:
            source.kill(block=False)
        gevent.joinall(list(sources), timeout=1)
        if any(not source.ready() for source in sources):
            logger.warning("Multiview worker %s still has tile requests finishing cleanup", token)

    def _launch_stream(self, layout_id, token, start_response):
        logger.debug(f"Stream request: layout {layout_id}")
        try:
            tiles, layout, audio_source = self._resolve_layout(layout_id)
        except LookupError as e:
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [str(e).encode()], None
        except Exception as e:  # noqa: BLE001
            logger.error(f"Layout {layout_id} error: {e}", exc_info=True)
            start_response("500 Internal Server Error", [("Content-Type", "text/plain")])
            return [b"error\n"], None

        from . import deps as _deps
        arch = _deps.detect_arch()
        if not arch or not _deps.pyav_status(arch, self.data_dir):
            logger.warning(f"Stream {layout_id}: PyAV not installed for {arch or 'this arch'}")
            start_response("503 Service Unavailable", [("Content-Type", "text/plain")])
            return [(f"PyAV media engine not installed for {arch or 'this CPU arch'}. "
                     f"Open the Multiview plugin settings and run the 'Install PyAV' "
                     f"action, then retry.\n").encode()], None

        settings = _settings()
        cfg = self._worker_config(tiles, layout, audio_source, settings)
        worker_cfg = dict(cfg, tiles=[
            dict(tile, url=f"{tile['url']}?worker={token}") for tile in cfg["tiles"]
        ])
        cmd = [_python_exe(), _WORKER, json.dumps(worker_cfg)]
        logger.debug(f"Starting compositor worker: {len(tiles)} tiles, layout={layout}, "
                     f"audio={audio_source}, {cfg['out_w']}x{cfg['out_h']}@{cfg['fps']}")

        import gevent
        env = dict(os.environ, MULTIVIEW_VENDOR_DIR=_deps.arch_dir(arch, self.data_dir))
        proc = None
        stderr_gl = None
        ready = False
        try:
            with gevent.Timeout(STARTUP_TIMEOUT, _StartupFailure("Worker startup timed out")):
                proc = _start_compositor(cmd, env)
                info = {"n": layout_id, "cfg": cfg, "token": token,
                        "stderr_tail": deque(maxlen=30),
                        "process_group": proc.pid}
                self._active_procs[proc] = info
                stderr_gl = gevent.spawn(self._drain_stderr, proc, f"worker-{layout_id}")
                info["stderr_gl"] = stderr_gl
                # A few complete TS packets distinguish actual encoder output
                # from an empty success or an accidental text/error response.
                first = bytearray()
                required = 188 * STARTUP_PACKETS
                while len(first) < required:
                    chunk = proc.stdout.read(required - len(first))
                    if not chunk:
                        raise _StartupFailure("Worker output ended during startup")
                    first.extend(chunk)
                if any(first[i] != 0x47 for i in range(0, required, 188)):
                    raise _StartupFailure("Worker produced invalid MPEG-TS during startup")
            info["started_at"] = time.monotonic()
            info["reload_monitor"] = gevent.spawn(self._monitor_live_reload, proc, layout_id)
            ready = True
            start_response("200 OK", [
                ("Content-Type", "video/mp2t"), ("Cache-Control", "no-cache"),
                ("X-Accel-Buffering", "no"),
            ])
            response = _ClosingIterator(
                self._pump_stdout(proc, f"worker {layout_id}", stderr_gl, bytes(first)),
                lambda: self._cleanup_worker(proc, "downstream consumer disconnected"),
            )
            return response, proc
        except Exception as exc:
            if ready:
                self._cleanup_worker(proc, "downstream consumer disconnected")
                raise
            reason = str(exc) if isinstance(exc, _StartupFailure) else "Worker could not start"
            if not isinstance(exc, _StartupFailure):
                logger.exception("Multiview layout %s could not start", layout_id)
            intentional = proc is not None and self._active_procs.get(proc, {}).get("intentional_stop")
            if proc is not None:
                self._cleanup_worker(proc, reason)
            retry = 1 if intentional else self._record_worker_failure(layout_id)
            return self._stream_unavailable(start_response, reason, retry), None
        except BaseException:
            if proc is not None:
                self._cleanup_worker(proc, "startup request cancelled")
            raise

    def _worker_config(self, tiles, layout, audio_source, settings) -> dict:
        out_w, out_h = _parse_resolution(settings)
        output_fps = fps_string(settings)
        custom_registry = settings.get("multiview_custom_layouts", {})
        rects = _layouts.tile_rects(layout, len(tiles), out_w, out_h, custom_registry)
        names = [t["name"] for t in tiles]

        background = None
        if isinstance(layout, str) and layout.startswith("custom:"):
            style = custom_registry.get(layout[len("custom:"):]) or {}
            bg_filename = style.get("background_image")
            if bg_filename:
                try:
                    bg_path = self.storage.background_path(self.data_dir, bg_filename)
                    if os.path.isfile(bg_path):
                        background = bg_path
                except (ValueError, TypeError):
                    logger.warning("Ignoring invalid custom background path")

        # Which tiles contribute an audio track, and their language codes.
        if audio_source == "all":
            audio_idx = set(range(len(tiles)))
            langs = dict(zip(range(len(tiles)), _deduplicate_lang_codes(names)))
        else:
            ai = int(audio_source) if str(audio_source).isdigit() else 0
            ai = max(0, min(ai, len(tiles) - 1))
            audio_idx = {ai}
            langs = {ai: _lang_code(names[ai])}

        # Only the main tile of a featured layout is "featured" (full-effort
        # decode); every other tile (whole auto grid, or the small side/bottom
        # tiles) decodes at lower effort to save CPU.
        featured_layout = layout in ("featured", "top_featured")
        encoder = settings.get("video_encoder") or "libx264"
        hold_seconds = TILE_HOLD_SECONDS
        tile_cfg = []
        for i, (t, (x, y, w, h, valign, halign)) in enumerate(zip(tiles, rects)):
            tile_cfg.append({
                "url": f"http://127.0.0.1:{self.port}/internal/realsrc/{t['id']}",
                "x": x, "y": y, "w": w, "h": h,
                "logo": t.get("logo"), "name": t["name"],
                "audio": i in audio_idx,
                "lang": langs.get(i, "und"),
                "featured": featured_layout and i == 0,
                "output_fps": output_fps,
                "tile_hold_secs": hold_seconds,
                "hwaccel": {"h264_nvenc": "cuda", "h264_vaapi": "vaapi", "h264_qsv": "qsv"}.get(encoder),
                "hwaccel_device": (settings.get("render_device") if settings.get("render_device") not in (None, "", "auto") and encoder in ("h264_vaapi", "h264_qsv") else None),
                "valign": valign, "halign": halign,
            })

        preset = resolve_preset(encoder, settings.get("encoder_preset"))
        return {
            "out_w": out_w, "out_h": out_h, "fps": output_fps,
            "bitrate": int(settings.get("output_bitrate") or 8000),
            "preset": preset,
            "video_encoder": encoder,
            "render_device": settings.get("render_device") or "auto",
            "audio_track_labels": settings.get("audio_track_labels", "enabled"),
            "background": background,
            "tiles": tile_cfg,
        }

    def get_active_streams(self) -> list:
        seen = {}
        for info in self._active_procs.values():
            n = info["n"]
            if n not in seen:
                tiles = info["cfg"].get("tiles", [])
                seen[n] = {"n": n, "channels": [{"idx": i, "name": t.get("name", f"Channel {i+1}")} for i, t in enumerate(tiles)]}
        order = _settings().get("multiview_order", [])
        order_rank = {layout_id: i for i, layout_id in enumerate(order)}
        return sorted(seen.values(), key=lambda s: order_rank.get(s["n"], len(order)))

    def start_diagnostic_sample(self):
        current = self._diagnostic_sample
        if current and time.monotonic() < current["expires"]:
            return "409 Conflict", {"error": "a diagnostic sample is already in progress"}
        sample_id = uuid.uuid4().hex
        sample = {"id": sample_id, "expires": time.monotonic() + 150,
                  "workers": {proc: {"layout_id": info["n"], "result": None}
                              for proc, info in self._active_procs.items()}}
        if not sample["workers"]:
            return "409 Conflict", {"error": "no active multiviews"}
        self._diagnostic_sample = sample
        command = json.dumps({"cmd": "diagnostic_sample", "sample_id": sample_id}).encode() + b"\n"
        for proc, entry in sample["workers"].items():
            try:
                proc.stdin.write(command)
                proc.stdin.flush()
            except (OSError, ValueError):
                entry["error"] = "could not start sample"
        return "200 OK", {"sample_id": sample_id, "worker_count": len(sample["workers"])}

    def diagnostic_sample_status(self, sample_id):
        sample = self._diagnostic_sample
        if not sample or sample["id"] != sample_id:
            return "404 Not Found", {"error": "diagnostic sample not found"}
        workers = []
        pending = 0
        for proc, entry in sample["workers"].items():
            if entry["result"] is not None:
                workers.append({"layout_id": entry["layout_id"], "result": entry["result"]})
            elif "error" in entry or proc not in self._active_procs:
                workers.append({"layout_id": entry["layout_id"], "error": entry.get("error", "stream ended during sampling")})
            else:
                pending += 1
                workers.append({"layout_id": entry["layout_id"], "pending": True})
        if not pending:
            sample["expires"] = 0
        return "200 OK", {"pending": pending, "workers": workers}

    def _monitor_live_reload(self, proc, layout_id: str):
        """Watch one active worker until it exits or its desired config changes."""
        import gevent

        while proc in self._active_procs:
            settings_failed = False
            try:
                interval = _live_reload_interval_secs(_settings())
            except Exception as exc:
                logger.warning("Could not read live reload settings: %s", exc)
                settings_failed = True
            finally:
                _close_db_connections()
            if settings_failed:
                gevent.sleep(15)
                continue
            if proc not in self._active_procs:
                return
            if interval is None:
                # Keep watching so enabling automatic reload affects active workers.
                self._active_procs[proc].pop("pending_reload_signature", None)
                gevent.sleep(15)
                continue
            gevent.sleep(interval)
            if proc not in self._active_procs:
                return
            try:
                current_interval = _live_reload_interval_secs(_settings())
            except Exception as exc:
                logger.warning("Could not read live reload settings: %s", exc)
                continue
            finally:
                _close_db_connections()
            if proc not in self._active_procs:
                return
            if current_interval != interval:
                self._active_procs[proc].pop("pending_reload_signature", None)
                continue
            if self._check_live_reload(proc, layout_id):
                return

    def _check_live_reload(self, proc, layout_id: str) -> bool:
        """Reload *proc* when its currently-resolved worker config changed.

        Returns True when the monitor should stop. The exact process is killed
        instead of looking up the layout again, so an old monitor can never
        terminate a replacement worker for the same layout id.
        """
        try:
            info = self._active_procs.get(proc)
            if info is None or info.get("n") != layout_id:
                return True

            settings = _settings()
            if layout_id not in settings.get("multiview_order", []):
                logger.info("Live reload stopping removed layout %s", layout_id)
                info["intentional_stop"] = True
                proc.kill()
                return True

            try:
                tiles, layout, audio_source = self._resolve_layout(layout_id)
                desired_cfg = self._worker_config(tiles, layout, audio_source, settings)
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "Live reload skipped layout %s because its new configuration is invalid: %s",
                    layout_id, e,
                )
                return False

            desired_signature = _live_reload_signature(desired_cfg)
            current_signature = _live_reload_signature(info["cfg"])
            if desired_signature == current_signature:
                info.pop("pending_reload_signature", None)
                return False

            # A single inconsistent observation should not interrupt playback.
            # Require the same desired configuration on two consecutive polls.
            if info.get("pending_reload_signature") != desired_signature:
                info["pending_reload_signature"] = desired_signature
                logger.info("Live reload detected a change for layout %s; awaiting confirmation", layout_id)
                return False

            if desired_signature != current_signature:
                logger.info("Live reload restarting changed layout %s", layout_id)
                info["intentional_stop"] = True
                proc.kill()
                return True
        except Exception as e:  # noqa: BLE001
            logger.warning("Live reload check failed for layout %s: %s", layout_id, e)
            return False
        finally:
            _close_db_connections()

    def kill_active_streams(self) -> int:
        procs = list(self._active_procs)
        if procs:
            logger.info("Multiview: stopping %d active stream worker(s) on request", len(procs))
        for proc in procs:
            try:
                self._active_procs[proc]["intentional_stop"] = True
                proc.kill()
            except Exception:
                pass
        return len(procs)

    def kill_stream(self, n: str) -> int:
        to_kill = [p for p, info in list(self._active_procs.items()) if info["n"] == n]
        if to_kill:
            logger.info("Multiview: stopping %d active worker(s) for layout %s on request", len(to_kill), n)
        for proc in to_kill:
            try:
                self._active_procs[proc]["intentional_stop"] = True
                proc.kill()
            except Exception:
                pass
        return len(to_kill)

    def reconnect_channel(self, n: str, idx: int) -> bool:
        import json as _json
        sent = False
        for proc, info in list(self._active_procs.items()):
            if info["n"] == n:
                try:
                    cmd = _json.dumps({"cmd": "reconnect_channel", "idx": idx}).encode() + b"\n"
                    proc.stdin.write(cmd)
                    proc.stdin.flush()
                    sent = True
                except Exception:
                    pass
        return sent

    def _pump_stdout(self, proc, label: str, stderr_gl=None, first=None):
        end_reason = "worker output ended"
        failed = True
        try:
            if first:
                yield first
            while True:
                chunk = proc.stdout.read(CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk
        except GeneratorExit:
            end_reason = "downstream consumer disconnected"
            failed = False
            raise
        except Exception as e:  # noqa: BLE001
            end_reason = f"output read failed: {e}"
            raise
        finally:
            info = self._active_procs.get(proc)
            if info and "started_at" in info:
                if time.monotonic() - info["started_at"] >= STABLE_STREAM_SECONDS:
                    self._layout_failures.pop(info["n"], None)
                elif failed and not info.get("intentional_stop"):
                    self._record_worker_failure(info["n"])
            self._cleanup_worker(proc, end_reason, label, stderr_gl)

    def _cleanup_worker(self, proc, reason, label=None, stderr_gl=None):
        """Reap before logging and allow final stderr to drain before closing it."""
        import gevent

        info = self._active_procs.get(proc)
        if info is None or info.get("cleaning"):
            return
        info["cleaning"] = True
        label = label or f"worker {info['n']}"
        stderr_gl = stderr_gl or info.get("stderr_gl")
        token = info.get("token")
        killed = False
        returncode = None
        exit_before_kill = None
        try:
            monitor = info.get("reload_monitor")
            if monitor is not None:
                monitor.kill(block=False)
            try:
                proc.stdin.close()
            except Exception:
                pass
            returncode = gevent.get_hub().threadpool.apply(
                _wait_compositor, (proc, EXIT_GRACE_SECONDS),
            )
            exit_before_kill = returncode
            if returncode is None:
                killed = True
                proc.kill()
                returncode = gevent.get_hub().threadpool.apply(
                    _wait_compositor, (proc, KILL_WAIT_SECONDS),
                )
                if returncode is None:
                    logger.error("Multiview %s did not exit after kill", label)
            if stderr_gl is not None:
                stderr_gl.join(timeout=STDERR_DRAIN_SECONDS)
        except Exception:
            logger.exception("Multiview %s cleanup failed", label)
        finally:
            # The encoder inherits the worker's session. A killed Python worker
            # cannot run its encoder cleanup, so reap its process group too.
            group = info.get("process_group")
            if isinstance(group, int) and group > 0:
                try:
                    os.killpg(group, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except OSError:
                    logger.exception("Multiview %s could not stop encoder process group", label)
            if returncode is None and isinstance(group, int) and group > 0:
                try:
                    returncode = gevent.get_hub().threadpool.apply(
                        _wait_compositor, (proc, KILL_WAIT_SECONDS),
                    )
                except Exception:
                    logger.exception("Multiview %s could not reap worker", label)
            self._close_worker_sources(token)
            if stderr_gl is not None:
                stderr_gl.kill(block=False)
            for pipe in (proc.stdout, proc.stderr):
                try:
                    pipe.close()
                except Exception:
                    pass
            logger.info("Multiview %s ended: %s (exit_before_kill=%s, final_returncode=%s, killed=%s)",
                        label, reason, exit_before_kill, returncode, killed)
            tail = info.get("stderr_tail")
            if tail and reason != "downstream consumer disconnected" and not info.get("intentional_stop"):
                logger.warning("Multiview %s final stderr: %s", label, "\n".join(tail))
            self._active_procs.pop(proc, None)
            self._release_layout(info["n"], token)

    def _drain_stderr(self, proc, label: str):
        traceback_active = False
        try:
            for raw in proc.stderr:
                line = raw.decode("utf-8", errors="replace").rstrip()
                if line:
                    info = self._active_procs.get(proc)
                    if info is not None and "stderr_tail" in info:
                        info["stderr_tail"].append(line[-2048:])
                    if line.startswith("[mvworker] DIAGNOSTIC "):
                        try:
                            result = json.loads(line[len("[mvworker] DIAGNOSTIC "):])
                            sample = self._diagnostic_sample
                            if sample and result.get("sample_id") == sample["id"] and proc in sample["workers"]:
                                result.pop("sample_id", None)
                                sample["workers"][proc]["result"] = result
                        except (ValueError, TypeError, AttributeError):
                            logger.warning("Invalid compositor diagnostic response")
                        continue
                    message = f"{label}: {line}"
                    lower = line.lower()
                    traceback_active = traceback_active or "traceback" in lower or "exception in thread" in lower
                    if traceback_active or line.startswith("[mvworker] WARNING: "):
                        logger.warning(message)
                    elif line.startswith("[mvworker] INFO: "):
                        logger.info(message)
                    elif any(marker in lower for marker in (
                        "fatal", "traceback", "exception", " error", " failed", "giving up", " ended:",
                    )):
                        logger.warning(message)
                    else:
                        logger.debug(message)
        except Exception:
            pass

    def _serve_worker_source(self, raw_id, token, start_response):
        import gevent

        sources = self._worker_sources.get(token)
        if sources is None:
            return self._stream_unavailable(start_response, "Worker is no longer active", 1)
        request = gevent.getcurrent()
        sources.add(request)
        try:
            response = self._serve_realsrc(raw_id, start_response)
        except BaseException:
            sources.discard(request)
            raise
        return _ClosingIterator(response, lambda: sources.discard(request))

    def _serve_realsrc(self, raw_id: str, start_response):
        channel_uuid = _dispatcharr.resolve_channel_uuid(raw_id)
        if channel_uuid is None:
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [b"Unknown channel\n"]

        # Retry briefly while the live_proxy warms up the channel after container
        # start. live_stream() cleans up its client registration in its finally
        # block before raising StopIteration, so retrying is safe. Keep retries
        # low (2) to avoid spamming logs when a channel is genuinely unavailable.
        first = None
        gen = None
        for attempt in range(3):
            gen = _dispatcharr.live_stream(channel_uuid)
            try:
                first = next(gen)
                break
            except StopIteration:
                if attempt < 2:
                    try:
                        import gevent as _gv
                        _gv.sleep(1.0)
                    except ImportError:
                        import time as _t
                        _t.sleep(1.0)
                else:
                    start_response("503 Service Unavailable", [("Content-Type", "text/plain")])
                    return [b"Channel not ready\n"]
            except BaseException:
                gen.close()
                raise

        try:
            start_response("200 OK", [
                ("Content-Type", "video/mp2t"),
                ("Cache-Control", "no-cache"),
                ("X-Accel-Buffering", "no"),
            ])
        except BaseException:
            gen.close()
            raise
        def _body():
            try:
                yield first
                yield from gen
            finally:
                gen.close()
        return _ClosingIterator(_body(), gen.close)

    # --------------------------------------------------------------- helpers

    def _resolve_layout(self, layout_id: str):
        """Return (tiles, layout, audio_source).

        tiles: list of {"id": channel_id, "name": str, "logo": str|None}. At
        least 2 required.
        """
        from apps.channels.models import Channel

        settings = _settings()
        n = layout_id  # short alias for the log/error messages below

        ch_count = int(settings.get(f"multiview_{layout_id}_channel_count", 4))
        if not 2 <= ch_count <= 9:
            raise LookupError(f"Layout {n} must have between 2 and 9 channel rows")
        layout = settings.get(f"multiview_{layout_id}_layout", "auto")
        selector_type = settings.get(f"multiview_{layout_id}_selector_type", "classic")

        tiles = []
        if selector_type == "regex":
            pattern = settings.get(f"multiview_{layout_id}_regex_pattern", "").strip()
            if not pattern:
                raise LookupError(f"Layout {n} is in regex mode but has no pattern configured")
            excluded = _mvconfig._get_multiview_channel_ids() | _mvconfig._get_streamless_channel_ids()
            regex_sort = settings.get(f"multiview_{layout_id}_regex_sort", "channel_number")
            matched = list(
                Channel.objects.select_related("logo").filter(name__iregex=pattern)
                .exclude(id__in=excluded)
            )
            matched.sort(key=lambda ch: regex_sort_key(
                pattern, ch.name, ch.channel_number, regex_sort,
            ))
            matched = matched[:ch_count]
            for ch in matched:
                tiles.append({"id": ch.id, "name": ch.name, "logo": _channel_logo(ch)})
            audio_source = settings.get(f"multiview_{layout_id}_audio_source", "0")
            if audio_source in ("regex_first", "regex_lowest"):
                audio_source = "0"
        else:
            for m in range(1, ch_count + 1):
                ch_id_str = settings.get(f"multiview_{layout_id}_channel_{m}", "_none")
                if not ch_id_str or ch_id_str == "_none":
                    continue
                try:
                    ch = Channel.objects.select_related("logo").get(id=int(ch_id_str))
                except Channel.DoesNotExist:
                    logger.warning(f"Layout {n} slot {m}: id={ch_id_str} not found, skipping")
                    continue
                tiles.append({"id": ch.id, "name": ch.name, "logo": _channel_logo(ch)})
            audio_source = settings.get(f"multiview_{layout_id}_audio_source", "0")

        if len(tiles) < 2:
            raise LookupError(
                f"Layout {n} needs at least 2 configured channels (found {len(tiles)})"
            )

        logger.debug(f"Layout {n}: {len(tiles)} channels, layout={layout}, audio={audio_source}")
        return tiles, layout, audio_source

    # ------------------------------------------------------------- lifecycle

    def serve(self, stop_event, on_ready=None, on_tick=None):
        """Run the listener in a host-managed service thread until stopped."""
        import gevent
        from gevent import pywsgi

        self._service_context = copy_context()
        try:
            for attempt in range(5):
                if stop_event.is_set():
                    return
                self._server = pywsgi.WSGIServer((self.host, self.port), self.wsgi_app, log=None)
                try:
                    self._server.start()
                    break
                except OSError:
                    if attempt == 4:
                        raise
                    gevent.sleep(0.25)

            if stop_event.is_set():
                return
            self.running = True
            set_server(self)
            if on_ready:
                on_ready()
            while not stop_event.is_set():
                if on_tick:
                    on_tick()
                gevent.sleep(0.25)
        finally:
            self.stop()
            _close_db_connections()

    def stop(self):
        self.kill_active_streams()
        if self._server:
            try:
                self._server.stop()
            except Exception:
                pass
        self.running = False
        if get_server() is self:
            set_server(None)
        logger.info("Multiview server stopped")

    def is_running(self) -> bool:
        return self.running
