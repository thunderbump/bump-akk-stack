"""Packet layouts used by the stock transcript and comparison."""
import socket
import struct


def _signed_coordinate(value: int) -> float:
    value &= 0x7ffff
    return (value - (1 << 19) if value & (1 << 18) else value) / 8


def _position(words: tuple[int, ...]) -> list[float]:
    return [
        _signed_coordinate(words[2]),
        _signed_coordinate(words[0] >> 12),
        _signed_coordinate(words[3] >> 10),
    ]


def decode_client_update(payload: bytes) -> dict:
    """One 46-byte client OP_ClientUpdate payload (the Rust server's ``position_sample`` layout)."""
    u16 = lambda at: int.from_bytes(payload[at:at + 2], "little")
    u32 = lambda at: int.from_bytes(payload[at:at + 4], "little")
    f32 = lambda at: struct.unpack_from("<f", payload, at)[0]
    raw_delta = u32(42) & 0x3ff
    return {
        "direction": "client_to_server",
        "opcode": "0x7dfc",
        "update_sequence": u16(0),
        "entity": u16(2),
        "position": [f32(18), f32(30), f32(26)],
        "delta": [f32(10), f32(38), f32(22)],
        "heading": u16(14) & 0xfff,
        "heading_delta": raw_delta - 0x400 if raw_delta & 0x200 else raw_delta,
        "animation": u32(34) & 0x3ff,
        "payload_hex": payload.hex(),
    }


def decode_ipv4_udp(frame: bytes) -> tuple[int, int, bytes] | None:
    """Parse one Ethernet-framed loopback IPv4/UDP frame from ``AF_PACKET``.

    Returns ``(src_port, dst_port, udp_payload)`` when the frame is IPv4, UDP,
    from 127.0.0.1 to 127.0.0.1 and long enough for its IP header length and
    UDP length field; None otherwise. The UDP payload length comes from the UDP
    header, not from the frame length.
    """
    ethernet_length = 14
    if len(frame) < ethernet_length + 20 or frame[12:14] != b"\x08\x00":
        return None
    version_and_length = frame[ethernet_length]
    ip_length = (version_and_length & 0xf) * 4
    if version_and_length >> 4 != 4 or ip_length < 20 or frame[23] != socket.IPPROTO_UDP:
        return None
    if frame[26:34] != b"\x7f\x00\x00\x01" * 2:
        return None

    udp_start = ethernet_length + ip_length
    if len(frame) < udp_start + 8:
        return None
    src_port, dst_port, udp_length = struct.unpack_from("!HHH", frame, udp_start)
    udp_end = udp_start + udp_length
    if udp_length < 8 or udp_end > len(frame):
        return None
    return src_port, dst_port, frame[udp_start + 8:udp_end]
