"""Makes sure that MuseScore opens the finished score.

MuseScore refuses a whole score for one bar it finds corrupt. The causes known are removed when the pages
are joined (reading.py); this catches the ones not known yet, by trying the score and looking for the bar.
"""
import copy
import os
import subprocess
import xml.etree.ElementTree as ET

import reading

MUSESCORE = os.environ.get("MUSESCORE", "/Applications/MuseScore 4.app/Contents/MacOS/mscore")
CORRUPT = 40                                     # MuseScore's exit code for it


def refused(score, folder):
    """MuseScore calls the score corrupt. False too when it could not be asked."""
    trial = folder / "trial.musicxml"
    reading.save(score, trial)
    try:
        return subprocess.run([MUSESCORE, "-o", str(folder / "trial.mscx"), str(trial)], timeout=90,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == CORRUPT
    except (OSError, subprocess.TimeoutExpired):
        return False


def _without(score, bars):
    """A copy of the score with whole-bar rests in the bars (indexes) given."""
    out = copy.deepcopy(score)
    for i, bar in enumerate(reading.bars_of(out)):
        for cell, div in zip(bar.cells, bar.divs):
            if i in bars:
                for e in list(cell):
                    if e.tag in reading.MUSIC:
                        cell.remove(e)
                note = ET.Element("note")
                ET.SubElement(note, "rest", measure="yes")
                ET.SubElement(note, "duration").text = str(int((bar.time or 1) * 4 * div))
                ET.SubElement(note, "voice").text = "1"
                at = next((k for k, e in enumerate(cell) if e.tag == "barline" and e.get("location") != "left"), len(cell))
                cell.insert(at, note)
    return out


def openable(score, folder, test=refused):
    """(a score that MuseScore opens, indexes of the bars emptied for it)."""
    if not test(score, folder):
        return score, []
    every = set(range(len(score.find("part").findall("measure"))))
    if test(_without(score, every), folder):
        return score, []                         # not because of a bar
    bad = []

    def look(bars):
        if not test(_without(score, every - set(bars)), folder):
            return
        if len(bars) == 1:
            bad.append(bars[0])
            return
        half = len(bars) // 2
        look(bars[:half])
        look(bars[half:])

    look(sorted(every))
    return _without(score, set(bad)), bad
