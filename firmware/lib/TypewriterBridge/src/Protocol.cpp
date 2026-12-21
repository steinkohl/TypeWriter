#include "Protocol.h"

#include "CapsLed.h"
#include "KeyboardScanner.h"
#include "Matrix.h"
#include "Morse.h"
#include "Tapper.h"
#include "TypewriterPort.h"
#include "WiringTest.h"

#define DEFAULT_GAP_MS 75

namespace {

char line[72];
uint8_t lineLen;
bool lineOverflow;

const char *skipSpaces(const char *p)
{
	while (*p == ' ') {
		p++;
	}
	return p;
}

bool isDigitChar(char c)
{
	return c >= '0' && c <= '9';
}

void ok()
{
	Serial.println(F("ok"));
}

/* T <row><col>[<row><col>...] [gap_ms]; "ok" follows when the tap is done */
void cmdTap(const char *p)
{
	if (Tapper::busy()) {
		Serial.println(F("err busy"));
		return;
	}
	Key keys[MAX_TAP_KEYS];
	uint8_t n = 0;
	p = skipSpaces(p);
	while (isDigitChar(p[0])) {
		if (!isDigitChar(p[1]) || n >= MAX_TAP_KEYS) {
			Serial.println(F("err keys"));
			return;
		}
		int8_t bit = rowToBit(p[0] - '0');
		if (bit < 0) {
			Serial.println(F("err row"));
			return;
		}
		keys[n].col = p[1] - '0';
		keys[n].rowMask = _BV(bit);
		n++;
		p += 2;
	}
	if (n == 0 || (*p != ' ' && *p != '\0')) {
		Serial.println(F("err keys"));
		return;
	}
	p = skipSpaces(p);
	Tapper::start(keys, n, *p ? (uint16_t) atoi(p) : DEFAULT_GAP_MS);
}

/* P 0|1: keyboard passthrough */
void cmdPassthrough(const char *p)
{
	p = skipSpaces(p);
	if (*p != '0' && *p != '1') {
		Serial.println(F("err arg"));
		return;
	}
	TypewriterPort::setPassthrough(*p == '1');
	TypewriterPort::commit();
	ok();
}

/* H <n>: typewriter scan cycles a key is held */
void cmdHoldScans(const char *p)
{
	int n = atoi(skipSpaces(p));
	if (n < 1 || n > 50) {
		Serial.println(F("err arg"));
		return;
	}
	Tapper::setHoldScans(n);
	ok();
}

/* L A|0|1: caps lock LED automatic (mirrors the typewriter), off, on */
void cmdLed(const char *p)
{
	p = skipSpaces(p);
	switch (*p) {
	case 'A':
		CapsLed::setMode(CapsLed::AUTO);
		break;
	case '0':
		CapsLed::setMode(CapsLed::OFF);
		break;
	case '1':
		CapsLed::setMode(CapsLed::ON);
		break;
	default:
		Serial.println(F("err arg"));
		return;
	}
	ok();
}

/* K 0|1: keyboard plug wired normally / rotated by 180° (kept in EEPROM) */
void cmdKeyboard(const char *p)
{
	p = skipSpaces(p);
	if ((*p != '0' && *p != '1') || *skipSpaces(p + 1)) {
		Serial.println(F("err arg"));
		return;
	}
	KeyboardScanner::setRotated(*p == '1', true);
	CapsLed::reconfigure();
	ok();
}

/* Y <a><b>: mainboard column wires a and b are swapped; "Y -": none */
void cmdColumnSwap(const char *p)
{
	p = skipSpaces(p);
	if (*p == '-' && !*skipSpaces(p + 1)) {
		TypewriterPort::setColumnSwap(0, 0);
		ok();
		return;
	}
	if (!isDigitChar(p[0]) || !isDigitChar(p[1]) || p[0] == p[1] || *skipSpaces(p + 2)) {
		Serial.println(F("err arg"));
		return;
	}
	TypewriterPort::setColumnSwap(p[0] - '0', p[1] - '0');
	ok();
}

/* M [unit_ms] <text>: blink text as Morse code; "M" alone stops */
void cmdMorse(const char *p)
{
	p = skipSpaces(p);
	uint16_t unit = 0;
	if (isDigitChar(*p)) {
		/* a leading number is the unit only if text follows it */
		const char *q = p;
		while (isDigitChar(*q)) {
			q++;
		}
		if (*q == ' ') {
			unit = atoi(p);
			if (unit < 20 || unit > 2000) {
				Serial.println(F("err arg"));
				return;
			}
			p = skipSpaces(q);
		}
	}
	if (*p) {
		Morse::start(p, unit);
	} else {
		Morse::stop();
	}
	ok();						/* answered at once; blinking goes on */
}

/* S [ms]: watch the typewriter's column strobes for a while (diagnostics) */
void cmdScan(const char *p)
{
	int ms = atoi(skipSpaces(p));
	if (ms <= 0) {
		ms = 300;
	}
	if (ms > 2000 || Tapper::busy()) {
		Serial.println(F("err arg"));
		return;
	}
	TypewriterPort::ScanDiag d = TypewriterPort::scanDiag(ms);

	Serial.print(F("scan ms="));
	Serial.print(ms);
	for (uint8_t c = 0; c < NUM_COLS; c++) {
		Serial.print(F(" c"));
		Serial.print(c);
		Serial.print('=');
		Serial.print(d.count[c]);
	}
	Serial.print(F(" multi="));
	Serial.print(d.multi);
	Serial.print(F(" overlap_us="));
	Serial.print(d.maxOverlapUs);
	Serial.print(F(" low_us="));
	Serial.print(d.minLowUs == 65535 ? 0 : d.minLowUs);
	Serial.print('-');
	Serial.print(d.maxLowUs);
	Serial.print(F(" gap_us="));
	Serial.print(d.minGapUs == 65535 ? -1 : (long) d.minGapUs);
	for (uint8_t c = 0; c < NUM_COLS; c++) {
		Serial.print(F(" u"));
		Serial.print(c);
		Serial.print('=');
		Serial.print(d.colMinUs[c]);
		Serial.print('-');
		Serial.print(d.colMaxUs[c]);
	}
	Serial.print(F(" order="));
	for (uint8_t i = 0; i < d.orderLen; i++) {
		Serial.print(d.order[i]);
	}
	Serial.println();
	ok();
}

/* W: electrical self test of the wiring (no key may be pressed) */
void cmdWiring()
{
	if (Tapper::busy()) {
		Serial.println(F("err busy"));
		return;
	}
	WiringTest::run(Serial);
	ok();
}

void cmdStatus()
{
	static const char modes[] = "A01";

	Serial.print(F("status fw=" FW_VERSION " passthrough="));
	Serial.print(TypewriterPort::passthrough()? 1 : 0);
	Serial.print(F(" scans="));
	Serial.print(Tapper::holdScans());
	Serial.print(F(" busy="));
	Serial.print(Tapper::busy()? 1 : 0);
	Serial.print(F(" led="));
	Serial.print(modes[CapsLed::mode()]);
	Serial.print(F(" morse="));
	Serial.print(Morse::busy()? 1 : 0);
	Serial.print(F(" caps="));
	Serial.print(CapsLed::capsLock()? 1 : 0);
	Serial.print(F(" kb="));
	Serial.print(KeyboardScanner::rotated()? 1 : 0);
	Serial.print(F(" mbswap="));
	uint8_t a, b;
	if (TypewriterPort::columnSwap(a, b)) {
		Serial.print(a);
		Serial.println(b);
	} else {
		Serial.println('-');
	}
	ok();
}

void handleLine(const char *p)
{
	p = skipSpaces(p);
	switch (*p) {
	case '\0':
		break;
	case 'T':
		cmdTap(p + 1);
		break;
	case 'P':
		cmdPassthrough(p + 1);
		break;
	case 'H':
		cmdHoldScans(p + 1);
		break;
	case 'X':					/* cancel: release all injected keys */
		Tapper::abort();
		ok();
		break;
	case 'L':
		cmdLed(p + 1);
		break;
	case 'K':
		cmdKeyboard(p + 1);
		break;
	case 'Y':
		cmdColumnSwap(p + 1);
		break;
	case 'M':
		cmdMorse(p + 1);
		break;
	case 'S':
		cmdScan(p + 1);
		break;
	case 'W':
		cmdWiring();
		break;
	case '?':
		cmdStatus();
		break;
	default:
		Serial.println(F("err cmd"));
		break;
	}
}

void readSerial()
{
	while (Serial.available()) {
		char c = Serial.read();
		if (c == '\r') {
			continue;
		}
		if (c == '\n') {
			if (lineOverflow) {
				Serial.println(F("err long"));
			} else {
				line[lineLen] = '\0';
				handleLine(line);
			}
			lineLen = 0;
			lineOverflow = false;
		} else if (lineLen < sizeof(line) - 1) {
			line[lineLen++] = c;
		} else {
			lineOverflow = true;
		}
	}
}

}

namespace Protocol {

void begin()
{
	Serial.begin(BAUDRATE);
	Serial.println(F("hello typewriter-bridge " FW_VERSION));
}

void poll()
{
	readSerial();
	Morse::poll();
	CapsLed::poll();

	switch (Tapper::poll()) {
	case Tapper::DONE:
		ok();
		break;
	case Tapper::NO_SCAN:
		Serial.println(F("err noscan"));
		break;
	default:
		break;
	}
}

void reportKey(bool down, uint8_t row, uint8_t col)
{
	Serial.print(down ? 'D' : 'U');
	Serial.print((char) ('0' + row));
	Serial.println((char) ('0' + col));
}

void reportCaps(bool on)
{
	Serial.println(on ? F("C1") : F("C0"));
}

}
