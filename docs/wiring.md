# Wiring

The keyboard ribbon cable is **unplugged** from the typewriter mainboard. The
Arduino Mega sits in between: the keyboard is connected to the Mega, and the
Mega is connected to the two keyboard connectors of the mainboard.

```
 Keyboard (matrix)                Arduino Mega 2560              KX-R191 mainboard
 ┌───────────────┐   10 columns  ┌─────────────────┐  10 columns ┌──────────────────┐
 │ left connector├──────────────►│ D30..D37, D39,  │◄────────────┤ left connector   │
 │               │               │ GND  D53..D50,  │             │                  │
 │               │    8 rows     │      D10..D15   │   8 rows    │                  │
 │ right conn.   ├──────────────►│ D40..D49        ├────────────►│ right connector  │
 │               │               │        D22..D29 │             │                  │
 │   pin 4 (GND) ├───────────────┤ D44         GND ├─────────────┤ pin 4 (GND)      │
 │   pin 5 (LED) │◄──────────────┤ D45         D38 │◄────────────┤ pin 5 (caps LED) │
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
| left (columns) | 4, 5, 6 | D10, D11, D12 | PB4 … PB6 |
| left (columns) | 7 | D2 | PE4 (INT4) |
| left (columns) | 8 | D15 | PJ0 |
| left (columns) | 9 | D14 | PJ1 |
| right (rows) | 0, 1, 2, 3 | D22, D23, D24, D25 | PA0 … PA3 |
| right (rows) | 6, 7, 8, 9 | D26, D27, D28, D29 | PA4 … PA7 |
| right | 4 (GND) | GND | – |
| right | 5 (caps lock LED) | D38, plus 10 kΩ from D38 to GND | PD7 |

## Keyboard side

This is how this machine is wired (the keyboard plug sits on the harness
turned by 180° compared to the mainboard side; the firmware is written for
exactly this).

| Connector | Pin | Mega pin | Port |
|-----------|-----|----------|------|
| left (columns) | 0, 1, 2, 3 | D30, D31, D32, D33 | PC7 … PC4 |
| left (columns) | 4 | D39 via a 330 Ω resistor | PG2 |
| left (columns) | 5 | GND | – |
| left (columns) | 6, 7, 8, 9 | D34, D35, D36, D37 | PC3 … PC0 |
| right (rows) | 0, 1, 2, 3 | D40, D41, D42, D43 | PG1, PG0, PL7, PL6 |
| right (rows) | 6, 7, 8, 9 | D46, D47, D48, D49 | PL3 … PL0 |
| right | 4 (GND) | D44 (held low by the firmware) | PL5 |
| right | 5 (caps lock LED) | D45 | PL4 |

Consequences of this wiring:

- **Column 5 sits on GND**, so it is always selected. The firmware reads it
  while no other column is selected and masks it out of the others. While a
  key on column 5 is held (s, d, h, j, ö, ä), the keys of its row in other
  columns are hidden: **Shift + ä gives ä**, not Ä.
- **The LED has no series resistor** on D45, so the firmware lights it
  through the internal pull-up only. It is dim.

## Notes

- **Column 6** has no keys and can be left unconnected on both sides.
- **Pin 4** of the mainboard's right connector (ground) goes to the Mega's
  GND.
- **Pin 5** (caps lock LED) goes through the Mega so the Pi can control the
  LED (e.g. to blink Morse code). The Mega reads the mainboard's level on D38
  and normally just copies it to the keyboard's LED pin (D45), so caps lock
  looks as before.
  - The **10 kΩ pull-down** on D38 keeps the input defined if the mainboard
    only drives the line while the LED is lit.
  - Measure R5 with caps lock on and off. The firmware assumes HIGH = LED on;
    if it is the other way round, add `-DCAPS_LED_ON_LEVEL=LOW` to
    `build_flags` in `firmware/platformio.ini`.
- The pins are tied to fixed ports (the firmware reads/writes whole ports so
  it reacts fast enough to the typewriter's strobes, which can be as short as ~100 µs). To use other
  pins, adapt the port accesses in `firmware/lib/TypewriterBridge/src/`
  (`TypewriterPort.cpp`, `KeyboardScanner.cpp`). The LED pins (D38, D44,
  D45) are set in `CapsLed.cpp`.
- The mainboard columns need pin change or external interrupts, so only
  certain pins work for them. Port B (D10–D12, D50–D53), D14/D15 and D2
  (INT4) are used; the analog
  pins A8–A15 (port K) would work too, but are harder to reach. D0/D1 must
  stay free (USB serial to the Pi). D14/D15 (Serial3) and D50–D53 (SPI, ICSP
  header) are not needed for anything else.
- **D13 is not used.** It drives the "L" LED of the Mega; on this clone the
  LED loads the pin so much that the column strobes never showed up there.
  Column 7 (Shift, #, b, comma, v, period, y) therefore goes to D2.
- Towards the typewriter the rows are open drain: low for a pressed key,
  released (input, no pull-up) otherwise. With the rows actively driven high
  (push-pull, like the original build) this typewriter scanned differently:
  longer strobes, columns L1/L2 skipped (`typewriter-test scan` compares both).
- 5 V logic on the mainboard is assumed (the previous build ran that way). If
  in doubt, measure a column pin first.
- The Mega is powered via USB from the Pi. The Pi 5 itself has **no** direct
  connection to the typewriter (its GPIOs are 3.3 V only).
