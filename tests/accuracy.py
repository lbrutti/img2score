"""Score a MusicXML reading against an answer key (omr-reader-measurements format).

A note is right when bar, onset, pitch (with accidental) and written length are right.
Bars are aligned first, so one missing bar does not spoil the rest.
"""
import json, sys, zipfile
from collections import Counter
from fractions import Fraction as F
from lxml import etree

LEN = {"whole": F(1), "half": F(1, 2), "quarter": F(1, 4), "eighth": F(1, 8), "16th": F(1, 16),
       "32nd": F(1, 32), "64th": F(1, 64), "breve": F(2)}


def length(kind, dots):
    v = LEN.get(kind, F(0))
    return v * (2 - F(1, 2 ** dots))


def root(path):
    if str(path).endswith(".mxl"):
        z = zipfile.ZipFile(path)
        name = [n for n in z.namelist() if n.endswith(".xml") and not n.startswith("META")][0]
        return etree.fromstring(z.read(name))
    return etree.parse(str(path)).getroot()


def bars_of_xml(path):
    bars = []
    for pi, part in enumerate(root(path).findall("part")):
        div = 1
        for mi, m in enumerate(part.findall("measure")):
            while len(bars) <= mi:
                bars.append(Counter())
            t = last = F(0)
            for e in m:
                if e.tag == "attributes" and e.findtext("divisions"):
                    div = int(e.findtext("divisions"))
                elif e.tag in ("backup", "forward"):
                    d = F(int(e.findtext("duration")), 4 * div)
                    t += d if e.tag == "forward" else -d
                elif e.tag == "note" and e.find("grace") is None:
                    d = F(int(e.findtext("duration")), 4 * div)
                    on = last if e.find("chord") is not None else t
                    p = e.find("pitch")
                    if p is not None:
                        bars[mi][(on, p.findtext("step"), int(float(p.findtext("alter") or 0)), int(p.findtext("octave")),
                                  length(e.findtext("type"), len(e.findall("dot"))))] += 1
                    if e.find("chord") is None:
                        last = t
                        t += d
    return bars


def bars_of_key(path):
    return [Counter((F(n["pos"]), n["step"], n["alter"], n["octave"], length(n["type"], n["dots"]))
                    for n in m["notes"] if not n["rest"] and not n["grace"]) for m in json.load(open(path))["measures"]]


def score(key, got):
    """(right, notes in key, notes read) over the best alignment of bars."""
    n, m = len(key), len(got)
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        for j in range(m):
            best[i + 1][j + 1] = max(best[i][j + 1], best[i + 1][j], best[i][j] + sum((key[i] & got[j]).values()))
    return best[n][m], sum(sum(b.values()) for b in key), sum(sum(b.values()) for b in got)


def f1(s):
    return 2 * s[0] / (s[1] + s[2]) if s[1] + s[2] else 0.0


if __name__ == "__main__":
    got = [b for p in sys.argv[2:] for b in bars_of_xml(p)]
    s = score(bars_of_key(sys.argv[1]), got)
    print("right %d  key %d  read %d  F1 %.2f%%" % (*s, 100 * f1(s)))
