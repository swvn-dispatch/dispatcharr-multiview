"""Access Dispatcharr channels through its stream-serving HTTP endpoint."""

import http.client
import logging
import os
import uuid as _uuid
from types import SimpleNamespace

logger = logging.getLogger(__name__)

USER_AGENT = "multiview-plugin"
STREAM_TIMEOUT = 30
STREAM_CHUNK_SIZE = 64 * 1024


def loopback_stream_access():
    """Check the normal loopback request against Dispatcharr's stream ACL."""
    try:
        from dispatcharr.utils import network_access_allowed
        request = SimpleNamespace(META={"REMOTE_ADDR": "127.0.0.1"})
        return network_access_allowed(request, "STREAMS")
    except Exception as e:  # noqa: BLE001
        logger.debug("multiview: could not check loopback streaming access: %s", e)
        return None


def resolve_channel_uuid(value) -> "str | None":
    """Accept a channel primary key or UUID and return its canonical UUID."""
    try:
        return str(_uuid.UUID(str(value)))
    except (TypeError, ValueError):
        pass
    try:
        from apps.channels.models import Channel
        return str(Channel.objects.values_list("uuid", flat=True).get(id=int(value)))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"multiview: cannot resolve channel uuid for {value!r}: {e}")
        return None


def _stream_connection(host, port, timeout):
    """Use a cooperative socket without subclassing the sandbox-wrapped constructor."""
    from gevent import socket
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    connection._create_connection = socket.create_connection
    return connection


def live_stream(channel_id):
    """Yield source bytes from Dispatcharr without owning its live-proxy runtime."""
    port = os.environ.get("DISPATCHARR_PORT", "9191")
    try:
        port = int(port)
        if not 1 <= port <= 65535:
            raise ValueError("port out of range")
    except ValueError:
        logger.warning("multiview: invalid DISPATCHARR_PORT; using 9191")
        port = 9191

    connection = _stream_connection("127.0.0.1", port, timeout=STREAM_TIMEOUT)
    response = None
    try:
        connection.request(
            "GET", f"/proxy/ts/stream/{channel_id}?output_format=mpegts",
            headers={"User-Agent": USER_AGENT},
        )
        response = connection.getresponse()
        if response.status != 200:
            if response.status == 403:
                logger.warning(
                    "multiview: Dispatcharr denied source channel %s (HTTP 403). "
                    "Check Settings > Network Access > Streaming Access permits 127.0.0.1/32.",
                    channel_id,
                )
                return
            logger.warning(
                "multiview: Dispatcharr stream for channel %s returned HTTP %s",
                channel_id, response.status,
            )
            return
        while True:
            chunk = response.read1(STREAM_CHUNK_SIZE)
            if not chunk:
                break
            yield chunk
    except (OSError, http.client.HTTPException) as e:
        logger.warning("multiview: Dispatcharr stream for channel %s failed: %s", channel_id, e)
    finally:
        try:
            if response is not None:
                response.close()
        finally:
            connection.close()
