/*
 * Minimal TypewriterBridge firmware: the Mega only plays keyboard towards
 * the typewriter mainboard, exactly like the original project did:
 *
 *   - rows behave like a real (passive) keyboard: a pressed row is pulled
 *     LOW, a released row is left open (input, no pull-up), so the
 *     typewriter can use its lines for other things meanwhile (D ... 1
 *     drives released rows HIGH instead, like the original project did),
 *   - to press a key, wait until its column goes LOW, pull the row LOW,
 *     wait until the column goes HIGH again, release the row,
 *   - every key is pressed like that twice,
 *   - modifiers (Shift, Code) get their own strobe before the key; only a
 *     modifier in the same column as the key is pressed together with it.
 *
 * No keyboard, no interrupts, no LED. The serial commands are a subset of
 * docs/protocol.md, so typewriterd and typewriter-test printer work with it:
 *
 *   T <keys> [gap_ms]   keys = row/col digit pairs, modifiers first
 *   D <delay_us> <hold_us> <presses> <push_pull>
 *                       timing experiment (until reset): press delay_us after
 *                       the column fell, release after hold_us (0 = when the
 *                       column rises), presses strobes per key, push_pull 1 =
 *                       released rows driven HIGH. Default: D 0 0 2 0
 *   W                   connection test: every used pin (both connectors and
 *                       the keyboard side) is pulled low in turn while the
 *                       others are read with pull-up; reports "low <pin>"
 *                       (low by itself: GND) and "short <pin> <pin>"
 *   ?                   status
 *   P, X, H, L, M       accepted and ignored
 *
 * Pins (docs/wiring.md, typewriter side):
 *   mainboard rows 0,1,2,3,6,7,8,9 -> D22..D29
 *   mainboard cols 0..9            -> D53, D52, D51, D50, D10, D11, D12, D2, D15, D14
 */

#include <Arduino.h>

#define FW_VERSION "12"
#define STROBE_TIMEOUT_MS 200	/* typewriter scans every ~20 ms */

static const uint8_t ROW_PIN[10] = { 22, 23, 24, 25, 0, 0, 26, 27, 28, 29 };
static const uint8_t COL_PIN[10] = { 53, 52, 51, 50, 10, 11, 12, 2, 15, 14 };

/* timing, changed by the D command (diagnostics) */
static uint16_t pressDelayUs = 0;
static uint16_t holdUs = 0;		/* 0: until the column rises */
static uint8_t presses = 2;		/* like the original */
static bool pushPull = false;	/* true: released rows driven HIGH (original) */

static volatile uint8_t *colReg[10];
static uint8_t colMask[10];

static char line[72];
static uint8_t lineLen;

static void pressRow(uint8_t row)
{
	digitalWrite(ROW_PIN[row], LOW);
	pinMode(ROW_PIN[row], OUTPUT);
}

static void releaseRow(uint8_t row)
{
	if (pushPull) {
		digitalWrite(ROW_PIN[row], HIGH);
		pinMode(ROW_PIN[row], OUTPUT);
	} else {
		pinMode(ROW_PIN[row], INPUT);	/* open, the typewriter's pull-up takes it */
		digitalWrite(ROW_PIN[row], LOW);
	}
}

static void releaseAll()
{
	for (uint8_t r = 0; r < 10; r++) {
		if (r != 4 && r != 5) {
			releaseRow(r);
		}
	}
}

static inline uint8_t readCol(uint8_t col)
{
	return (*colReg[col] & colMask[col]) ? HIGH : LOW;
}

static bool validKey(uint8_t row, uint8_t col)
{
	return row < 10 && col < 10 && row != 4 && row != 5;
}

/* Wait until the column pin has the given level; false on timeout. */
static bool waitColumn(uint8_t col, uint8_t level)
{
	unsigned long start = millis();
	while (readCol(col) != level) {
		if (millis() - start > STROBE_TIMEOUT_MS) {
			return false;
		}
	}
	return true;
}

/*
 * Hold the given rows low for exactly one strobe of the column.
 * Waits for the column to be HIGH first, so the press starts with a fresh
 * strobe instead of in the middle of one.
 */
static bool strobe(uint8_t col, const uint8_t *rows, uint8_t n)
{
	/*
	 * Pull-up only on this one column and only for this one strobe: the
	 * typewriter seems to use the column lines for other things between
	 * its scans, and a pull-up there disturbs it.
	 */
	pinMode(COL_PIN[col], INPUT_PULLUP);
	bool ok = waitColumn(col, HIGH) && waitColumn(col, LOW);
	if (!ok) {
		pinMode(COL_PIN[col], INPUT);
		return false;
	}
	if (pressDelayUs) {
		delayMicroseconds(pressDelayUs);
	}
	for (uint8_t i = 0; i < n; i++) {
		pressRow(rows[i]);
	}
	if (holdUs) {
		delayMicroseconds(holdUs);
	} else {
		ok = waitColumn(col, HIGH);
	}
	for (uint8_t i = 0; i < n; i++) {
		releaseRow(rows[i]);
	}
	pinMode(COL_PIN[col], INPUT);
	return ok;
}

/* keys[0..n-2]: modifiers, keys[n-1]: the key itself */
static bool tap(const uint8_t (*keys)[2], uint8_t n)
{
	uint8_t mainRow = keys[n - 1][0];
	uint8_t mainCol = keys[n - 1][1];

	for (uint8_t p = 0; p < presses; p++) {
		uint8_t rows[4];
		uint8_t nRows = 0;
		rows[nRows++] = mainRow;
		for (uint8_t i = 0; i + 1 < n; i++) {
			if (keys[i][1] == mainCol) {
				rows[nRows++] = keys[i][0];	/* same column: together */
			} else if (!strobe(keys[i][1], &keys[i][0], 1)) {
				return false;
			}
		}
		if (!strobe(mainCol, rows, nRows)) {
			return false;
		}
	}
	return true;
}

static void cmdTap(const char *p)
{
	while (*p == ' ') {
		p++;
	}
	uint8_t keys[4][2];
	uint8_t n = 0;
	while (p[0] >= '0' && p[0] <= '9' && p[1] >= '0' && p[1] <= '9') {
		if (n == 4) {
			Serial.println(F("err keys"));
			return;
		}
		keys[n][0] = p[0] - '0';
		keys[n][1] = p[1] - '0';
		if (!validKey(keys[n][0], keys[n][1])) {
			Serial.println(F("err row"));
			return;
		}
		n++;
		p += 2;
	}
	if (n == 0 || (*p != ' ' && *p != '\0')) {
		Serial.println(F("err keys"));
		return;
	}
	unsigned long gap = 75;
	while (*p == ' ') {
		p++;
	}
	if (*p) {
		gap = strtoul(p, NULL, 10);
	}
	if (!tap(keys, n)) {
		Serial.println(F("err noscan"));
		return;
	}
	delay(gap);
	Serial.println(F("ok"));
}

static void cmdTiming(const char *p)
{
	char *end;
	unsigned long v[4];
	for (uint8_t i = 0; i < 4; i++) {
		v[i] = strtoul(p, &end, 10);
		if (end == p) {
			Serial.println(F("err arg"));
			return;
		}
		p = end;
	}
	if (v[0] > 1000 || v[1] > 1000 || v[2] < 1 || v[2] > 9 || v[3] > 1) {
		Serial.println(F("err arg"));
		return;
	}
	pressDelayUs = v[0];
	holdUs = v[1];
	presses = v[2];
	pushPull = v[3];
	releaseAll();
	Serial.println(F("ok"));
}

/* all pins of the harness, plus D13/D38 to catch wires on unused pins */
static const uint8_t TEST_PINS[] = {
	53, 52, 51, 50, 10, 11, 12, 2, 15, 14,	/* mainboard columns */
	22, 23, 24, 25, 26, 27, 28, 29,		/* mainboard rows */
	30, 31, 32, 33, 39, 34, 35, 36, 37,	/* keyboard columns */
	40, 41, 42, 43, 46, 47, 48, 49,		/* keyboard rows */
	44, 45, 13, 38,
};
#define NUM_TEST_PINS (sizeof(TEST_PINS) / sizeof(TEST_PINS[0]))

static void cmdConnections()
{
	for (uint8_t i = 0; i < NUM_TEST_PINS; i++) {
		pinMode(TEST_PINS[i], INPUT_PULLUP);
	}
	delay(5);
	bool low[NUM_TEST_PINS];
	for (uint8_t i = 0; i < NUM_TEST_PINS; i++) {
		low[i] = digitalRead(TEST_PINS[i]) == LOW;
		if (low[i]) {
			Serial.print(F("low "));
			Serial.println(TEST_PINS[i]);
		}
	}
	for (uint8_t i = 0; i < NUM_TEST_PINS; i++) {
		if (low[i]) {
			continue;
		}
		digitalWrite(TEST_PINS[i], LOW);
		pinMode(TEST_PINS[i], OUTPUT);
		delayMicroseconds(50);
		for (uint8_t j = i + 1; j < NUM_TEST_PINS; j++) {
			if (!low[j] && digitalRead(TEST_PINS[j]) == LOW) {
				Serial.print(F("short "));
				Serial.print(TEST_PINS[i]);
				Serial.print(' ');
				Serial.println(TEST_PINS[j]);
			}
		}
		pinMode(TEST_PINS[i], INPUT_PULLUP);
		delayMicroseconds(50);
	}
	/* back to normal: columns without pull-up, rows released */
	for (uint8_t i = 0; i < NUM_TEST_PINS; i++) {
		pinMode(TEST_PINS[i], INPUT);
	}
	releaseAll();
	pinMode(44, OUTPUT);	/* keyboard R4 back to GND (setup) */
	Serial.println(F("ok"));
}

static void handleLine(const char *p)
{
	while (*p == ' ') {
		p++;
	}
	switch (*p) {
	case '\0':
		break;
	case 'T':
		cmdTap(p + 1);
		break;
	case 'D':
		cmdTiming(p + 1);
		break;
	case 'W':
		cmdConnections();
		break;
	case '?':
		Serial.println(F("status fw=" FW_VERSION " minimal=1 passthrough=0 scans=2 "
						 "busy=0 led=A morse=0 caps=0"));
		Serial.println(F("ok"));
		break;
	case 'P':
	case 'X':
	case 'H':
	case 'L':
	case 'M':
		Serial.println(F("ok"));	/* not supported here, harmless */
		break;
	default:
		Serial.println(F("err cmd"));
		break;
	}
}

void setup()
{
	for (uint8_t c = 0; c < 10; c++) {
		pinMode(COL_PIN[c], INPUT);	/* no pull-up, like the real keyboard */
		colReg[c] = portInputRegister(digitalPinToPort(COL_PIN[c]));
		colMask[c] = digitalPinToBitMask(COL_PIN[c]);
	}
	releaseAll();
	/*
	 * Keyboard LED test: keyboard R4 (D44) to GND, keyboard R5 (D45) left
	 * open. With the mainboard R5 wire on D45 as well, the typewriter sees
	 * the keyboard's LED on its pin 5 exactly as with the keyboard plugged in.
	 */
	digitalWrite(44, LOW);
	pinMode(44, OUTPUT);
	pinMode(45, INPUT);
	Serial.begin(115200);
	Serial.println(F("hello typewriter-bridge " FW_VERSION " minimal"));
}

void loop()
{
	while (Serial.available()) {
		char c = Serial.read();
		if (c == '\r') {
			continue;
		}
		if (c == '\n') {
			line[lineLen] = '\0';
			handleLine(line);
			lineLen = 0;
		} else if (lineLen < sizeof(line) - 1) {
			line[lineLen++] = c;
		}
	}
}
