#!/usr/bin/env python3
"""Art-Net probe for the node under test. Python standard library only.

Discover nodes on the LAN, or stream one DMX channel so a dimmer can be checked
before QLC+ is installed.

  python3 tools/artnet_probe.py
  python3 tools/artnet_probe.py --dest 192.168.1.255
  python3 tools/artnet_probe.py --channel 1 --level 200 --seconds 10

Bind to the Ethernet interface of this Mac when Wi-Fi is also connected,
otherwise the broadcast can leave on the wrong adapter:

  python3 tools/artnet_probe.py --bind 192.168.1.20 --dest 192.168.1.255
"""

from __future__ import annotations

import argparse
import socket
import struct
import sys
import time

ARTNET_PORT = 6454
OP_POLL = 0x2000
OP_POLL_REPLY = 0x2100
OP_DMX = 0x5000


def art_poll() -> bytes:
    return b"Art-Net\x00" + struct.pack("<H", OP_POLL) + bytes((0, 14, 0, 0))


def art_dmx(universe: int, channel: int, level: int, sequence: int) -> bytes:
    slots = bytearray(512)
    slots[channel - 1] = level
    subuni = universe & 0xFF
    net = (universe >> 8) & 0x7F
    return (
        b"Art-Net\x00"
        + struct.pack("<H", OP_DMX)
        + bytes((0, 14, sequence & 0xFF, 0, subuni, net, 0x02, 0x00))
        + bytes(slots)
    )


def parse_reply(data: bytes) -> str | None:
    if len(data) < 44 or data[:8] != b"Art-Net\x00":
        return None
    op = struct.unpack_from("<H", data, 8)[0]
    if op != OP_POLL_REPLY:
        return None
    ip = ".".join(str(b) for b in data[10:14])
    short = data[26:44].split(b"\x00", 1)[0].decode("ascii", "replace")
    net = data[18] & 0x7F if len(data) > 18 else 0
    sub = data[19] & 0x0F if len(data) > 19 else 0
    sw = data[190] & 0x0F if len(data) > 190 else 0
    universe = (net << 8) | (sub << 4) | sw
    return f"{ip}  {short or '-'}  universe {universe}"


def open_socket(bind_ip: str) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        sock.bind((bind_ip, ARTNET_PORT))
    except OSError as exc:
        sys.exit(f"cannot bind {bind_ip}:{ARTNET_PORT}: {exc}")
    return sock


def discover(sock: socket.socket, dest: str, wait_s: float) -> int:
    sock.sendto(art_poll(), (dest, ARTNET_PORT))
    sock.settimeout(0.2)
    deadline = time.time() + wait_s
    seen: set[str] = set()
    while time.time() < deadline:
        try:
            data, _addr = sock.recvfrom(1024)
        except socket.timeout:
            continue
        line = parse_reply(data)
        if line and line not in seen:
            seen.add(line)
            print(line)
    if not seen:
        print("no ArtPollReply")
    return len(seen)


def stream(sock: socket.socket, dest: str, universe: int, channel: int, level: int, seconds: float) -> None:
    print(f"streaming universe {universe} channel {channel} at {level} for {seconds:.0f}s -> {dest}")
    sock.settimeout(0.01)
    sequence = 1
    end = time.time() + seconds
    next_poll = 0.0
    while time.time() < end:
        now = time.time()
        if now >= next_poll:
            sock.sendto(art_poll(), (dest, ARTNET_PORT))
            next_poll = now + 2.0
        sock.sendto(art_dmx(universe, channel, level, sequence), (dest, ARTNET_PORT))
        sequence = sequence % 255 + 1
        try:
            data, _addr = sock.recvfrom(1024)
        except socket.timeout:
            data = b""
        line = parse_reply(data) if data else None
        if line:
            print(line)
        time.sleep(0.03)


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover an Art-Net node or send one DMX channel.")
    parser.add_argument("--bind", default="0.0.0.0", help="local IP to send from (selects the Ethernet adapter)")
    parser.add_argument("--dest", default="255.255.255.255", help="node IP or subnet broadcast")
    parser.add_argument("--universe", type=int, default=0, help="Art-Net universe 0..32767")
    parser.add_argument("--channel", type=int, default=1, help="DMX channel 1..512")
    parser.add_argument("--level", type=int, default=None, help="channel level 0..255; omit to only discover")
    parser.add_argument("--seconds", type=float, default=10, help="how long to stream when --level is set")
    args = parser.parse_args()

    if not 0 <= args.universe <= 32767:
        sys.exit("universe must be 0..32767")
    if not 1 <= args.channel <= 512:
        sys.exit("channel must be 1..512")
    if args.level is not None and not 0 <= args.level <= 255:
        sys.exit("level must be 0..255")

    sock = open_socket(args.bind)
    try:
        if args.level is None:
            found = discover(sock, args.dest, 2.0)
            sys.exit(0 if found else 1)
        discover(sock, args.dest, 1.0)
        stream(sock, args.dest, args.universe, args.channel, args.level, args.seconds)
    finally:
        sock.close()


if __name__ == "__main__":
    main()
