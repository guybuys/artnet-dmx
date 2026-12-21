#!/usr/bin/env python3
"""Small Art-Net desk for the node in this repository.

Four dimmers, three 6-channel RGB spots, a cue list, and an OSC input from
another program on this machine. Python standard library only (tkinter).

  python3 tools/artnet_desk.py --bind 192.168.1.20
  python3 tools/artnet_desk.py --bind 192.168.1.20 --dest 192.168.1.50

Bind to the Ethernet address of this Mac when Wi-Fi is also connected.
The socket uses an ephemeral port, so it does not take UDP 6454 from QLC+.

DMX layout (channel numbers start at 1):

  1-4     dimmers
  5-7     spot 1 red, green, blue
  8       spot 1 master (255 = full, no strobe; 191-254 = strobe)
  9-10    spot 1 specials
  11-16   spot 2, same order
  17-22   spot 3, same order

OSC is received on 127.0.0.1 port 9000 (change with --osc-port). A float in
the range 0..1 is scaled to 0..255. Any other number is a DMX level.

  /dimmer/1                     float or int
  /spot/1/red                   /green  /blue   (r g b also work)
  /spot/1/master                same as /spot/1/special/1
  /spot/1/special/2             specials 2 and 3, same for /spot/2 and /spot/3
  /dmx/12                       any channel 1..512
  /cue 3                        or /cue/3, or /program with the same shape
  /cue/store 3                  store the current output as that cue
  /blackout

Cues are written to tools/cues.json. The desk keeps streaming ArtDmx while
the node is reachable. The node holds the last frame when the stream stops.
"""

from __future__ import annotations

import argparse
import json
import queue
import socket
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

ARTNET_PORT = 6454
OP_POLL = 0x2000
OP_POLL_REPLY = 0x2100
OP_DMX = 0x5000
FRAME_PERIOD = 1 / 30
REPLY_TIMEOUT = 3.0
CUES_PATH = Path(__file__).with_name("cues.json")

# Spot attribute -> DMX channel. The first channel after RGB is the fixture
# master: 255 is full open with no strobe, and 191-254 sets the strobe speed.
SPOTS = {
    1: {"red": 5, "green": 6, "blue": 7, "special": (8, 9, 10)},
    2: {"red": 11, "green": 12, "blue": 13, "special": (14, 15, 16)},
    3: {"red": 17, "green": 18, "blue": 19, "special": (20, 21, 22)},
}
MASTER_LEVEL = 255
SLIDER_CHANNELS = [1, 2, 3, 4]
for _spec in SPOTS.values():
    SLIDER_CHANNELS.extend([_spec["red"], _spec["green"], _spec["blue"], *_spec["special"]])

COLOUR_NAMES = {
    "r": "red",
    "red": "red",
    "g": "green",
    "green": "green",
    "b": "blue",
    "blue": "blue",
}


def art_poll() -> bytes:
    return b"Art-Net\x00" + struct.pack("<H", OP_POLL) + bytes((0, 14, 0, 0))


def art_dmx(universe: int, slots: bytes, sequence: int) -> bytes:
    subuni = universe & 0xFF
    net = (universe >> 8) & 0x7F
    return (
        b"Art-Net\x00"
        + struct.pack("<H", OP_DMX)
        + bytes((0, 14, sequence & 0xFF, 0, subuni, net, 0x02, 0x00))
        + bytes(slots)
    )


def parse_reply(data: bytes) -> dict | None:
    if len(data) < 44 or not data.startswith(b"Art-Net\x00"):
        return None
    op = struct.unpack_from("<H", data, 8)[0]
    if op != OP_POLL_REPLY:
        return None
    ip = ".".join(str(b) for b in data[10:14])
    short = data[26:44].split(b"\x00", 1)[0].decode("ascii", "replace")
    net = data[18] & 0x7F if len(data) > 18 else 0
    sub = data[19] & 0x0F if len(data) > 19 else 0
    sw = data[190] & 0x0F if len(data) > 190 else 0
    return {
        "ip": ip,
        "name": short or "-",
        "universe": (net << 8) | (sub << 4) | sw,
    }


def is_broadcast(host: str) -> bool:
    return host == "255.255.255.255" or host.endswith(".255")


def local_ipv4() -> list[str]:
    ips = ["0.0.0.0"]
    try:
        out = subprocess.check_output(["ifconfig"], text=True, errors="replace")
    except (OSError, subprocess.CalledProcessError):
        return ips
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "inet" and parts[1] != "127.0.0.1":
            if parts[1] not in ips:
                ips.append(parts[1])
    return ips


def _read_osc_string(data: bytes, offset: int) -> tuple[str, int]:
    end = data.find(b"\x00", offset)
    if end < 0:
        raise ValueError("unterminated string")
    text = data[offset:end].decode("utf-8", "replace")
    size = end - offset + 1
    return text, offset + ((size + 3) & ~3)


def parse_message(data: bytes) -> tuple[str, list]:
    address, offset = _read_osc_string(data, 0)
    if not address.startswith("/"):
        raise ValueError("not a message")
    tags, offset = _read_osc_string(data, offset)
    if not tags.startswith(","):
        raise ValueError("missing typetag")
    args: list = []
    for tag in tags[1:]:
        if tag == "i":
            args.append(struct.unpack_from(">i", data, offset)[0])
            offset += 4
        elif tag == "f":
            args.append(struct.unpack_from(">f", data, offset)[0])
            offset += 4
        elif tag == "d":
            args.append(struct.unpack_from(">d", data, offset)[0])
            offset += 8
        elif tag == "h":
            args.append(struct.unpack_from(">q", data, offset)[0])
            offset += 8
        elif tag == "s":
            text, offset = _read_osc_string(data, offset)
            args.append(text)
        elif tag == "T":
            args.append(True)
        elif tag == "F":
            args.append(False)
        elif tag in ("N", "I"):
            args.append(None)
        elif tag == "b":
            size = struct.unpack_from(">i", data, offset)[0]
            offset += 4
            args.append(bytes(data[offset : offset + size]))
            offset += (size + 3) & ~3
        else:
            raise ValueError(f"unsupported type {tag}")
    return address, args


def parse_packet(data: bytes) -> list[tuple[str, list]]:
    if data.startswith(b"#bundle\x00"):
        offset = 16
        found: list[tuple[str, list]] = []
        while offset + 4 <= len(data):
            size = struct.unpack_from(">i", data, offset)[0]
            offset += 4
            if size < 0 or offset + size > len(data):
                break
            found.extend(parse_packet(data[offset : offset + size]))
            offset += size
        return found
    return [parse_message(data)]


def dmx_level(value: object) -> int | None:
    """Map an OSC number onto a DMX slot. Floats of 0..1 are full-scale."""
    if isinstance(value, bool):
        return 255 if value else 0
    if isinstance(value, int):
        return max(0, min(255, value))
    if isinstance(value, float):
        scaled = value * 255 if 0.0 <= value <= 1.0 else value
        return max(0, min(255, int(round(scaled))))
    return None


def format_args(args: list) -> str:
    parts: list[str] = []
    for value in args:
        if isinstance(value, float):
            parts.append(f"{value:.3f}".rstrip("0").rstrip("."))
        else:
            parts.append(str(value))
    return " ".join(parts)


def cue_number(parts: list[str], args: list) -> int | None:
    if parts and parts[0].isdigit():
        number = int(parts[0])
        return number if number >= 1 else None
    for value in args:
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and float(value).is_integer():
            number = int(value)
            return number if number >= 1 else None
    return None


def channel_for(parts: list[str]) -> int | None:
    if len(parts) < 2:
        return None
    head = parts[0].casefold()
    if head == "dimmer" and parts[1].isdigit():
        number = int(parts[1])
        return number if 1 <= number <= 4 else None
    if head == "dmx" and parts[1].isdigit():
        number = int(parts[1])
        return number if 1 <= number <= 512 else None
    if head != "spot" or not parts[1].isdigit() or len(parts) < 3:
        return None
    spec = SPOTS.get(int(parts[1]))
    if spec is None:
        return None
    attr = parts[2].casefold()
    colour = COLOUR_NAMES.get(attr)
    if colour:
        return spec[colour]
    if attr == "master":
        return spec["special"][0]
    if attr == "special" and len(parts) >= 4 and parts[3].isdigit():
        index = int(parts[3])
        if 1 <= index <= 3:
            return spec["special"][index - 1]
    return None


class Show:
    """DMX buffer and cue list. The Art-Net thread only reads the buffer."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.slots = bytearray(512)
        self.open_masters()
        self.cues: dict[int, dict] = {}
        self.load()

    def open_masters(self) -> None:
        for spec in SPOTS.values():
            self.slots[spec["special"][0] - 1] = MASTER_LEVEL

    def set_level(self, channel: int, level: int) -> None:
        with self.lock:
            self.slots[channel - 1] = max(0, min(255, level))

    def frame(self) -> bytes:
        with self.lock:
            return bytes(self.slots)

    def levels(self) -> list[int]:
        with self.lock:
            return list(self.slots)

    def restore(self, levels: list[int]) -> None:
        with self.lock:
            count = min(512, len(levels))
            self.slots[:count] = bytes(max(0, min(255, int(v))) for v in levels[:count])
            if count < 512:
                self.slots[count:] = bytes(512 - count)

    def blackout(self) -> None:
        with self.lock:
            self.slots[:] = bytes(512)
            self.open_masters()

    def store_cue(self, number: int, name: str | None) -> None:
        label = (name or "").strip() or f"Cue {number}"
        self.cues[number] = {"name": label, "levels": self.levels()}
        self.save()

    def recall_cue(self, number: int) -> bool:
        cue = self.cues.get(number)
        if cue is None:
            return False
        self.restore(cue["levels"])
        return True

    def delete_cue(self, number: int) -> None:
        self.cues.pop(number, None)
        self.save()

    def next_number(self) -> int:
        return max(self.cues) + 1 if self.cues else 1

    def apply_osc(self, address: str, args: list) -> tuple[str, str, int]:
        """Return summary, refresh ("none"|"one"|"all"), and a channel."""
        parts = [part for part in address.strip().split("/") if part]
        if not parts:
            return "empty path", "none", 0
        head = parts[0].casefold()
        rest = parts[1:]
        if head in ("cue", "program"):
            if rest and rest[0].casefold() == "store":
                number = cue_number(rest[1:], args)
                if number is None:
                    return "store needs a cue number", "none", 0
                self.store_cue(number, None)
                return f"stored cue {number}", "cues", 0
            number = cue_number(rest, args)
            if number is None:
                return "cue needs a number", "none", 0
            if not self.recall_cue(number):
                return f"cue {number} is empty", "none", 0
            return f"cue {number}", "all", 0
        if head == "blackout":
            self.blackout()
            return "blackout", "all", 0
        channel = channel_for(parts)
        if channel is None:
            return "no channel", "none", 0
        if not args:
            return "no value", "none", 0
        level = dmx_level(args[0])
        if level is None:
            return "value is not a number", "none", 0
        self.set_level(channel, level)
        return f"channel {channel} = {level}", "one", channel

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        cues = raw.get("cues", {})
        if not isinstance(cues, dict):
            return
        for key, cue in cues.items():
            if not str(key).isdigit() or not isinstance(cue, dict):
                continue
            levels = cue.get("levels")
            if not isinstance(levels, list):
                continue
            self.cues[int(key)] = {
                "name": str(cue.get("name") or f"Cue {key}"),
                "levels": [int(v) for v in levels[:512]],
            }

    def save(self) -> None:
        payload = {
            "cues": {
                str(number): {"name": cue["name"], "levels": cue["levels"]}
                for number, cue in sorted(self.cues.items())
            }
        }
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)


class LinkConfig:
    def __init__(self, bind: str, dest: str, universe: int, osc_port: int) -> None:
        self._lock = threading.Lock()
        self.bind = bind
        self.dest = dest
        self.universe = universe
        self.osc_port = osc_port
        self.generation = 0

    def update(self, bind: str, dest: str, universe: int, osc_port: int) -> None:
        with self._lock:
            self.bind = bind
            self.dest = dest
            self.universe = universe
            self.osc_port = osc_port
            self.generation += 1

    def snapshot(self) -> tuple[str, str, int, int, int]:
        with self._lock:
            return self.bind, self.dest, self.universe, self.osc_port, self.generation


class Engine:
    """Art-Net sender plus OSC receiver. The UI drains `inbox` on the main thread."""

    def __init__(self, show: Show, config: LinkConfig) -> None:
        self.show = show
        self.config = config
        self.inbox: queue.Queue = queue.Queue(maxsize=400)
        self.status = "looking for a node"
        self.osc_status = "OSC starting"
        self._status_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        self._threads = [
            threading.Thread(target=self._artnet_loop, name="artnet", daemon=True),
            threading.Thread(target=self._osc_loop, name="osc", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        self._stop.set()

    def set_status(self, text: str) -> None:
        with self._status_lock:
            self.status = text

    def set_osc_status(self, text: str) -> None:
        with self._status_lock:
            self.osc_status = text

    def read_status(self) -> tuple[str, str]:
        with self._status_lock:
            return self.status, self.osc_status

    def push(self, item: tuple) -> None:
        try:
            self.inbox.put_nowait(item)
        except queue.Full:
            try:
                self.inbox.get_nowait()
            except queue.Empty:
                pass
            try:
                self.inbox.put_nowait(item)
            except queue.Full:
                pass

    def _artnet_loop(self) -> None:
        sock: socket.socket | None = None
        generation = -1
        sequence = 1
        next_poll = 0.0
        last_reply = 0.0
        node_ip: str | None = None
        node_label = ""
        while not self._stop.is_set():
            bind, dest, universe, _port, gen = self.config.snapshot()
            if sock is None or gen != generation:
                if sock is not None:
                    sock.close()
                generation = gen
                node_ip = None
                node_label = ""
                last_reply = 0.0
                next_poll = 0.0
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.bind((bind, 0))
                    sock.setblocking(False)
                except OSError as exc:
                    sock = None
                    self.set_status(f"cannot bind {bind}: {exc}")
                    self._stop.wait(1.0)
                    continue
            now = time.time()
            target = dest if not is_broadcast(dest) else node_ip
            try:
                if now >= next_poll:
                    sock.sendto(art_poll(), (dest, ARTNET_PORT))
                    next_poll = now + 1.0
                if target:
                    sock.sendto(art_dmx(universe, self.show.frame(), sequence), (target, ARTNET_PORT))
                    sequence = sequence % 255 + 1
            except OSError as exc:
                self.set_status(f"send failed: {exc}")
                self._stop.wait(0.5)
                continue
            while True:
                try:
                    data, _addr = sock.recvfrom(2048)
                except BlockingIOError:
                    break
                except OSError:
                    break
                reply = parse_reply(data)
                if reply is None:
                    continue
                last_reply = now
                node_ip = reply["ip"]
                extra = ""
                if reply["universe"] != universe:
                    extra = f" · node universe {reply['universe']} (sending {universe})"
                node_label = f"{reply['name']} · {reply['ip']}{extra}"
            if node_label and now - last_reply <= REPLY_TIMEOUT:
                self.set_status(node_label)
            elif target or node_ip:
                self.set_status("no reply")
            else:
                self.set_status("looking for a node")
            self._stop.wait(FRAME_PERIOD)

    def _osc_loop(self) -> None:
        sock: socket.socket | None = None
        seen = -1
        while not self._stop.is_set():
            _bind, _dest, _universe, port, gen = self.config.snapshot()
            if sock is None or gen != seen:
                if sock is not None:
                    sock.close()
                seen = gen
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.bind(("127.0.0.1", port))
                    sock.settimeout(0.3)
                except OSError as exc:
                    sock = None
                    self.set_osc_status(f"OSC port {port} failed: {exc}")
                    self._stop.wait(1.0)
                    continue
                self.set_osc_status(f"OSC 127.0.0.1:{port}")
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                sock.close()
                sock = None
                continue
            try:
                messages = parse_packet(data)
            except (ValueError, struct.error) as exc:
                self.push((addr, "", [], f"not OSC ({exc})"))
                continue
            for address, args in messages:
                self.push((addr, address, args, ""))


class DeskView:
    def __init__(self, root: tk.Tk, show: Show, engine: Engine, config: LinkConfig) -> None:
        self.root = root
        self.show = show
        self.engine = engine
        self.config = config
        self.suspend = False
        self.vars: dict[int, tk.IntVar] = {}
        self.swatches: dict[int, tk.Canvas] = {}
        self.last_status = ("", "")
        self.log_lines: list[tuple[str | None, str]] = []

        root.title("Art-Net desk")
        root.configure(bg="#1c1c1c")
        style = ttk.Style(root)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Desk.TFrame", background="#1c1c1c")
        style.configure("Desk.TLabel", background="#1c1c1c", foreground="#e8e8e8")
        style.configure("Spot.TLabelframe", background="#262626", foreground="#e8e8e8")
        style.configure("Spot.TLabelframe.Label", background="#262626", foreground="#e8e8e8")
        style.configure("Desk.TButton", padding=4)

        outer = ttk.Frame(root, style="Desk.TFrame", padding=10)
        outer.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        self.status = tk.Label(outer, text="looking for a node", anchor="w", bg="#1c1c1c", fg="#e8e8e8")
        self.status.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.osc_label = tk.Label(outer, text="OSC starting", anchor="e", bg="#1c1c1c", fg="#9ad")
        self.osc_label.grid(row=0, column=1, sticky="e", pady=(0, 6))

        bind, dest, universe, osc_port, _gen = config.snapshot()
        link = ttk.Frame(outer, style="Desk.TFrame")
        link.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.bind_var = tk.StringVar(value=bind)
        self.dest_var = tk.StringVar(value=dest)
        self.universe_var = tk.IntVar(value=universe)
        self.osc_port_var = tk.IntVar(value=osc_port)
        self._field(link, 0, "Bind", ttk.Combobox(link, textvariable=self.bind_var, values=local_ipv4(), width=16))
        self._field(link, 2, "Dest", ttk.Entry(link, textvariable=self.dest_var, width=16))
        self._field(link, 4, "Universe", tk.Spinbox(link, from_=0, to=32767, textvariable=self.universe_var, width=7))
        self._field(link, 6, "OSC port", tk.Spinbox(link, from_=1, to=65535, textvariable=self.osc_port_var, width=7))
        ttk.Button(link, text="Apply", command=self.apply_link).grid(row=0, column=8, padx=(8, 0))

        dimmers = ttk.LabelFrame(outer, text="Dimmers  1–4", style="Spot.TLabelframe", padding=8)
        dimmers.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        for index, channel in enumerate((1, 2, 3, 4)):
            self._vertical_slider(dimmers, index, channel, f"Dim {channel}")

        spots = ttk.Frame(outer, style="Desk.TFrame")
        spots.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        for index in range(len(SPOTS)):
            spots.columnconfigure(index, weight=1)
        for index, spot in enumerate(SPOTS):
            self._spot(spots, index, spot)
        ttk.Label(
            spots,
            text="Master at 255 is full open, without strobe. 191–254 sets the strobe speed.",
            style="Desk.TLabel",
        ).grid(row=1, column=0, columnspan=len(SPOTS), sticky="w", pady=(6, 0))

        cues = ttk.LabelFrame(outer, text="Cues", style="Spot.TLabelframe", padding=8)
        cues.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.cue_list = tk.Listbox(cues, height=6, width=36, bg="#111", fg="#e8e8e8", selectbackground="#345")
        self.cue_list.grid(row=0, column=0, rowspan=3, sticky="ns")
        self.cue_list.bind("<Double-Button-1>", lambda _event: self.recall_selected())
        buttons = ttk.Frame(cues, style="Desk.TFrame")
        buttons.grid(row=0, column=1, sticky="nw", padx=(8, 0))
        ttk.Button(buttons, text="Recall", command=self.recall_selected).grid(row=0, column=0, padx=(0, 4))
        ttk.Button(buttons, text="Store", command=self.store_current).grid(row=0, column=1, padx=(0, 4))
        ttk.Button(buttons, text="Delete", command=self.delete_selected).grid(row=0, column=2, padx=(0, 4))
        ttk.Button(buttons, text="Blackout", command=self.blackout).grid(row=0, column=3)
        form = ttk.Frame(cues, style="Desk.TFrame")
        form.grid(row=1, column=1, sticky="nw", padx=(8, 0), pady=(6, 0))
        ttk.Label(form, text="Number", style="Desk.TLabel").grid(row=0, column=0, sticky="w")
        self.cue_number = ttk.Entry(form, width=6)
        self.cue_number.grid(row=0, column=1, padx=(4, 8))
        ttk.Label(form, text="Name", style="Desk.TLabel").grid(row=0, column=2, sticky="w")
        self.cue_name = ttk.Entry(form, width=18)
        self.cue_name.grid(row=0, column=3, padx=(4, 0))
        hint = ttk.Label(
            cues,
            text="OSC /cue 3 recalls. /cue/store 3 stores the current levels.",
            style="Desk.TLabel",
        )
        hint.grid(row=2, column=1, sticky="w", padx=(8, 0), pady=(6, 0))

        log_frame = ttk.LabelFrame(outer, text="OSC", style="Spot.TLabelframe", padding=8)
        log_frame.grid(row=5, column=0, columnspan=2, sticky="nsew")
        outer.rowconfigure(5, weight=1)
        self.log = tk.Text(log_frame, height=8, bg="#111", fg="#d7d7d7", wrap="none", state=tk.DISABLED)
        self.log.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(log_frame, command=self.log.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self.refresh_cues()
        self.sync_sliders()
        self.root.after(50, self.drain)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _field(self, parent: ttk.Frame, column: int, label: str, widget: tk.Widget) -> None:
        ttk.Label(parent, text=label, style="Desk.TLabel").grid(row=0, column=column, padx=(8 if column else 0, 4))
        widget.grid(row=0, column=column + 1)

    def _attach_var(self, channel: int) -> tk.IntVar:
        var = tk.IntVar(value=self.show.levels()[channel - 1])
        var.trace_add("write", lambda *_args, ch=channel: self._on_var(ch))
        self.vars[channel] = var
        return var

    def _on_var(self, channel: int) -> None:
        if self.suspend:
            return
        try:
            level = int(self.vars[channel].get())
        except (tk.TclError, ValueError):
            return
        self.show.set_level(channel, level)
        self.paint_swatches(channel)

    def _vertical_slider(self, parent: tk.Widget, column: int, channel: int, label: str) -> None:
        var = self._attach_var(channel)
        frame = ttk.Frame(parent, style="Desk.TFrame")
        frame.grid(row=0, column=column, padx=8)
        ttk.Label(frame, text=label, style="Desk.TLabel").grid(row=0)
        tk.Scale(
            frame,
            from_=255,
            to=0,
            orient=tk.VERTICAL,
            variable=var,
            length=170,
            showvalue=False,
            bg="#262626",
            fg="#e8e8e8",
            highlightthickness=0,
            troughcolor="#111",
        ).grid(row=1, pady=4)
        ttk.Label(frame, textvariable=var, style="Desk.TLabel", width=3).grid(row=2)

    def _horizontal_slider(self, parent: tk.Widget, row: int, channel: int, label: str) -> None:
        var = self._attach_var(channel)
        ttk.Label(parent, text=label, style="Desk.TLabel", width=10).grid(row=row, column=0, sticky="w")
        tk.Scale(
            parent,
            from_=0,
            to=255,
            orient=tk.HORIZONTAL,
            variable=var,
            showvalue=False,
            length=140,
            bg="#262626",
            fg="#e8e8e8",
            highlightthickness=0,
            troughcolor="#111",
        ).grid(row=row, column=1, sticky="ew", padx=4)
        ttk.Label(parent, textvariable=var, style="Desk.TLabel", width=3).grid(row=row, column=2, sticky="e")

    def _spot(self, parent: tk.Widget, column: int, spot: int) -> None:
        spec = SPOTS[spot]
        frame = ttk.LabelFrame(
            parent,
            text=f"Spot {spot}   {spec['red']}–{spec['special'][2]}",
            style="Spot.TLabelframe",
            padding=8,
        )
        frame.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 8, 0))
        swatch = tk.Canvas(frame, width=72, height=72, bg="#000000", highlightthickness=1, highlightbackground="#666")
        swatch.grid(row=0, column=0, rowspan=3, padx=(0, 8))
        self.swatches[spot] = swatch
        colours = (("R", spec["red"]), ("G", spec["green"]), ("B", spec["blue"]))
        for row, (label, channel) in enumerate(colours):
            self._horizontal_slider(frame, row, channel, label)
        labels = ("Master", "Special 2", "Special 3")
        for row, (label, channel) in enumerate(zip(labels, spec["special"])):
            self._horizontal_slider(frame, row + 3, channel, label)

    def paint_swatches(self, channel: int = 0) -> None:
        levels = self.show.levels()
        for spot, spec in SPOTS.items():
            watched = (spec["red"], spec["green"], spec["blue"])
            if channel and channel not in watched:
                continue
            colour = "#{:02x}{:02x}{:02x}".format(*(levels[ch - 1] for ch in watched))
            self.swatches[spot].configure(bg=colour)

    def sync_sliders(self) -> None:
        levels = self.show.levels()
        self.suspend = True
        try:
            for channel, var in self.vars.items():
                var.set(levels[channel - 1])
        finally:
            self.suspend = False
        self.paint_swatches()

    def apply_link(self) -> None:
        bind = self.bind_var.get().strip() or "0.0.0.0"
        dest = self.dest_var.get().strip() or "255.255.255.255"
        try:
            universe = int(self.universe_var.get())
            osc_port = int(self.osc_port_var.get())
        except (tk.TclError, ValueError):
            self.engine.set_status("universe and OSC port must be numbers")
            return
        if not 0 <= universe <= 32767 or not 1 <= osc_port <= 65535:
            self.engine.set_status("universe must be 0..32767 and OSC port 1..65535")
            return
        self.config.update(bind, dest, universe, osc_port)

    def selected_cue(self) -> int | None:
        selection = self.cue_list.curselection()
        if not selection:
            typed = self.cue_number.get().strip()
            return int(typed) if typed.isdigit() else None
        label = self.cue_list.get(selection[0])
        head = label.split()[0] if label else ""
        return int(head) if head.isdigit() else None

    def refresh_cues(self) -> None:
        self.cue_list.delete(0, tk.END)
        for number, cue in sorted(self.show.cues.items()):
            self.cue_list.insert(tk.END, f"{number}   {cue['name']}")

    def store_current(self) -> None:
        typed = self.cue_number.get().strip()
        number = int(typed) if typed.isdigit() and int(typed) >= 1 else self.show.next_number()
        self.show.store_cue(number, self.cue_name.get())
        self.cue_number.delete(0, tk.END)
        self.cue_number.insert(0, str(number))
        self.refresh_cues()
        self.push_log(None, f"{time.strftime('%H:%M:%S')}  stored cue {number}", False)

    def recall_selected(self) -> None:
        number = self.selected_cue()
        if number is None or not self.show.recall_cue(number):
            self.push_log(None, f"{time.strftime('%H:%M:%S')}  cue is empty", False)
            return
        self.sync_sliders()
        self.push_log(None, f"{time.strftime('%H:%M:%S')}  recalled cue {number}", False)

    def delete_selected(self) -> None:
        number = self.selected_cue()
        if number is None:
            return
        self.show.delete_cue(number)
        self.refresh_cues()

    def blackout(self) -> None:
        self.show.blackout()
        self.sync_sliders()

    def push_log(self, path: str | None, text: str, replace: bool) -> None:
        if replace and self.log_lines and self.log_lines[-1][0] == path:
            self.log_lines[-1] = (path, text)
            redraw = True
        else:
            self.log_lines.append((path if replace else None, text))
            if len(self.log_lines) > 200:
                del self.log_lines[:-200]
            redraw = True
        if not redraw:
            return
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.insert(tk.END, "\n".join(line for _path, line in self.log_lines) + "\n")
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def drain(self) -> None:
        while True:
            try:
                addr, address, args, error = self.engine.inbox.get_nowait()
            except queue.Empty:
                break
            stamp = time.strftime("%H:%M:%S")
            src = f"{addr[0]}:{addr[1]}"
            if error:
                self.push_log(None, f"{stamp}  {src}  {error}", False)
                continue
            summary, refresh, channel = self.show.apply_osc(address, args)
            if refresh == "all":
                self.sync_sliders()
                self.refresh_cues()
            elif refresh == "cues":
                self.refresh_cues()
            elif refresh == "one" and channel in self.vars:
                self.suspend = True
                try:
                    self.vars[channel].set(self.show.levels()[channel - 1])
                finally:
                    self.suspend = False
                self.paint_swatches(channel)
            args_text = format_args(args)
            detail = f"{address}  {args_text}  -> {summary}".rstrip()
            self.push_log(address if refresh == "one" else None, f"{stamp}  {src}  {detail}", refresh == "one")
        artnet, osc = self.engine.read_status()
        if (artnet, osc) != self.last_status:
            self.last_status = (artnet, osc)
            self.status.configure(text=artnet, fg=status_colour(artnet))
            self.osc_label.configure(text=osc)
        self.root.after(50, self.drain)

    def close(self) -> None:
        self.engine.stop()
        self.root.destroy()


def status_colour(text: str) -> str:
    if text.startswith(("no reply", "looking", "cannot", "send failed", "universe")):
        return "#e07070"
    if "node universe" in text:
        return "#e0b050"
    return "#7dcea0"


def main() -> None:
    parser = argparse.ArgumentParser(description="Art-Net desk with an OSC input and a cue list.")
    parser.add_argument("--bind", default="0.0.0.0", help="local IP to send from (selects the Ethernet adapter)")
    parser.add_argument("--dest", default="255.255.255.255", help="node IP, or broadcast until a node replies")
    parser.add_argument("--universe", type=int, default=0, help="Art-Net universe 0..32767")
    parser.add_argument("--osc-port", type=int, default=9000, help="UDP port for OSC on 127.0.0.1")
    args = parser.parse_args()
    if not 0 <= args.universe <= 32767:
        sys.exit("universe must be 0..32767")
    if not 1 <= args.osc_port <= 65535:
        sys.exit("OSC port must be 1..65535")

    show = Show(CUES_PATH)
    config = LinkConfig(args.bind, args.dest, args.universe, args.osc_port)
    engine = Engine(show, config)
    root = tk.Tk()
    DeskView(root, show, engine, config)
    engine.start()
    root.mainloop()


if __name__ == "__main__":
    main()
