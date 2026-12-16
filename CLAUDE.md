# CLAUDE.md

A MuseScore 4 plugin that turns a scanned PDF or image of printed music into an editable score. **Accuracy comes
first**: notes right (pitch, position in the bar, written length), and every bar that might be wrong marked for the user
to check. Speed comes second. User-facing docs are in README.md; this file is for agents and developers.

## Commands

```bash
python3 -m unittest discover tests            # unit tests; need only: pip install -r tests/requirements.txt
./install.sh                                  # builds .runtime/ (copista env, weights, tessdata, launcher) and installs the plugin
.runtime/img2score score.pdf --job out        # run the engine without MuseScore; result + status in out/
.runtime/img2score score.pdf --job out --quality fast --pages 1-2
python3 tests/accuracy.py key.json out/*.musicxml   # score a reading against an answer key (needs lxml)
```

**Debugging a failed import:** the plugin's job folders are `$TMPDIR/img2score-<ms>` (newest = last run). Each holds
`status.json`, `error.log` (traceback of an unexpected error), the extracted `pageNNN-*.png`, `copista-*.musicxml`,
and per treatment `pNNN-<treatment>/` with Audiveris's `page.mxl`, `page.omr` and log. Rerun the engine on the extracted
page image to reproduce; replaying `fuse.fuse` on the saved readings is much faster than a full run.

CI (`.github/workflows/tests.yml`) runs the unit tests on macOS and Linux with `MUSESCORE` and `AUDIVERIS` pointing
nowhere. Keep tests independent of MuseScore, Audiveris, copista and PyTorch.

## How it fits together

- `plugin/ImportScannedScore.qml`: the dialog (legacy QML plugin API, MuseScore 4.7). It starts the launcher with
  `QProcess.startWithArgs`, polls `<job>/status.json` every 700 ms and opens the result with `readScore`. `install.sh`
  replaces `"@LAUNCHER@"` with the absolute path of `.runtime/img2score`.
- `engine/img2score.py`: the CLI. It extracts pages (`pdfimages` for a single full-page scan, else `pdftoppm` at 400 ppi),
  prepares treatments (`imaging.py`), runs copista (`copista.py`, in its own Python at `.runtime/env`), then Audiveris
  under 2 treatments, plus 3 more unless the readings already agree. Then it fuses the readings (`fuse.py`), joins the
  pages (`reading.py`), and tries the result in MuseScore (`check.py`).
- `reading.py`: bar alignment (DP), voting, rhythm checks, doubt marks (notes coloured `#E0561B`), joining.
- `recover.py`: rebuilds bars where Audiveris dropped a voice, using notes it keeps in its `.omr` file but doesn't export.
- `fuse.py`: decides between copista and Audiveris, bar by bar and note by note.
- `.runtime/` (1.5 GB, git-ignored) is rebuilt by `install.sh`. Never commit it. Pinned versions: torch 2.2.2 and
  numpy 1.26.4 (the last for Intel Macs), copisteria at a fixed commit, and weights checked by sha256.

## Things learnt the hard way

- **MuseScore shadows Qt's `FileDialog`.** Import `QtQuick.Dialogs as Dialogs` and use `Dialogs.FileDialog`, or the
  plugin fails on opening.
- **The plugin's `FileIO.write` only works inside MuseScore's own folders.** The engine writes status and results; the
  plugin only reads.
- **MuseScore refuses some valid-looking MusicXML** as a "corrupted score" (exit code 40 with `-o`). Causes found so far:
  a `<forward>` gap with an odd length (a triplet part), so write a rest instead; wrong tuplet brackets; and the extra
  parts copista sometimes invents for a tablature staff. `check.py` tries the score, and if one bar still blocks it,
  empties that bar and names it.
- **copista pads short bars with unprinted rests** (`print-object="no"`), so its bars always look complete. Rhythm checks
  must ignore them; they are also the trace of a missed note.
- **copista sometimes drops whole bars of rest**, which shifts every later bar. The accurate mode restores them; the
  quick draft can't.
- **Audiveris writes `<divisions>0</divisions>`** when a treatment leaves it nothing to read (empty bars, no clef).
  `Reading` drops invalid divisions on load; every duration calculation divides by it.
- **Interleaved voices** (two voices in one staff) are where both readers fail most. Those bars must end up marked.

## Measuring accuracy

Every change to reading logic must be measured, not assumed:

- Answer keys: [omr-reader-measurements](https://github.com/lurk1ndog/omr-reader-measurements) (Bach cello and piano
  pages under simulated scan, blur and phone photo). Download them as data; they are not in this repo.
- Report the share of notes right **and** whether every wrong bar was marked. An unmarked wrong bar is the worst
  outcome.
- Test on pages not used while developing the change. Tuning on the same pages you report flatters the result (see the
  two accuracy tables in README.md). When keying a real scan by hand, write the key before looking at the output.
- After any change to the output, check that MuseScore actually opens it (`check.py`, or
  `mscore -o out.mscx file.musicxml`).

## Conventions

- macOS only for now; README.md "Platforms" lists what a port would touch. Don't add platform code you can't test
  without saying so in the pull request.
- External programs are found through env vars with macOS defaults: `AUDIVERIS`, `MUSESCORE`, `MUSESCORE_PLUGINS`,
  `PYTHON`.
- Messages shown to the user (via `status.json`) are plain, short sentences that say what to do.
- Keep the plugin running fully offline: nothing is uploaded.
