"""python3 -m unittest discover tests"""
import copy
import sys
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "engine"))
import check                                                      # noqa: E402
import fuse                                                       # noqa: E402
import imaging                                                    # noqa: E402
import recover                                                    # noqa: E402
import reading as R                                               # noqa: E402
from img2score import Problem, page_numbers                       # noqa: E402
from PIL import Image, ImageDraw                                  # noqa: E402

TYPES = {1: "eighth", 2: "quarter", 4: "half", 8: "whole"}


def score(bars, div=2, time="4", clef=True, parts=1):
    """A score from strings like "C2 D2 E4" (step, length in eighths)."""
    root = ET.Element("score-partwise")
    plist = ET.SubElement(root, "part-list")
    for n in range(parts):
        ET.SubElement(plist, "score-part", id=f"P{n + 1}")
        part = ET.SubElement(root, "part", id=f"P{n + 1}")
        for i, bar in enumerate(bars):
            m = ET.SubElement(part, "measure", number=str(i + 1))
            if i == 0:
                a = ET.SubElement(m, "attributes")
                ET.SubElement(a, "divisions").text = str(div)
                if time:
                    t = ET.SubElement(a, "time")
                    ET.SubElement(t, "beats").text = time
                    ET.SubElement(t, "beat-type").text = "4"
                if clef:
                    ET.SubElement(ET.SubElement(a, "clef"), "sign").text = "G"
            for w in bar.split():
                e = ET.SubElement(m, "note")
                p = ET.SubElement(e, "pitch")
                ET.SubElement(p, "step").text = w[0]
                ET.SubElement(p, "octave").text = "4"
                ET.SubElement(e, "duration").text = str(int(w[1]) * div // 2)
                ET.SubElement(e, "type").text = TYPES[int(w[1])]
    return root


def steps(cell):
    return "".join(e.text for e in cell.iter("step"))


GOOD = ["C2 D2 E4", "F4 G4", "A2 B2 C2 D2", "E8"]


class Combining(unittest.TestCase):
    def test_outvoted_bar_is_replaced_and_durations_rescaled(self):
        wrong = list(GOOD)
        wrong[1] = "F4 A4"
        rs = [R.Reading("a", [score(wrong, div=4)]), R.Reading("b", [score(GOOD)]), R.Reading("c", [score(GOOD)])]
        best, doubt, _, time = R.combine(rs, None)
        out, flagged, n = R.join([(best, doubt, time)])
        cells = out.findall("part/measure")
        self.assertEqual([steps(c) for c in cells], ["CDE", "FG", "ABCD", "E"])
        self.assertEqual((flagged, n, time), ([], 4, F(1)))
        self.assertEqual([b.length[0] for b in R.bars_of(out)], [1, 1, 1, 1])

    def test_bar_that_adds_up_beats_one_that_does_not(self):
        short = list(GOOD)
        short[2] = "A2 B2 C2"
        best, doubt, changed, _ = R.combine([R.Reading("a", [score(short)]), R.Reading("b", [score(short)]),
                                             R.Reading("c", [score(GOOD)])], None)
        self.assertEqual(steps(best.bars[2].cells[0]), "ABCD")
        self.assertIn(2, doubt)                      # right, but outnumbered: to be checked

    def test_reading_without_clefs_has_no_vote(self):
        junk = [score(["G8"] * 4, clef=False) for _ in range(3)]
        rs = [R.Reading("x", [j]) for j in junk] + [R.Reading("a", [score(GOOD)])]
        self.assertEqual(R.combine(rs, None)[0].name, "a")

    def test_settled_needs_agreement_and_sound_rhythm(self):
        a, b = R.Reading("a", [score(GOOD)]), R.Reading("b", [score(GOOD, div=4)])
        self.assertTrue(R.settled([a, b], None))
        bad = [R.Reading("a", [score(["C2", "C8", "C2 D2"])]) for _ in range(2)]
        self.assertFalse(R.settled(bad, None))

    def test_pickup_and_split_bars_are_sound(self):
        s = score(["C2", "D8", "E2", "F2 G4", "A8"])
        self.assertEqual(R.misfits(R.Reading("a", [s]).bars, [F(1)] * 5), {2, 3})
        line = ET.SubElement(s.findall("part/measure")[2], "barline", location="right")
        ET.SubElement(line, "repeat", direction="backward")
        self.assertEqual(R.misfits(R.Reading("a", [s]).bars, [F(1)] * 5), set())


    def test_note_struck_again_while_sounding_is_unsound(self):
        note = lambda t, d, k="eighth": (F(t, 16), ("E", 0, 3), F(d, 16), k, 1)      # noqa: E731
        self.assertTrue(R._repeats_oddly([note(1, 4), note(4, 4)]))                  # still sounding
        self.assertTrue(R._repeats_oddly([note(1, 2), note(4, 4)]))                  # a dot is missing
        self.assertFalse(R._repeats_oddly([note(1, 3), note(4, 4)]))
        rest = (F(3, 16), "rest", F(1, 16), "16th", 1)
        self.assertFalse(R._repeats_oddly([note(1, 2), rest, note(4, 4)]))


    def test_missed_beam_is_told_by_even_spacing(self):
        col = lambda x, d: [(x, 0, "1", (F(1, d), 0, F(1, d)), ["head"], "")]        # noqa: E731
        read = [col(100 * i, 4 if i < 4 else 8) for i in range(8)]
        self.assertEqual([c[0][3][2] for c in recover.evenly(read, F(1))], [F(1, 8)] * 8)
        self.assertIsNone(recover.evenly(read[:3] + [col(390, 4)] + read[4:], F(3, 4)))
        self.assertIsNone(recover.evenly([col(100 * i, 4) for i in range(8)], F(1)))  # none was read so


    def test_needless_accidental_is_marked(self):
        s = score(["C2 D2 E4", "B2 C2 B4"])
        ET.SubElement(s.findall("part/measure")[1].findall("note")[2], "accidental").text = "natural"
        bars = R.Reading("a", [s]).bars
        self.assertTrue(R.needless_accidental(bars[1], bars[0]))
        ET.SubElement(s.find("part/measure").findall("note")[0].find("pitch"), "alter").text = "1"
        s.findall("part/measure")[1].findall("note")[2].find("pitch/step").text = "C"
        bars = R.Reading("a", [s]).bars              # a reminder after the C sharp of the bar before
        self.assertFalse(R.needless_accidental(bars[1], bars[0]))


def gap(root, bar, at):
    """The bar with one note unseen: an unprinted rest in its place, as copista writes it."""
    n = root.findall("part/measure")[bar].findall("note")[at]
    n.set("print-object", "no")
    n.remove(n.find("pitch"))
    ET.SubElement(n, "rest")
    return root


class TwoReaders(unittest.TestCase):
    def read(self, root):
        return R.Reading("r", [root])

    def test_missed_note_is_filled_in(self):
        cop = self.read(gap(score(GOOD), 2, 1))
        self.assertFalse(fuse.sound(cop.bars[2], F(1)))
        out, marked, changed, _ = fuse.fuse(cop, None, [self.read(score(GOOD))], None)
        self.assertEqual(steps(out.bars[2].cells[0]), "ABCD")
        self.assertEqual((marked, changed), ([], 1))

    def test_disagreement_is_marked(self):
        other = list(GOOD)
        other[1] = "F4 A4"
        out, marked, _, _ = fuse.fuse(self.read(score(GOOD)), self.read(score(GOOD)),
                                      [self.read(score(other))] * 2, None)
        self.assertEqual(marked, [1])

    def test_unexplained_accidental_is_taken_back_and_marked(self):
        a = score(GOOD)
        p = a.findall("part/measure")[1].findall("note")[1].find("pitch")
        alter = ET.Element("alter")
        alter.text = "-1"
        p.insert(1, alter)                          # no flat printed, none before it, none in the key
        out, marked, _, _ = fuse.fuse(self.read(a), self.read(copy.deepcopy(a)), [], None)
        self.assertEqual(marked, [1])
        self.assertIsNone(out.bars[1].cells[0].find("note/pitch/alter"))

    def test_pitches_are_compared_when_the_rhythm_is_lost(self):
        a = score(["A2 B2 A2 C2"])
        for n in (0, 2):
            p = a.findall("part/measure/note")[n]
            alter = ET.Element("alter")
            alter.text = "-1"
            p.find("pitch").insert(1, alter)
            if n == 0:
                ET.SubElement(p, "accidental").text = "flat"
        seen = score(["A4 B4 A4 C4"])               # every note twice as long, the second A natural
        out, marked, _, _ = fuse.fuse(self.read(a), self.read(copy.deepcopy(a)),
                                      [self.read(copy.deepcopy(seen)) for _ in range(3)], None)
        notes = out.bars[0].cells[0].findall("note")
        self.assertEqual([n.findtext("pitch/alter") for n in notes], ["-1", None, None, None])
        self.assertEqual(marked, [0])

    def test_second_reading_fills_a_hole_of_the_first(self):
        heard = score([b.replace("2", "4") for b in GOOD])
        out, marked, _, _ = fuse.fuse(self.read(gap(score(GOOD), 2, 1)), self.read(score(GOOD)),
                                      [self.read(copy.deepcopy(heard)) for _ in range(2)], None)
        self.assertEqual(steps(out.bars[2].cells[0]), "ABCD")
        self.assertNotIn(2, marked)

    def test_whole_bar_is_not_given_up_for_an_unreliable_reader(self):
        other = ["E8"] * 4
        out, _, _, _ = fuse.fuse(self.read(score(GOOD)), self.read(score(GOOD)), [self.read(score(other))] * 2, None)
        self.assertEqual([b.tune for b in out.bars], [b.tune for b in self.read(score(GOOD)).bars])

    def test_gap_in_a_triplet_becomes_a_rest(self):
        cell = ET.fromstring("<measure><note><duration>4</duration></note><forward><duration>4</duration></forward>"
                             "<note><duration>4</duration></note><forward><duration>12</duration></forward></measure>")
        R._show_gaps(cell, 12)
        self.assertEqual([e.tag for e in cell], ["note", "note", "note", "forward"])
        rest = cell[1]
        self.assertEqual([rest.findtext(t) for t in ("duration", "type", "time-modification/actual-notes")],
                         ["4", "eighth", "3"])

    def test_only_brackets_that_fit_are_kept(self):
        def bar(*marks):
            return ET.fromstring("<measure>" + "".join(
                "<note><duration>4</duration><voice>1</voice><time-modification/><notations>"
                + "".join(f'<tuplet type="{t}"/>' for t in m.split()) + "</notations></note>" for m in marks) + "</measure>")
        for marks, kept in ((("start", "", "stop", "start", "", "stop"), 4), (("", "start", "", "stop", "", ""), 0)):
            cell = bar(*marks)
            R._check_tuplets(cell, 12)
            self.assertEqual(len(list(cell.iter("tuplet"))), kept)

    def test_overlap_in_a_voice_is_moved_to_a_free_one(self):
        note = "<note><duration>{}</duration><voice>{}</voice></note>".format
        cell = ET.fromstring("<measure>" + note(4, 5) + "<backup><duration>4</duration></backup>" + note(8, 6)
                             + "<backup><duration>4</duration></backup>" + note(4, 6) + "</measure>")
        R._untangle(cell)
        self.assertEqual([n.findtext("voice") for n in cell.findall("note")], ["5", "6", "5"])

    def test_silent_bar_left_out_is_put_back(self):
        whole = score([GOOD[0], "", GOOD[1], GOOD[2]])
        whole.findall("part/measure")[1].append(
            ET.fromstring('<note><rest measure="yes"/><duration>8</duration><voice>1</voice></note>'))
        out, marked, _, _ = fuse.fuse(self.read(score(GOOD[:3])), self.read(whole),
                                      [self.read(copy.deepcopy(whole)) for _ in range(2)], None)
        self.assertEqual([steps(b.cells[0]) for b in out.bars], ["CDE", "", "FG", "ABCD"])
        self.assertEqual(marked, [])

    def test_bar_put_back_with_notes_gets_them(self):
        out, _, _, _ = fuse.fuse(self.read(score(GOOD[:2] + GOOD[3:])), self.read(score(GOOD)),
                                 [self.read(score(GOOD)) for _ in range(2)], None)
        self.assertEqual([steps(b.cells[0]) for b in out.bars], ["CDE", "FG", "ABCD", "E"])

    def test_note_as_in_the_key_is_not_altered_by_audiveris(self):
        other = score(GOOD)
        alter = ET.Element("alter")
        alter.text = "-1"
        other.findall("part/measure")[2].findall("note")[0].find("pitch").insert(1, alter)
        out, marked, _, _ = fuse.fuse(self.read(score(GOOD)), self.read(score(GOOD)),
                                      [self.read(copy.deepcopy(other)) for _ in range(3)], None)
        self.assertIsNone(out.bars[2].cells[0].find("note/pitch/alter"))
        self.assertEqual(marked, [2])

    def test_brackets_are_made_for_a_triplet_with_a_dotted_note(self):
        tm = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"
        cell = ET.fromstring("<measure>" + "".join(
            f"<note><duration>{d}</duration><voice>1</voice><type>{t}</type>{tm}</note>"
            for d, t in ((8, "quarter"), (8, "quarter"), (8, "quarter"), (8, "quarter"), (12, "quarter"), (4, "eighth")))
            + "</measure>")
        R._check_tuplets(cell, 12)
        self.assertEqual([[t.get("type") for t in n.iter("tuplet")] for n in cell],
                         [["start"], [], ["stop"], ["start"], [], ["stop"]])

    def test_bar_with_fewer_notes_does_not_replace_a_whole_one(self):
        other = GOOD + GOOD
        mine = list(other)
        other[2] = "A4 C4"                          # half of its notes lost, and yet it adds up
        out, _, _, _ = fuse.fuse(self.read(score(mine)), self.read(score(mine)),
                                 [self.read(score(other)) for _ in range(3)], None)
        self.assertEqual(steps(out.bars[2].cells[0]), "ABCD")

    def test_tied_note_keeps_its_pitch(self):
        a = score(["A2 A2 B4"])
        for n, tag in zip(a.findall("part/measure/note"), ("accidental", "tie")):
            alter = ET.Element("alter")
            alter.text = "1"
            n.find("pitch").insert(1, alter)
            e = ET.SubElement(n, tag)
            if tag == "tie":
                e.set("type", "stop")
            else:
                e.text = "sharp"
        out, _, _, _ = fuse.fuse(self.read(a), self.read(copy.deepcopy(a)),
                                 [self.read(score(["A2 A2 B4"])) for _ in range(3)], None)
        self.assertEqual([n.findtext("pitch/alter") for n in out.bars[0].cells[0].findall("note")], ["1", "1", None])

    def test_padding_becomes_a_gap(self):
        cell = ET.fromstring('<measure><note print-object="no"><rest/><duration>5</duration><voice>1</voice></note></measure>')
        R._show_gaps(cell, 2)
        self.assertEqual([(e.tag, e.findtext("duration")) for e in cell], [("forward", "5")])

    def test_tablature_part_with_stray_rests_is_dropped(self):
        a = score(GOOD, parts=2)
        for m in a.findall("part")[1].findall("measure"):
            for n in m.findall("note"):
                m.remove(n)
            m.append(ET.fromstring("<note><rest/><duration>1</duration><type>eighth</type></note>"))
            m.append(ET.fromstring("<forward><duration>7</duration></forward>"))
        self.assertEqual(self.read(a).parts, 1)

    def test_silent_player_is_kept(self):
        a = score(GOOD, parts=2)
        for m in a.findall("part")[1].findall("measure"):
            for n in m.findall("note"):
                m.remove(n)
            m.append(ET.fromstring('<note><rest measure="yes"/><duration>8</duration></note>'))
        self.assertEqual(self.read(a).parts, 2)

    def test_pickup_is_not_marked(self):
        bars = ["C2"] + GOOD
        _, marked, _, _ = fuse.fuse(self.read(score(bars)), self.read(score(bars)), [self.read(score(bars))], None)
        self.assertEqual(marked, [])

    def test_second_reader_failing_keeps_the_first(self):
        out, marked, _, _ = fuse.fuse(self.read(score(GOOD)), self.read(score(GOOD)), [R.Reading("x", [])], None)
        self.assertEqual((len(out.bars), marked), (4, []))

    def test_empty_reading_with_divisions_zero_is_harmless(self):
        blank = self.read(score([""], div=0, clef=False))      # as Audiveris writes a page it could not read
        other = self.read(score(["C2 D2 E4", "F4 A4"]))         # disagrees, so bar 2 is looked at note by note
        out, marked, _, _ = fuse.fuse(self.read(score(["C2 D2 E4", "F4 G4"])), None, [blank, other], None)
        self.assertEqual((len(out.bars), marked), (2, [1]))

    def test_first_reader_failing_keeps_the_second(self):
        out, _, _, _ = fuse.fuse(None, None, [self.read(score(GOOD))], None)
        self.assertEqual(len(out.bars), 4)

    def test_chord_names_come_along(self):
        a = score(GOOD)
        m = a.findall("part/measure")[1]
        m.insert(1, ET.Element("harmony"))          # before the second note
        out, _, _, _ = fuse.fuse(self.read(score(GOOD)), None, [self.read(a)], None)
        self.assertEqual([e.tag for e in out.bars[1].cells[0]], ["note", "harmony", "note"])


class Joining(unittest.TestCase):
    def test_second_page_continues_numbers_meter_and_divisions(self):
        one = R.Reading("a", [score(GOOD[:2])])
        two = R.Reading("a", [score(GOOD[2:], div=4, time=None)])
        b1, d1, _, t1 = R.combine([one], None)
        b2, d2, _, t2 = R.combine([two], t1)
        out, _, n = R.join([(b1, d1, t1), (b2, d2, t2)])
        cells = out.findall("part/measure")
        self.assertEqual([c.get("number") for c in cells], ["1", "2", "3", "4"])
        self.assertEqual(len(list(out.iter("divisions"))), 1)
        self.assertEqual(len(list(out.iter("clef"))), 1)     # not printed again
        self.assertEqual([b.length[0] for b in R.bars_of(out)], [1, 1, 1, 1])

    def test_missing_part_is_filled_with_rests(self):
        one = R.Reading("a", [score(GOOD[:2], parts=2)])
        two = R.Reading("a", [score(GOOD[2:])])
        out, _, _ = R.join([(one, [], F(1)), (two, [], F(1))])
        self.assertEqual([len(p.findall("measure")) for p in out.findall("part")], [4, 4])
        self.assertTrue(all(b.fits(F(1)) for b in R.bars_of(out)))

    def test_doubtful_bars_are_coloured(self):
        out, flagged, _ = R.join([(R.Reading("a", [score(GOOD)]), [1], F(1))])
        coloured = [c.get("number") for c in out.iter("measure") if c.find("note").get("color")]
        self.assertEqual((flagged, coloured), ([2], ["2"]))


class Checking(unittest.TestCase):
    def test_only_the_refused_bars_are_emptied(self):
        bad = lambda s, _: any(steps(m).startswith(("F", "E")) for m in s.iter("measure"))
        out, emptied = check.openable(score(GOOD), None, bad)
        self.assertEqual(emptied, [1, 3])
        self.assertEqual([steps(m) for m in out.iter("measure")], ["CDE", "", "ABCD", ""])


class Recovering(unittest.TestCase):
    def test_interleaved_voices_fill_the_bar(self):
        s = F(1, 16)
        self.assertEqual(recover.schedule([[s]] * 4, F(1, 4)), [0, s, 2 * s, 3 * s])
        self.assertIsNone(recover.schedule([[s]] * 3, F(1, 4)))          # too short: refused

    def test_held_note_under_moving_ones(self):
        e = F(1, 8)
        self.assertEqual(recover.schedule([[F(1, 2), e], [e], [e], [e]], F(1, 2)), [0, e, 2 * e, 3 * e])


class Images(unittest.TestCase):
    def test_staff_space_and_skew(self):
        im = Image.new("L", (1200, 1600), 225)
        d = ImageDraw.Draw(im)
        for top in range(200, 1400, 250):
            for k in range(5):
                d.rectangle([100, top + k * 14, 1100, top + k * 14 + 1], fill=40)
        page, space = imaging.prepare(im.rotate(1.5, Image.BICUBIC, fillcolor=225))
        self.assertAlmostEqual(space, 14, delta=1)
        self.assertLess(abs(imaging.skew_angle(page)), 0.3)

    def test_page_numbers(self):
        self.assertEqual(page_numbers("1-3, 5", 4), [1, 2, 3])
        self.assertEqual(page_numbers("", 2), [1, 2])
        with self.assertRaises(Problem):
            page_numbers("x", 4)


if __name__ == "__main__":
    unittest.main()
