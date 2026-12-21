# Serial protocol Pi ⇄ Mega

USB serial, 115200 baud, 8N1. ASCII lines terminated by `\n`.
A key is written as two digits `<row><col>` (e.g. `03` = "e", `87` = Shift),
see the matrix table in the README.

The Pi always sends exactly one command and waits for `ok` or `err …`
(stop-and-wait, which also takes care of flow control).

## Pi → Mega

| Command | Meaning |
|---------|---------|
| `T <keys> [gap_ms]` | Tap a key. With several keys (max. 4), all but the last are modifiers: they are pressed first and released last. `T 8703 75` = Shift+e, then a 75 ms pause. `ok` is sent only once the key has been released and the pause is over. |
| `P 0` / `P 1` | Physical keyboard passthrough off/on (on after reset). |
| `H <n>` | Number of typewriter scan cycles a key is held (1–50, default 2). |
| `X` | Cancel: release all keys pressed by the Pi. |
| `L A` / `L 0` / `L 1` | Caps lock LED: automatic (mirrors the typewriter, default), off, on. |
| `M [unit_ms] <text>` | Blink `<text>` as Morse code on the caps lock LED (A–Z, 0–9, spaces; max. 60 characters). `unit_ms` is the length of a dot (20–2000, default 120). Answers `ok` at once; blinking runs alongside taps. A new `M` replaces a running message, `M` alone stops it. Afterwards the LED returns to its `L` mode. |
| `S [ms]` | Diagnostics: watch the typewriter's column strobes for `ms` (default 300, max. 2000) and report `scan ms=… c0=… … c9=… multi=… overlap_us=… low_us=min-max gap_us=… u0=min-max … u9=min-max order=…`: strobes per column, how often (and for how long at most) several columns were low at once, strobe length, shortest gap between releasing one column and strobing the next, strobe length per column (`u<n>`, µs), and the order of the strobes. Blocks meanwhile. |
| `W` | Diagnostics: electrical self test of the keyboard lines and the mainboard rows. Reports `low <pin>` (line low on its own) and `short <pin> <pin>` (two lines connected), with Arduino pin numbers. No key may be pressed. |
| `K 0` / `K 1` | Keyboard plug wired normally / rotated by 180° (see [wiring.md](wiring.md#keyboard-plug-rotated-by-180)). Kept in the EEPROM. |
| `Y <a><b>` / `Y -` | Mainboard column wires `a` and `b` are on each other's pins (`Y 79` = L7 and L9 swapped) / no swap. Kept in the EEPROM; taps and `S` then use the real column numbers. |
| `?` | Status: `status fw=6 passthrough=1 scans=2 busy=0 led=A morse=0 caps=0 kb=0 mbswap=-`, then `ok`. `kb=1`: rotated keyboard wiring (`K 1`); `mbswap=79`: columns swapped with `Y 79`. |

## Mega → Pi

| Line | Meaning |
|------|---------|
| `hello typewriter-bridge <version>` | after reset (the Mega restarts when the Pi opens the port) |
| `ok` | command done |
| `err <reason>` | `noscan` (typewriter is not scanning the keyboard – switched off?), `busy`, `keys`, `row`, `arg`, `cmd`, `long` |
| `D<row><col>` | key of the physical keyboard pressed (sent at any time, also with `P 0`) |
| `U<row><col>` | key released |
| `C1` / `C0` | the typewriter switched its caps lock LED on / off |

## Trying it by hand

```bash
cd firmware && pio device monitor
```

Then type e.g. `T 03`: the typewriter types an "e". `M SOS` blinks SOS on
the caps lock LED.
