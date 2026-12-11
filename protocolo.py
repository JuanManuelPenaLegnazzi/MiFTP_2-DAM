"""Framing and validation helpers for the MiniFTP TCP protocol."""

import json
import socket
import struct
from typing import Any

PROTOCOL_VERSION = 1
HEADER_SIZE = 4
MAX_CONTROL_SIZE = 1024 * 1024
CHUNK_SIZE = 64 * 1024
MAX_FILE_SIZE = 64 * 1024 * 1024
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5001
SOCKET_TIMEOUT = 30.0


class ProtocolError(Exception):
    """Raised when a peer sends an invalid or incomplete protocol message."""


class ConnectionClosed(ProtocolError):
    """Raised when a peer closes the connection before a frame is complete."""


def recv_exact(sock: socket.socket, size: int) -> bytes:
    """Read exactly size bytes from a TCP stream."""
    if size < 0:
        raise ValueError("size must not be negative")

    chunks = bytearray()
    while len(chunks) < size:
        chunk = sock.recv(min(CHUNK_SIZE, size - len(chunks)))
        if not chunk:
            raise ConnectionClosed(
                f"connection closed after {len(chunks)} of {size} bytes"
            )
        chunks.extend(chunk)
    return bytes(chunks)


def send_message(sock: socket.socket, message: dict[str, Any]) -> None:
    """Send one length-prefixed UTF-8 JSON control message."""
    if not isinstance(message, dict):
        raise TypeError("control messages must be dictionaries")

    payload = json.dumps(
        message, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    if not payload or len(payload) > MAX_CONTROL_SIZE:
        raise ProtocolError("control message exceeds the configured limit")
    sock.sendall(struct.pack("!I", len(payload)))
    sock.sendall(payload)


def recv_message(sock: socket.socket) -> dict[str, Any]:
    """Receive and validate one length-prefixed control message."""
    length = struct.unpack("!I", recv_exact(sock, HEADER_SIZE))[0]
    if length == 0 or length > MAX_CONTROL_SIZE:
        raise ProtocolError("invalid control message length")

    payload = recv_exact(sock, length)
    try:
        message = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("invalid UTF-8 JSON control message") from exc

    if not isinstance(message, dict):
        raise ProtocolError("control message must be a JSON object")
    version = message.get("v")
    if type(version) is not int or version != PROTOCOL_VERSION:
        raise ProtocolError("unsupported protocol version")
    return message
