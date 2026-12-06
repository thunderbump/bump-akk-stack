import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "qeynos2-journey"))
import observer  # noqa: E402


ZONE_PORT = 17001
PEER_PORT = 40001
def udp_frame(payload, options=b"", protocol=socket.IPPROTO_UDP, source=b"\x7f\x00\x00\x01"):
    ip_header = struct.pack(
        "!BBHHHBBH4s4s", 0x45 + len(options) // 4, 0,
        20 + len(options) + 8 + len(payload), 0, 0, 64, protocol, 0,
        source, b"\x7f\x00\x00\x01",
    )
    udp_header = struct.pack("!HHHH", ZONE_PORT, PEER_PORT, 8 + len(payload), 0)
    return bytes(12) + b"\x08\x00" + ip_header + options + udp_header + payload


class ClientUpdate(unittest.TestCase):
    def test_client_update_captured_from_the_pinned_client(self):
        # A rest the pinned client fb883ca sent in run 20261129T163920Z-2cb45d (observer payload),
        # against that update's fields in the client's own trace (goto_arrived rest_trace_row).
        payload = bytes.fromhex("020001000000000000000000000000060000d7fe68c4000000000000484000409544"
                                "000000000000000000000000")
        row = observer.decode_client_update(payload)
        trace = {"animation": 0, "delta": [0.0, 0.0, 0.0], "heading": 1536,
                 "position": [-931.9818725585938, 1194.0, 3.125], "sequence": 2}
        self.assertEqual((row["update_sequence"], row["position"], row["delta"], row["heading"], row["animation"],
                          row["heading_delta"]),
                         (trace["sequence"], trace["position"], trace["delta"], trace["heading"], trace["animation"], 0))

class FrameTests(unittest.TestCase):
    def test_udp_header_sets_payload_length(self):
        self.assertEqual(observer.decode_ipv4_udp(udp_frame(b"packet") + b"padding"),
                         (ZONE_PORT, PEER_PORT, b"packet"))

    def test_uses_ipv4_header_length_with_options(self):
        frame = udp_frame(b"packet", options=b"\x01\x01\x01\x00")
        self.assertEqual(observer.decode_ipv4_udp(frame), (ZONE_PORT, PEER_PORT, b"packet"))

    def test_rejects_non_udp_and_non_loopback(self):
        self.assertIsNone(observer.decode_ipv4_udp(udp_frame(b"", protocol=socket.IPPROTO_TCP)))
        self.assertIsNone(observer.decode_ipv4_udp(udp_frame(b"", source=b"\x7f\x00\x00\x02")))
        frame = udp_frame(b"")
        self.assertIsNone(observer.decode_ipv4_udp(frame[:30] + b"\x0a\x00\x00\x01" + frame[34:]))
        self.assertIsNone(observer.decode_ipv4_udp(frame[:12] + b"\x86\xdd" + frame[14:]))

    def test_rejects_truncated_or_invalid_headers(self):
        frame = udp_frame(b"packet", options=b"\x01\x01\x01\x00")
        for length in (13, 33, 38, 45, len(frame) - 1):
            with self.subTest(length=length):
                self.assertIsNone(observer.decode_ipv4_udp(frame[:length]))
        self.assertIsNone(observer.decode_ipv4_udp(frame[:14] + b"\x44" + frame[15:]))
        self.assertIsNone(observer.decode_ipv4_udp(frame[:42] + b"\x00\x07" + frame[44:]))
