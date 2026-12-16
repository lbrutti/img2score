#!/usr/bin/env python3
"""Reads a scanned score (PDF or image) and writes it as one MusicXML file.

    img2score.py score.pdf --job out [--pages 1-3] [--quality best|fast]

Progress and the result are written to <job>/status.json, which the MuseScore plugin polls.
"""
import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import traceback
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check                                       # noqa: E402
import fuse                                        # noqa: E402
import imaging                                     # noqa: E402
import reading                                     # noqa: E402
from PIL import Image                              # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
AUDIVERIS = os.environ.get("AUDIVERIS", "/Applications/Audiveris.app/Contents/MacOS/Audiveris")
COPISTA_PYTHON = RUNTIME / "env" / "bin" / "python"
COPISTA_WEIGHTS = RUNTIME / "copisteria" / "models" / "small" / "v7_obj-recall-30m_best.pt"
TESSDATA = RUNTIME / "tessdata"
SWITCH = "org.audiveris.omr.sheet.ProcessingSwitches."
RENDER_PPI = 400
READ_TIMEOUT = 900
Image.MAX_IMAGE_PIXELS = 400_000_000

running = set()


class Problem(Exception):
    """Something the person using the plugin can act on."""


class Status:
    def __init__(self, path):
        self.path = path

    def say(self, message, progress, state="running", **more):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"state": state, "message": message, "progress": round(progress, 3), **more}))
        os.replace(tmp, self.path)
        print(f"[{progress:4.0%}] {message}", flush=True)


def tool(name):
    own = RUNTIME / "env" / "bin" / name
    found = str(own) if own.exists() else shutil.which(name)
    if not found:
        raise Problem(f"{name} is missing. Run install.sh again.")
    return found


def page_numbers(text, count):
    if not text:
        return list(range(1, count + 1))
    pages = []
    for bit in text.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", bit)
        if not m:
            raise Problem(f"“{text}” is not a list of pages. Write it like 1-3,5.")
        pages += range(int(m[1]), int(m[2] or m[1]) + 1)
    pages = [p for p in dict.fromkeys(pages) if 1 <= p <= count]
    if not pages:
        raise Problem(f"The file has {count} pages; none of the pages asked for is in it.")
    return pages


def pdf_pages(pdf, wanted, folder):
    """The pages as images. A page that is one scan is taken out of the PDF untouched; any other is drawn."""
    info = subprocess.run([tool("pdfinfo"), str(pdf)], capture_output=True, text=True)
    if info.returncode:
        raise Problem("the PDF cannot be opened (damaged, or protected by a password).")
    count = int(re.search(r"^Pages:\s+(\d+)", info.stdout, re.M)[1])
    for n in page_numbers(wanted, count):
        one = ["-f", str(n), "-l", str(n), str(pdf)]
        size = subprocess.run([tool("pdfinfo"), *one], capture_output=True, text=True).stdout
        w, h = map(float, re.search(r"size:\s+([\d.]+) x ([\d.]+)", size).groups())
        turn = int((re.search(r"rot:\s+(-?\d+)", size) or [0, 0])[1]) % 360
        rows = [x.split() for x in subprocess.run([tool("pdfimages"), "-list", *one],
                                                  capture_output=True, text=True).stdout.splitlines()[2:]]
        out = folder / f"page{n:03d}"
        path = None
        if len(rows) == 1 and rows[0][2] == "image":
            iw, ih, xppi, yppi = int(rows[0][3]), int(rows[0][4]), float(rows[0][12]), float(rows[0][13])
            covers = iw / xppi * 72 > 0.85 * w and ih / yppi * 72 > 0.85 * h
            if covers and abs(xppi - yppi) < 0.03 * xppi:
                subprocess.run([tool("pdfimages"), "-png", *one, str(out)], check=True)
                found = sorted(folder.glob(out.name + "-*.png"))
                if len(found) == 1:
                    path = found[0]
                    if turn:
                        with Image.open(path) as im:
                            turned = im.convert("L").rotate(-turn, expand=True)
                        turned.save(path)
        if path is None:
            subprocess.run([tool("pdftoppm"), "-r", str(RENDER_PPI), "-gray", "-png", "-singlefile", *one, str(out)],
                           check=True)
            path = out.with_suffix(".png")
        yield n, path


def recognise(image, folder, lang, tab, chords):
    """One reading of one page image: the scores found on it (several when the page holds several movements)."""
    folder.mkdir(parents=True, exist_ok=True)
    cmd = [AUDIVERIS, "-batch", "-transcribe", "-export", "-output", str(folder),
           "-constant", f"org.audiveris.omr.text.Language.defaultSpecification={lang}",
           "-constant", f"{SWITCH}sixStringTablatures={str(tab).lower()}",
           "-constant", f"{SWITCH}chordNames={str(chords).lower()}", "--", str(image)]
    env = dict(os.environ, TESSDATA_PREFIX=str(TESSDATA))
    with open(folder / "audiveris.log", "w") as log:
        p = subprocess.Popen(cmd, stdout=log, stderr=log, env=env, start_new_session=True)
        running.add(p)
        try:
            p.wait(READ_TIMEOUT)
        except subprocess.TimeoutExpired:
            stop(p)
        finally:
            running.discard(p)
    def order(f):
        m = re.search(r"mvt(\d+)", f.name)
        return int(m[1]) if m else 0
    scores = []
    for f in sorted(folder.glob("*.mxl"), key=order):
        try:
            s = reading.load(f)
        except Exception:                          # an unreadable export is a reading that failed
            continue
        if s.find("part/measure") is not None:
            scores.append(s)
    return scores, next(iter(folder.glob("*.omr")), None)


def read_with_copista(images, folder, tick):
    """copista's reading of each image, in order; None for one it could not read."""
    outs = [folder / f"copista-{i:03d}.musicxml" for i in range(len(images))]
    cmd = [str(COPISTA_PYTHON), str(Path(__file__).with_name("copista.py"))]
    for image, out in zip(images, outs):
        cmd += [str(image), str(out)]
    with open(folder / "copista.log", "w") as log:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=log, text=True, start_new_session=True)
        running.add(p)
        for line in p.stdout:
            log.write(line)
            if line.startswith("{"):
                tick()
        p.wait()
        running.discard(p)
    found = []
    for out in outs:
        try:
            r = reading.Reading("copista", [ET.parse(out).getroot()])
            found.append(r if r.bars else None)
        except (OSError, ET.ParseError):
            found.append(None)
    return found


def stop(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def stop_all(*_):
    for p in list(running):
        stop(p)
    os._exit(130)


def run(a, status):
    source = Path(a.input).expanduser()
    job = Path(a.job)
    if not source.is_file():
        raise Problem("the file was not found.")
    if not os.access(AUDIVERIS, os.X_OK):
        raise Problem("Audiveris is not installed in Applications.")
    missing = [x for x in a.lang.split("+") if not (TESSDATA / f"{x}.traineddata").exists()]
    if missing:
        raise Problem(f"text data for “{', '.join(missing)}” is missing. Run install.sh again.")
    status.say("Taking the pages out of the file…", 0.01)
    if source.suffix.lower() == ".pdf":
        pages = list(pdf_pages(source, a.pages, job))
    else:
        pages = [(1, source)]

    best = a.quality == "best"
    copista = COPISTA_PYTHON.exists() and COPISTA_WEIGHTS.exists()
    names = imaging.TREATMENTS if best else () if copista else imaging.TREATMENTS[:1]
    per_page = len(names) + (2 if best else 1) * copista
    total = per_page * len(pages)
    done = [0]
    workers = a.workers or max(1, min(3, (os.cpu_count() or 2) // 2))

    def tick():
        done[0] += 1
        status.say(message[0], 0.03 + 0.92 * min(1, done[0] / total))

    message = ["Preparing the pages…"]
    status.say(message[0], 0.03)
    for n, path in pages:
        try:
            with Image.open(path) as im:
                im = im.convert("L")
        except OSError:
            raise Problem("the file is not a PDF or an image that can be opened.") from None
        page, space = imaging.prepare(im)
        for name in names or ("clean",):
            target = job / f"p{n:03d}-{name}" / "page.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            imaging.treat(im, page, space, name).save(target, dpi=(300, 300))

    firsts, seconds = [None] * len(pages), [None] * len(pages)
    if copista:
        message[0] = "First reading…" if best else "Reading…"
        status.say(message[0], 0.03)
        images = [job / f"p{n:03d}-clean" / "page.png" for n, _ in pages]
        if best:
            images += [job / f"p{n:03d}-original" / "page.png" for n, _ in pages]
        found = read_with_copista(images, job, tick)
        firsts = found[:len(pages)]
        seconds = found[len(pages):] or seconds
        if not any(firsts) and not names:        # the quick draft needs one reader that works
            names = imaging.TREATMENTS[:1]

    results, skipped, carried, replaced = [], [], None, 0
    with ThreadPoolExecutor(workers) as pool:
        for index, (n, _) in enumerate(pages):
            message[0] = f"Checking page {index + 1} of {len(pages)}…" if firsts[index] \
                else f"Reading page {index + 1} of {len(pages)}…"
            status.say(message[0], 0.03 + 0.92 * min(1, done[0] / total))

            def one(name):
                folder = job / f"p{n:03d}-{name}"
                scores, omr = recognise(folder / "page.png", folder, a.lang, a.tab, a.chords)
                tick()
                return reading.Reading(name, scores, omr)

            got = list(pool.map(one, names[:2]))
            enough = fuse.agreed(firsts[index], got, carried) if firsts[index] else reading.settled(got, carried)
            if len(names) > 2 and not enough:
                got += pool.map(one, names[2:])
            done[0] = max(done[0], total - (len(pages) - index - 1) * len(names))
            first, doubtful, changed, time = fuse.fuse(firsts[index], seconds[index], got, carried)
            if first is None:
                skipped.append(n)
                continue
            carried = time
            replaced += changed
            results.append((first, doubtful, time))
    if not results:
        raise Problem("no music was found on these pages. A sharper scan (300 dpi, straight, good contrast) may help.")
    status.say("Putting the score together…", 0.97)
    score, doubts, bars = reading.join(results, marks=a.marks)
    score, emptied = check.openable(score, job)
    emptied = [score.find("part").findall("measure")[i].get("number") for i in emptied]
    name = re.sub(r"[/\\:]+", "_", source.stem)
    out = job / f"{name}.musicxml"
    reading.save(score, out)
    text = f"Read {bars} bars."
    if doubts:
        listed = ", ".join(map(str, doubts[:25])) + ("…" if len(doubts) > 25 else "")
        text += f" {len(doubts)} need checking: {listed}."
    else:
        text += " The readings agreed on every bar." if best else " Every bar adds up."
    if emptied:
        text += f" MuseScore could not take bar {', '.join(emptied)} as read: left empty, copy it from the scan."
    if not any(firsts):
        text += " (copista did not run: read with Audiveris alone, which is less accurate.)"
    if skipped:
        text += f" No music was found on page {', '.join(map(str, skipped))}."
    status.say(text, 1.0, "done", score=str(out), doubtful=doubts, bars=bars, skipped=skipped, replaced=replaced)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--job", required=True, help="folder for the result and the working files")
    ap.add_argument("--pages", default="")
    ap.add_argument("--lang", default="eng")
    ap.add_argument("--quality", choices=("best", "fast"), default="best")
    ap.add_argument("--tab", action="store_true", help="the score has six-line guitar tablature")
    ap.add_argument("--chords", action="store_true", help="the score has chord names above the staff")
    ap.add_argument("--no-marks", dest="marks", action="store_false", help="do not colour doubtful bars")
    ap.add_argument("--workers", type=int, default=0)
    a = ap.parse_args()
    Path(a.job).mkdir(parents=True, exist_ok=True)
    status = Status(Path(a.job) / "status.json")
    signal.signal(signal.SIGTERM, stop_all)
    signal.signal(signal.SIGINT, stop_all)
    try:
        run(a, status)
    except Problem as e:
        status.say(str(e), 1.0, "error")
        return 1
    except Exception as e:
        traceback.print_exc()
        log = Path(a.job) / "error.log"              # the plugin shows no console: keep the details for a report
        log.write_text(traceback.format_exc())
        status.say(f"unexpected problem ({type(e).__name__}: {e}). Details are in {log}.", 1.0, "error")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
