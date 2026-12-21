# Wiring

The keyboard ribbon cable is **unplugged** from the typewriter mainboard. The
Arduino Mega sits in between: the keyboard is connected to the Mega, and the
Mega is connected to the two keyboard connectors of the mainboard.

```
 Keyboard (matrix)                Arduino Mega 2560              KX-R191 mainboard
 ┌───────────────┐   10 columns  ┌─────────────────┐  10 columns ┌──────────────────┐
 │ left connector├──────────────►│ D49..D40        │◄────────────┤ left connector   │
 │               │               │   D53..D50,     │             │                  │
 │               │    8 rows     │   D10..D15      │   8 rows    │                  │
 │ right conn.   ├──────────────►│ D37..D30        ├────────────►│ right connector  │
 │               │               │        D22..D29 │             │                  │
 │   pin 4 (GND) ├───────────────┼──── GND ────────┼─────────────┤ pin 4 (GND)      │
 │   pin 5 (LED) │◄──── 330 Ω ───┤ D39         D38 │◄────────────┤ pin 5 (caps LED) │
 └───────────────┘               └────────┬────────┘             └──────────────────┘
                                          │ USB
                                  ┌───────┴────────┐
                                  │ Raspberry Pi 5 │
                                  └────────────────┘
```

![Pinout](pinout.svg)

"Column" = pin of the left connector, "row" = pin of the right connector
(numbered as in the matrix table in the README, 0 = top).

## Typewriter side (mainboard)

| Connector | Pin | Mega pin | Port |
|-----------|-----|----------|------|
| left (columns) | 0, 1, 2, 3 | D53, D52, D51, D50 | PB0 … PB3 |
| left (columns) | 4, 5, 6, 7 | D10, D11, D12, D13 | PB4 … PB7 |
| left (columns) | 8 | D15 | PJ0 |
| left (columns) | 9 | D14 | PJ1 |
| right (rows) | 0, 1, 2, 3 | D22, D23, D24, D25 | PA0 … PA3 |
| right (rows) | 6, 7, 8, 9 | D26, D27, D28, D29 | PA4 … PA7 |
| right | 4 (GND) | GND | – |
| right | 5 (caps lock LED) | D38, plus 10 kΩ from D38 to GND | PD7 |

Two column wires on each other's pins can stay that way: `Y 79` tells the
firmware that L7 and L9 are swapped (kept in the EEPROM), `Y -` clears it.
Check a swap with keys (e.g. `typewriter-test printer`), not with the strobe
order: the typewriter does not strobe strictly from L9 down to L0.

## Keyboard side

| Connector | Pin | Mega pin | Port |
|-----------|-----|----------|------|
| left (columns) | 0 … 7 | D49, D48, D47, D46, D45, D44, D43, D42 | PL0 … PL7 |
| left (columns) | 8 | D41 | PG0 |
| left (columns) | 9 | D40 | PG1 |
| right (rows) | 0, 1, 2, 3 | D37, D36, D35, D34 | PC0 … PC3 |
| right (rows) | 6, 7, 8, 9 | D33, D32, D31, D30 | PC4 … PC7 |
| right | 4 (GND) | GND (shared with the typewriter) | – |
| right | 5 (caps lock LED) | D39 via a 330 Ω resistor | PG2 |

## Notes

- **Column 6** has no keys and can be left unconnected on both sides.
- **Pin 4** of the right connector (ground) is connected 1:1 from the
  mainboard to the keyboard and to the Mega's GND.
- **Pin 5** (caps lock LED) goes through the Mega so the Pi can control the
  LED (e.g. to blink Morse code). The Mega reads the mainboard's level on D38
  and normally just copies it to D39, so caps lock looks as before.
  - The **10 kΩ pull-down** on D38 keeps the input defined if the mainboard
    only drives the line while the LED is lit.
  - The **330 Ω resistor** limits the LED current. If the keyboard already
    has a series resistor for the LED, a wire is fine instead.
  - Measure R5 with caps lock on and off. The firmware assumes HIGH = LED on;
    if it is the other way round, add `-DCAPS_LED_ON_LEVEL=LOW` to
    `build_flags` in `firmware/platformio.ini`.
  - Without these two wires, connect pin 5 straight through as before; only
    the LED features are lost.
- The pins are tied to fixed ports (the firmware reads/writes whole ports so
  it reacts fast enough to the typewriter's strobes, which can be as short as ~100 µs). To use other
  pins, adapt the port accesses in `firmware/lib/TypewriterBridge/src/`
  (`TypewriterPort.cpp`, `KeyboardScanner.cpp`). The LED pins (D38, D39)
  are set in `CapsLed.cpp` and can be changed freely.
- The mainboard columns need pin change interrupts, so only certain pins
  work for them. Port B (D10–D13, D50–D53) and D14/D15 are used; the analog
  pins A8–A15 (port K) would work too, but are harder to reach. D0/D1 must
  stay free (USB serial to the Pi). D14/D15 (Serial3) and D50–D53 (SPI, ICSP
  header) are not needed for anything else.
- **D13 (column 7)** also drives the "L" LED of the Mega. On a genuine Mega
  2560 R3 the LED hangs behind a buffer (op-amp) and does not load the pin.
  On clones with an unbuffered LED, check that column 7 still works; if not,
  remove the LED's series resistor.
- Towards the typewriter the rows are driven push-pull, like in the original
  build: low for a pressed key, actively high otherwise. Merely releasing a
  row (open drain) was too slow: the typewriter still saw the key when it
  moved on to the next column, i.e. two keys at once.
- 5 V logic on the mainboard is assumed (the previous build ran that way). If
  in doubt, measure a column pin first.
- The Mega is powered via USB from the Pi. The Pi 5 itself has **no** direct
  connection to the typewriter (its GPIOs are 3.3 V only).

### Keyboard plug rotated by 180°

If the keyboard plug went on the other way round (both keyboard connectors
swapped and mirrored), the wires can stay as they are. The firmware is built
for that by default (`-DKEYBOARD_ROTATED_DEFAULT=1` in
`firmware/platformio.ini`, this machine is wired that way); `K 0` / `K 1`
switch at runtime and are kept in the EEPROM (`typewriter-test scanner`
detects a mismatch and offers to switch). The pins then carry:

| Keyboard | Mega pin |
|----------|----------|
| columns 0, 1, 2, 3 | D30, D31, D32, D33 |
| column 4 | D39 (through the 330 Ω resistor) |
| column 5 | GND |
| columns 6, 7, 8, 9 | D34, D35, D36, D37 |
| rows 0, 1, 2, 3 | D40, D41, D42, D43 |
| rows 6, 7, 8, 9 | D46, D47, D48, D49 |
| GND (right pin 4) | D44 (driven low) |
| caps lock LED (right pin 5) | D45 |

Two things are worse than with the normal wiring:

- Column 5 sits on GND, so it is always selected. The firmware reads it while
  no other column is selected and masks it out of the others. While a key on
  column 5 is held (s, d, h, j, ö, ä), keys in the same row are hidden:
  **Shift + ä gives ä**, not Ä.
- The LED has no series resistor on D45, so the firmware lights it through
  the internal pull-up only. It is much dimmer.
