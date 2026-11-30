"""Application-layer packet transcript, shared by Rust and native runs.

One passive ``AF_PACKET`` capture on ``lo`` (``PACKET_HOST`` copies only, as
in ``observer.py``) keeps every UDP datagram to or from the server's login,
world and zone ports. After the run, ``decode`` undoes the EQ session layer
(daybreak) for each client-server session and writes one row per
application packet, so a server that compresses and adds CRCs (native) and one
that does not (Rust) produce the same rows.

Session layer, from the session response (``00 02``: connect code u32,
encode key u32, CRC bytes u8, encode pass 1 u8, encode pass 2 u8, max length
u32, all big-endian): every later datagram except a session request or
response carries ``crc_bytes`` trailing CRC bytes, which are stripped, not
checked. Encode passes are undone in reverse order. Compression (pass 1)
starts after the 2-byte header of a protocol packet, or after byte 0 of a raw
application packet: ``5a`` means zlib data follows, ``a5`` means raw data
follows. A client session disconnect (``00 05`` and the session's connect
code) whose ``5a`` does not inflate was sent unencoded and is parsed as is;
any other inflate failure becomes an ``undecoded`` row. XOR (pass 4) is not decoded; its datagrams become ``undecoded`` rows.

Protocol packets: ``03`` combined (u8 length per subpacket), ``09``-``0c``
reliable (u16 sequence), ``0d``-``10`` fragments (u16 sequence; the first
carries a u32 total length), and session rows for everything else (ACK,
keepalive, stats, disconnect). Reliable copies are kept once per sequence
(first copy) and assembled in sequence order. Reliable data starting
``00 19`` is an application combined packet (u8 lengths, ``ff`` then a u16
for longer ones). An application packet starting ``00`` carries its opcode in
the next two bytes (``zero_prefix``).

Rows (``transcript.jsonl``, one JSON object per line, in capture order):

* ``{"layer": "mark", "t", "milestone"}`` when a journey milestone starts;
* ``{"layer": "session", "t", "stream", "dir", "kind", "len"}``;
* ``{"layer": "app", "t", "stream", "dir", "reliable", "seq", "opcode",
  "len", "body"}``, where ``body`` is hex, or null with ``"redacted": true``
  for login-stream packets and each world session's first client packet
  (credentials and session keys);
* ``{"layer": "undecoded", "t", "stream", "dir", "len", "reason"}``.

``t`` is seconds since capture start. ``stream`` is ``login``, ``world`` or
``zone`` by server port, and ``dir`` is ``c2s`` or ``s2c``.
"""
from __future__ import annotations

import socket
import threading
import time
import zlib

import observer as obs

MAX_DATAGRAMS = 50000
SESSION_NAMES = {0x01: "session_request", 0x02: "session_response", 0x05: "session_disconnect",
                 0x06: "keepalive", 0x07: "session_stats_request", 0x08: "session_stats_response",
                 0x11: "out_of_order_ack", 0x15: "ack", 0x1d: "out_of_session"}


class Capture:
    """Keeps (t, src_port, dst_port, payload) for every UDP datagram touching ``ports``."""

    def __init__(self, ports: dict[int, str]):
        self.ports = dict(ports)
        self.started = time.monotonic()
        self.datagrams: list[tuple[float, int, int, bytes]] = []
        self.marks: list[tuple[float, str]] = []
        self.error: str | None = None
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._socket = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0800))
        self._socket.bind(("lo", 0))
        self._socket.settimeout(0.05)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def add_ports(self, ports: dict[int, str]) -> None:
        with self._lock:
            self.ports.update(ports)

    def mark(self, milestone: str) -> None:
        with self._lock:
            self.marks.append((time.monotonic() - self.started, milestone))

    def _run(self) -> None:
        try:
            while not self._done.is_set():
                try:
                    frame, address = self._socket.recvfrom(65536)
                except socket.timeout:
                    continue
                if address[2] != 0:
                    continue
                datagram = obs.decode_ipv4_udp(frame)
                if datagram is None:
                    continue
                src, dst, payload = datagram
                with self._lock:
                    if src not in self.ports and dst not in self.ports:
                        continue
                    if len(self.datagrams) >= MAX_DATAGRAMS:
                        self.error = "datagram budget"
                        return
                    self.datagrams.append((time.monotonic() - self.started, src, dst, payload))
        except BaseException as error:
            self.error = repr(error)

    def stop(self) -> list[dict]:
        self._done.set()
        self._thread.join(timeout=1)
        self._socket.close()
        with self._lock:
            rows = decode(self.datagrams, self.ports)
            rows += [{"layer": "mark", "t": round(t, 4), "milestone": m} for t, m in self.marks]
        rows.sort(key=lambda r: r["t"])
        return rows


def _decompress(data: bytes, offset: int) -> bytes:
    flag = data[offset:offset + 1]
    if flag == b"\x5a":
        return data[:offset] + zlib.decompress(data[offset + 1:])
    if flag == b"\xa5":
        return data[:offset] + data[offset + 1:]
    return data


def _app(data: bytes) -> list[tuple[int, bytes, bool]]:
    """(opcode, body, zero_prefix) for each application packet in one unit of app data."""
    if data[:2] == b"\x00\x19":
        out, at = [], 2
        while at < len(data):
            size = data[at]
            at += 1
            if size == 0xff:
                size = int.from_bytes(data[at:at + 2], "big")
                at += 2
            out += _app(data[at:at + size])
            at += size
        return out
    if data[:1] == b"\x00" and len(data) >= 3:
        return [(int.from_bytes(data[1:3], "little"), data[3:], True)]
    return [(int.from_bytes(data[0:2], "little"), data[2:], False)]


class _Session:
    def __init__(self, key, connect_code: bytes = b""):
        self.key = key
        self.connect_code = connect_code
        self.crc = 0
        self.passes = (0, 0)
        self.reliable: dict[tuple[str, int], dict[int, tuple[float, int, bytes]]] = {}


def decode(datagrams, ports: dict[int, str]) -> list[dict]:
    """Pure: datagrams [(t, src, dst, payload)] to transcript rows (see the module docstring)."""
    sessions: dict[tuple, _Session] = {}  # the current session per (client port, server port)
    every: list[_Session] = []
    rows: list[dict] = []

    def new_session(key, code=b""):
        sessions[key] = _Session(key, code)
        every.append(sessions[key])
        return sessions[key]

    def protocol(t, base, stream_dir, session, data):
        if data[:1] != b"\x00":
            for opcode, body, zero in _app(data):
                rows.append({**base, "layer": "app", "t": t, "reliable": False, "seq": None,
                             "opcode": f"0x{opcode:04x}", "len": len(body), "body": body.hex(),
                             **({"zero_prefix": True} if zero else {})})
            return
        op = data[1]
        if op == 0x19:  # an application combined packet sent outside a reliable one
            for opcode, body, zero in _app(data):
                rows.append({**base, "layer": "app", "t": t, "reliable": False, "seq": None,
                             "opcode": f"0x{opcode:04x}", "len": len(body), "body": body.hex(),
                             **({"zero_prefix": True} if zero else {})})
        elif op == 0x03:
            at = 2
            while at < len(data):
                size = data[at]
                protocol(t, base, stream_dir, session, data[at + 1:at + 1 + size])
                at += 1 + size
        elif 0x09 <= op <= 0x10:
            seq = int.from_bytes(data[2:4], "big")
            channel = (op - 0x09) % 4
            kind = "packet" if op <= 0x0c else "fragment"
            session.reliable.setdefault((stream_dir, channel), {}).setdefault(seq, (t, kind, data[4:]))
        else:
            rows.append({**base, "layer": "session", "t": t,
                         "kind": SESSION_NAMES.get(op, f"0x{op:02x}"), "len": len(data)})

    for t, src, dst, payload in datagrams:
        t = round(t, 4)
        if dst in ports:
            client, server, direction = src, dst, "c2s"
        else:
            client, server, direction = dst, src, "s2c"
        stream = ports.get(server)
        base = {"stream": stream, "dir": direction}
        key = (client, server)
        if payload[:2] == b"\x00\x01":
            # A retried request (same connect code) keeps its session; a new code on a reused port starts one.
            code = payload[6:10]
            if key not in sessions or sessions[key].connect_code != code:
                new_session(key, code)
            rows.append({**base, "layer": "session", "t": t, "kind": "session_request", "len": len(payload)})
            continue
        session = sessions.get(key) or new_session(key)
        if payload[:2] == b"\x00\x02" and len(payload) >= 15:
            session.crc = payload[10]
            session.passes = (payload[11], payload[12])
            rows.append({**base, "layer": "session", "t": t, "kind": "session_response", "len": len(payload),
                         "crc_bytes": session.crc, "encode_passes": list(session.passes)})
            continue
        data = payload[:len(payload) - session.crc] if session.crc else payload
        try:
            for encode in reversed(session.passes):
                if encode == 1:
                    try:
                        data = _decompress(data, 2 if data[:1] == b"\x00" else 1)
                    except zlib.error:
                        # The client's OP_SessionDisconnect at logout is sent unencoded, and its connect code can
                        # start with a byte that looks like the 0x5a flag (native run 20261130T220352Z-5711b5).
                        # Only that packet is parsed as is; any other inflate failure stays undecoded.
                        if not (direction == "c2s" and data[:2] == b"\x00\x05"
                                and data[2:6] == session.connect_code):
                            raise
                elif encode == 4:
                    raise ValueError("xor encode pass")
            protocol(t, {**base, "_session": session}, direction, session, data)
        except (ValueError, zlib.error, IndexError) as error:
            rows.append({**base, "layer": "undecoded", "t": t, "len": len(payload), "reason": str(error)})

    # Reliable data in sequence order, first copy of each sequence, fragments assembled.
    first_world_client = set()
    for session in every:
        key = session.key
        stream = ports.get(key[1])
        for (direction, channel), by_seq in session.reliable.items():
            pending = None
            for seq in sorted(by_seq):
                t, kind, data = by_seq[seq]
                if kind == "fragment":
                    if pending is None:
                        pending = [seq, int.from_bytes(data[:4], "big"), bytearray(data[4:])]
                    else:
                        pending[2] += data
                    if len(pending[2]) < pending[1]:
                        continue
                    seq, data, pending = pending[0], bytes(pending[2]), None
                for opcode, body, zero in _app(data):
                    row = {"_session": session, "stream": stream, "dir": direction, "layer": "app", "t": t, "reliable": True,
                           "seq": seq, "opcode": f"0x{opcode:04x}", "len": len(body), "body": body.hex(),
                           **({"zero_prefix": True} if zero else {})}
                    rows.append(row)
    rows.sort(key=lambda r: (r["t"], r.get("seq") if r.get("seq") is not None else -1))
    for row in rows:
        session = row.pop("_session", None)
        if row["layer"] != "app":
            continue
        world_first = row["stream"] == "world" and row["dir"] == "c2s" and session not in first_world_client
        if world_first:
            first_world_client.add(session)
        if row["stream"] == "login" or world_first:
            row["body"], row["redacted"] = None, True
    return rows

