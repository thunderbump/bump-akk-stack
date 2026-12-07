"""Application-layer packet transcript, shared by Rust and native runs.

One passive ``AF_PACKET`` capture on ``lo`` (``PACKET_HOST`` copies only) keeps every UDP datagram to or from the server's login,
world and zone ports. After the run, ``decode`` undoes the EQ session layer
(daybreak) for each client-server session and writes one row per
application packet, so a server that compresses and adds CRCs (native) and one
that does not (Rust) produce the same rows.

Session layer, from the session response (``00 02``: connect code u32,
encode key u32, CRC bytes u8, encode pass 1 u8, encode pass 2 u8, max length
u32, all big-endian): every later datagram except a session request or
response carries ``crc_bytes`` trailing CRC bytes, which are checked and
stripped. The CRC is native's (``common/net/crc32.cpp`` ``Crc32(data, size,
key)``): CRC-32 over the encode key's four little-endian bytes then the
datagram, its low ``crc_bytes`` bytes stored big-endian. Encode passes are undone in reverse order. Compression (pass 1)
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
* ``{"layer": "undecoded", "t", "stream", "dir", "len", "reason", "payload"}``,
  where ``payload`` is the whole datagram in hex (null with ``"redacted":
  true`` on the login stream and for client world datagrams). A fragment
  whose pieces never complete is one undecoded row, ``reason`` ``incomplete
  fragment``, at its first piece, whose ``payload`` and ``len`` are the
  pieces' data so far; a sequence gap or a non-fragment inside one ends it.
  After a sequence gap, each fragment piece is an undecoded row, ``fragment
  after a gap``, until a non-fragment packet.

Every row but a mark names ``client``, the client's UDP port, so sessions
can be told apart. Every session, app and undecoded row after the session request and
response also has ``crc`` and ``framing``. ``crc`` is ``ok``, ``bad``, or
null when there is none to check: the session has no CRC, its session
response was not captured (sessions that began before the capture), or the
datagram is a server ``00 1d`` out-of-session reply, which native sends
without one. ``framing`` lists the layers it came through, outermost first:
``zlib`` or
``uncompressed`` (the compression flag), ``combined`` (``00 03``),
``reliable`` or ``fragment`` (``00 09``-``00 10``), and ``app_combined``
(``00 19``). An assembled fragment's ``crc`` is ``bad`` if any piece's is,
and it records ``fragments``, the number of pieces. With ``--raw-datagrams``,
reliable app rows also record ``copies`` when their sequence appeared more than
once (the maximum over fragment pieces): the resend count. Without it the rows
are as before the switch existed.

``t`` is seconds since capture start. ``stream`` is ``login``, ``world`` or
``zone`` by server port, and ``dir`` is ``c2s`` or ``s2c``.

With the hold's ``--raw-datagrams`` switch (central-00d6.2.1) the guest also
writes ``raw-datagrams.jsonl`` (``raw_lines``): one ``{"t", "src", "dst",
"payload"}`` object per captured datagram, in capture order, ``t`` in seconds
since capture start to the microsecond and ``payload`` the whole UDP payload
in hex. Nothing in it is redacted: login bodies and the first world packet
stay (Brian, 2026-12-06: the password is random per run and the account
exists only in the hold's database, deleted with the hold). It stays in the run folder and is never committed.
"""
from __future__ import annotations

import json
import socket
import struct
import threading
import time
import zlib

import observer as obs

# Long stock-client holds need a 400,000-datagram budget across all their sessions.
MAX_DATAGRAMS = 400000
# A server's zone-in burst (central-w70t: Rust sent about 225 datagrams in 0.5 ms) overran the default socket
# buffer and the kernel dropped the burst's tail. The capture asks for a large buffer and fails on any drop.
RCVBUF = 64 << 20
SO_RCVBUFFORCE = getattr(socket, "SO_RCVBUFFORCE", 33)  # CAP_NET_ADMIN; else SO_RCVBUF, capped by rmem_max
SOL_PACKET, PACKET_STATISTICS = 263, 6  # linux/if_packet.h: struct tpacket_stats {u32 packets, drops}
SESSION_NAMES = {0x01: "session_request", 0x02: "session_response", 0x05: "session_disconnect",
                 0x06: "keepalive", 0x07: "session_stats_request", 0x08: "session_stats_response",
                 0x11: "out_of_order_ack", 0x15: "ack", 0x1d: "out_of_session"}


class Capture:
    """Keeps (t, src_port, dst_port, payload) for every UDP datagram touching ``ports``."""

    def __init__(self, ports: dict[int, str], max_datagrams: int = MAX_DATAGRAMS, copies: bool = False):
        self.ports = dict(ports)
        self.copies = copies
        self.max_datagrams = max_datagrams
        self.started = time.monotonic()
        self.started_unix = time.time()  # the same instant on the host's real-time clock, for other containers' times
        self.datagrams: list[tuple[float, int, int, bytes]] = []
        self.marks: list[tuple[float, str]] = []
        self.error: str | None = None
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._socket = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0800))
        try:
            self._socket.setsockopt(socket.SOL_SOCKET, SO_RCVBUFFORCE, RCVBUF)
        except OSError:
            self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF)
        self.rcvbuf = self._socket.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        self.dropped = 0
        self._socket.bind(("lo", 0))
        self._socket.settimeout(0.05)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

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
                    if len(self.datagrams) >= self.max_datagrams:
                        self.error = "datagram budget"
                        return
                    self.datagrams.append((time.monotonic() - self.started, src, dst, payload))
        except BaseException as error:
            self.error = repr(error)

    def stop(self) -> list[dict]:
        self._done.set()
        self._thread.join(timeout=1)
        # Frames the kernel dropped for this socket (any lo frame, so a drop fails even if it was not ours).
        self.dropped = struct.unpack("II", self._socket.getsockopt(SOL_PACKET, PACKET_STATISTICS, 8))[1]
        if self.dropped and not self.error:
            self.error = f"capture dropped {self.dropped} frames"
        self._socket.close()
        with self._lock:
            rows = decode(self.datagrams, self.ports, self.copies)
            rows += [{"layer": "mark", "t": round(t, 4), "milestone": m} for t, m in self.marks]
        rows.sort(key=lambda r: r["t"])
        return rows


def raw_lines(datagrams) -> str:
    """The raw dump's text for datagrams [(t, src, dst, payload)] (see the module docstring)."""
    return "".join(json.dumps({"t": round(t, 6), "src": src, "dst": dst, "payload": payload.hex()},
                              separators=(",", ":")) + "\n" for t, src, dst, payload in datagrams)


def _decompress(data: bytes, offset: int, framing: list) -> bytes:
    flag = data[offset:offset + 1]
    if flag == b"\x5a":
        framing.append("zlib")  # kept on an undecoded row when the inflate fails
        return data[:offset] + zlib.decompress(data[offset + 1:])
    if flag == b"\xa5":
        framing.append("uncompressed")
        return data[:offset] + data[offset + 1:]
    return data


def crc_check(payload: bytes, size: int, key: int) -> str | None:
    """Native's session CRC (``Crc32(data, size, key)``): ``ok`` or ``bad``, None without one."""
    if size not in (2, 4):
        return None
    if len(payload) < size:
        return "bad"
    calculated = zlib.crc32(payload[:-size], zlib.crc32(key.to_bytes(4, "little"))) & ((1 << (8 * size)) - 1)
    return "ok" if calculated == int.from_bytes(payload[-size:], "big") else "bad"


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


def undecoded(base: dict, t: float, payload: bytes, reason: str, framing: list) -> dict:
    """An undecoded row keeps its bytes, except where credentials or session keys can be (login, client world)."""
    private = base["stream"] == "login" or (base["stream"] == "world" and base["dir"] == "c2s")
    return {**base, "layer": "undecoded", "t": t, "len": len(payload), "reason": reason, "framing": framing,
            "payload": None if private else payload.hex(), **({"redacted": True} if private else {})}


class _Session:
    def __init__(self, key, connect_code: bytes = b""):
        self.key = key
        self.connect_code = connect_code
        self.encode_key = 0  # seeds the CRC
        self.crc = 0
        self.passes = (0, 0)
        self.duplicates = {}  # (direction, channel, seq) -> copies after the first
        # (direction, channel) -> seq -> (t, kind, data, framing, crc) of the first copy
        self.reliable: dict[tuple[str, int], dict[int, tuple]] = {}


def decode(datagrams, ports: dict[int, str], copies: bool = False) -> list[dict]:
    """Pure: datagrams [(t, src, dst, payload)] to transcript rows (see the module docstring). ``copies`` adds the
    resend count, which only a ``--raw-datagrams`` hold asks for."""
    sessions: dict[tuple, _Session] = {}  # the current session per (client port, server port)
    every: list[_Session] = []
    rows: list[dict] = []

    def new_session(key, code=b""):
        sessions[key] = _Session(key, code)
        every.append(sessions[key])
        return sessions[key]

    def protocol(t, base, stream_dir, session, data, framing):
        if data[:1] != b"\x00" or data[1] == 0x19:  # raw app data, or an app combined packet outside a reliable one
            inner = framing + (["app_combined"] if data[:2] == b"\x00\x19" else [])
            for opcode, body, zero in _app(data):
                rows.append({**base, "layer": "app", "t": t, "reliable": False, "seq": None,
                             "opcode": f"0x{opcode:04x}", "len": len(body), "body": body.hex(),
                             **({"zero_prefix": True} if zero else {}), "framing": inner})
            return
        op = data[1]
        if op == 0x03:
            at = 2
            while at < len(data):
                size = data[at]
                protocol(t, base, stream_dir, session, data[at + 1:at + 1 + size], framing + ["combined"])
                at += 1 + size
        elif 0x09 <= op <= 0x10:
            seq = int.from_bytes(data[2:4], "big")
            channel = (op - 0x09) % 4
            kind = "packet" if op <= 0x0c else "fragment"
            packets = session.reliable.setdefault((stream_dir, channel), {})
            if seq in packets:
                key = (stream_dir, channel, seq)
                session.duplicates[key] = session.duplicates.get(key, 0) + 1
            else:
                packets[seq] = (t, kind, data[4:], framing + ["reliable" if kind == "packet" else "fragment"], base["crc"])
        else:
            rows.append({**base, "layer": "session", "t": t,
                         "kind": SESSION_NAMES.get(op, f"0x{op:02x}"), "len": len(data), "framing": framing})

    for t, src, dst, payload in datagrams:
        t = round(t, 4)
        if dst in ports:
            client, server, direction = src, dst, "c2s"
        else:
            client, server, direction = dst, src, "s2c"
        stream = ports.get(server)
        base = {"stream": stream, "dir": direction, "client": client}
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
            session.encode_key = int.from_bytes(payload[6:10], "big")
            session.crc = payload[10]
            session.passes = (payload[11], payload[12])
            rows.append({**base, "layer": "session", "t": t, "kind": "session_response", "len": len(payload),
                         "crc_bytes": session.crc, "encode_passes": list(session.passes)})
            continue
        size = 0 if payload[:2] == b"\x00\x1d" else session.crc  # out of session: sent raw, no CRC
        data = payload[:len(payload) - size] if size else payload
        base["crc"] = crc_check(payload, size, session.encode_key)
        framing: list[str] = []
        try:
            for encode in reversed(session.passes):
                if encode == 1:
                    try:
                        data = _decompress(data, 2 if data[:1] == b"\x00" else 1, framing)
                    except zlib.error:
                        # The client's OP_SessionDisconnect at logout is sent unencoded, and its connect code can
                        # start with a byte that looks like the 0x5a flag (native run 20261130T220352Z-5711b5).
                        # Only that packet is parsed as is; any other inflate failure stays undecoded.
                        if not (direction == "c2s" and data[:2] == b"\x00\x05"
                                and data[2:6] == session.connect_code):
                            raise
                        framing.remove("zlib")  # parsed as is: it was never compressed
                elif encode == 4:
                    raise ValueError("xor encode pass")
            protocol(t, {**base, "_session": session}, direction, session, data, framing)
        except (ValueError, zlib.error, IndexError) as error:
            rows.append(undecoded(base, t, payload, str(error), framing))

    # Reliable data in sequence order, first copy of each sequence, fragments assembled.
    first_world_client = set()
    for session in every:
        key = session.key
        stream = ports.get(key[1])
        for (direction, channel), by_seq in session.reliable.items():
            pending = None
            base = {"stream": stream, "dir": direction, "client": key[0]}
            def incomplete(pending):
                first = by_seq[pending[0]]
                rows.append(undecoded({**base, "crc": "bad" if "bad" in pending[4] else pending[4][0]}, first[0],
                                      bytes(pending[2]), "incomplete fragment", pending[3]))

            last, synced = None, True
            for seq in sorted(by_seq):
                t, kind, data, framing, crc = by_seq[seq]
                gap, last = last is not None and seq != last + 1, seq
                if pending is not None and (gap or kind != "fragment"):
                    incomplete(pending)  # a piece was never captured: never splice the next packet onto it
                    pending = None
                # After a gap a fragment piece may be a middle or last piece, which cannot be told from a first
                # one: pieces stay undecoded until a whole packet shows where the next fragment can start.
                synced = kind != "fragment" or (synced and not gap)
                if not synced:
                    rows.append(undecoded({**base, "crc": crc}, t, data, "fragment after a gap", framing))
                    continue
                extra = {}
                if kind == "fragment":
                    if pending is None:
                        pending = [seq, int.from_bytes(data[:4], "big"), bytearray(data[4:]), framing, [crc]]
                    else:
                        pending[2] += data
                        pending[4].append(crc)
                    if len(pending[2]) < pending[1]:
                        continue
                    seq, data, framing, crcs, pending = pending[0], bytes(pending[2]), pending[3], pending[4], None
                    crc = "bad" if "bad" in crcs else crcs[0]
                    extra = {"fragments": len(crcs)}
                duplicates = max(session.duplicates.get((direction, channel, piece), 0)
                                 for piece in range(seq, seq + extra.get("fragments", 1)))
                if duplicates and copies:
                    extra["copies"] = 1 + duplicates
                if data[:2] == b"\x00\x19":
                    framing = framing + ["app_combined"]
                for opcode, body, zero in _app(data):
                    row = {"_session": session, **base, "layer": "app", "t": t, "reliable": True,
                           "seq": seq, "opcode": f"0x{opcode:04x}", "len": len(body), "body": body.hex(),
                           **({"zero_prefix": True} if zero else {}), "crc": crc, "framing": framing, **extra}
                    rows.append(row)
            if pending is not None:
                incomplete(pending)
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

