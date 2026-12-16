#include "Morse.h"

#include "CapsLed.h"

namespace {

/*
 * One byte per character: a leading 1 bit marks the start, the bits after
 * it are the elements from first to last (0 = dot, 1 = dash).
 * Example: A = .- = 0b1'01 = 0x05.
 */
const uint8_t LETTERS[26] PROGMEM = {
	0x05, 0x18, 0x1A, 0x0C, 0x02, 0x12, 0x0E, 0x10, 0x04, 0x17, 0x0D, 0x14, 0x07,
	0x06, 0x0F, 0x16, 0x1D, 0x0A, 0x08, 0x03, 0x09, 0x11, 0x0B, 0x19, 0x1B, 0x1C
};
const uint8_t DIGITS[10] PROGMEM = {
	0x3F, 0x2F, 0x27, 0x23, 0x21, 0x20, 0x30, 0x38, 0x3C, 0x3E
};

char text[MORSE_MAX_TEXT + 1];
uint8_t pos;					/* next character of text */
uint8_t code;					/* current character, see above */
int8_t element;					/* next element bit of code, -1: done */
bool lit;
uint16_t unit;
uint16_t waitUnits;
unsigned long since;
bool running;
bool started;					/* a character was sent already */

uint8_t lookup(char c)
{
	if (c >= 'a' && c <= 'z') {
		c -= 'a' - 'A';
	}
	if (c >= 'A' && c <= 'Z') {
		return pgm_read_byte(&LETTERS[c - 'A']);
	}
	if (c >= '0' && c <= '9') {
		return pgm_read_byte(&DIGITS[c - '0']);
	}
	return 0;
}

void wait(uint16_t units)
{
	waitUnits = units;
	since = millis();
}

void setLight(bool on)
{
	lit = on;
	CapsLed::override(on);
}

/* Load the next character. Returns false at the end of the text. */
bool nextChar()
{
	bool wordGap = false;
	while (text[pos]) {
		char c = text[pos++];
		if (c == ' ') {
			wordGap = true;
			continue;
		}
		code = lookup(c);
		if (!code) {
			continue;			/* unsupported character */
		}
		element = 6;
		while (!(code & _BV(element + 1))) {
			element--;			/* find the start marker */
		}
		/*
		 * Gap before this letter: 3 units, or 7 after a space. One unit
		 * has already passed after the last element of the previous one.
		 */
		wait(started ? (wordGap ? 6 : 2) : 0);
		started = true;
		return true;
	}
	return false;
}

}

namespace Morse {

void start(const char *newText, uint16_t unitMs)
{
	strncpy(text, newText, MORSE_MAX_TEXT);
	text[MORSE_MAX_TEXT] = '\0';
	unit = unitMs ? unitMs : MORSE_DEFAULT_UNIT_MS;
	pos = 0;
	element = -1;
	started = false;
	setLight(false);
	running = nextChar();
	if (!running) {
		CapsLed::release();
	}
}

void stop()
{
	running = false;
	CapsLed::release();
}

void poll()
{
	if (!running || millis() - since < (unsigned long) waitUnits * unit) {
		return;
	}
	if (lit) {
		setLight(false);
		wait(1);				/* gap inside a letter */
		return;
	}
	if (element < 0) {
		if (!nextChar()) {
			stop();
		}
		return;
	}
	bool dash = code & _BV(element);
	element--;
	setLight(true);
	wait(dash ? 3 : 1);
}

bool busy()
{
	return running;
}

}
