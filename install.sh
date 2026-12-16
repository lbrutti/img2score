#!/bin/bash
# Sets up the reader and puts the plugin where MuseScore 4 looks for it. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
PLUGINS="${MUSESCORE_PLUGINS:-$HOME/Documents/MuseScore4/Plugins}"
fail() { echo "✗ $1" >&2; exit 1; }

[ -x "${AUDIVERIS:-/Applications/Audiveris.app/Contents/MacOS/Audiveris}" ] \
  || fail "Audiveris is not in Applications. Get it from https://github.com/Audiveris/audiveris/releases"

mkdir -p .runtime

# copista, the main reader: its own Python 3.12, the code and the weights, all at fixed versions
COPISTA=9d7583ff83e365b189eca52ba8d162a53f3ed848
WEIGHTS=https://huggingface.co/kobimusic/copista-28m/resolve/44464d11234a22ba23634ec8eb1e31e3b012021a
ENV="$ROOT/.runtime/env"
if [ ! -x "$ENV/bin/python" ]; then
  command -v conda >/dev/null || fail "conda is needed to set up copista: https://conda-forge.org/download"
  conda create -y -q -p "$ENV" --override-channels -c conda-forge python=3.12 pip poppler
fi
if [ ! -d .runtime/copisteria ]; then
  git clone -q https://github.com/kobimusic/copisteria .runtime/copisteria
fi
git -C .runtime/copisteria checkout -q "$COPISTA"
"$ENV/bin/python" -c 'import torch, torchvision, cv2, scipy, PIL, copisteria' 2>/dev/null || {
  "$ENV/bin/python" -m pip install -q -r engine/copista-requirements.txt
  "$ENV/bin/python" -m pip install -q --no-deps -e .runtime/copisteria
}
weights() {  # file, sha256
  f=".runtime/copisteria/models/$1"
  mkdir -p "$(dirname "$f")"
  [ -s "$f" ] || { echo "Downloading weights: $1"; curl -fL --progress-bar "$WEIGHTS/$1" -o "$f.part"; mv "$f.part" "$f"; }
  echo "$2  $f" | shasum -a 256 -c - >/dev/null || { rm -f "$f"; fail "The download of $1 is damaged. Run install.sh again."; }
}
weights evidence-2m.pt 7a3eb0362b44016e941680c5df1e133239576592ab134057c3dbac8e9f3b8838
weights small/v7_obj-recall-30m_best.pt 9f1db282271fb1064461387da4a2e15de14b099c49b619c21429cdc45be85cfe
echo "✓ copista ready"

# A Python that has the three libraries the reader uses
PY=""
for p in "${PYTHON:-}" "$ROOT/.runtime/env/bin/python" /usr/local/anaconda3/bin/python3 \
         /opt/anaconda3/bin/python3 "$(command -v python3 || true)"; do
  if [ -n "$p" ] && [ -x "$p" ] && "$p" -c 'import numpy, scipy, PIL' 2>/dev/null; then PY="$p"; break; fi
done
[ -n "$PY" ] || fail "No Python with numpy, scipy and pillow was found. Set PYTHON=/path/to/python3 and retry."

[ -x "$ROOT/.runtime/env/bin/pdftoppm" ] || command -v pdftoppm >/dev/null \
  || fail "Poppler is missing. Install it with: brew install poppler"

# Text data: Audiveris needs the full files, not the small ones Homebrew installs
mkdir -p .runtime/tessdata
for l in eng ita deu fra; do
  f=".runtime/tessdata/$l.traineddata"
  if [ ! -s "$f" ]; then
    echo "Downloading text data: $l"
    curl -fL --progress-bar "https://github.com/tesseract-ocr/tessdata/raw/4.1.0/$l.traineddata" -o "$f.part"
    mv "$f.part" "$f"
  fi
done

cat > .runtime/img2score <<EOF
#!/bin/bash
exec "$PY" "$ROOT/engine/img2score.py" "\$@"
EOF
chmod +x .runtime/img2score

mkdir -p "$PLUGINS/ImportScannedScore"
"$PY" - "$ROOT" "$PLUGINS" <<'EOF'
import json, sys
root, plugins = sys.argv[1:]
text = open(f"{root}/plugin/ImportScannedScore.qml", encoding="utf-8").read()
text = text.replace('"@LAUNCHER@"', json.dumps(f"{root}/.runtime/img2score", ensure_ascii=False))
open(f"{plugins}/ImportScannedScore/ImportScannedScore.qml", "w", encoding="utf-8").write(text)
EOF
echo "✓ Reader ready (Python: $PY)"
echo "✓ Plugin installed in $PLUGINS/ImportScannedScore"
echo "  In MuseScore: Home > Plugins, choose “Import scanned score (PDF)”, then Enable."
