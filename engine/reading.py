"""Readings of a page: comparing them bar by bar, choosing between them and joining pages.

Several readings of one page rarely make the same mistake. The reading the others agree
with most is the base; a bar of it that the others outvote, or whose rhythm does not add
up, is replaced by the version with the most support. What stays in doubt is reported.
"""
import copy
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from fractions import Fraction as F

import recover

DOUBT = "#E0561B"
MUSIC = {"note", "backup", "forward", "direction", "harmony", "figured-bass"}


def load(path):
    """The score in a .mxl file."""
    with zipfile.ZipFile(path) as z:
        box = ET.fromstring(z.read("META-INF/container.xml"))
        name = next(e.get("full-path") for e in box.iter() if e.tag.endswith("rootfile"))
        return ET.fromstring(z.read(name))


def _repeats_oddly(notes):
    """A note begins again before it has ended, or after a hole that only a missed dot explains:
    half its length, with no rest and nothing else beginning on the staff."""
    begins = {(staff, on) for on, _, _, _, staff in notes}
    last = {}
    for on, what, d, kind, staff in sorted((n for n in notes if n[1] != "rest"), key=lambda n: n[0]):
        before = last.get((staff, what))
        if before is not None and before[0] < on:
            start, length, plain = before
            if on < start + length:
                return True
            if plain and on == start + length * F(3, 2) and (staff, start + length) not in begins:
                return True
        last[staff, what] = (on, d, recover.TYPES.get(d) == kind)
    return False


class Bar:
    """One measure over all parts: the elements, and what they say musically."""

    def __init__(self, cells, divs, time, key):
        self.cells, self.divs, self.time, self.key = cells, divs, time, key
        self.lost = False                        # notes were found that are not here
        self.refresh()

    def refresh(self):
        self.notes = [self._notes(c, d) for c, d in zip(self.cells, self.divs)]
        self.length = [n[1] for n in self.notes]
        self.tune = Counter((on, what, d) for n in self.notes for (on, what, d, _, _), c in n[0].items()
                            if what != "rest" for _ in range(c))
        self.clash = any(_repeats_oddly(n[0]) for n in self.notes)
        self.sign = tuple(frozenset(n[0].items()) for n in self.notes)
        self.bag = Counter((i, *k) for i, n in enumerate(self.notes) for k, v in n[0].items() for _ in range(v))

    @staticmethod
    def _notes(cell, div):
        bag, t, last, end = Counter(), F(0), F(0), F(0)
        for e in cell:
            if e.tag in ("backup", "forward"):
                d = F(int(e.findtext("duration")), 4 * div)
                t += d if e.tag == "forward" else -d
            elif e.tag == "note":
                if e.find("grace") is not None:
                    continue
                d = F(int(e.findtext("duration") or 0), 4 * div)
                if e.get("print-object") == "no":            # copista fills with these what it could not read
                    t += d
                    continue
                chord = e.find("chord") is not None
                on = last if chord else t
                p = e.find("pitch")
                if p is not None:
                    what = (p.findtext("step"), int(float(p.findtext("alter") or 0)), int(p.findtext("octave")))
                else:
                    what = "rest"
                bag[(on, what, d, e.findtext("type"), int(e.findtext("staff") or 1))] += 1
                end = max(end, on + d)
                if not chord:
                    last, t = t, t + d
        return bag, end

    def fits(self, nominal):
        """Every part lasts exactly as long as the time signature says."""
        return not self.clash and not self.lost and (nominal is None or all(x == nominal for x in self.length))


def bars_of(score):
    """The score's measures, across its parts."""
    parts = score.findall("part")
    state = [{"div": 1, "time": None, "key": None} for _ in parts]
    bars = []
    for cells in zip(*(p.findall("measure") for p in parts)):
        for st, cell in zip(state, cells):
            for a in cell.findall("attributes"):
                if a.findtext("divisions"):
                    st["div"] = int(a.findtext("divisions"))
                t = a.find("time")
                if t is not None and t.findtext("beats"):
                    try:
                        st["time"] = F(sum(int(x) for x in t.findtext("beats").split("+")), int(t.findtext("beat-type")))
                    except ValueError:
                        pass
                k = a.find("key")
                if k is not None and k.findtext("fifths"):
                    st["key"] = int(k.findtext("fifths"))
        bars.append(Bar(cells, [s["div"] for s in state], state[0]["time"] if state else None,
                        tuple(s["key"] for s in state)))
    return bars


def _bare(part):
    """Most bars have nothing in them, or stray rests that leave part of the bar unaccounted for. (A player
    who is silent has whole-bar rests.)"""
    bars, empty = part.findall("measure"), 0
    for m in bars:
        seen = [n for n in m.findall("note") if n.get("print-object") != "no"]
        holes = len(seen) < len(m.findall("note")) or m.find("forward") is not None
        empty += not seen or (holes and not any(n.find("pitch") is not None for n in seen))
    return empty * 2 > len(bars)


class Reading:
    def __init__(self, name, scores, omr=None):
        """``omr``: Audiveris's own file for the page, from which lost voices can be recovered."""
        self.name, self.scores, self.page = name, scores, None
        for s in scores:                         # Audiveris writes divisions 0 when it finds no notes on a page
            for a in s.iter("attributes"):
                for d in a.findall("divisions"):
                    if not (d.text or "").strip().isdigit() or int(d.text) <= 0:
                        a.remove(d)
        # tablature comes as a part with nothing, or next to nothing, in it
        self.kept = [[i for i, p in enumerate(s.findall("part")) if not _bare(p)] for s in scores]
        for s, kept in zip(scores, self.kept):
            infos = s.findall("part-list/score-part")
            for i, p in enumerate(s.findall("part")):
                if kept and i not in kept:
                    s.remove(p)
                    if i < len(infos):
                        s.find("part-list").remove(infos[i])
        if omr is not None:
            try:
                self.page = recover.Page(omr)
            except (OSError, KeyError, ValueError, AttributeError, zipfile.BadZipFile, ET.ParseError):
                pass                             # no recovery for this reading
        self.parts = max((len(s.findall("part")) for s in scores), default=0)
        self.bars = [b for s in scores for b in bars_of(s)]
        self.kept = [k for s, k in zip(scores, self.kept) for _ in bars_of(s)]
        if self.page is not None and len(self.page.bars) == len(self.bars):
            for k, bar in enumerate(self.bars):
                if len(self.page.bars[k]) > max(self.kept[k], default=0):
                    bar.lost = recover.lost(self.page, k, bar, self.kept[k])
        # without its clefs a page is read at the wrong pitch throughout, and usually all else is wrong too
        heads = [p.find("measure/attributes/clef") is not None for s in scores for p in s.findall("part")]
        self.sound = bool(heads) and sum(heads) * 2 >= len(heads)


def likeness(a, b, tune=False):
    """Share of notes and rests two bars have in common, 0 to 1. ``tune``: of notes, whatever their staff, and
    half of it for the pitches alone, so that a bar is known again by a reader that got its rhythm wrong."""
    if tune:
        n = sum(a.tune.values()) + sum(b.tune.values())
        if not n:
            return 1.0
        p, q = (Counter(what for _, what, _ in x.tune.elements()) for x in (a, b))
        return (sum((a.tune & b.tune).values()) + sum((p & q).values())) / n
    n = sum(a.bag.values()) + sum(b.bag.values())
    return 2 * sum((a.bag & b.bag).values()) / n if n else 1.0


def align(a, b, tune=False):
    """Pairs (i, j) of bars of two readings that are the same bar of the page."""
    n, m, gap = len(a), len(b), 0.15
    sim = [[likeness(x, y, tune) for y in b] for x in a]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        best[i][0] = -gap * i
    for j in range(1, m + 1):
        best[0][j] = -gap * j
    for i in range(n):
        for j in range(m):
            best[i + 1][j + 1] = max(best[i][j] + sim[i][j], best[i][j + 1] - gap, best[i + 1][j] - gap)
    pairs, i, j = [], n, m
    while i and j:
        if best[i][j] == best[i - 1][j - 1] + sim[i - 1][j - 1]:
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif best[i][j] == best[i - 1][j] - gap:
            i -= 1
        else:
            j -= 1
    return pairs[::-1], sum(sim[i][j] for i, j in pairs)


def nominal_lengths(readings, carried):
    """For each reading, the length each of its bars should have. A page that prints no time
    signature goes on in the one before it."""
    votes = Counter(r.bars[0].time for r in readings if r.bars and r.bars[0].time)
    opening = votes.most_common(1)[0][0] if votes else carried
    if opening is None:                          # none printed at all: what most bars last
        seen = Counter(x for r in readings for b in r.bars for x in b.length if x)
        opening = seen.most_common(1)[0][0] if seen else None
    return [[b.time or opening for b in r.bars] for r in readings]


def _divided(a, b):
    """A repeat or a double bar stands between two bars."""
    return any(e.find("repeat") is not None or e.findtext("bar-style") in ("light-light", "light-heavy", "heavy-light")
               for cell, side in ((a.cells[0], "right"), (b.cells[0], "left"))
               for e in cell.findall("barline") if e.get("location", "right") == side)


def misfits(bars, nominal):
    """Bars whose rhythm does not add up. A pickup bar, and a bar split by a repeat, are sound."""
    bad = {i for i, (b, n) in enumerate(zip(bars, nominal)) if not b.fits(n)}
    for i in sorted(bad):
        b, n = bars[i], nominal[i]
        if i + 1 in bad and _divided(b, bars[i + 1]) and all(0 < x and x + y == n for x, y in zip(b.length, bars[i + 1].length)):
            bad -= {i, i + 1}
    if 0 in bad and bars[0].length and nominal[0] and len(set(bars[0].length)) == 1 and 0 < bars[0].length[0] < nominal[0]:
        bad.discard(0)
    return bad


def mend(readings, carried):
    for r, nominal in zip(readings, nominal_lengths(readings, carried)):
        recover.mend(r, misfits(r.bars, nominal), nominal)


def settled(readings, carried):
    """The readings agree on every bar and every bar adds up: no more readings are needed."""
    mend(readings, carried)
    if len(readings) < 2 or not all(r.sound for r in readings):
        return False
    nom = nominal_lengths(readings, carried)
    first = [b.sign for b in readings[0].bars]
    return bool(first) and all([b.sign for b in r.bars] == first for r in readings[1:]) \
        and not misfits(readings[0].bars, nom[0])


def transplant(base, donor, kinds=frozenset(MUSIC)):
    """Give the bar ``base`` the notes of ``donor``; its own clefs, barlines and layout stay."""
    for cell, new, d0, d1 in zip(base.cells, donor.cells, base.divs, donor.divs):
        keep_head = [e for e in cell if e.tag in ("print", "attributes")]
        bars = [e for e in cell if e.tag == "barline"]
        left = [e for e in bars if e.get("location") == "left"]
        right = [e for e in bars if e.get("location") != "left"]
        music = [e for e in cell if e.tag in MUSIC - set(kinds)]
        for e in new:
            if e.tag in kinds:
                e = copy.deepcopy(e)
                for d in e.iter("duration"):
                    d.text = str(F(int(d.text) * d0, d1))
                music.append(e)
        cell[:] = keep_head + left + music + right


def can_replace(base, donor):
    if len(base.cells) != len(donor.cells):
        return False
    for cell, new, d0, d1 in zip(base.cells, donor.cells, base.divs, donor.divs):
        if any(int(d.text) * d0 % d1 for e in new if e.tag in MUSIC for d in e.iter("duration")):
            return False
        if len(cell.findall("attributes")) > 1 or len(new.findall("attributes")) > 1:
            return False                         # a clef change inside the bar: leave it whole
    return True


def needless_accidental(bar, previous):
    """An accidental that changes nothing, with nothing in the bar before to be a reminder of: an earlier one
    in this bar was probably missed."""
    signs = {"sharp": 1, "flat": -1, "natural": 0}
    for p, cell in enumerate(bar.cells):
        fifths = bar.key[p] or 0
        key = {s: 1 for s in "FCGDAEB"[:fifths]} if fifths > 0 else {s: -1 for s in "FCGDAEB"[fifths:]} if fifths else {}
        before = {n.findtext("pitch/step") for c in (previous.cells[p:p + 1] if previous else []) for n in c.iter("note")
                  if n.find("pitch") is not None
                  and int(float(n.findtext("pitch/alter") or 0)) != key.get(n.findtext("pitch/step"), 0)}
        seen = {}
        for n in cell.findall("note"):
            mark = n.find("accidental")
            if mark is None or n.find("pitch") is None:
                continue
            step, line = n.findtext("pitch/step"), (n.findtext("staff"), n.findtext("pitch/step"), n.findtext("pitch/octave"))
            now = signs.get(mark.text)
            if now is not None and line not in seen and now == key.get(step, 0) and step not in before \
                    and mark.get("parentheses") != "yes" and mark.get("cautionary") != "yes" \
                    and not any(s == step for _, s, _ in seen):
                return True
            seen[line] = now
    return False


def combine(readings, carried):
    """The best reading of a page: (reading, doubtful bar indexes, number of bars replaced, last time)."""
    readings = [r for r in readings if r.bars]
    readings = [r for r in readings if r.sound] or readings
    if not readings:
        return None, [], 0, carried
    mend(readings, carried)
    nom = nominal_lengths(readings, carried)
    bad = [misfits(r.bars, n) for r, n in zip(readings, nom)]
    links = {}
    keys = Counter(r.bars[0].key for r in readings)
    support = []
    for i, r in enumerate(readings):
        total = 0.0
        for j, q in enumerate(readings):
            if i == j:
                continue
            pairs, like = align(r.bars, q.bars) if r.parts == q.parts else ([], 0.0)
            links[i, j] = dict(pairs)
            total += 2 * like / (len(r.bars) + len(q.bars))
        others = max(1, len(readings) - 1)
        support.append(total / others + 0.5 * (1 - len(bad[i]) / len(r.bars))
                       + 0.25 * keys[r.bars[0].key] / len(readings))
    b = max(range(len(readings)), key=lambda i: support[i])
    base, doubtful, changed = readings[b], [], 0
    unsure = False
    for k, bar in enumerate(base.bars):
        if any(p.get("new-system") == "yes" or p.get("new-page") == "yes" for p in bar.cells[0].findall("print")):
            unsure = False
        versions = {bar.sign: [1, k not in bad[b], bar, True]}
        voters = 1
        for j, q in enumerate(readings):
            m = links.get((b, j), {}).get(k)
            if j == b or m is None:
                continue
            voters += 1
            v = versions.setdefault(q.bars[m].sign, [0, m not in bad[j], q.bars[m], False])
            v[0] += 1
        best = max(versions.values(), key=lambda v: (v[1], v[0], v[3]))
        if not best[3] and can_replace(bar, best[2]):
            transplant(bar, best[2])
            bar.refresh()
            changed += 1
        elif not best[3]:
            best = versions[bar.sign]
        # sound: the rhythm adds up, a second reading says the same, and no other sound version has as many
        rival = max((v[0] for v in versions.values() if v[1] and v is not best), default=0)
        if not best[1] or (voters > 1 and (best[0] < 2 or rival >= best[0])):
            doubtful.append(k)
            # Music past the end of a bar is often a clef read as a note. What follows on the line would then be
            # in the wrong clef, in every reading alike.
            if nom[b][k] and not best[1] and max(bar.length, default=0) > nom[b][k]:
                unsure = True
        elif unsure or (k and needless_accidental(bar, base.bars[k - 1])):
            doubtful.append(k)
    return base, doubtful, changed, nom[b][-1]


# ---- joining pages ---------------------------------------------------------------------------

def _shape(part):
    cell = part.find("measure")
    staves = int((cell.findtext("attributes/staves") if cell is not None else None) or 1)
    clef = cell.findtext("attributes/clef/sign") if cell is not None else None
    return staves, clef


def _place(parts, shapes):
    """For a page with fewer parts than the score: which of the score's parts each one is, in order."""
    n, m = len(parts), len(shapes)
    if n == m:
        return list(range(n))
    mine = [_shape(p) for p in parts]
    best = {(0, j): (0, ()) for j in range(m + 1)}
    for i in range(1, n + 1):
        for j in range(i, m + 1):
            s = 3 * (mine[i - 1][0] == shapes[j - 1][0]) + (mine[i - 1][1] == shapes[j - 1][1])
            options = [(best[i - 1, j - 1][0] + s, best[i - 1, j - 1][1] + (j - 1,))]
            if (i, j - 1) in best:
                options.append(best[i, j - 1])
            best[i, j] = max(options, key=lambda o: o[0])
    return list(best[n, m][1])


def _silent(length, div, number):
    cell = ET.Element("measure", number=str(number))
    note = ET.SubElement(cell, "note")
    ET.SubElement(note, "rest", measure="yes")
    ET.SubElement(note, "duration").text = str(int((length or F(1)) * 4 * div))
    ET.SubElement(note, "voice").text = "1"
    return cell


def _rescale(cell, div, common):
    for d in cell.iter("duration"):
        d.text = str(int(d.text) * common // div)


def _tidy_attributes(cell, state, common, first):
    """Keep only the clefs, keys and times that change something; the score has one division."""
    for a in cell.findall("attributes"):
        for e in list(a):
            if e.tag == "divisions":
                a.remove(e)
            elif e.tag in ("key", "time", "clef", "staves"):
                mark = (e.tag, e.get("number"))
                text = ET.tostring(e, encoding="unicode").split(">", 1)[1].split()
                if state.get(mark) == text:
                    a.remove(e)
                state[mark] = text
        if first:
            d = ET.Element("divisions")
            d.text = str(common)
            a.insert(0, d)
            first = False
        if len(a) == 0:
            cell.remove(a)
    if first:
        a = ET.Element("attributes")
        ET.SubElement(a, "divisions").text = str(common)
        cell.insert(0, a)


def _show_gaps(cell, div):
    """Put rests in the gaps that are a part of a triplet or the like (a note was missed there). MuseScore
    calls a score with such a gap corrupt and does not open it, and so it does with some of the unprinted
    rests without a note value that copista pads bars with: those become gaps first."""
    for n in cell.findall("note"):
        if n.get("print-object") == "no" and n.find("rest") is not None and n.find("type") is None:
            n.tag = "forward"
            n.attrib.clear()
            for e in list(n):
                if e.tag not in ("duration", "voice", "staff"):
                    n.remove(e)
    for gap in cell.findall("forward"):
        left = F(int(gap.findtext("duration")), 4 * div)
        odd = left.denominator
        while odd % 2 == 0:
            odd //= 2
        if odd == 1:
            continue
        normal = 1
        while normal * 2 < odd:
            normal *= 2
        at = list(cell).index(gap)
        cell.remove(gap)
        for value in (F(2) ** -i for i in range(8)):
            real = value * normal / odd          # what this note value lasts inside the tuplet
            while real <= left and (real * 4 * div).denominator == 1:
                rest = ET.Element("note")
                ET.SubElement(rest, "rest")
                ET.SubElement(rest, "duration").text = str(int(real * 4 * div))
                ET.SubElement(rest, "voice").text = gap.findtext("voice") or "1"
                ET.SubElement(rest, "type").text = recover.TYPES[value]
                m = ET.SubElement(rest, "time-modification")
                ET.SubElement(m, "actual-notes").text = str(odd)
                ET.SubElement(m, "normal-notes").text = str(normal)
                if gap.find("staff") is not None:
                    rest.append(copy.deepcopy(gap.find("staff")))
                cell.insert(at, rest)
                at += 1
                left -= real


def _untangle(cell):
    """Move a note that begins while another of its own voice still sounds to a voice of its staff that is
    free then. MuseScore calls a score with such an overlap corrupt and does not open it."""
    taken, t, voice = {}, 0, None                # voice -> [(staff, start, end), ...]
    for e in cell:
        d = int(e.findtext("duration") or 0)
        if e.tag in ("backup", "forward"):
            t += d if e.tag == "forward" else -d
        if e.tag != "note" or e.find("grace") is not None:
            continue
        mark, staff = e.find("voice"), e.findtext("staff") or "1"
        if e.find("chord") is not None:
            if voice is not None and mark is not None:
                mark.text = voice
            continue
        voice = e.findtext("voice")
        if mark is not None and d:
            free = [v for v, spans in taken.items() if all(s == staff and (b <= t or a >= t + d) for s, a, b in spans)]
            if voice in taken and voice not in free:
                new = str(max([int(v) for v in taken if v.isdigit()], default=0) + 1)
                voice = mark.text = free[0] if free else new
            taken.setdefault(voice, []).append((staff, t, t + d))
        t += d


def _check_tuplets(cell, div):
    """Put right the tuplet brackets of a bar unless they enclose its tuplets exactly. MuseScore believes wrong
    ones, guesses wrongly at some tuplets without any, and then calls the score corrupt."""
    total, inside, sound, runs = {}, {}, True, {}
    for n in cell.findall("note"):
        if n.find("grace") is not None or n.find("chord") is not None:
            continue
        voice = n.findtext("voice")
        kinds = [t.get("type") for t in n.iter("tuplet")]
        if "start" in kinds:
            sound &= not inside.get(voice)
            inside[voice], total[voice] = True, F(0)
        sound &= bool(inside.get(voice)) == (n.find("time-modification") is not None)
        runs.setdefault(voice, []).append(n)
        total[voice] = total.get(voice, F(0)) + F(int(n.findtext("duration") or 0), 4 * div)
        if "stop" in kinds:
            size = total[voice].denominator
            sound &= bool(inside.get(voice)) and size & (size - 1) == 0
            inside[voice] = False
    if sound and not any(inside.values()):
        return
    for holder in cell.iter("notations"):
        for t in holder.findall("tuplet"):
            holder.remove(t)
    values = {name: value for value, name in recover.TYPES.items()}
    for notes in runs.values():
        group, ratio = [], None
        for n in notes:
            m = n.find("time-modification")
            now = (m.findtext("actual-notes"), m.findtext("normal-notes")) if m is not None else None
            if now != ratio:
                group, ratio = [], now
            if now is None or n.findtext("type") not in values or not now[1]:
                continue
            group.append(n)
            length = sum(F(int(x.findtext("duration") or 0), 4 * div) for x in group)
            least = int(now[1]) * min(values[x.findtext("type")] for x in group)
            if length >= least and length.denominator & (length.denominator - 1) == 0:
                for x, kind in ((group[0], "start"), (group[-1], "stop")):
                    holder = x.find("notations")
                    if holder is None:
                        holder = ET.Element("notations")
                        late = [k for k, e in enumerate(x) if e.tag in ("lyric", "play", "listen")]
                        x.insert(late[0] if late else len(x), holder)
                    ET.SubElement(holder, "tuplet", type=kind)
                group = []


def _pair_slurs(part):
    """Drop slur ends that have lost their other end (a replaced bar can leave them behind)."""
    open_ = {}
    loose = []
    for note in part.iter("note"):
        for holder in note.findall("notations"):
            for s in list(holder.findall("slur")):
                n, kind = s.get("number", "1"), s.get("type")
                if kind == "start":
                    if n in open_:
                        loose.append(open_[n])
                    open_[n] = (holder, s)
                elif kind == "stop":
                    if n in open_:
                        del open_[n]
                    else:
                        loose.append((holder, s))
    for holder, s in loose + list(open_.values()):
        holder.remove(s)


def _name_parts(score):
    """Audiveris calls a part it finds no name for "Voice", sung or not. Without lyrics it becomes a
    nameless part with a piano sound."""
    for info, part in zip(score.findall("part-list/score-part"), score.findall("part")):
        if info.findtext("part-name") == "Voice" and part.find(".//lyric") is None:
            info.find("part-name").text = "Piano"
            info.find("part-name").set("print-object", "no")
            for e in info.findall("part-abbreviation"):
                info.remove(e)
            for e in info.iter("instrument-name"):
                e.text = "Piano"
            for e in info.iter("midi-program"):
                e.text = "1"


def _lcm(a, b):
    return F(a, 1) * b / _gcd(a, b)


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


def join(pages, marks=True):
    """One score from the pages' readings. ``pages``: [(reading, doubtful bars, time), ...].
    Returns (score, numbers of the doubtful bars, number of bars)."""
    scores = [(s, r, p) for p, (r, _, _) in enumerate(pages) for s in r.scores]
    master = max((s for s, _, _ in scores), key=lambda s: len(s.findall("part")))
    shapes = [_shape(p) for p in master.findall("part")]
    out = copy.deepcopy(scores[0][0])
    for p in out.findall("part"):
        out.remove(p)
    old = out.find("part-list")
    at = list(out).index(old)
    out.remove(old)
    out.insert(at, copy.deepcopy(master.find("part-list")))
    for c in out.findall("credit"):              # bar numbers read as page text
        if (c.findtext("credit-words") or "").strip(" .()[]").isdigit():
            out.remove(c)
    ids = [p.get("id") for p in master.findall("part")]
    parts = [ET.SubElement(out, "part", id=i) for i in ids]
    common = 1
    for s, _, _ in scores:
        for d in s.iter("divisions"):
            common = int(_lcm(common, int(d.text)))
    state = [{} for _ in parts]
    doubts, number = [], 0
    for p, (reading, doubtful, time) in enumerate(pages):
        k = 0
        for s in reading.scores:
            mine = s.findall("part")
            where = _place(mine, shapes)
            for bar in bars_of(s):
                if number == 0 and bar.length and bar.time and max(bar.length) < bar.time:
                    pickup = True
                else:
                    number += 1
                    pickup = False
                opening = parts[0].find("measure") is None
                if k in set(doubtful):
                    doubts.append(number)
                for i, part in enumerate(parts):
                    if i in where:
                        j = where.index(i)
                        cell = copy.deepcopy(bar.cells[j])
                        _show_gaps(cell, bar.divs[j])
                        _untangle(cell)
                        _check_tuplets(cell, bar.divs[j])
                        _rescale(cell, bar.divs[j], common)
                    else:
                        cell = _silent(bar.time or time, common, number)
                    cell.set("number", str(number))
                    cell.attrib.pop("width", None)
                    if pickup:
                        cell.set("implicit", "yes")
                    else:
                        cell.attrib.pop("implicit", None)
                    if k == 0 and s is reading.scores[0] and p > 0 and cell.find("print") is None:
                        cell.insert(0, ET.Element("print", {"new-page": "yes"}))
                    for e in cell.findall("print"):
                        e[:] = []                # distances measured on the scan: MuseScore sets its own
                    _tidy_attributes(cell, state[i], common, opening)
                    if marks and k in set(doubtful):
                        for note in cell.findall("note"):
                            note.set("color", DOUBT)
                    part.append(cell)
                k += 1
    for part in parts:
        _pair_slurs(part)
    _name_parts(out)
    return out, doubts, number


def save(score, path):
    body = ET.tostring(score, encoding="unicode")
    with open(path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE score-partwise PUBLIC '
                '"-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">\n' + body)
