# Import scanned score: a MuseScore 4 plugin

Opens a scanned PDF (or PNG, JPEG, TIFF) of printed sheet music as an editable MuseScore score.
Everything runs on this computer; nothing is uploaded.

## Install

**macOS only for now** (see [Platforms](#platforms)). You need [MuseScore 4](https://musescore.org) (written for and tested on 4.7.7),
[Audiveris](https://github.com/Audiveris/audiveris/releases) in Applications, and
[conda](https://conda-forge.org/download).

    ./install.sh

This sets up [copista](https://github.com/kobimusic/copisteria), the main reader, in `.runtime` (1.5 GB: its own
Python, PyTorch and the weights, at fixed and checked versions). It changes nothing in your other Python setups.
The versions of PyTorch and numpy are the last for Intel Macs; the installer has only been run on one.

Then in MuseScore: **Home > Plugins > Import scanned score (PDF) > Enable**. It appears in the **Plugins** menu.
Keep this folder where it is: the plugin runs the reader from here. If you move it, run `install.sh` again.

## Use

1. **Choose file…**, and the pages if you do not want them all.
2. Tick **tablature** or **chord names** if the score has them.
3. **Read score**. The most accurate reading takes about 3 to 5 minutes a page, the quick draft about 20 seconds
   (measured on a 4-core Intel Mac).

Notes in **orange** are in bars to check against the scan. **Remove colours** clears them when you are done.
Then save the score as usual.

## How it reads

1. **Page.** The scan is taken out of the PDF untouched when possible, straightened, its paper tone removed and its
   staves brought to the size the readers read best.
2. **copista reads.** This neural reader reads the cleaned page and the untouched one. It makes few mistakes, mostly a
   missed note or an accidental nobody printed.
3. **Audiveris checks.** It reads the page under two to five image treatments. A bar both programs read alike is taken
   as right. A missed note is filled in from the second reading or from Audiveris. Pitches are compared note by note
   even where Audiveris has the rhythm wrong.
4. **Check marks.** A bar is marked when it does not add up, when the readers disagree, or when it was corrected on
   weak grounds.
5. **Last check.** The score is tried in MuseScore. If a bar would stop it from opening, that bar is left empty and
   named in the message.

The quick draft is copista's first reading alone: less accurate, and more wrong bars go unmarked. Titles, lyrics and
chord names come from Audiveris, so it has none. If copista cannot run, Audiveris reads alone and the message says so.

## Accuracy

Share of notes right: pitch, position in the bar and written length.

**On pages it had never seen:** three pages of a scanned, printed guitar book (notes and tablature, 274 notes), read once
and checked by hand against the print: **97 %** right, six of 52 bars wrong, five of those marked. copista alone had 95 %.
This is the figure to expect from a clean scan of a simple part. The faults found there have since been corrected.

**On the pages used to develop it**, which flatter it:

| Pages | Audiveris alone | copista alone | Both, most accurate |
|---|---:|---:|---:|
| Guitar book, 9 pages, 772 notes | not measured | 87 % ¹ | 99.9 % |
| Bach, cello prelude: simulated scan, blurred, phone photo | 47–94 % | 99 % | 100 % |
| Bach, piano prelude BWV 846: the same three | 37–76 % | 99.9 % | 99.9–100 % |

¹ On one page copista left out bars of rest, so all later bars were one or more places off. Without it: 95 %.

In these, every wrong bar is marked. About one guitar bar in seven is marked although its notes are right, often because they were corrected. The Bach pages and their
keys are from [omr-reader-measurements](https://github.com/lurk1ndog/omr-reader-measurements). Not tried: full
orchestral scores, songs with several verses, old engravings, handwriting.
## Limits

- Handwritten music is not read. Tablature numbers are skipped: you get the notes of the standard staff.
- An unmarked bar can still be wrong, when every reading makes the same mistake. Proofread anything that matters.
- Dynamics, lyrics, chord names and other text are read less reliably than notes, and are not checked by the
  comparison.
- The quick draft can leave out bars of rest without saying so. Use it for a first look, not for a score to keep.
- A sharp, straight scan at 300 dpi or more helps more than any setting.

## Files

| | |
|---|---|
| `plugin/ImportScannedScore.qml` | the MuseScore dialog |
| `engine/img2score.py` | the reader; also works alone: `.runtime/img2score score.pdf --job out` |
| `engine/imaging.py` | page treatments |
| `engine/copista.py` | runs copista |
| `engine/fuse.py` | deciding between copista and Audiveris |
| `engine/reading.py` | comparing readings, joining pages |
| `engine/recover.py` | rebuilding bars with a lost voice |
| `engine/check.py` | making sure MuseScore opens the result |
| `tests/` | `python3 -m unittest discover tests`; `accuracy.py` scores a reading against a key |

## Platforms

**macOS only for now.** It has been run on one Intel Mac (macOS 14, MuseScore 4.7.7). Apple Silicon Macs should work
(the pinned PyTorch has builds for them) but have not been tried.

The reading logic is plain Python and the readers it uses run on Linux and Windows too, so a port is mostly about the
places below. Contributions are welcome; please say on which system you tested.

| Where | What ties it to macOS | Linux | Windows |
|---|---|:-:|:-:|
| `engine/img2score.py` (`AUDIVERIS`), `engine/check.py` (`MUSESCORE`) | Default paths are macOS app bundles. Both can be set by environment variable, but the plugin's launcher sets neither. | needs work | needs work |
| `install.sh`, the `.runtime/img2score` launcher it writes | bash. MuseScore on Windows cannot start a bash launcher: it would need a PowerShell installer writing a `.bat` launcher. | works | needs work |
| `tool()` in `engine/img2score.py` | Looks for poppler in `env/bin`; conda puts it in `env\Library\bin` on Windows. | works | needs work |
| `stop()` in `engine/img2score.py` | Cancels with `os.killpg`, which Windows lacks. | works | needs work |
| `plugin/ImportScannedScore.qml`, the file-URL to path conversion | Removing `file://` leaves `/C:/…` on Windows. | works | needs work |
| `install.sh`, plugin folder | Defaults to `~/Documents/MuseScore4/Plugins`; can differ on Linux (set `MUSESCORE_PLUGINS`). | check | works |

## Contributing

1. Fork, make a branch, and run `python3 -m unittest discover tests` (needs only `pip install -r tests/requirements.txt`).
2. If a change affects what is read, measure accuracy before and after with `tests/accuracy.py` (see
   [CLAUDE.md](CLAUDE.md)) and put the figures in the pull request.
3. Open a pull request against `main`. The tests run on macOS and Linux; a pull request is merged once they pass and
   the maintainer approves it.

## License

MIT, see [LICENSE](LICENSE). The readers it uses are not part of this repository:
`install.sh` downloads [copista](https://github.com/kobimusic/copisteria) (Apache-2.0),
and [Audiveris](https://github.com/Audiveris/audiveris) (AGPL-3.0) is installed separately and run as its own program.
