"""Two readers on one page: copista reads, Audiveris checks.

copista (a neural reader) makes few mistakes: mostly a note it did not see, which leaves a hole in the bar,
or an accidental nobody printed. Audiveris (rules) makes more, of other kinds, and on some pages loses every
rhythm but has the pitches right. So a bar both read alike is taken as right; a hole is filled from copista's
second reading or from Audiveris; pitches are compared note by note even where the rhythms differ; and what
was corrected on weak grounds, or stays contradicted, is marked.
"""
import copy
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction as F

from reading import Reading, align, can_replace, combine, likeness, mend, misfits, needless_accidental, transplant


def hole(bar):
    """Time in the bar that no printed note or rest of some voice accounts for, where no other note on the
    staff sounds either: a missed note."""
    for bag, _ in bar.notes:
        staves = {n[4] for n in bag}
        for s in staves:
            spans = sorted((on, on + d) for on, _, d, _, staff in bag if staff == s)
            t = F(0)
            for a, b in spans:
                if a > t:
                    return True
                t = max(t, b)
    return False


def sound(bar, nominal):
    return bar.fits(nominal) and not hole(bar)


def _adds_only(more, less):
    """``more`` has all the notes of ``less`` and some besides."""
    return not less.tune - more.tune and sum(more.tune.values()) > sum(less.tune.values())


def _partners(cop, others):
    """For each other reading: bar of copista's -> its own bar that is the same one."""
    return [{i: r.bars[j] for i, j in align(cop.bars, r.bars, True)[0]} for r in others]


def agreed(cop, auds, carried):
    """Every bar of copista's is sound and some Audiveris reading says exactly the same."""
    if cop is None or not cop.bars:
        return False
    partners = _partners(cop, auds)
    return all(sound(b, b.time or carried) and any(i in p and p[i].tune == b.tune for p in partners)
               for i, b in enumerate(cop.bars))


def _lines(bar):
    """The bar's printed notes in reading order, per part and staff: [(start, pitch, element), ...]."""
    out = {}
    for c, (cell, div) in enumerate(zip(bar.cells, bar.divs)):
        for e, on in _walk(cell, div):
            p = e.find("pitch") if e.tag == "note" and e.find("grace") is None else None
            if p is not None and e.get("print-object") != "no":
                pitch = (int(p.findtext("octave")), "CDEFGAB".index(p.findtext("step")), int(float(p.findtext("alter") or 0)))
                out.setdefault((c, int(e.findtext("staff") or 1)), []).append((on, pitch, e))
    for line in out.values():
        line.sort(key=lambda n: n[:2])
    return out


def _match(a, b):
    """Two lists of pitches side by side, whatever their rhythm: pairs (i, j), with None for a note the
    other list lacks."""
    n, m = len(a), len(b)
    like = [[3 if x == y else 2 if x[:2] == y[:2] else -1 for y in b] for x in a]
    best = [[-(i + j) for j in range(m + 1)] for i in range(n + 1)]
    for i in range(n):
        for j in range(m):
            best[i + 1][j + 1] = max(best[i][j] + like[i][j], best[i][j + 1] - 1, best[i + 1][j] - 1)
    pairs, i, j = [], n, m
    while i or j:
        if i and j and best[i][j] == best[i - 1][j - 1] + like[i - 1][j - 1]:
            i, j = i - 1, j - 1
            pairs.append((i, j))
        elif i and best[i][j] == best[i - 1][j] - 1:
            i -= 1
            pairs.append((i, None))
        else:
            j -= 1
            pairs.append((None, j))
    return pairs[::-1]


def _hearsay(bar, same):
    """What Audiveris's readings ``same`` of a bar say of its pitches, whatever rhythm they give it:
    [(element, pitch, Counter of the pitches read there)], {element or None: Counter of the notes read
    just before it that the bar lacks}, and the share of pitches in common. Audiveris can lose every beam
    of a page and still have its pitches right."""
    notes, extra, common, total = [], {}, 0, 0
    theirs = [_lines(b) for b in same]
    for key, line in _lines(bar).items():
        votes = [Counter() for _ in line]
        for other in theirs:
            other = other.get(key, [])
            pairs = _match([n[1] for n in line], [n[1] for n in other])
            right = sum(i is not None and j is not None and line[i][1] == other[j][1] for i, j in pairs)
            common += 2 * right
            total += len(line) + len(other)
            if sum(i is not None and j is not None and line[i][1][:2] == other[j][1][:2] for i, j in pairs) * 2 < len(line):
                continue                         # too unlike to say anything of single notes
            between = []
            for i, j in pairs + [(len(line), None)]:
                if i is None:
                    between.append(other[j][1])
                    continue
                at = line[i][2] if i < len(line) else None
                if between:
                    extra.setdefault(at, Counter())[tuple(between)] += 1
                    between = []
                if j is not None:
                    votes[i][other[j][1]] += 1
        notes += [(n[2], n[1], v) for n, v in zip(line, votes)]
    return notes, extra, common / total if total else 0.0


def _most(votes, readings):
    """What at least half of the readings, and no fewer than two, say."""
    what, n = votes.most_common(1)[0] if votes else (None, 0)
    return what if n >= 2 and n * 2 >= readings else None


def _key(bar, part):
    """The notes (0 for C to 6 for B) that the key raises or lowers: {note: 1 or -1}."""
    fifths = bar.key[part] or 0
    signed = "FCGDAEB"[:fifths] if fifths > 0 else "FCGDAEB"[fifths:] if fifths else ""
    return {"CDEFGAB".index(s): 1 if fifths > 0 else -1 for s in signed}


def unexplained(bar):
    """Notes that differ from the key although no accidental is printed on them or before them in the bar, the key
    does not ask for it and no tie brings it along: [(element, the alteration in force there), ...]."""
    found = []
    for (c, _), line in _lines(bar).items():
        key = _key(bar, c)
        seen, force = set(), {}
        for _, (octave, step, alter), e in line:
            if e.find("accidental") is not None or any(t.get("type") == "stop" for t in e.findall("tie")):
                seen.add((step, alter))
                force[octave, step] = alter
            elif alter != key.get(step, 0) and (step, alter) not in seen:
                found.append((e, force.get((octave, step), key.get(step, 0))))
    return found


def _settle_pitches(bar, same):
    """Correct the accidentals that copista made up or missed, by what Audiveris reads there. True if the
    bar is in doubt: something was corrected, or the readings contradict the bar."""
    odd = unexplained(bar)
    signs = {id(e): _key(bar, c).get(p[1], 0) for (c, _), line in _lines(bar).items() for _, p, e in line}
    for e, alter in odd:
        _alter(e, alter)
    doubt = bool(odd)
    for e, pitch, votes in _hearsay(bar, same)[0]:
        said = _most(votes, len(same))
        if said is None or said == pitch:
            continue
        # What copista does: go on with an accidental that a later sign took back. What Audiveris does: miss a
        # printed sign, or give it to the wrong note. So only a carried accidental is corrected.
        if said[:2] != pitch[:2]:
            doubt = True
        elif any(t.get("type") == "stop" for t in e.findall("tie")):
            continue                             # as the note it is tied to
        elif e.find("accidental") is None:
            if pitch[2] != signs[id(e)]:
                _alter(e, said[2])
            doubt = True
    bar.refresh()
    return doubt


def _alter(note, alter):
    p = note.find("pitch")
    for x in p.findall("alter"):
        p.remove(x)
    if alter:
        x = ET.Element("alter")
        x.text = str(alter)
        p.insert(1, x)


def _fill(bar, same):
    """Put in a single note that copista missed, where Audiveris has one between the same neighbours. The
    hole must be as long as a note next to it, whose value it then takes."""
    extra = _hearsay(bar, same)[1]
    done = False
    for cell in bar.cells:
        for at, votes in extra.items():
            said = _most(votes, len(same))
            here = list(cell)
            if said is None or len(said) != 1 or at is None or at not in here:
                continue
            i = here.index(at)
            gap = here[i - 1] if i else None
            if gap is None or not (gap.tag == "forward" or gap.get("print-object") == "no") \
                    or gap.findtext("duration") != at.findtext("duration"):
                continue
            note = ET.Element("note")
            p = ET.SubElement(note, "pitch")
            ET.SubElement(p, "step").text = "CDEFGAB"[said[0][1]]
            if said[0][2]:
                ET.SubElement(p, "alter").text = str(said[0][2])
            ET.SubElement(p, "octave").text = str(said[0][0])
            for tag in ("duration", "voice", "type", "dot", "time-modification", "staff"):
                note.extend(copy.deepcopy(at.findall(tag)))
            cell[i - 1] = note
            done = True
    bar.refresh()
    return done


def fuse(cop, second, auds, carried):
    """The page from copista's reading ``cop``, its ``second`` reading of another treatment (or None) and
    Audiveris's. Returns what reading.combine does."""
    mend(auds, carried)
    # combine changes the reading it returns; each reading's own word is still needed below
    aud, doubt, changed, time = combine(copy.deepcopy(auds), carried) if auds else (None, [], 0, carried)
    if cop is None or not cop.bars:
        return aud, doubt, changed, time
    cop, added = _restore(cop, [r for r in [second, *auds] if r is not None and r.bars and r.parts == cop.parts])
    _drop_guessed_time(cop, carried)
    doubt = {id(aud.bars[k]) for k in doubt} if aud else set()
    readings = [r for r in auds if r.bars]
    partners = _partners(cop, readings)
    main = _partners(cop, [aud])[0] if aud else {}
    again = _partners(cop, [second])[0] if second and second.bars else {}
    nominal = [b.time or carried for b in cop.bars]
    short = misfits(cop.bars, nominal)
    for k, b in enumerate(cop.bars):             # a pickup, or a bar split by a repeat, is as long as it is
        if k not in short and not b.fits(nominal[k]) and not b.clash:
            nominal[k] = max(b.length)
    alone = not readings and second is None      # a quick draft: nothing to compare with
    # only where Audiveris has most of the page right is its word on the rest worth copista's
    reliable = sum(k in main and main[k].tune == b.tune for k, b in enumerate(cop.bars)) >= 0.7 * len(cop.bars)
    marked, changed = [], len(added)
    for k, bar in enumerate(cop.bars):
        n = nominal[k]
        same = [p[k] for p in partners if k in p]
        if sound(bar, n) and any(b.tune == bar.tune for b in same):
            continue
        if k in added and not any(b.tune for b in same + [again[k]] * (k in again)):
            continue                             # a silent bar, as the others have it
        before = bar.tune
        if _choose(bar, n, same, again.get(k), main.get(k) if id(main.get(k)) not in doubt else None, reliable, alone):
            marked.append(k)
        changed += bar.tune != before
        if any(b.tune == bar.tune for b in same) and k not in marked:
            continue
        before = bar.tune
        if (_settle_pitches(bar, same) or (k and needless_accidental(bar, cop.bars[k - 1]))) and k not in marked:
            marked.append(k)
        changed += bar.tune != before
    if aud:
        _graft(cop, aud, main)
    last = next((b.time for b in reversed(cop.bars) if b.time), None)
    return cop, marked, changed, last or carried


def _choose(bar, n, same, other, rival, reliable, alone):
    """Leave in ``bar`` the best version of it. ``other``: copista's second reading; ``rival``: the version
    Audiveris's readings settled on, if any. True if it stays in doubt."""
    whole = sound(bar, n)
    if rival is not None and (not rival.fits(n) or sum(rival.tune.values()) < sum(bar.tune.values())):
        rival = None                             # copista misses notes, it hardly ever makes one up
    if not whole:
        for b in same:                           # only a rest was missed
            if b.tune == bar.tune and sound(b, n) and _put(bar, b):
                return False
        fuller = Counter(frozenset(b.tune.items()) for b in same if b.fits(n) and _adds_only(b, bar))
        begins = {on for on, _, _ in bar.tune}
        for tune in list(fuller):                # one reading alone is believed about the hole, not about the rest
            if fuller[tune] < 2 and any(on in begins for on, _, _ in Counter(dict(tune)) - bar.tune):
                del fuller[tune]
        if fuller:
            best = fuller.most_common(1)[0][0]
            if _put(bar, next(b for b in same if b.fits(n) and frozenset(b.tune.items()) == best)):
                return False
    if other is not None and sound(other, n):
        if other.tune == bar.tune and whole:
            if reliable and rival is not None and rival.tune != bar.tune:
                _put(bar, rival)
                return True
            return False
        said = any(b.tune == other.tune for b in same)
        added = other.tune - bar.tune
        known = _adds_only(other, bar) and _heard(other, added, same)
        if said or not whole or _hearsay(other, same)[2] > _hearsay(bar, same)[2]:
            if _put(bar, other):
                return not (said or known)
        return True
    if whole:
        if alone:
            return False
        if reliable and rival is not None:
            _put(bar, rival)
        return True
    if not (_fill(bar, same) and sound(bar, n)) and rival is not None and (reliable or likeness(bar, rival, True) >= 0.7):
        _put(bar, rival)
    return True


def _heard(bar, added, same):
    """Most of Audiveris's readings have the ``added`` notes of the bar where they stand."""
    votes = {id(e): _most(v, len(same)) == p for e, p, v in _hearsay(bar, same)[0]}
    starts = {(on, ("CDEFGAB"[p[1]], p[2], p[0])): id(e) for line in _lines(bar).values() for on, p, e in line}
    return all(votes.get(starts.get((on, what))) for on, what, _ in added)


def _restore(cop, others):
    """copista leaves out some silent bars, and what follows then stands in the wrong bar. Put back the bars
    that most of the other readings have: (the reading, indexes of the bars put in)."""
    votes = Counter()                            # (bar it stands before, how many) -> readings with at least so many
    for r in others:
        pairs = align(cop.bars, r.bars, True)[0] + [(len(cop.bars), len(r.bars))]
        start = 0
        for i, j in pairs:
            for n in range(j - start):
                votes[i, n] += 1
            start = j + 1
    wanted = [at for at, v in votes.items() if v >= 2 and v * 2 > len(others)]
    if not wanted or len(cop.scores) != 1:
        return cop, set()
    parts = cop.scores[0].findall("part")
    added = set()
    for i, n in sorted(wanted, reverse=True):
        model = cop.bars[min(i, len(cop.bars) - 1)]
        for part, div in zip(parts, model.divs):
            cell = ET.Element("measure")
            note = ET.SubElement(cell, "note")
            ET.SubElement(note, "rest", measure="yes")
            ET.SubElement(note, "duration").text = str(int((model.time or 1) * 4 * div))
            ET.SubElement(note, "voice").text = "1"
            here = part.findall("measure")
            if i == 0:                           # the page's clef, key and time stand in its first bar
                first = here[0].find("attributes")
                if first is not None:
                    here[0].remove(first)
                    cell.insert(0, first)
            part.insert(list(part).index(here[i]) if i < len(here) else len(part), cell)
        added = {k + 1 for k in added} | {i}
    again = Reading(cop.name, cop.scores)
    return again, added


def _drop_guessed_time(cop, carried):
    """A page that prints no time signature goes on in the one before it, whatever copista took it for."""
    if carried is None:
        return
    for cell in cop.bars[0].cells:
        for a in cell.findall("attributes"):
            t = a.find("time")
            if t is not None and t.get("print-object") == "no":
                a.remove(t)
                for b in cop.bars:
                    if b.time != cop.bars[0].time:
                        break
                    if b is not cop.bars[0]:
                        b.time = carried
    if all(c.find("attributes/time") is None for c in cop.bars[0].cells):
        cop.bars[0].time = carried


def _put(bar, donor):
    """Put the donor's notes in a bar of copista's, if their parts and staves match."""
    if not can_replace(bar, donor):
        return False
    for a, b in zip(bar.cells, donor.cells):
        count = [max((int(n.findtext("staff") or 1) for n in c.findall("note")), default=1) for c in (a, b)]
        if count[0] != count[1]:
            return False
    transplant(bar, donor, {"note", "backup", "forward"})
    bar.refresh()
    return True


def _graft(cop, aud, pairs):
    """What copista does not read, from Audiveris: title and composer, part names, chord names, words, lyrics."""
    mine, theirs = cop.scores[0], aud.scores[0]
    for e in list(mine):
        if e.tag not in ("part-list", "part"):
            mine.remove(e)
    for i, e in enumerate(e for e in theirs if e.tag not in ("part-list", "part", "defaults")):
        mine.insert(i, copy.deepcopy(e))
    if cop.parts == aud.parts:
        old, new = mine.find("part-list"), copy.deepcopy(theirs.find("part-list"))
        for info, part, name in zip(new.findall("score-part"), mine.findall("part"), old.findall("score-part")):
            was, now = info.get("id"), name.get("id")
            for e in info.iter():
                if (e.get("id") or "").startswith(was):
                    e.set("id", now + e.get("id")[len(was):])
        at = list(mine).index(old)
        mine.remove(old)
        mine.insert(at, new)
        for k, other in pairs.items():
            for a, b, d0, d1 in zip(cop.bars[k].cells, other.cells, cop.bars[k].divs, other.divs):
                _texts(a, b, d0, d1)


def _walk(cell, div):
    """(element, start in whole notes) over a bar."""
    t = last = F(0)
    for e in cell:
        d = F(int(e.findtext("duration") or 0), 4 * div)
        if e.tag == "note":
            on = last if e.find("chord") is not None else t
            yield e, on
            if e.find("chord") is None and e.find("grace") is None:
                last, t = t, t + d
        else:
            yield e, t
            if e.tag in ("backup", "forward"):
                t += d if e.tag == "forward" else -d


def _texts(cell, other, d0, d1):
    kept = {}                                    # start -> chord names and words
    sung = {}
    for e, t in _walk(other, d1):
        if e.tag == "harmony" or (e.tag == "direction" and e.find("direction-type/words") is not None):
            e = copy.deepcopy(e)
            for x in e.findall("offset"):
                e.remove(x)
            kept.setdefault(t, []).append(e)
        elif e.tag == "note" and e.find("lyric") is not None:
            sung[t] = e.findall("lyric")
    if not kept and not sung:
        return
    if cell.find("harmony") is not None:
        kept = {}
    notes = [(e, t) for e, t in _walk(cell, d0) if e.tag == "note" and e.find("chord") is None]
    for t in sorted(kept):
        target = min(notes, key=lambda n: (abs(n[1] - t)), default=None)
        at = list(cell).index(target[0]) if target else len(cell)
        for e in kept[t]:
            cell.insert(at, e)
            at += 1
    for e, t in notes:
        if t in sung and e.find("pitch") is not None and e.find("lyric") is None:
            e.extend(copy.deepcopy(sung.pop(t)))
