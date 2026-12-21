# artnet-dmx

Art-Net to DMX512 node for one universe. It runs on the ELAN ESP32-S3 board: W5500 Ethernet in, SP3072E RS485 out. QLC+ is the intended controller.

The node answers `ArtPoll`, so it shows up in an Art-Net node list. It outputs the `ArtDmx` stream for its configured universe and ignores the others. The latest packet wins. When the stream stops, the last frame stays on the DMX output until the next packet or a power cycle. The green LED still goes out after one second without `ArtDmx`.

Wi-Fi is compiled out. The node uses DHCP. The universe is stored in NVS and survives a reboot. The default universe is 0.

## Hardware

| Function | Connection |
| --- | --- |
| Ethernet | W5500 on SPI2. INT 3, MISO 9, MOSI 46, SCK 10, CS 11, RST 8 |
| DMX | UART2. TX 21, RX 48, driver-enable 47 held high |
| Console | USB-C, USB Serial/JTAG |
| LEDs | GPIO 36 green, 37 orange, 38 and 39 unused |

DMX512 on the wire is 250 kbit/s, 8 data bits, 2 stop bits, with a break before each frame. The SP3072E is the 250 kbit/s slew-limited part of that family. A short run to a few fixtures is fine. A long cable or a heavy bus can be marginal because the edges are slow.

DMX pin 1 is ground, pin 2 is data−, pin 3 is data+. If the green LED shows incoming Art-Net and the fixture stays dark, swap the A and B screw terminals. Put 120 Ω across the data pair at the last fixture.

## LEDs

Active high. GPIO 38 and 39 are driven low so those lamps stay dark.

| LED | Meaning |
| --- | --- |
| Orange (GPIO 37) | Ethernet link. Steady on while the cable has link. |
| Green (GPIO 36) | Art-Net activity. On while `ArtDmx` for this universe arrived within the last second. The last DMX frame stays up after it goes out. |

Green is much brighter than orange, so activity is on green and the steady link lamp is orange.

## Build and flash

ESP-IDF 5.5, target ESP32-S3, 8 MB flash, DIO, 80 MHz.

```bash
source ~/esp-idf/export.sh
cd artnet-dmx
idf.py set-target esp32s3
idf.py build
idf.py -p /dev/cu.usbmodem* flash monitor
```

On macOS the USB Serial/JTAG port looks like `/dev/cu.usbmodem…`. Quit the monitor with Ctrl-].

Flashing replaces whatever firmware is on the board.

## USB console

The prompt is `artnet>`.

```text
status
universe
universe 1
```

`universe` prints the current Art-Net port address (0–32767). `universe <n>` saves it. The node name is `AN-` plus the last three bytes of the Ethernet MAC, so two boards are distinguishable without configuration. IP addresses come from DHCP.

## What to test first

Bring up a DMX fixture before installing QLC+. This repository includes a small Art-Net sender, so the Mac can already play the part of the controller. QLC+ only becomes useful once a lamp proves the RS485 output.

The Mac and the board must be on the same Ethernet subnet. Bind the probe to the Mac's Ethernet address, not its Wi-Fi address, or the packets leave on the wrong adapter. The board prints its address on the USB console when DHCP completes (`eth: Got IP …`).

Discover the node:

```bash
python3 tools/artnet_probe.py --bind 192.168.1.20 --dest 192.168.1.50
```

A healthy node answers with its IP, short name, and universe:

```text
192.168.1.50  AN-D0B9CF  universe 0
```

Then drive one channel for ten seconds. Channel numbers are 1–512. Level is 0–255.

```bash
python3 tools/artnet_probe.py --bind 192.168.1.20 --dest 192.168.1.50 --channel 1 --level 200 --seconds 10
```

During those ten seconds the green LED stays on and the monitor prints `DMX live`. About a second after the probe stops, the monitor prints `DMX holding` and the green LED goes out. The dimmer stays at the last level until the board loses power.

Replace the example addresses with the Mac and the board. `--dest` may be the node's IP or the subnet broadcast.

## Desk

`tools/artnet_desk.py` is a small controller for the same node: four dimmer faders, three 6-channel RGB spots, a cue list, and an OSC input from another program on this computer. It uses only the Python standard library.

```bash
python3 tools/artnet_desk.py --bind 192.168.1.20
python3 tools/artnet_desk.py --bind 192.168.1.20 --dest 192.168.1.50
```

`--bind` selects the Ethernet adapter, as with the probe. Leave `--dest` as the broadcast address to discover the node, or set it to the node IP. The desk sends from an ephemeral UDP port, so it does not occupy port 6454. It keeps streaming ArtDmx while it can reach the node. After the stream stops, the node holds the last frame.

The faders follow this layout. On each spot the first channel after red, green, and blue is the fixture master. It starts at 255, which is full open with no strobe. Values 191–254 set the strobe speed. Blackout returns each master to 255 and clears the other channels.

| Channels | Control |
| --- | --- |
| 1–4 | dimmers |
| 5–7, 11–13, 17–19 | spot 1, 2, and 3, red / green / blue |
| 8, 14, 20 | master of each spot |
| 9–10, 15–16, 21–22 | two remaining specials on each spot |

The status line shows the node short name and IP while ArtPollReply packets arrive, and `no reply` when they stop. Incoming OSC is listed at the bottom. The desk listens on `127.0.0.1` port 9000 (`--osc-port` changes it). A float from 0 to 1 is scaled to 0–255. Any other number is used as a DMX level.

```text
/dimmer/1
/spot/1/red          /spot/1/green    /spot/1/blue
/spot/1/master       /spot/3/special/2
/dmx/12
/cue 3               /cue/3           /program 3
/cue/store 3
/blackout
```

Store writes the current 512 levels to `tools/cues.json`. That file is local and is not part of the repository. Recall from the window or from `/cue` replaces the output in one step.

## QLC+

Install QLC+ after the fixture responds to the probe. Add an Art-Net output and set its Art-Net universe to the node's universe (0 unless you changed it). QLC+ output 1 is often Art-Net universe 0. The node should appear as `AN-……` after an ArtPoll. Patch the dimmer to that output and move a fader.

Several nodes can share one QLC+. Each extra board needs its own universe (`universe 1`, `universe 2`, …) if the chains should carry different data. Identical firmware and DHCP are enough when every chain should show the same DMX.
