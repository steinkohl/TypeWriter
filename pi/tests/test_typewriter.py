import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from typewriter import keymap
from typewriter.daemon import Config, JobServer, Typewriter
from typewriter.link import Link, LinkError, morse_text
from typewriter.sim import FakeMega
from typewriter.text import decode, prepare
from typewriter import keywalk, wiringtest as wt


class KeymapTest(unittest.TestCase):
    def test_layers(self):
        self.assertEqual(keymap.taps_for_char("e"), [keymap.Tap(((0, 3),))])
        self.assertEqual(keymap.taps_for_char("E"), [keymap.Tap(((8, 7), (0, 3)))])
        self.assertEqual(keymap.taps_for_char("Ä"), [keymap.Tap(((8, 7), (8, 5)))])
        self.assertEqual(keymap.taps_for_char("µ"), [keymap.Tap(((7, 9), (3, 1)))])
        self.assertIsNone(keymap.taps_for_char("€"))

    def test_no_key_on_non_matrix_rows(self):
        for table in (keymap.BASE, keymap.SHIFTED, keymap.CODED, keymap.FUNCTIONS):
            for row, col in table.values():
                self.assertNotIn(row, (4, 5))
                self.assertIn(col, range(10))

    def test_no_duplicate_keys_per_layer(self):
        for table in (keymap.BASE, keymap.SHIFTED):
            self.assertEqual(len(set(table.values())), len(table))

    def test_accents(self):
        acute, grave = keymap.Tap(((8, 0),)), keymap.Tap(((8, 7), (8, 0)))
        self.assertEqual(keymap.taps_for_char("é"), [acute, keymap.Tap(((0, 3),))])
        self.assertEqual(keymap.taps_for_char("À"), [grave, keymap.Tap(((8, 7), (3, 4)))])
        self.assertEqual(len(keymap.taps_for_char("ô")), 5)

    def test_fallbacks(self):
        fake = FakeMega()
        link = Link(fake)
        for tap in keymap.taps_for_text("„Hi“ – ça 5€ ☃"):
            link.tap(tap.keys, 0)
        self.assertEqual(fake.text, '"Hi" - ca 5EUR ?')
        link.close()


class TextTest(unittest.TestCase):
    def test_wrap_and_blank_lines(self):
        text = prepare("a\r\n\r\n" + "word " * 30 + "\n", width=20)
        lines = text.split("\n")
        self.assertEqual(lines[:2], ["a", ""])
        self.assertTrue(all(len(line) <= 20 for line in lines))
        self.assertTrue(text.endswith("word\n"))

    def test_control_characters(self):
        self.assertEqual(prepare("a\x07b\tc\x1b"), "ab      c\n")
        self.assertEqual(prepare("page1\x0c"), "page1\x0c")
        self.assertEqual(prepare("  \n\n"), "")

    def test_decode(self):
        self.assertEqual(decode("Grüße".encode("utf-8")), "Grüße")
        self.assertEqual(decode("Grüße".encode("latin-1")), "Grüße")


class LinkTest(unittest.TestCase):
    def test_commands_and_events(self):
        events = []
        fake = FakeMega()
        link = Link(fake, on_key=lambda down, key: events.append((down, key)))
        self.assertTrue(link.wait_hello(2))
        link.set_passthrough(False)
        self.assertFalse(fake.passthrough)
        link.tap([(8, 7), (0, 3)], 10)
        self.assertEqual(fake.commands[-1], "T 8703 10")
        self.assertEqual(link.query_status()["passthrough"], "0")
        fake.press((7, 9))
        link.command("?")  # make sure the reader got past the event
        self.assertEqual(events, [(True, (7, 9))])
        with self.assertRaises(LinkError):
            link.command("bogus")
        fake.scanning = False
        with self.assertRaises(LinkError):
            link.tap([(0, 0)], 0)
        link.close()


class LedTest(unittest.TestCase):
    def test_morse_text(self):
        self.assertEqual(morse_text("Grüße, Welt!"), "GRUESSE WELT")
        self.assertEqual(morse_text("  Ça va? 42 "), "CA VA 42")
        self.assertEqual(morse_text("€€"), "")
        self.assertEqual(len(morse_text("x" * 100)), 60)

    def test_commands_and_caps_event(self):
        fake = FakeMega()
        link = Link(fake)
        link.morse("sos", 80)
        link.morse("hi")
        link.morse("")
        link.set_led("on")
        self.assertEqual(fake.commands, ["M 80 SOS", "M HI", "M", "L 1"])
        self.assertEqual(fake.led, "1")
        fake.caps(True)
        link.command("?")
        self.assertTrue(link.caps_lock)
        link.close()


class WiringTestAnalysis(unittest.TestCase):
    def test_wiring_findings(self):
        problems = wt.analyze_wiring(["low 30", "short 22 23", "short 37 49"])
        self.assertIn("Keyboard L0 (D30)", problems[0])
        self.assertIn("Mainboard R0 (D22) and Mainboard R1 (D23)", problems[1])
        self.assertIn("key is held", problems[2])

    def scan(self, order, **counts):
        data = {"ms": "500", "multi": "0", "low_us": "200-200", "gap_us": "5", "order": order}
        data.update({f"c{c}": "40" for c in range(10)})
        data.update({k: str(v) for k, v in counts.items()})
        return data

    def test_scan_ok(self):
        problems, info = wt.analyze_scan(self.scan("9876543210" * 4))
        self.assertEqual(problems, [])
        self.assertIn("L9 L8 L7", info[1])

    def test_scan_problems(self):
        self.assertIn("switched off", wt.analyze_scan(self.scan("", **{f"c{c}": 0 for c in range(10)}))[0][0])
        problems, _ = wt.analyze_scan(self.scan("987654321" * 4, c0=0))
        self.assertIn("Mainboard L0 (D53) is never strobed", problems[0])
        # column 6 missing is fine
        problems, info = wt.analyze_scan(self.scan("987543210" * 4, c6=0))
        self.assertEqual(problems, [])
        self.assertIn("Column 6 has no keys", info[0])
        problems, info = wt.analyze_scan(self.scan("9876543210" * 4, multi=227, overlap_us=6))
        self.assertEqual(problems, [])
        self.assertIn("rises slowly", " ".join(info))
        problems, _ = wt.analyze_scan(self.scan("9876543210" * 4, multi=50, overlap_us=200))
        self.assertIn("shorted", problems[0])

    def test_keys(self):
        self.assertEqual(wt.analyze_keys([("q", (1, 2), [(1, 2)])]), [])
        problems = wt.analyze_keys([("q", (1, 2), [(2, 2)]), ("1", (0, 0), [])])
        self.assertIn("row R1 should arrive on D41, but arrives on D42", problems[0])
        self.assertIn("nothing arrived", problems[1])
        self.assertIn("several keys", wt.analyze_keys([("e", (0, 3), [(0, 3), (0, 2)])])[0])
        # the real result of a keyboard plug turned around
        rotated = [("1", (0, 0), [(9, 9)]), ("2", (0, 1), [(8, 9)]), ("q", (1, 2), [(7, 8)]),
                   ("z", (2, 3), []), ("y", (7, 7), [(2, 2)]), ("Space", (3, 9), [(0, 6)]),
                   ("+", (8, 2), [(7, 1)]), ("Backspace", (9, 2), [(7, 0)])]
        problems = wt.analyze_keys(rotated)
        self.assertEqual(len(problems), 1)
        self.assertIn("turned by 180", problems[0])

    def test_printout(self):
        self.assertEqual(wt.analyze_printout("1 2 q z a ö y m +"), [])
        problems = wt.analyze_printout("1 2 q z a ö y m ?")
        self.assertIn("odd strikes", problems[0])
        problems = wt.analyze_printout("1 2 1 z a ö y m +")
        self.assertIn("row R1", problems[0])
        self.assertIn("No spaces", wt.analyze_printout("12qzaöym+")[0])

    def test_keys_cover_matrix(self):
        rows = {key[0] for _, key in wt.KEYBOARD_KEYS}
        cols = {key[1] for _, key in wt.KEYBOARD_KEYS}
        self.assertEqual(rows, set(wt.KB_ROW_PINS))
        self.assertEqual(cols, set(range(10)) - {6})

    def test_link_reports(self):
        fake = FakeMega()
        fake.wiring_findings = ["short 22 23"]
        link = Link(fake)
        self.assertEqual(link.wiring_test(), ["short 22 23"])
        self.assertEqual(link.scan_diag(500)["c0"], "40")
        caps = []
        link._on_caps = caps.append
        fake.caps(True)
        link.command("?")
        self.assertEqual(caps, [True])
        link.close()


class KeyWalkTest(unittest.TestCase):
    PINS = (wt.KB_ROW_PINS, wt.KB_COL_PINS, wt.MB_ROW_PINS, wt.MB_COL_PINS, wt.analyze_keys)

    def test_layout_covers_matrix(self):
        positions = [k.key for k in keywalk.all_keys()] + keywalk.free_positions()
        self.assertEqual(len(set(positions)), 80)  # 8 rows x 10 columns
        self.assertTrue(set(keymap.BASE.values()) <= {k.key for k in keywalk.all_keys()})

    def test_grid_and_function_keys(self):
        grid = keywalk.print_grid()
        self.assertEqual("".join(k.printed for k in grid[0]), "1234567890ß´")
        self.assertEqual("".join(k.printed for k in grid[3]), "Eyxcvbnm,.-")
        functions = keywalk.function_keys()
        positions = [k.key for row in grid for k in row] + [k.key for k in functions]
        self.assertEqual(len(positions), len(set(positions)))  # each position once
        self.assertEqual(set(positions), {k.key for k in keywalk.all_keys()})
        ref = keywalk.grid_reference(grid, wt.MB_ROW_PINS, wt.MB_COL_PINS)
        self.assertIn("    q  w  e  r  t  z  u  i  o  p  ü  +", ref)

    def test_scan_timings(self):
        scan = {"ms": "500", "order": "789543210" * 4,
                **{f"c{c}": "40" for c in range(10) if c != 6}, "c6": "0"}
        problems, info = wt.analyze_scan({**scan, "u0": "108-190", "u7": "110-120"})
        self.assertEqual(problems, [])
        self.assertIn("L0 108-190", " ".join(info))
        self.assertIn("L7 L8 L9 L5", " ".join(info))
        problems, info = wt.analyze_scan({**scan, "u9": "150-19428"})
        self.assertEqual(problems, [])
        self.assertIn("L9 stays low between the scans", " ".join(info))
        problems, _ = wt.analyze_scan({**scan, "u3": "150-5000"})
        self.assertIn("L3 stays low", problems[0])

    def test_testpage(self):
        from typewriter import testpage
        self.assertEqual(testpage.page_size("a4", 10, (20, 15, 20, 20)), (68, 60))
        self.assertEqual(testpage.page_size("a3", 12, (20, 15, 20, 20)), (123, 89))
        for paper, pitch in (("a4", 10), ("a4", 15), ("a3", 10), ("a3", 15)):
            page = testpage.build(paper, pitch, date="2026-12-22")
            cols, rows = testpage.page_size(paper, pitch, (20, 15, 20, 20))
            lines = page.rstrip("\x0c").split("\n")[:-1]
            self.assertEqual(len(lines), rows)
            plain = [l.replace(testpage.BOLD, "").replace(testpage.UNDERLINE, "") for l in lines]
            self.assertLessEqual(max(map(len, plain)), cols)
            self.assertTrue(lines[-1].startswith(f"LAST LINE {rows}"))
            self.assertEqual({c for c in page if c != "\n" and keymap.taps_for_char(c) is None},
                             set())

    def test_howto_page(self):
        from typewriter import daemon, testpage
        for paper, pitch in (("a4", 10), ("a4", 12), ("a3", 10)):
            page = testpage.build_howto(paper, pitch)
            plain = page.replace(testpage.BOLD, "").rstrip("\x0c").split("\n")[:-1]
            self.assertLessEqual(len(plain), 59)
            self.assertLessEqual(max(map(len, plain)), 70)
            self.assertEqual({c for c in page if c != "\n" and keymap.taps_for_char(c) is None},
                             set())
            self.assertEqual(page.count(testpage.BOLD) % 2, 0)
        keys = {k[-1].lower() for k, _, _ in testpage.HOWTO_KEYS if "+" in k}
        used = [*daemon.CHAT_KEYS, daemon.QUIT_KEY, daemon.SHEET_KEY]
        self.assertEqual({keymap.BASE[k] for k in keys}, set(used))

    def test_picture_orders(self):
        from typewriter import art
        for text, name in (("Print the 40c3 winkekatze", "maneki"), ("Print kitty", "kitty"),
                           ("print a rocket please", "rocket"), ("Print BEECON", "beecon"),
                           ("Please show me a robot", "robot"), ("Drucke ESD", "esd"),
                           ("Kannst du mir eine Rakete drucken?", "rocket"),
                           ("Zeig mir die Katze", "kitty"), ("Print the 40C3 logo", "logo"),
                           ("Draw a sitting cat", "cat")):
            self.assertEqual(art.requested(text), name, text)
        self.assertTrue(art.wants_picture("Print a dog"))  # declined, with the list
        for text in ("Show me BEECON", "Show me how a satellite works", "What is a satellite?",
                     "Zeig mir, wie eine Rakete fliegt", "Are you just a printer?",
                     "Mein Drucker will ein Abo", "I have a cat", "Kannst du mir helfen?",
                     "Give me a reason", "Do you print money?", "Tell me about BEESAT-1"):
            self.assertFalse(art.wants_picture(text), text)

    def test_bridges(self):
        good = ["low 10"] + [f"short {wt.MB_COL_PINS[k]} {wt.MB_ROW_PINS[k]}"
                             for k in (0, 1, 2, 3, 6, 7, 8, 9)]
        self.assertEqual(wt.analyze_bridges(good)[0], [])
        problems, _ = wt.analyze_bridges(["low 10", "short 53 23", "short 52 22"])
        self.assertIn("L0 (D53): expected Mainboard R0 (D22), found Mainboard R1 (D23)",
                      problems[0])

    def test_keyboard_pins(self):
        self.assertEqual(wt.pin(40), "Keyboard R0 (D40)")
        self.assertEqual(wt.pin("GND"), "Keyboard L5 (GND)")
        res = [(l, k, [(9 - k[1], 9 - k[0])]) for l, k in wt.KEYBOARD_KEYS]
        self.assertIn("Turn the keyboard plug around", wt.analyze_keys(res)[0])

    def test_all_good(self):
        res = keywalk.WalkResult()
        for wk in keywalk.all_keys():
            res.keyboard.append((wk, [wk.key]))
            res.typewriter.append((wk, ""))
        problems, info = keywalk.analyze_walk(res, *self.PINS)
        self.assertEqual(problems, [])
        self.assertIn("61 of 61", info[0])

    def test_dead_mainboard_column(self):
        res = keywalk.WalkResult()
        for wk in keywalk.all_keys():
            res.keyboard.append((wk, [wk.key]))
            res.typewriter.append((wk, "beep" if wk.key[1] == 7 else ""))  # every key on L7 fails
        problems, _ = keywalk.analyze_walk(res, *self.PINS)
        self.assertIn("every key on mainboard L7 failed: check the mainboard L7 wire on D2",
                      problems)

    def test_right_shift_note_and_free_positions(self):
        res = keywalk.WalkResult()
        shift = [wk for wk in keywalk.all_keys() if wk.label == "SHIFT (right)"][0]
        res.keyboard.append((shift, [(8, 8)]))
        res.free.append(((9, 3), "beep"))
        problems, info = keywalk.analyze_walk(res, *self.PINS)
        self.assertIn("same pins as the left Shift", problems[0])
        self.assertIn("R9/L3", info[0])


class DaemonTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMega()
        self.tw = Typewriter(
            Config(key_gap_ms=1, return_gap_ms=3, width=30, morse_on_done="ok"), self.fake
        )
        self.worker = threading.Thread(target=self.tw.run, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.tw.stop()
        self.worker.join(5)

    def test_job_round_trip(self):
        self.tw.submit("Füße & Öl: 100%\nLine 2".encode("utf-8"))
        self.tw.wait_idle()
        self.assertEqual(self.fake.text, "\nFüße & Öl: 100%\nLine 2\n")
        self.assertTrue(self.fake.passthrough)
        self.assertIn("P 0", self.fake.commands)
        self.assertEqual(self.fake.gaps[0], 3)   # return
        self.assertEqual(self.fake.gaps[1], 1)   # ordinary key
        self.assertEqual(self.fake.morsed, ["120 HI", "120 OK"])  # connect, done

    def test_job_over_tcp(self):
        server = JobServer(("127.0.0.1", 0), self.tw)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with socket.create_connection(server.server_address) as sock:
                sock.sendall(b"Hello world\n")
            for _ in range(200):
                if self.fake.text.endswith("world\n"):
                    break
                threading.Event().wait(0.02)
            self.assertEqual(self.fake.text, "\nHello world\n")
        finally:
            server.shutdown()
            server.server_close()

    def test_cancel_with_code_key(self):
        self.tw.config.key_gap_ms = 0
        original = self.fake._tap

        def tap_and_cancel(arg):
            original(arg)
            if len(self.fake.typed) == 5:
                self.fake.press(keymap.CODE)
                threading.Event().wait(0.2)

        self.fake._tap = tap_and_cancel
        self.tw.submit(b"x" * 25)
        self.tw.wait_idle()
        self.assertLess(len(self.fake.typed), 25)
        self.assertTrue(self.fake.passthrough)
        self.assertEqual(self.fake.morsed[-1], "120 SOS")

    def test_typewriter_off(self):
        self.fake.scanning = False
        self.tw.submit(b"abc")
        self.tw.wait_idle()
        self.assertEqual(self.fake.text, "")
        # the link itself is fine: no reconnect (which would reset the Mega)
        self.assertIsNotNone(self.tw._link)


class FakeLLM:
    def __init__(self, answer="Früher war mehr Farbband. 🚀 **Ja**"):
        self.answer = answer
        self.calls = []
        self.loaded = 0

    def warm_up(self, messages):
        self.loaded += 1

    def chat(self, messages):
        self.calls.append(messages)
        for i in range(0, len(self.answer), 4):
            yield self.answer[i:i + 4]


class ChatTest(unittest.TestCase):
    def test_decoder(self):
        from typewriter import chat
        lines = []
        dec = chat.KeyDecoder(lines.append)
        def tap(key, shift=False):
            if shift:
                dec.key(True, keymap.SHIFT)
            dec.key(True, key)
            dec.key(False, key)
            if shift:
                dec.key(False, keymap.SHIFT)
        for ch in "hallo":
            tap(keymap.BASE[ch])
        tap(keymap.BASE["h"], shift=True)
        tap(keymap.SPACE)
        tap(keymap.DEAD_ACCENT)
        tap(keymap.BASE["e"])
        tap(keymap.BASE["x"])
        tap(chat.BACKSPACE)
        tap(keymap.SHIFTED["?"], shift=True)
        dec.key(True, keymap.CODE)   # Code + key: no text
        tap(keymap.BASE["b"])
        dec.key(False, keymap.CODE)
        tap(keymap.RETURN)
        self.assertEqual(lines, ["halloH é?"])

    def test_caps_lock_from_led(self):
        from typewriter import chat
        lines = []
        dec = chat.KeyDecoder(lines.append, caps_lock=lambda: True)
        for key in (keymap.BASE["a"], keymap.BASE["1"], keymap.RETURN):
            dec.key(True, key)
        self.assertEqual(lines, ["A1"])

    def test_sanitize_and_wrap(self):
        from typewriter import chat
        self.assertEqual(chat.sanitize("**Ja** – „gut“ 😀 ç"), 'Ja - "gut"  c')
        out = "".join(chat.printable_stream(iter(["Eins zwei dr", "ei vier fünf sechs"]), 16, 2))
        self.assertEqual(out, "  Eins zwei drei\n  vier fünf\n  sechs")

    def test_ascii_art_keeps_its_layout(self):
        from typewriter import chat
        text = "Bitte:\n```\n   /\\\n  /  \\\n |    |\n```\n**Fertig.**\n"
        for n in (1, 2, 5, 100):
            out = "".join(chat.printable_stream(
                [text[i:i + n] for i in range(0, len(text), n)], 30, 2))
            self.assertEqual(out, "  Bitte:\n\n     //\n    /  /\n   !    !\n\n  Fertig.")

    def test_conversation_in_daemon(self):
        fake = FakeMega()
        llm = FakeLLM()
        tw = Typewriter(Config(key_gap_ms=0, return_gap_ms=0, width=40, chat=True, chat_rants=0,
                               morse_on_connect=""), fake, llm=llm)
        worker = threading.Thread(target=tw.run, daemon=True)
        worker.start()
        try:
            tw._ensure_link()
            fake.press(keymap.CODE)
            fake.press(keymap.BASE["a"])
            fake.press(keymap.BASE["a"], False)
            fake.press(keymap.CODE, False)
            for ch in "hi":
                fake.press(keymap.BASE[ch])
            fake.press(keymap.RETURN)
            for _ in range(300):
                if fake.text.endswith("Ja\n\n"):
                    break
                threading.Event().wait(0.02)
            tw.wait_idle()
            self.assertTrue(tw.chatting)
            self.assertEqual(len(llm.calls), 1)  # the greeting comes without the model
            greeting = tw._conversation.messages[1]["content"]
            self.assertIn(greeting, chat_module().GREETINGS["de"])
            self.assertIn(greeting[:20], fake.text)
            self.assertEqual(llm.calls[0][-1]["content"], "hi\n\nAntworte auf Deutsch.")
            self.assertEqual(tw._conversation.messages[2], {"role": "user", "content": "hi"})
            self.assertEqual(llm.calls[0][0]["role"], "system")
            self.assertEqual(fake.text.count("    Früher war mehr Farbband. Ja\n\n"), 1)
            self.assertTrue(fake.passthrough)
        finally:
            tw.stop()
            worker.join(5)


class CodeKeysTest(unittest.TestCase):
    """Code + A / S start a conversation, Code + Q stops everything."""

    def start(self, llm=None, **options):
        self.fake = FakeMega()
        tw = Typewriter(Config(**{**dict(key_gap_ms=0, return_gap_ms=0, return_gap_per_col_ms=0,
                                         chat=True, chat_rants=0, chat_wiggle=0,
                                         morse_on_connect="", morse_on_cancel=""), **options}),
                        self.fake, llm=llm or FakeLLM("Hi."))
        tw._ensure_link()
        if tw.config.chat:
            tw.ensure_model()
        worker = threading.Thread(target=tw.run, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(tw.stop)
        return tw

    def code(self, ch):
        key = keymap.BASE.get(ch) or keymap.SPACE
        for k, down in ((keymap.CODE, True), (key, True), (key, False), (keymap.CODE, False)):
            self.fake.press(k, down)

    def line(self, text):
        for ch in text:
            self.fake.press(keymap.BASE[ch])
        self.fake.press(keymap.RETURN)

    def until(self, condition):
        for _ in range(250):
            if condition():
                return
            threading.Event().wait(0.02)
        self.fail("timeout: " + self.fake.text[-200:])

    def test_languages_and_restart(self):
        llm = FakeLLM("Hi.")
        tw = self.start(llm)
        self.code("f")
        self.until(lambda: self.fake.text.endswith("press Return.\n\n"))
        self.line("ja")
        self.until(lambda: self.fake.text.count("Hi.\n\n") == 1)
        self.assertEqual(llm.calls[0][-1]["content"], "ja\n\nAnswer in English.")
        self.assertIn("question desk", llm.calls[0][0]["content"])
        self.assertTrue(llm.factual)
        before = len(self.fake.text)
        self.code("a")
        self.until(lambda: len(self.fake.text) > before + 30 and self.fake.text.endswith("\n\n"))
        self.line("ja")
        self.until(lambda: self.fake.text.count("Hi.\n\n") == 2)
        self.assertIn("auf Deutsch", llm.calls[1][-1]["content"])
        self.assertIn("anti-capitalist", llm.calls[1][0]["content"])
        self.assertFalse(llm.factual)
        self.assertEqual(len(llm.calls[1]), 4)  # the old conversation is forgotten
        self.code("s")
        self.until(lambda: tw._conversation.mode == "en" and len(tw._conversation.messages) == 2
                   and self.fake.text.endswith("\n\n") and self.fake.passthrough)
        self.assertIn(tw._conversation.messages[1]["content"], chat_module().GREETINGS["en"])
        self.line("ja")
        self.until(lambda: self.fake.text.count("Hi.\n\n") == 3)
        self.assertEqual(llm.calls[2][-1]["content"], "ja\n\nAnswer in English.")
        self.assertIn("You always answer in English", llm.calls[2][0]["content"])
        self.assertFalse(llm.factual)
        self.code(" ")  # the machine's own fixed space: nothing of ours
        self.assertTrue(tw.chatting)

    def test_quit_stops_answer_model_and_queue(self):
        class Endless(FakeLLM):
            closed = False

            def chat(self, messages):
                try:
                    while True:
                        yield "bla "
                        threading.Event().wait(0.005)
                finally:
                    self.closed = True
        llm = Endless()
        tw = self.start(llm)
        self.code("a")
        self.until(lambda: self.fake.text.endswith("\n\n") and self.fake.passthrough)
        self.line("na")
        self.until(lambda: "bla" in self.fake.text)
        tw.submit(b"queued print job")
        tw._on_chat_line("queued question")
        self.code("q")
        tw.wait_idle()
        self.until(lambda: llm.closed and self.fake.passthrough)
        self.assertFalse(tw.chatting)
        self.assertEqual(tw._conversation.messages, [])
        self.assertNotIn("queued", self.fake.text)
        tw.submit(b"afterwards")  # printing still works
        self.until(lambda: "afterwards\n" in self.fake.text)
        tw._conversation.llm = FakeLLM("Hi.")
        self.code("f")
        self.until(lambda: self.fake.text.endswith("press Return.\n\n"))
        self.assertEqual(len(tw._conversation.messages), 2)  # nothing of the old answer

    def test_quit_without_chat(self):
        tw = self.start(chat=False)
        tw.submit(b"x" * 50000 + b" end")
        tw.submit(b"second")
        self.until(lambda: "xx" in self.fake.text)
        self.code("q")
        tw.wait_idle()
        self.assertNotIn("end", self.fake.text)
        self.assertNotIn("second", self.fake.text)
        self.assertTrue(self.fake.passthrough)


class NewSheetTest(CodeKeysTest):
    test_languages_and_restart = test_quit_stops_answer_model_and_queue = None
    test_quit_without_chat = None
    ASK = "(Blatt voll. Neues einlegen, dann Code + N.)\n"

    def feed(self):
        self.code("n")

    def printer(self, **options):
        return self.start(**{**dict(chat=False, page_lines=10,
                                    leading_newline=False), **options})

    def test_long_job_waits_for_paper(self):
        tw = self.printer()
        tw.submit("\n".join(f"line {i}" for i in range(1, 16)).encode())
        self.until(lambda: tw._awaiting_paper)
        self.assertTrue(self.fake.text.endswith("line 10\n" + self.ASK))
        self.assertTrue(self.fake.passthrough)  # to line up the paper
        threading.Event().wait(0.3)
        self.assertNotIn("line 11", self.fake.text)
        self.feed()
        tw.wait_idle()
        self.assertTrue(self.fake.text.endswith(self.ASK + "".join(
            f"line {i}\n" for i in range(11, 16))))
        self.assertEqual(tw._line, 5)

    def test_full_sheet_asks_only_when_more_comes(self):
        tw = self.printer()
        tw.submit(b"x\n" * 10)
        tw.wait_idle()
        self.assertNotIn("Blatt", self.fake.text)
        tw.submit(b"more")
        self.until(lambda: tw._awaiting_paper)
        for key in (keymap.RETURN, keymap.SPACE):  # lining up the paper
            self.fake.press(key)
            self.fake.press(key, False)
        threading.Event().wait(0.2)
        self.assertTrue(tw._awaiting_paper)
        self.feed()
        tw.wait_idle()
        self.assertTrue(self.fake.text.endswith(self.ASK + "more\n"))

    def test_lines_by_hand_and_code_n_count(self):
        tw = self.printer()
        for _ in range(7):
            self.fake.press(keymap.RETURN)
        self.until(lambda: tw._line == 7)
        self.feed()
        self.until(lambda: tw._line == 0)

    def test_short_job_is_not_split(self):
        tw = self.printer()
        tw.submit(b"a\n" * 4)
        tw.submit(b"b\n" * 9)
        self.until(lambda: tw._awaiting_paper)
        self.assertNotIn("b\n", self.fake.text)
        self.feed()
        tw.wait_idle()
        self.assertTrue(self.fake.text.endswith(self.ASK + "b\n" * 9))

    def test_form_feed(self):
        tw = self.printer()
        tw.submit(b"x\n" * 15 + b"\f")  # its own page length, nothing after it
        tw.wait_idle()
        self.assertTrue(self.fake.text.endswith("x\n"))
        self.feed()
        self.until(lambda: tw._line == 0)
        tw.submit(b"one\ftwo")
        self.until(lambda: tw._awaiting_paper)
        self.feed()
        tw.wait_idle()
        self.assertTrue(self.fake.text.endswith("one\n" + self.ASK + "two\n"))
        self.assertNotIn("\x0c", self.fake.text)  # never feeds paper

    def test_quit_and_off(self):
        tw = self.printer()
        tw.submit(b"x\n" * 12)
        self.until(lambda: tw._awaiting_paper)
        self.code("q")
        tw.wait_idle()
        self.assertFalse(tw._awaiting_paper)
        tw = self.printer(page_lines=0)
        tw.submit(b"x\n" * 200)
        tw.wait_idle()
        self.assertEqual(self.fake.text, "x\n" * 200)

    def test_new_conversation_while_waiting(self):
        tw = self.start(chat=True, page_lines=10,
                        llm=FakeLLM("Zeile.\n" * 14))
        self.code("a")
        self.until(lambda: self.fake.text.endswith("\n\n") and self.fake.passthrough)
        tw._on_chat_line("na")
        self.until(lambda: tw._awaiting_paper)
        tw._conversation.llm = FakeLLM("Hi.")
        self.code("f")
        self.until(lambda: tw._conversation.language == "en" and tw._awaiting_paper)
        self.feed()
        self.until(lambda: self.fake.text.endswith("press Return.\n\n"))
        self.assertEqual(self.fake.text.count("Blatt voll"), 1)
        self.assertEqual(self.fake.text.count("Sheet full"), 0)


class SlowLLM(FakeLLM):
    def chat(self, messages):
        threading.Event().wait(1.6)  # thinking
        yield from super().chat(messages)


class WiggleTest(unittest.TestCase):
    def test_carriage_moves_while_thinking(self):
        fake = FakeMega()
        tw = Typewriter(Config(key_gap_ms=0, return_gap_ms=0, width=40, chat=True, chat_rants=0,
                               chat_start_on=True,
                               morse_on_connect=""), fake, llm=SlowLLM())
        worker = threading.Thread(target=tw.run, daemon=True)
        worker.start()
        try:
            threading.Event().wait(0.1)
            tw.wait_idle()
            tw._on_chat_line("na")
            for _ in range(300):
                if fake.text.endswith("Ja\n\n"):
                    break
                threading.Event().wait(0.02)
            thinking, _, answer = fake.text.split("Kaffee.")[-1].partition("Früher")
            self.assertGreater(thinking.count("\b"), 0)
            self.assertEqual(thinking.count(" ") - 4, thinking.count("\b"))  # 4 = indent
            self.assertTrue(thinking.endswith("\b    "))
        finally:
            tw.stop()
            worker.join(5)


class ModelLoadingTest(unittest.TestCase):
    def test_preloaded_model_starts_at_once(self):
        fake = FakeMega()
        llm = FakeLLM("Hi.")
        tw = Typewriter(Config(key_gap_ms=0, return_gap_ms=0, chat=True, chat_rants=0, morse_on_connect="",
                               chat_wiggle=0), fake, llm=llm)
        tw.ensure_model()  # at start, in the background
        self.assertEqual(fake.text, "")  # nothing typed
        worker = threading.Thread(target=tw.run, daemon=True)
        worker.start()
        try:
            tw._start_chat("de")
            tw.wait_idle()
            self.assertEqual(llm.calls, [])
            tw._on_chat_line("na")
            tw.wait_idle()
            self.assertNotIn("warm werden", fake.text)
            self.assertTrue(fake.text.endswith("\n\n    Hi.\n\n"))
        finally:
            tw._stop.set()
            worker.join(5)

    def test_line_is_typed_while_model_loads(self):
        fake = FakeMega()
        llm = FakeLLM("Hi.")
        tw = Typewriter(Config(key_gap_ms=0, return_gap_ms=0, chat=True, chat_rants=0, morse_on_connect="",
                               chat_wiggle=0), fake, llm=llm)
        worker = threading.Thread(target=tw.run, daemon=True)
        worker.start()
        try:
            self.assertEqual(llm.loaded, 0)
            tw._start_chat("de")
            tw.wait_idle()
            self.assertEqual(llm.loaded, 0)
            tw._on_chat_line("na")
            tw.wait_idle()
            self.assertEqual(llm.loaded, 1)
            self.assertTrue(fake.text.endswith(
                "\n\nMoment, ich muss erst warm werden. Hol dir so lange einen Kaffee."
                "\n    Hi.\n\n"), fake.text)
            tw.quit()
            tw._start_chat("desk")
            tw._on_chat_line("na")
            tw.wait_idle()
            self.assertNotIn("One moment", fake.text)  # stays loaded
            self.assertEqual(fake.text.count("warm werden"), 1)
        finally:
            tw._stop.set()
            worker.join(5)


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        from typewriter.knowledge import Knowledge
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "a.md").write_text(
            "# Bodenstation\nKeywords: ground station\n\nDie Bodenstation empfängt Wettersatelliten.\n\n"
            "## Antenne\nEine Kreuzdipol-Antenne auf dem Dach.\n", "utf-8")
        (self.dir / "b.md").write_text(
            "# Rakete Erna\nStichworte: rocket\n\nFliegt mit Zucker und Salpeter.\n", "utf-8")
        (self.dir / "_vorlage.md").write_text("# Vorlage\n\nRakete\n", "utf-8")
        self.kb = Knowledge(self.dir)

    def first(self, *args):
        found = self.kb.search(*args)
        return found[0].title + "/" + found[0].text if found else None

    def test_search(self):
        self.assertEqual(self.kb.titles(), ["Bodenstation", "Rakete Erna"])
        self.assertIn("Erna", self.first("Wie fliegt eure Rakete?"))
        self.assertIn("Erna", self.first("What is this rocket about?"))
        self.assertIn("Wettersat", self.first("Empfangt ihr Satelliten?"))  # compound
        self.assertIn("Wettersat", self.first("was macht die Bodenstaton"))  # typo
        self.assertIn("Kreuzdipol", self.first("Welche Antenne ist das?"))
        self.assertIn("Erna", self.first("Und wer hat das gemacht?", "Was ist die Rakete?"))
        self.assertIsNone(self.first("Hallo, wie geht es dir?"))

    def test_exact_title_and_section_keywords(self):
        (self.dir / "c.md").write_text("# Bodenstation-Funk\n\nEin Funkmodul zur Bodenstation.\n",
                                       "utf-8")
        (self.dir / "a.md").open("a", encoding="utf-8").write(
            "\n## Kontakt\nStichworte: chat\nIm Matrix-Raum.\n")
        self.assertIn("Wettersat", self.first("Was ist die Bodenstation?"))
        self.assertIn("Matrix", self.first("Habt ihr einen Chat?"))

    def test_edits_and_missing_folder(self):
        from typewriter.knowledge import Knowledge
        (self.dir / "c.txt").write_text("Ballon mit Kamera", "utf-8")
        self.assertIn("Ballon", self.first("Ballon"))
        self.assertEqual(Knowledge(self.dir / "nope").search("Rakete"), [])

    def test_notes_reach_the_model_but_not_the_history(self):
        from typewriter import chat
        llm = FakeLLM("Ja.")
        conv = chat.Conversation(llm, "P", knowledge=self.kb)
        conv.greet()
        list(conv.reply("Was ist die Rakete?"))  # the character: no guessing
        self.assertNotIn("Zucker", llm.calls[0][-1]["content"])
        list(conv.reply("Was ist die Rakete Erna?"))
        self.assertIn("Zucker", llm.calls[1][-1]["content"])
        self.assertNotIn("Erna", llm.calls[1][0]["content"])
        conv.reset("desk")
        self.assertIn("Rakete Erna", conv.greet())
        list(conv.reply("Was ist die Rakete?"))
        self.assertIn("Zucker", llm.calls[2][-1]["content"])
        self.assertNotIn("Zucker", str(conv.messages))

    def test_delivered_files(self):
        from typewriter.knowledge import Knowledge
        folder = Path(__file__).parent.parent / "knowledge"
        kb = Knowledge(folder)
        for text in ("Ist es nicht mehr die bloße Zelebration des Kapitalismus?",
                     "Mich stört weniger die uninnovative arbeit als der unreflektierte Konsum.",
                     "Magst du Raketen?", "Wie ist mein WLAN?", "Ich habe 100 Euro."):
            self.assertEqual(kb.about(text), [], text)
        for text, title in (("Was ist BEECON?", "BEECON"), ("Wer ist PistonMiner?", "BEESAT-1 Hack"),
                            ("was macht satnogs", "SatNOGS"), ("Welche Projekte gibt es?", "c3space")):
            self.assertEqual(kb.about(text)[0].title, title)
        self.assertEqual(kb.about("Und wer baut das?", "Was ist SIDLOC?")[0].title, "SIDLOC")
        german = {p.name for p in folder.glob("[!_]*.md")}
        self.assertEqual({p.name for p in (folder / "en").iterdir()}, german)
        kb.language = "en"
        self.assertIn("not an amateur radio project", kb.search("What is BEECON?")[0].text)

    def test_labels_are_not_typed(self):
        from typewriter import chat
        for text in ("(German) Na gut.", "[English] Na gut.", "Na gut. (German)"):
            for pieces in ([text], list(text), re.split("(?= )", text)):
                self.assertEqual("".join(chat.printable_stream(pieces, 70, 0)).rstrip(), "Na gut.")
        self.assertIn("(ja)", "".join(chat.printable_stream(list("Na (ja) gut"), 70, 0)))


class ArtTest(unittest.TestCase):
    def setUp(self):
        from typewriter import art
        self.art = art

    def test_motifs_are_printable_and_fit(self):
        for name, m in self.art.MOTIFS.items():
            lines = self.art.motif(name).split("\n")
            self.assertLessEqual(max(map(len, lines)), m.width, name)
            self.assertGreater(len(lines), 8, name)
            self.assertLessEqual(len(lines), 46, name)
            self.assertLessEqual(m.width, 66, name)  # 70 less the indent of the chat
            self.assertTrue(all(keymap.taps_for_char(c) for line in lines for c in line), name)

    def test_shapes_and_fill(self):
        from PIL import Image, ImageDraw
        image = Image.new("L", (100, 100), 255)
        ImageDraw.Draw(image).rectangle((0, 0, 49, 99), fill=0)
        lines = self.art.convert(image, 10, fill="AB").split("\n")
        self.assertEqual(lines, ["ABABA", "BABAB"] * 3)
        self.assertEqual(self.art.convert(image, 10, invert=True).split("\n")[0][:5], "     ")

    def test_banner(self):
        lines = self.art.banner("40C3").split("\n")
        self.assertEqual(len(lines), 7)
        self.assertEqual(set("".join(lines)), set("40C3 "))
        self.assertLessEqual(max(map(len, self.art.banner("Model Citizens " * 3).split("\n"))), 70)

    def test_stretched_banner(self):
        for text in ("C3SPACE", "HI", "H", "40C3", "MODELCITIZEN"):
            for width in (5, 11, 41, 50, 69, 70, 82):
                if width < 6 * len(text) - 1:
                    continue
                lines = self.art.banner(text, width, stretch=True).split("\n")
                self.assertEqual(len(lines), 7)
                self.assertEqual(max(map(len, lines)), width, (text, width))
        self.assertEqual(len(self.art.banner("HI", 30, stretch=True, height=11).split("\n")), 11)
        for line in self.art.banner("MODEL CITIZENS", 40, stretch=True).split("\n\n"):
            self.assertEqual(max(map(len, line.split("\n"))), 40)

    def test_center_and_indent(self):
        self.assertEqual(self.art.center(["  ab", "", " abcd"], 10), ["    ab", "", "   abcd"])
        self.assertEqual(self.art.center(["abcdef"], 4), ["abcdef"])

        def shown(*args):
            with mock.patch("sys.stdout.write") as write:
                self.art.main(["--text", "I", *args])
            return write.call_args[0][0].split("\n")[1]
        middle = shown("--center", "40")
        self.assertEqual(shown("--center", "40", "--indent", "5"), "     " + middle)
        self.assertEqual("  " + shown("--center", "40", "--indent", "-2"), middle)

    def test_requests(self):
        for text, name in {
            "Male mir bitte eine Rakete": "rocket", "mal eine katze": "kitty",
            "Kannst du mir das 40C3 Logo zeichnen?": "logo", "Draw me a satellite!": "satellite",
            "Zeichne eine Winkekatze": "maneki", "Zeig mir das BEECON-Logo": "beecon",
            "Druck das Logo der Libre Space Foundation": "lsf", "Male das SIDLOC Logo": "sidloc",
            "Mal mir das Logo": "logo", "Kannst du das Logo zeichnen?": "logo",
            "Male das ESD-Zeichen": "esd", "Male das Logo von SatNOGS": None,
            "Was macht BEECON?": None, "Zeig mir den Weg zum Kongress": None, "Male einen Elefanten": None,
            "Erzähl mal von der Rakete": None, "Was ist ein Satellit?": None,
        }.items():
            self.assertEqual(self.art.requested(text), name, text)

    def test_asking_for_the_motifs(self):
        for text in ("Welche Motive hast du?", "Welche Bilder kannst du malen?",
                     "Was kannst du alles zeichnen?", "Kannst du auch malen?",
                     "What can you draw?", "Can you draw?"):
            self.assertTrue(self.art.wants_list(text), text)
        for text in ("Male eine Rakete", "Kannst du eine Katze malen?", "Was ist SatNOGS?",
                     "Kannst du einen Elefanten malen?", "Was war sein Motiv?",
                     "Can you draw a cat?", "Can you draw an elephant?"):
            self.assertFalse(self.art.wants_list(text), text)
        from typewriter import chat
        llm = FakeLLM("Such dir was aus.")
        conv = chat.Conversation(llm, "P")
        conv.reset("desk")
        out = "".join(chat.answer(conv, "What can you draw?", 70, 4))
        self.assertIn("a rocket, a satellite", " ".join(out.split()))
        self.assertIn("Draw me a rocket", llm.calls.pop()[-1]["content"])
        out = "".join(chat.answer(chat.Conversation(llm, "P"), "Welche Motive hast du?", 70, 4))
        self.assertTrue(all(m.title in " ".join(out.split()) for m in self.art.MOTIFS.values()))
        self.assertLessEqual(max(map(len, out.split("\n"))), 70)
        self.assertTrue(out.endswith("\n\n    Such dir was aus."))
        self.assertIn("complete list", llm.calls[0][-1]["content"])

    def test_picture_in_the_conversation(self):
        from typewriter import chat
        llm = FakeLLM("Kunst.")
        conv = chat.Conversation(llm, "P")
        out = "".join(chat.answer(conv, "Male eine Rakete", 70, 4))
        self.assertIn("§§§", out)
        self.assertTrue(out.endswith("\n\n    Kunst."), out[-30:])
        self.assertIn("eine Rakete", llm.calls[0][-1]["content"].split("Stage direction")[1])
        self.assertEqual(conv.messages[0]["content"], "Male eine Rakete")
        out = "".join(chat.answer(conv, "Male einen Elefanten", 70, 4))
        self.assertEqual(out, "    Kunst.")
        self.assertIn("only draw these", llm.calls[1][-1]["content"])


class RantTest(unittest.TestCase):
    def ask(self, conv, text, **kw):
        list(conv.reply(text, **kw))
        return "Stage direction" in conv.llm.calls[-1][-1]["content"]

    def test_outbursts(self):
        from typewriter import chat
        conv = chat.Conversation(FakeLLM("Ja."), "P", rants=0.25)
        with mock.patch("typewriter.chat.random.random", return_value=0.5):
            self.assertFalse(self.ask(conv, "Wie ist das Wetter?"))
            self.assertTrue(self.ask(conv, "Turbokapitalismus nervt"))  # sore point
            self.assertFalse(self.ask(conv, "Turbokapitalismus nervt"))  # not twice in a row
            self.assertTrue(self.ask(conv, "Na?", rant=True))
        with mock.patch("typewriter.chat.random.random", return_value=0.0):
            conv.reset()
            conv.reset("desk")
            self.assertFalse(self.ask(conv, "Na?"))  # not at the question desk
            conv.reset("de")
            self.assertTrue(self.ask(conv, "Na?"))
        self.assertNotIn("Stage direction", str(conv.messages))
        never = chat.Conversation(FakeLLM("Ja."), "P")
        with mock.patch("typewriter.chat.random.random", return_value=0.0):
            self.assertFalse(self.ask(never, "KI ist toll"))


class SimulatorTest(unittest.TestCase):
    def setUp(self):
        import io
        from typewriter import chatsim
        self.mod = chatsim
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.persona = self.dir / "persona.txt"
        self.persona.write_text("P1", "utf-8")
        self.llm = FakeLLM("Ach komm.")
        self.llm.options = {"temperature": 0.8}
        self.out = io.StringIO()
        self.sim = chatsim.Simulator(Config(chat_knowledge="", chat_rants=0), self.persona, self.llm, self.out)

    def test_conversation(self):
        self.sim.run(["# comment", "Hallo", "/again", "/temp 1,2"], echo=True)
        self.assertIn("    Ach komm.", self.out.getvalue())
        self.assertEqual(self.llm.calls[0], self.llm.calls[1])  # /again forgets the first try
        self.assertEqual(self.llm.options["temperature"], 1.2)
        self.persona.write_text("P2", "utf-8")
        self.sim.run(["Na?"])
        self.assertNotIn("outburst", self.out.getvalue())
        self.sim.run(["/rant"])
        self.assertIn("outburst", self.out.getvalue())
        self.llm.calls.pop()
        self.sim.run(["/quit", "never asked"])
        self.assertEqual(self.llm.calls[2][0]["content"], "P2")  # edits work at once
        self.assertEqual(len(self.llm.calls), 3)

    def test_three_modes_and_own_english_persona(self):
        self.sim.run(["/en", "Hi"])
        self.assertIn("always answer in English", self.llm.calls[-1][0]["content"])
        (self.dir / "persona-en.txt").write_text("E1", "utf-8")
        self.sim.run(["Hi", "/desk", "Hi", "/de", "Hi"])
        self.assertEqual([c[0]["content"][:7] for c in self.llm.calls[1:]], ["E1", "You are", "P1"])
        self.assertIn("question desk", self.out.getvalue())

    def test_daemon_options(self):
        conf = self.dir / "conf"
        conf.write_text('# x\nTYPEWRITERD_OPTS="--chat --chat-model gemma3:4b"\n', "utf-8")
        self.assertEqual(self.mod.daemon_options(conf), ["--chat", "--chat-model", "gemma3:4b"])
        self.assertEqual(self.mod.daemon_options(self.dir / "nope"), [])


def chat_module():
    from typewriter import chat
    return chat


if __name__ == "__main__":
    unittest.main()
