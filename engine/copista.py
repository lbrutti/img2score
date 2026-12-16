#!/usr/bin/env python3
"""Reads page images with copista (github.com/kobimusic/copisteria). Runs in .runtime/env, apart from the reader.

    copista.py image.png out.musicxml [image.png out.musicxml ...]

Prints one JSON line per page as it is done. The detector's working files go beside the image.
"""
import functools
import json
import sys
import time
import traceback
from pathlib import Path

import torch

# copisteria asks for the unrestricted loader, which lets a weights file run code; plain tensors do not need it
_load = torch.load


@functools.wraps(_load)
def _safe_load(*args, **kw):
    kw["weights_only"] = True
    return _load(*args, **kw)


torch.load = _safe_load

from copisteria import pipeline, read                              # noqa: E402
from copisteria.paths import EVIDENCE                              # noqa: E402


def main(args):
    model = read.load_model(str(EVIDENCE), "cpu")
    for image, out in zip(args[::2], args[1::2]):
        began = time.time()
        try:
            xml = pipeline.transcribe(Path(image), model)
            Path(out).write_text(xml, encoding="utf-8")
            done = {"page": image, "ok": True}
        except Exception as e:                                     # one bad page must not lose the others
            traceback.print_exc()
            done = {"page": image, "ok": False, "error": f"{type(e).__name__}: {e}"}
        print(json.dumps({**done, "seconds": round(time.time() - began, 1)}), flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
