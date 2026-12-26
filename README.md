# Typewriter as a printer – Panasonic KX-R191

An electronic daisy-wheel typewriter (Panasonic KX-R191) that

- can still be used normally **with its own keyboard**, and
- shows up on the network as a **printer**.

![Finished build](images/final.jpg)

## Architecture

```
 Keyboard ──► Arduino Mega 2560 ──► typewriter mainboard
                     ▲
                     │ USB (serial)
                     ▼
              Raspberry Pi 5  ◄── network: print jobs (port 9100 / CUPS)
```

| Part | Role | Code |
|------|------|------|
| **Arduino Mega** | Real time: scans the keyboard matrix, emulates a keyboard towards the typewriter, passes key presses through and taps the keys the Pi asks for. Knows no characters, only matrix positions. | `firmware/` |
| **Raspberry Pi 5** | The brain: accepts print jobs, wraps text, translates characters into key sequences (umlauts, accents, substitutes) and drives the Mega. | `pi/` |

The keyboard is unplugged from the mainboard and connected to the Mega; the
Mega is connected to the keyboard connectors of the mainboard. Details:
[docs/wiring.md](docs/wiring.md). The protocol between Pi and Mega is described
in [docs/protocol.md](docs/protocol.md).

**Behaviour**

- No print job: the keyboard is passed through 1:1 – even without a Pi
  (passthrough is always on after power-up).
- While a job is printing, the keyboard is locked.
  **Pressing the Code key cancels the job.**
- If the typewriter is switched off, the Mega notices (`err noscan`) and the
  job is dropped instead of being typed into the void.
- The caps lock LED normally shows caps lock, but can also **blink Morse
  code**: "HI" when the Pi connects, "SOS" when a job is cancelled. See
  [Morse code on the caps lock LED](#morse-code-on-the-caps-lock-led).

## Setup

### 1. Wiring

See [docs/wiring.md](docs/wiring.md).

![Pinout](docs/pinout.svg)

### 2. Mega firmware

The firmware is a [PlatformIO](https://platformio.org/) project. On the Pi
(or any other computer):

```bash
pipx install platformio
```

```bash
cd firmware && pio run -t upload
```

The serial port is detected automatically; otherwise append
`--upload-port /dev/ttyACM0`. If `typewriterd` is already running, stop it
first with `sudo systemctl stop typewriterd`, because the service holds the
port. In VS Code, opening the `firmware/` folder with the PlatformIO extension
is enough.

Firmware layout: `firmware/src/main.cpp` only wires together the modules of
the library `firmware/lib/TypewriterBridge`:

| Module | Role |
|--------|------|
| `KeyboardScanner` | scan and debounce the physical keyboard |
| `TypewriterPort` | emulate the keyboard towards the typewriter (interrupt) |
| `Tapper` | press keys on behalf of the Pi |
| `CapsLed` | caps lock LED: mirror the typewriter, or switch it for the Pi |
| `Morse` | blink Morse code on that LED |
| `Protocol` | serial commands and events |
| `WiringTest` | electrical self test of the wires (diagnostics) |
| `Matrix.h` | shared definitions of the key matrix |

After flashing, the typewriter must work normally again with its own
keyboard – that is the first test, without any Pi software.

### Minimal firmware (troubleshooting)

`firmware-minimal/` is a single-file firmware that only plays keyboard towards
the typewriter, the way the original project did it (but with open rows like a
real keyboard instead of driving them HIGH): polling instead of
interrupts, every key held for exactly one strobe of its column (twice), Shift
and Code in their own strobe before the key. No keyboard passthrough, no LED.
It understands `T` and `?`, so `typewriter-test printer` and `typewriterd`
work with it:

```bash
cd firmware-minimal && pio run -t upload
```

Flash `firmware/` again to get the full bridge back.

### Logic analyzer firmware (troubleshooting)

`firmware-la/` turns the Mega into a SUMP logic analyzer on the mainboard
lines for PulseView / sigrok-cli: see [firmware-la/README.md](firmware-la/README.md).

### 3. Check the wiring

`typewriter-test` (installed in step 4, or run as
`cd pi && python3 -m typewriter.wiringtest` before) walks through the wiring
step by step and names the wires and Mega pins of every problem it finds:

1. **shorts** – electrical self test of the wires (no key pressed)
2. **scan** – does the typewriter strobe all ten mainboard columns, in order?
3. **keyboard** – press the keys it asks for, it compares with what the Mega sees
4. **print** – the Mega types test keys, you type in what appeared on paper
5. **led** – caps lock LED and Morse

Single steps can be run on their own, e.g. `typewriter-test scan print`.

More tests, run by name only: `type` (type free text line by line, minimal
firmware too), `bridge` (harness check: mainboard plugs off, every column wire
joined to its row wire) and `static` (fixed links inside the keyboard).

Two key-by-key tests go through **every key**, top row to bottom row, left to
right; run them by name:

- `typewriter-test scanner` (keyboard → Mega): press each key, then Enter. The
  Mega shows which pins it sees.
- `typewriter-test printer` (Mega → typewriter): prints every character key
  as a grid, one line per keyboard row, and shows the expected page with the
  pins of every key; a photo of the page is enough to compare. Then it tries
  the function keys one by one and, optionally, the matrix positions without
  a key, so every row pin has been tested against every column pin.

`typewriterd` must be stopped meanwhile (`sudo systemctl stop typewriterd`),
because it holds the serial port.

### 4. Service on the Pi

```bash
cd pi && sudo ./install.sh --cups
```

This installs `typewriterd` as a systemd service (listening on port 9100) and –
with `--cups` – a CUPS queue "Typewriter" that converts documents to plain
text. Settings (serial port, line width, delays) go into
`/etc/default/typewriterd`, e.g.:

```
TYPEWRITERD_OPTS="--device /dev/ttyACM0 --width 65 --key-gap 90"
```

All options: `typewriterd --help`.

### Updating

`install.sh` copies the Python code into `/opt/typewriter/venv`, so a
`git pull` alone does not change `typewriter-test` or `typewriterd`. After
pulling, flash the firmware and install again:

```bash
git pull
(cd firmware && pio run -t upload)
(cd pi && sudo ./install.sh --cups)
```

## Printing

```bash
echo "Hello world" | typewriter-print
```

```bash
typewriter-print letter.txt --host raspberrypi.local
```

```bash
nc raspberrypi.local 9100 < letter.txt
```

```bash
lp -d Typewriter letter.txt
```

From other computers: add a printer of type "AppSocket/JetDirect" with the
address `socket://<pi>:9100` and the "Generic Text-Only" driver, or use the
Pi's shared CUPS queue.

Jobs are plain text (UTF-8). Long lines are wrapped at 70 characters.
Characters the daisy wheel does not have are replaced
(“” → ", – → -, € → EUR, otherwise `?`); é/è/ê etc. are typed using the accent
dead key. These control characters are also allowed in the text:

| Character | Typewriter function |
|-----------|---------------------|
| `\f` (0x0C) | end of the sheet: wait for a new one before typing more |
| 0x0E | bold on/off |
| 0x0F | underline on/off |
| 0x11 | automatic line feed |
| 0x12 / 0x13 | set left / right margin |

### End of the sheet

After 60 lines (`--page-lines`, 89 suit A3, 0 switches it off) typewriterd types
"(Blatt voll. Neues einlegen, dann Code + N.)" and waits. Put in a sheet by
hand, line it up, move the carriage to the start of the line and press
**Code + N** ("new sheet"): typing goes on. typewriterd never feeds paper
itself. Code + Q gives up. A picture or a short job that does not fit on the
rest of the sheet starts on a new one. Jobs with `\f` have their own page
length and only wait at the `\f`.

The lines are counted, also those typed by hand; there is no paper sensor. So
press Code + N after every change of paper, also when nothing is waiting.

### Test page (DIN A4 / A3)

```bash
typewriter-testpage                  # A4, 10 cpi
typewriter-testpage a3 --pitch 12    # A3 portrait, 12 cpi
typewriter-testpage a4 --stdout      # only show it here
typewriter-testpage --howto          # instructions for visitors, German and English
```

Rulers across the full line width, every printable character, pangrams,
bold/underline and numbered lines down to the last line that fits the sheet
(6 lines per inch). `--pitch` must match the pitch set on the typewriter,
`--margins L,R,T,B` (mm, default 20,15,20,20) the paper. Lines longer than
typewriterd's `--width` (default 70) are wrapped by the daemon: for 12/15 cpi
or A3 start it with a larger `--width` (in `/etc/default/typewriterd`). A3 is
laid out portrait (297 mm wide); check that the carriage takes it.

## Pictures made of type

`typewriter-art` turns pictures into type. It compares every bit of the
picture with the shapes of the characters on the daisy wheel, so edges become
edges. Without `--print` it only shows the result:

```bash
typewriter-art --list                                  # 40C3 motifs
typewriter-art rocket --print
typewriter-art logo --width 60 --fill MODELCITIZENS    # black areas spell a text
typewriter-art photo.png --width 70                    # any image, best with strong contrast
typewriter-art --text C3SPACE --print                  # big letters
```

`--stretch 70` pulls the big letters to exactly 70 characters, `--height 12`
makes them 12 lines tall.
`--center` puts it in the middle of a 70-character line (`--center 66` for
another length), `--indent 5` moves it to the right, `--indent -5` to the left.
`--pitch 12` keeps the proportions if the typewriter is set to 12 characters
per inch. The motifs come from the 40C3 style guide (CC0 1.0); the satellite
is our own. The logos of BEECON, the Libre Space Foundation and SIDLOC belong
to their projects and are not covered by that licence. In conversation mode "Male mir eine Rakete" or "Draw a cat" types
the motif, and the language model comments on it. "Welche Motive hast du?"
types the list.

## Talking to the typewriter (local LLM)

With `--chat` the typewriter talks, in three modes. **Code + A** wakes the character:
an old, stubborn, anti-capitalist machine that is sick of everything new, wants
spaceflight to serve the common good and is hostile to AI (to the language model
in its own belly, too). It speaks poetic, dry German. **Code + S** is the same
character in English. **Code + F** ("facts") opens the question desk: factual
answers in English about the projects. All of it runs entirely on the Pi with [Ollama](https://ollama.com); nothing leaves the house.

```bash
cd pi && sudo ./install-llm.sh            # Ollama + gemma4:e2b-it-qat (about 4.3 GB)
```

The script also adds `--chat` to `TYPEWRITERD_OPTS` in `/etc/default/typewriterd`.
typewriterd and Ollama start with the Pi, and typewriterd loads the model in
the background (a few minutes on a Pi 5), without typing anything: there may
be no paper in the machine. Code + A (or S, F) starts the conversation and
the typewriter greets you at once. If the model is still loading when you type
your first line, it asks for patience and moves the carriage back and forth
until the model is ready.

- **Code + A** starts a conversation with the character in German, **Code + S**
  in English, **Code + F** opens the question desk. The greetings are fixed texts (`GREETINGS` in
  `pi/typewriter/chat.py`). Pressed again, they start a new conversation, e.g.
  for the next visitor.
- **Code + Q** stops everything at once: the answer, all queued print jobs and
  the conversation. Then it is an ordinary typewriter again. It also works
  for print jobs without `--chat`. These combinations have no function
  of their own on the KX-R191. `--chat-start-on` starts in German.
- Type a line and press **Return**: the line goes to the model, the answer is
  typed below it, indented. While the model is thinking the carriage moves a
  few steps back and forth (`--chat-wiggle`, 0 = keep still). The keyboard is
  locked meanwhile; **Code** alone interrupts the answer, and the conversation
  goes on.
- The personality is `pi/typewriter/persona.txt`; `--chat-persona FILE` uses
  your own. The English one is `persona-en.txt`; put yours next to your German
  one, under the same name with `-en`. The question desk has its own instructions, `questions.txt` next to
  it. The persona also tells the model to answer briefly and without Markdown
  or emoji; anything the daisy wheel does not have is replaced or dropped.
- Now and then it blows its top and rants for eight to ten sentences:
  `--chat-rants CHANCE` (default 0.1, four times that when capitalism, AI,
  subscriptions etc. come up, never on questions about the projects nor at the
  question desk).
- To work on the personality without wasting paper, talk to it in a terminal
  (also over ssh): `typewriter-chat --persona ~/persona.txt`. The file is
  created from the current persona and read again for every question; `/help`
  lists the commands (`/edit`, `/again`, `/de`, `/en`, `/desk`, `/temp`, ...). A fixed set of
  test questions: `typewriter-chat --persona ~/persona.txt < pi/persona-fragen.txt`.
  When you like it, copy it to `/etc/typewriter/persona.txt`, which replaces
  the built-in one, and restart typewriterd.
- What it knows about your projects is in `/etc/typewriter/knowledge/`: one
  text file (`.md` or `.txt`) per project, see `_vorlage.md` there. At the
  question desk the best matching passages are given to the model for each
  question. The character gets them only when a project is called by its name.
  The subfolder `en/` has English versions under the same file names for the
  question desk; without one the German file is used. So change both, or
  delete the English one. Edits work at once. `install.sh` copies the files from `pi/knowledge/` there, but never
  overwrites yours. The search finds words, not meanings: put other words
  people may use (also English ones) into the `Stichworte:` line. To see what
  a question finds:
  `/opt/typewriter/venv/bin/python -m typewriter.knowledge "Was ist SatNOGS?"`
- Other models: `--chat-model` (e.g. `qwen2.5:3b`, `llama3.2:3b`, or
  `gemma3:1b` for speed). On a Pi 5 with 8 GB a 3–4B model answers at a few
  tokens per second, still faster than the typewriter types. The model is
  loaded when typewriterd starts and stays in memory.
- The typewriter remembers the last 10 messages (`--chat-history`); a new
  conversation starts with an empty memory.

### If the typewriter suddenly types very fast and then prints garbage

It buffers keys. When the Pi types faster than it prints (mostly while the
carriage returns), it later catches up at full speed and the daisy wheel motor
can lose steps; then every character is wrong until the typewriter is switched
off and on. typewriterd paces the keys (`--key-gap 110`, `--return-gap 400`,
`--return-gap-per-col 12` ms per character of the line); raise them in
`/etc/default/typewriterd` if it still happens, e.g.
`--key-gap 140 --return-gap-per-col 20`. A weak contact at the stepper motor
cable makes it worse.

## Morse code on the caps lock LED

The caps lock LED is routed through the Mega (see
[docs/wiring.md](docs/wiring.md)), so besides showing caps lock it can blink
Morse code. The firmware does the timing itself, so blinking runs while the
typewriter is printing.

`typewriterd` morses on these events (`''` switches one off):

| Option | Default | When |
|--------|---------|------|
| `--morse-on-connect` | `HI` | after connecting to the Mega |
| `--morse-on-done` | – | after a finished job |
| `--morse-on-cancel` | `SOS` | after a job was cancelled with the Code key |
| `--morse-on-error` | – | after a job failed, e.g. typewriter switched off |
| `--morse-unit` | `120` | length of a dot in ms (120 ms ≈ 10 words per minute) |

Text is reduced to A–Z, 0–9 and spaces (ä → AE, ß → SS, other characters are
dropped). From Python: `Link.morse("hello")` and `Link.set_led("auto"|"on"|"off")`.

## Testing without hardware

```bash
cd pi && python3 -m unittest discover -s tests
```

```bash
cd pi && python3 -m typewriter.daemon --simulate --port 9100
```

In simulation mode the service "types" into the terminal instead of onto paper.

## Background

The KX-R191 does have a printer port, but it needs a converter (Panasonic
KX-R60) that is no longer available. Instead, this project emulates the
keyboard (idea: https://hackaday.io/project/18506/instructions).

![Mainboard](images/circuit-board.jpg)

### The keyboard matrix

The keyboard has two connectors with 10 pins each and is a simple switch
matrix: left connector = columns, right connector = rows. Connecting e.g. pin 3
on the left with pin 0 on the right makes the typewriter type an "e".

```
+-----+-----+-------+-----------+-----+----------+-----+-----+-------+-------+----------------+
| R\L |  0  |   1   |     2     |  3  |    4     |  5  |  6  |   7   |   8   |       9        |
+-----+-----+-------+-----------+-----+----------+-----+-----+-------+-------+----------------+
|   0 | 1   | 2     | r         | e   | g        | h   |     | #     |       |                |
|   1 | ⇼   |       | q         | w   | f        | d   |     | b     | n     |                |
|   2 | 4   | 3     | t         | z   | k        | j   |     | ,     | m     |                |
|   3 | 5   | 6     | Tab       |     | a        | s   |     | v     | c     | Space          |
|   4 |                                      GND                                              |
|   5 |                                  CAPS LOCK LED                                        |
|   6 | 8   | 7     | i         | u   | l        | ö   |     | .     | -     | Tab+           |
|   7 | 9   | 0     | o         | p   | CapsLock |     |     | y     | x     | Code           |
|   8 | ´   | ß     | +         | ü   | Return   | ä   |     | Shift |       | QuickEraseLine |
|   9 | ←   | Print | Backspace |     |          |     |     |       | Reloc | ↨              |
+-----+-----+-------+-----------+-----+----------+-----+-----+-------+-------+----------------+
```

(Columns = pins of the left connector, rows = pins of the right connector.)

### How the typewriter scans the keyboard

The mainboard pulls each column low in turn and checks whether a row goes low
with it – if so, the key at that crossing is pressed. Measured on this machine
with the logic analyzer firmware: every 20 ms it strobes L5, L4, L3, L2, L1, L0,
L7, L8 for about 150 µs each, then rests on L9 for the remaining ~19 ms; L6
(no keys) stays low all the time.

The Mega keeps an internal matrix of "which keys should be pressed right now"
(physical keyboard OR keys tapped by the Pi). A pin change interrupt on the
column lines looks the rows up in a prepared table and drives them about
1.5 µs after every strobe begins. That way
held keys, Shift, key repeat etc. work exactly as with the original keyboard.

## Status

The minimal firmware types correctly on the real machine. The full firmware
(keyboard passthrough + injection) builds; the Pi side is tested against a
simulated Mega.

### If the typewriter prints wrong characters

Wrong but repeatable characters, or `|` strokes between two letters, even from
the real keyboard or a plain jumper wire between a column and a row pin: the
daisy wheel motor is losing steps. On this machine one contact of the flat
flex cable (FFC) to the stepper motor had come off its plug. With the battery
removed the KX-R191 beeps twice after homing and stops: put it back.

Based on the original "Typewriter Arduino project" by Xou (printing via the
Arduino only, without keyboard passthrough).
