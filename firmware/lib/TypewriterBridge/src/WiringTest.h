/*
 * Electrical self test of the wiring: finds wires shorted to each other or
 * to ground.
 *
 * Tests the keyboard rows and columns and the mainboard rows (the mainboard
 * columns are driven by the typewriter; check them with the scan
 * diagnostics instead). All lines get their pull-up, then each line in turn
 * is pulled low for a few microseconds while the others are read.
 *
 * No key may be pressed meanwhile (a pressed key connects a keyboard row
 * with a keyboard column).
 */
#pragma once

#include <Arduino.h>

namespace WiringTest {

/* Reports one line per finding, as Arduino pin numbers:
 *   "low <pin>"            line reads low by itself (short to GND?)
 *   "short <pin> <pin>"    two lines are connected
 */
void run(Print & out);

}
