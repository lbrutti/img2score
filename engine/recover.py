"""Bars whose voices Audiveris could not place in time.

When two voices interleave with no rests printed, Audiveris finds every note but leaves
one voice out of the score it exports. Its own file (.omr) still holds the notes. Here a
bar is built again from them: the columns of notes are put in order, each beginning when
the shortest note sounding ends. The result is used only if it fills the bar exactly and
holds every note the export had; otherwise the bar stays as it was.
"""
import copy
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from fractions import Fraction as F

HEADS = {"NOTEHEAD_BLACK": F(1, 4), "NOTEHEAD_VOID": F(1, 2), "WHOLE_NOTE": F(1), "BREVE": F(2)}
RESTS = {"HALF_REST": F(1, 2), "QUARTER_REST": F(1, 4), "EIGHTH_REST": F(1, 8), "ONE_16TH_REST": F(1, 16),
         "ONE_32ND_REST": F(1, 32), "ONE_64TH_REST": F(1, 64)}
TYPES = {F(2): "breve", F(1): "whole", F(1, 2): "half", F(1, 4): "quarter", F(1, 8): "eighth", F(1, 16): "16th",
         F(1, 32): "32nd", F(1, 64): "64th"}
MIDDLE = {"G_CLEF": 34, "G_CLEF_8VB": 27, "G_CLEF_8VA": 41, "F_CLEF": 22, "F_CLEF_8VB": 15, "F_CLEF_8VA": 29}
ALTERS = {"SHARP": 1, "FLAT": -1, "NATURAL": 0, "DOUBLE_SHARP": 2, "DOUBLE_FLAT": -2}
PLAIN = {"left-barline", "mid-barline", "right-barline", "clefs", "keys", "times", "head-chords", "rest-chords", "voice",
         "flags", "augmentations-dots"}
STEPS = "CDEFGAB"
SHARPS = "FCGDAEB"


class Page:
    """What Audiveris found on a page, bar by bar."""

    def __init__(self, omr):
        self.bars = []                           # per bar: [(measure element, staff ids)] over the parts
        self.ids, self.links = {}, {}
        self.mid = {}                            # (bar, staff id) -> [(x, the note on the middle line)]
        with zipfile.ZipFile(omr) as z:
            names = [n for n in z.namelist() if re.fullmatch(r"sheet#\d+/sheet#\d+\.xml", n)]
            for n in sorted(names):
                self._sheet(ET.fromstring(z.read(n)))

    def _sheet(self, root):
        for e in root.iter():
            if e.get("id") and e.get("grade"):
                self.ids[e.get("id")] = e
        for r in root.iter("relation"):
            kind = r[0].tag
            self.links.setdefault((kind, "of", r.get("source")), []).append(r.get("target"))
            self.links.setdefault((kind, "to", r.get("target")), []).append(r.get("source"))
        for system in root.iter("system"):
            parts = [([s.get("id") for s in p.findall("staff")], p.findall("measure")) for p in system.findall("part")]
            clef = {}
            for k in range(min((len(m) for _, m in parts), default=0)):
                at = len(self.bars)
                self.bars.append([(m[k], staves) for staves, m in parts])
                for staves, m in parts:
                    for s in staves:
                        self.mid[at, s] = [(-1, clef[s])] if s in clef else []
                    for c in (m[k].findtext("clefs") or "").split():
                        e = self.ids.get(c)
                        if e is None:
                            continue
                        mid = MIDDLE.get(e.get("shape"))
                        if e.get("shape") == "C_CLEF":
                            mid = 28 + round(float(e.get("pitch") or 0))
                        s = e.get("staff")
                        clef[s] = mid
                        self.mid.setdefault((at, s), []).append((centre(e), mid))

    def linked(self, kind, way, i):
        return [self.ids[x] for x in self.links.get((kind, way, i), []) if x in self.ids]

    def value(self, chord):
        """How long a chord lasts as written, or None."""
        i = chord.get("id")
        inside = self.linked("containment", "of", i)
        if chord.tag == "rest-chord":
            shape = {e.get("shape") for e in inside}
            v = RESTS.get(shape.pop()) if len(shape) == 1 else None
        else:
            shapes = {HEADS.get(e.get("shape")) for e in inside if e.tag == "head"}
            v = shapes.pop() if len(shapes) == 1 else None
            if v == F(1, 4):
                for stem in self.linked("chord-stem", "of", i):
                    v /= 2 ** len(self.linked("beam-stem", "to", stem.get("id")))
                    for flag in self.linked("flag-stem", "to", stem.get("id")):
                        n = re.search(r"FLAG_(\d)", flag.get("shape") or "")
                        if not n:
                            return None
                        v /= 2 ** int(n[1])
        if v is None:
            return None
        dots = max((len(self.linked("augmentation", "to", e.get("id"))) for e in inside), default=0)
        return None if dots > 1 else (v, dots, v * (2 - F(1, 2 ** dots)))


def centre(e):
    b = e.find("bounds")
    return float(b.get("x")) + float(b.get("w")) / 2


def schedule(columns, nominal):
    """When each column begins, if the columns fill the bar exactly. ``columns``: lists of lengths."""
    t, sounding, starts = F(0), [], []
    for i, col in enumerate(columns):
        if i:
            later = [e for e in sounding if e > t]
            if not later:
                return None
            t = min(later)
        starts.append(t)
        sounding += [t + d for d in col]
    return starts if sounding and max(sounding) == nominal else None


def lost(page, k, bar, kept):
    """Audiveris found more notes in this bar than it exported."""
    found = page.bars[k]
    n = sum(h.tag == "head" for i in kept for c in (found[i][0].findtext("head-chords") or "").split()
            for h in page.linked("containment", "of", c))
    return n > sum(e.find("pitch") is not None for cell in bar.cells for e in cell.findall("note"))


def evenly(columns, nominal):
    """One note length for all, when a beam was missed: single notes and rests, evenly spaced, that fill the bar
    as equal values, at least two of which were read so."""
    n = len(columns)
    if n < 4 or any(len(col) > 1 for col in columns):
        return None
    each = nominal / n
    xs = [col[0][0] for col in columns]
    gaps = [b - a for a, b in zip(xs, xs[1:])]
    mean = sum(gaps) / len(gaps)
    read = [col[0][3][2] for col in columns]
    if each not in TYPES or max(abs(g - mean) for g in gaps) > 0.12 * mean or min(read) < each or read.count(each) < 2:
        return None
    if any(not col[0][4] and col[0][3][2] != each for col in columns):       # a rest is read by its own shape
        return None
    return [[(x, p, staff, (each, 0, each), heads, i)] for ((x, p, staff, _, heads, i),) in columns]


def rebuild(page, k, bar, nominal, kept=()):
    """New cells for bar ``k`` of a page, or None when it cannot be told for certain."""
    found = page.bars[k]
    if kept:
        found = [found[i] for i in kept]
    if len(found) != len(bar.cells) or not nominal:
        return None
    chords = []                                  # (x, part, staff, length, note heads, id)
    for p, (measure, staves) in enumerate(found):
        if any(c.tag not in PLAIN for c in measure):
            return None
        names = " ".join(measure.findtext(t) or "" for t in ("head-chords", "rest-chords")).split()
        for c in names:
            e = page.ids.get(c)
            v = page.value(e) if e is not None else None
            if v is None or e.get("staff") not in staves:
                return None
            heads = [h for h in page.linked("containment", "of", c) if h.tag == "head"]
            x = sum(map(centre, heads)) / len(heads) if heads else centre(e)
            chords.append((x, p, e.get("staff"), v, heads, c))
    if not chords:
        return None
    chords.sort(key=lambda c: c[0])
    wide = [float(h.find("bounds").get("w")) for c in chords for h in c[4]]
    near = 0.8 * (sum(wide) / len(wide)) if wide else 12
    columns = []
    for c in chords:
        if columns and c[0] - columns[-1][0][0] < near:
            columns[-1].append(c)
        else:
            columns.append([c])
    starts = schedule([[c[3][2] for c in col] for col in columns], nominal)
    if starts is None:
        columns = evenly(columns, nominal)
        if columns is None:
            return None
        starts = [nominal * i / len(columns) for i in range(len(columns))]
    placed = [(t, c) for t, col in zip(starts, columns) for c in col]
    placed = [(t, _own_staff(page, t, c, placed, found[c[1]][1])) for t, c in placed]
    placed = [(t, _until_struck_again(t, c, placed)) for t, c in placed]
    cells = []
    for p, (cell, (_, staves)) in enumerate(zip(bar.cells, found)):
        new = _cell(page, k, cell, staves, bar.divs[p], bar.key[p] or 0, nominal, [(t, c) for t, c in placed if c[1] == p])
        if new is None:
            return None
        cells.append(new)
    return cells


def _until_struck_again(t, chord, placed):
    """The true length of a note whose flag or dot was missed, told by the same note coming again: it cannot
    still sound then, nor leave a hole of half its length with no rest printed."""
    x, part, staff, (value, dots, length), heads, i = chord
    lines = {round(float(h.get("pitch"))) for h in heads}
    again = [u for u, c in placed if u > t and c[2] == staff
             and lines & {round(float(h.get("pitch"))) for h in c[4]}]
    if not again:
        return chord
    gap = min(again) - t
    hole = dots == 0 and gap == length * F(3, 2) and not any(u == t + length and c[2] == staff for u, c in placed)
    if gap < length or hole:
        for v in TYPES:
            for d in (0, 1):
                if v * (2 - F(1, 2 ** d)) == gap:
                    return x, part, staff, (v, d, gap), heads, i
    return chord


def _own_staff(page, t, chord, placed, staves):
    """A rest between two staves may be filed under the wrong one: it belongs where a note follows it."""
    x, part, staff, value, heads, _ = chord
    if heads or len(staves) != 2:
        return chord
    sign = page.linked("containment", "of", chord[5])
    if not sign or abs(float(sign[0].get("pitch") or 0)) < 7:
        return chord
    follows = {c[2] for u, c in placed if c[1] == part and c[4] and u == t + value[2]}
    other = staves[1 - staves.index(staff)]
    return (x, part, other, value, heads, chord[5]) if follows == {other} else chord


def _cell(page, k, cell, staves, div, fifths, nominal, placed):
    old = [n for n in cell.findall("note") if n.find("pitch") is not None]
    if any(n.find("grace") is not None for n in old):
        return None
    old.sort(key=lambda n: float(n.get("default-x") or 0))
    signed = {s: 1 for s in SHARPS[:fifths]} if fifths > 0 else {s: -1 for s in SHARPS[fifths:]} if fifths < 0 else {}
    local, voices = {}, {}
    for t, (x, _, staff, (value, dots, length), heads, _) in placed:
        notes, printed = [], {}
        mids = [m for cx, m in page.mid.get((k, staff), []) if cx < x]
        if heads and (not mids or mids[-1] is None):
            return None
        for h in heads:
            line = mids[-1] - round(float(h.get("pitch")))
            step, octave = STEPS[line % 7], line // 7
            for a in page.linked("alter-head", "to", h.get("id")):
                if a.get("shape") not in ALTERS:
                    return None
                local[staff, line] = ALTERS[a.get("shape")]
                printed[step, octave] = a.get("shape").lower().replace("_", "-").replace("double-flat", "flat-flat")
            notes.append((step, local.get((staff, line), signed.get(step, 0)), octave))
        if (length * 4 * div).denominator != 1 or (t * 4 * div).denominator != 1:
            return None
        s = staves.index(staff)
        lanes = voices.setdefault(s, [])
        lane = next((v for v in lanes if v[-1][0] + v[-1][1] <= t), None)
        if lane is None:
            lane = []
            lanes.append(lane)
        lane.append((t, length, value, dots, notes, printed))
    if any(len(v) > 4 for v in voices.values()):
        return None

    # chord names and directions stay before the note they stood before
    above, waiting = {}, []
    for e in cell:
        if e.tag in ("direction", "harmony"):
            waiting.append(e)
        elif e.tag == "note" and waiting and any(e is o for o in old):
            above[id(e)], waiting = waiting, []
    out = [copy.deepcopy(e) for e in cell if e.tag in ("print", "attributes")
           or (e.tag == "barline" and e.get("location") == "left")]
    out += [copy.deepcopy(e) for e in waiting]
    used, at = Counter(), F(0)

    def move(to):
        nonlocal at
        if to != at:
            e = ET.Element("forward" if to > at else "backup")
            ET.SubElement(e, "duration").text = str(int(abs(to - at) * 4 * div))
            out.append(e)
            at = to

    for s in sorted(voices):
        for v, lane in enumerate(voices[s]):
            beams = _beams(lane, nominal)
            for t, length, value, dots, notes, printed in lane:
                move(t)
                for i, pitch in enumerate(notes or [None]):
                    e = ET.Element("note")
                    if i:
                        ET.SubElement(e, "chord")
                    if pitch is None:
                        ET.SubElement(e, "rest")
                    else:
                        used[pitch] += 1
                        n = ET.SubElement(e, "pitch")
                        ET.SubElement(n, "step").text = pitch[0]
                        if pitch[1]:
                            ET.SubElement(n, "alter").text = str(pitch[1])
                        ET.SubElement(n, "octave").text = str(pitch[2])
                    ET.SubElement(e, "duration").text = str(int(length * 4 * div))
                    twin = next((o for o in old if pitch is not None and _pitch(o) == pitch), None)
                    if twin is not None:         # its ties, slurs and articulations come along
                        old.remove(twin)
                        out.extend(copy.deepcopy(d) for d in above.pop(id(twin), []))
                        e.extend(copy.deepcopy(twin.findall("tie")))
                    ET.SubElement(e, "voice").text = str(4 * s + v + 1)
                    ET.SubElement(e, "type").text = TYPES[value]
                    for _ in range(dots):
                        ET.SubElement(e, "dot")
                    if pitch is not None and (pitch[0], pitch[2]) in printed:
                        ET.SubElement(e, "accidental").text = printed[pitch[0], pitch[2]]
                    if len(staves) > 1:
                        ET.SubElement(e, "staff").text = str(s + 1)
                    for level, kind in enumerate(beams.get(t, []) if i == 0 else [], 1):
                        ET.SubElement(e, "beam", number=str(level)).text = kind
                    if twin is not None:
                        e.extend(copy.deepcopy(twin.findall("notations") + twin.findall("lyric")))
                    out.append(e)
                at = t + length
    if old:                                      # a note of the export is not among those found here
        return None
    move(nominal)
    out += [copy.deepcopy(e) for e in cell if e.tag == "barline" and e.get("location") != "left"]
    new = ET.Element("measure", cell.attrib)
    new.extend(out)
    return new


def _beams(lane, nominal):
    """Beams for a voice: by the beat, and four eighths together in half a 4/4 bar. {start: [kind per level]}"""
    level = {F(1, 8): 1, F(1, 16): 2, F(1, 32): 3, F(1, 64): 4}
    groups = []
    for t, length, value, _, notes, _ in lane:
        n = level.get(value, 0) if notes else 0
        half = nominal == 1 and n == 1 and all(x[2] == F(1, 8) and x[4] for x in lane if x[0] // F(1, 2) == t // F(1, 2))
        beat = (half, t // (F(1, 2) if half else F(1, 4)))
        if n and groups and groups[-1][0] == beat and groups[-1][1][-1][1] == t:
            groups[-1][1].append((t, t + length, n))
        elif n:
            groups.append((beat, [(t, t + length, n)]))
        else:
            groups.append((None, [(t, t + length, 0)]))
    out = {}
    for _, g in groups:
        if len(g) < 2:
            continue
        for i, (t, _, n) in enumerate(g):
            kinds = []
            for k in range(1, n + 1):
                left, right = i > 0 and g[i - 1][2] >= k, i + 1 < len(g) and g[i + 1][2] >= k
                kinds.append("continue" if left and right else "begin" if right else "end" if left
                             else "backward hook" if i else "forward hook")
            out[t] = kinds
    return out


def _pitch(note):
    p = note.find("pitch")
    return p.findtext("step"), int(float(p.findtext("alter") or 0)), int(p.findtext("octave"))


def mend(reading, bad, nominal):
    """Rebuild what can be rebuilt of a reading's unsound bars."""
    page = reading.page
    if page is None or len(page.bars) != len(reading.bars):
        return 0
    n = 0
    for k in sorted(bad):
        bar = reading.bars[k]
        try:
            cells = rebuild(page, k, bar, nominal[k], reading.kept[k])
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
            print(f"bar {k + 1} of {reading.name} left as read: {type(e).__name__}: {e}")
            continue                             # unfamiliar data: the bar stays as read, and marked
        if cells is not None:
            for cell, new in zip(bar.cells, cells):
                cell[:] = list(new)              # in place: the score holds these same elements
            bar.refresh()
            bar.lost = lost(page, k, bar, reading.kept[k])
            n += 1
    return n
