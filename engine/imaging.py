"""Image treatments applied to a page before it is given to the recogniser.

Optical music recognition is sensitive to blur, uneven paper tone and, above all, to
the size of the staves. Each treatment returns a grey page whose staff space (the
distance between two staff lines) is normalised to the size the recogniser likes.
"""
import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage as ndi

TARGET_SPACE = 21.0       # staff space in px, what a 300 dpi scan of a normal score has
MAX_PIXELS = 36_000_000
MIN_SCALE, MAX_SCALE = 0.5, 4.0


def flatten(im):
    """Grey page with paper tone and shading removed: paper is white, ink is black."""
    a = np.asarray(im.convert("L"), dtype=np.float32)
    if np.median(a) < 110:                      # white on black scan
        a = 255.0 - a
    k = max(8, min(a.shape) // 60)              # background estimated on a reduced page
    small = np.asarray(Image.fromarray(a.astype(np.uint8)).resize(
        (max(1, a.shape[1] // 8), max(1, a.shape[0] // 8)), Image.BOX), dtype=np.float32)
    bg = ndi.percentile_filter(small, 80, size=max(5, k // 4) | 1)
    bg = ndi.gaussian_filter(bg, 4)
    bg = np.asarray(Image.fromarray(bg).resize((a.shape[1], a.shape[0]), Image.BILINEAR))
    a = np.clip(a / np.maximum(bg, 40.0), 0, 1)
    lo = float(np.percentile(a, 1.0))           # the ink's own tone
    lo = min(lo, 0.6)
    a = np.clip((a - lo) / max(0.93 - lo, 0.05), 0, 1)
    return Image.fromarray((a * 255).astype(np.uint8))


def staff_space(im):
    """Staff space in px from the vertical run lengths of the ink (0 when undecided)."""
    a = np.asarray(im.convert("L")) < 140
    cols = a[:, :: max(1, a.shape[1] // 600)].T
    pairs = {}
    for col in cols:
        edges = np.flatnonzero(np.diff(col.astype(np.int8)))
        if len(edges) < 4:
            continue
        runs = np.diff(edges)
        start = 0 if not col[edges[0]] else 1   # runs[start] is black, the next white
        black, white = runs[start::2], runs[start + 1::2]
        for b, w in zip(black, white):
            if 1 <= b <= 14 and 4 <= w <= 90 and b < w:
                pairs[b + w] = pairs.get(b + w, 0) + 1
    if not pairs:
        return 0.0
    hist = np.zeros(max(pairs) + 3)
    for s, n in pairs.items():
        hist[s] = n
    smooth = hist.copy()
    smooth[1:-1] = hist[:-2] + hist[1:-1] + hist[2:]
    top = int(np.argmax(smooth))
    # Tablature has wider spaces than the staff above it, and more lines: the notes' staff is the smaller one
    peaks = [i for i in range(1, len(smooth) - 1)
             if smooth[i] >= smooth[i - 1] and smooth[i] >= smooth[i + 1] and smooth[i] >= 0.3 * smooth[top]
             and 0.55 * top <= i <= 0.85 * top]
    best = max(peaks, key=lambda i: smooth[i]) if peaks else top
    near = range(max(0, best - 1), min(len(hist), best + 2))
    total = sum(hist[i] for i in near)
    return float(sum(i * hist[i] for i in near) / total) if total else 0.0


def skew_angle(im):
    """Rotation, in degrees, that makes the staff lines horizontal."""
    small = im.convert("L")
    f = 1000.0 / max(small.size)
    if f < 1:
        small = small.resize((int(small.width * f), int(small.height * f)), Image.BOX)
    inv = Image.fromarray(255 - np.asarray(small))

    def sharpness(angle):
        rows = np.asarray(inv.rotate(angle, Image.BILINEAR), dtype=np.float32).sum(axis=1)
        return float(np.square(np.diff(rows)).sum())

    best = max(np.arange(-4, 4.01, 0.5), key=sharpness)
    best = max(np.arange(best - 0.5, best + 0.51, 0.1), key=sharpness)
    return float(best)


def prepare(im):
    """The flattened, straightened page and its staff space: the input of every treatment."""
    page = flatten(im)
    angle = skew_angle(page)
    if abs(angle) >= 0.15:
        page = page.rotate(angle, Image.BICUBIC, expand=True, fillcolor=255)
    return page, staff_space(page)


def scaled(page, space, target):
    f = target / space if space else 1.0
    f = min(max(f, MIN_SCALE), MAX_SCALE)
    f = min(f, (MAX_PIXELS / (page.width * page.height)) ** 0.5)
    if abs(f - 1) < 0.04:
        return page
    return page.resize((round(page.width * f), round(page.height * f)), Image.LANCZOS)


def crisp(page, space, target, level):
    """Ink and paper separated at twice the size, then reduced: clean shapes with soft edges.
    Audiveris misjudges the thickness of staff lines on an image with hard edges."""
    f = min(max(target / space if space else 1.0, MIN_SCALE), MAX_SCALE)
    f = min(f, (MAX_PIXELS / (page.width * page.height)) ** 0.5)
    w, h = round(page.width * f), round(page.height * f)
    a = np.asarray(page.resize((w * 2, h * 2), Image.BICUBIC), dtype=np.float32)
    a = ndi.gaussian_filter(a, target / 21.0)
    local = ndi.uniform_filter(a, int(target * 6) | 1)
    ink = a < np.minimum(local * 0.85, level)
    lab, n = ndi.label(ink, structure=np.ones((3, 3)))
    if n:                                       # specks far smaller than a dot
        size = np.bincount(lab.ravel())
        size[0] = 1 << 30
        ink &= size[lab] >= target * target * 0.12
    soft = Image.fromarray(np.where(ink, 0, 255).astype(np.uint8))
    return soft.resize((w, h), Image.BOX).filter(ImageFilter.GaussianBlur(0.5))


def treat(im, page, space, name):
    """One named treatment of a page."""
    if name == "original":
        return im.convert("L")
    if name == "clean":
        return scaled(page, space, TARGET_SPACE)
    if name == "crisp":
        return crisp(page, space, TARGET_SPACE, 150)
    if name == "bold":                          # a later threshold: mends broken lines and thin stems
        return crisp(page, space, TARGET_SPACE, 200)
    if name == "small":
        return scaled(page, space, TARGET_SPACE * 0.82)
    raise ValueError(name)


TREATMENTS = ("clean", "crisp", "small", "bold", "original")
