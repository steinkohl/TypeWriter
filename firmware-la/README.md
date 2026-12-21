# Logic analyzer firmware

Turns the Mega into a small SUMP / OpenBench Logic Sniffer compatible logic
analyzer on the **mainboard side of the harness**, so the typewriter's
keyboard lines can be looked at in PulseView or sigrok-cli (driver `ols`).
Nothing is driven: every pin is an input.

| sigrok channel | name | Mega pin |
|---|---|---|
| 0 … 3 | R0 … R3 | D22 … D25 |
| 4 … 7 | R6 … R9 | D26 … D29 |
| 8 … 14 | L0 … L6 | D53, D52, D51, D50, D10, D11, D12 |
| 15 | L7 | D2 |
| 16, 17 | L8, L9 | D15, D14 |
| 18 | R5 (only if wired to D38) | D38 |
| 19 … 23 | always 0 | – |

- Up to 2300 samples, up to 250 kHz. At 100 kHz that is 23 ms: one whole
  keyboard scan of the typewriter (one every 20 ms, about 150 µs per column).
- Trigger: one stage, level only (channel = 0 or 1), with pre-trigger.
- The typewriter only pulls its columns low. The default build puts the
  Mega's pull-ups on the columns so they read high in between; the
  `nopullup` build leaves them floating (useful to see what the pull-ups do).

## Use

```bash
sudo systemctl stop typewriterd
(cd firmware-la && pio run -t upload)          # or: pio run -e nopullup -t upload
sudo apt install sigrok-cli pulseview
```

Capture one scan cycle into a file (open it in PulseView later):

```bash
sigrok-cli -d ols:conn=/dev/serial/by-id/usb-1a86_USB2.0-Serial-if00-port0 \
  -C 0=R0,1=R1,2=R2,3=R3,4=R6,5=R7,6=R8,7=R9,8=L0,9=L1,10=L2,11=L3,12=L4,13=L5,14=L6,15=L7,16=L8,17=L9,18=R5 \
  -c samplerate=100k --samples 2300 -o scan.sr
```

Wait for a key: trigger on a row going low (here R1) while you press a key
on the keyboard or let the Mega inject one:

```bash
sigrok-cli -d ols:conn=/dev/serial/by-id/usb-1a86_USB2.0-Serial-if00-port0 \
  -c samplerate=100k:captureratio=20 --samples 2300 -t R1=0 -o key.sr
```

(`-t` takes the channel name only together with the same `-C` list; or use
the number: `-t 1=0`.)

In PulseView: *Connect to Device* → driver *Openbench Logic Sniffer & SUMP
compatibles (ols)* → interface *Serial port*, the Mega's port, 115200 baud →
*Scan for devices*. The Mega resets when the port is opened; if the scan finds
nothing the first time, press *Scan* again.

## Watching the typewriter react to a key

The `key` build also plays one key while it records, like a real key: the
row is pulled low exactly while its column is low (well under 1 µs late),
from 25 % of the capture to its end. Default key "1" (row 0, column 0):

```bash
(cd firmware-la && pio run -e key -t upload)
# another key, row/column as in pi/typewriter/keymap.py ("char": (row, column)):
(cd firmware-la && PLATFORMIO_BUILD_FLAGS="-DKEY_ROW=8 -DKEY_COL=4" pio run -e key -t upload)
```

Use a low sample rate to see several scans, e.g. 20 kHz = 115 ms
(`-c samplerate=20k --samples 2300`). Triggers are ignored in this build.

To look at the **original keyboard** instead of the Mega, plug the keyboard
onto the mainboard and connect the Mega's harness in parallel (same pins, GND
to R4). Then flash this firmware, it never drives anything.
