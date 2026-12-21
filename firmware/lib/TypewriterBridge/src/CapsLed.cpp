#include "CapsLed.h"

#include "KeyboardScanner.h"

#define PIN_FROM_MAINBOARD 38
#define PIN_TO_KEYBOARD 39
/* rotated keyboard wiring: the keyboard's LED and GND pins */
#define PIN_ROT_LED 45
#define PIN_ROT_GND 44
#define CAPS_DEBOUNCE_MS 20		/* report only levels stable this long */

namespace {

CapsLed::CapsHandler onCaps;
CapsLed::Mode currentMode = CapsLed::AUTO;
bool overridden;
bool overrideOn;

bool reported;					/* caps lock state last reported */
bool candidate;
unsigned long candidateSince;

bool rotatedPins;
int8_t lastOut = -1;

inline uint8_t level(bool on)
{
	return on ? CAPS_LED_ON_LEVEL : !CAPS_LED_ON_LEVEL;
}

void writeLed(uint8_t out)
{
	if (rotatedPins != KeyboardScanner::rotated()) {
		CapsLed::reconfigure();
	}
	if (out == lastOut) {
		return;
	}
	lastOut = out;
	if (!rotatedPins) {
		digitalWrite(PIN_TO_KEYBOARD, out);
	} else if (out) {
		/*
		 * No series resistor on this wire: "high" is only the internal
		 * pull-up, which limits the current (the LED is dimmer).
		 */
		pinMode(PIN_ROT_LED, INPUT_PULLUP);
	} else {
		digitalWrite(PIN_ROT_LED, LOW);	/* pull-up off before driving */
		pinMode(PIN_ROT_LED, OUTPUT);
	}
}

}

namespace CapsLed {

void begin(CapsHandler handler)
{
	onCaps = handler;
	pinMode(PIN_FROM_MAINBOARD, INPUT);
	reconfigure();
	writeLed(level(false));
	reported = candidate = (digitalRead(PIN_FROM_MAINBOARD) == CAPS_LED_ON_LEVEL);
}

void poll()
{
	uint8_t in = digitalRead(PIN_FROM_MAINBOARD);

	uint8_t out;
	if (overridden) {
		out = level(overrideOn);
	} else if (currentMode == AUTO) {
		out = in;				/* plain copy, independent of polarity */
	} else {
		out = level(currentMode == ON);
	}
	writeLed(out);

	bool caps = (in == CAPS_LED_ON_LEVEL);
	if (caps != candidate) {
		candidate = caps;
		candidateSince = millis();
	} else if (caps != reported && millis() - candidateSince >= CAPS_DEBOUNCE_MS) {
		reported = caps;
		if (onCaps) {
			onCaps(caps);
		}
	}
}

void reconfigure()
{
	rotatedPins = KeyboardScanner::rotated();
	lastOut = -1;
	if (rotatedPins) {
		/* D39 is a keyboard column now (KeyboardScanner owns it) */
		digitalWrite(PIN_ROT_GND, LOW);
		pinMode(PIN_ROT_GND, OUTPUT);
		digitalWrite(PIN_ROT_LED, LOW);
		pinMode(PIN_ROT_LED, OUTPUT);
	} else {
		/* D44/D45 are keyboard columns again (KeyboardScanner owns them) */
		pinMode(PIN_ROT_GND, INPUT);
		pinMode(PIN_ROT_LED, INPUT);
		digitalWrite(PIN_TO_KEYBOARD, LOW);
		pinMode(PIN_TO_KEYBOARD, OUTPUT);
	}
}

void setMode(Mode mode)
{
	currentMode = mode;
}

Mode mode()
{
	return currentMode;
}

void override(bool on)
{
	overridden = true;
	overrideOn = on;
}

void release()
{
	overridden = false;
}

bool capsLock()
{
	return reported;
}

}
