"""Find the installed font that best reproduces the lettering of a text block.

The known source text is rendered with every candidate and compared with the
ink extracted from the untouched page. Only ``QImage`` painting is used, so the
search can run outside the GUI thread.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from qtpy.QtCore import QPointF, Qt
from qtpy.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

from .fontformat import coerce_font_weight, font_weight_to_qt
from . import shared

# Candidate glyphs are drawn at this size and scaled down to the page size.
RENDER_PX = 64
SHORTLIST = 24
CONFIDENT = 0.6  # below this a result is only a guess
# Plain upright faces win unless a synthesised style is clearly better.
BOLD_MARGIN = 0.015
ITALIC_MARGIN = 0.008


@dataclass(frozen=True)
class Candidate:
    family: str  # name stored in the project
    qt_family: str
    weight: int = 400
    italic: bool = False
    path: str = ''  # set for library faces that Qt has not loaded
    face: int = 0
    synthetic_bold: bool = False
    synthetic_italic: bool = False

    def __post_init__(self) -> None:
        # Fonts state weights such as 375 or 705; Qt and projects take hundreds.
        object.__setattr__(self, 'weight', int(coerce_font_weight(self.weight)))


@dataclass
class SourceLine:
    ink: np.ndarray  # float alpha in [0, 1], cropped to the glyphs
    left: float
    top: float

    @property
    def size(self) -> Tuple[int, int]:
        return self.ink.shape[1], self.ink.shape[0]


@dataclass
class SourceSample:
    lines: List[SourceLine]
    color: List[int]
    stroke_color: Optional[List[int]] = None
    stroke_px: float = 0.0


@dataclass
class Match:
    candidate: Candidate
    score: float
    font_size: float
    letter_spacing: float
    line_spacing: Optional[float]
    alignment: Optional[int]  # 0 left, 1 center, 2 right
    color: List[int]
    stroke_color: Optional[List[int]]
    stroke_width: float  # relative to the font size
    pitch: float = 0.0  # distance between rows on the page
    alternatives: Tuple['Match', ...] = ()  # best distinct fonts, this one first


def _tight(ink: np.ndarray, threshold: float = 0.5) -> Optional[Tuple[int, int, int, int]]:
    ys, xs = np.nonzero(ink > threshold)
    if xs.size == 0:
        return None
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def _snap_color(rgb: np.ndarray) -> List[int]:
    values = [int(round(float(v))) for v in rgb]
    if min(values) >= 228:
        return [255, 255, 255]
    if max(values) <= 32:
        return [0, 0, 0]
    return values


def source_regions(lines: Sequence, box: Sequence[float], angle: float = 0.0) -> List[List[np.ndarray]]:
    """Return the polygon sets that may hold a block's source lettering.

    The first set is the likeliest; later ones are for when it does not match.

    Detected line polygons stay put when a box is redrawn, so they are
    preferred. Copied or hand-moved boxes keep stale polygons elsewhere on the
    page, and a detector may cover only one row of a paragraph.

    ``box`` is the unrotated ``[x, y, width, height]`` of the block.

    >>> source_regions([], [0, 0, 10, 4])[0][0].tolist()[2]
    [10.0, 4.0]
    """
    x, y, w, h = (float(v) for v in box)
    corners = np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], np.float32)
    if angle:
        matrix = cv2.getRotationMatrix2D((x + w / 2, y + h / 2), -float(angle), 1.0)
        corners = cv2.transform(corners[None], matrix)[0]
    polys = [np.asarray(q, np.float32).reshape(-1, 2) for q in lines]
    if not polys:
        return [[corners]]
    points = np.concatenate(polys)
    low, high = points.min(axis=0), points.max(axis=0)
    overlap = np.minimum(high, corners.max(axis=0)) - np.maximum(low, corners.min(axis=0))
    area = float(np.prod(np.maximum(high - low, 1)))
    # A translated frame may be narrower, or shifted vertically after fitting.
    # Keep nearby OCR rows, but reject polygons left behind by a copied box.
    offset = np.abs((low + high) / 2 - corners.mean(axis=0))
    if (np.prod(np.maximum(overlap, 0)) / area < 0.5
            and np.any(offset > np.maximum(high - low, [w, h]) * [0.55, 1.1])):
        return [[corners]]
    if not angle and len(polys) == 1 and h > (high[1] - low[1]) * 2.2 and w >= (high[0] - low[0]) * 0.9:
        return [polys, [corners]]
    return [polys]


def _words(ink: np.ndarray, count: int) -> Optional[List[np.ndarray]]:
    """Cut a row at its ``count - 1`` widest gaps."""
    if count < 2:
        return None
    columns = np.flatnonzero((ink > 0.5).any(axis=0))
    gaps = np.flatnonzero(np.diff(columns) > 1)
    spans = [(columns[i] + 1, columns[i + 1]) for i in gaps]
    spans = [span for span in spans if span[1] - span[0] >= max(2, ink.shape[0] * 0.2)]
    if len(spans) < count - 1:
        return None
    spans = sorted(sorted(spans, key=lambda span: span[0] - span[1])[:count - 1])
    edges = [0, *[v for span in spans for v in span], ink.shape[1]]
    parts = []
    for left, right in zip(edges[::2], edges[1::2]):
        box = _tight(ink[:, left:right])
        if box is None:
            return None
        x1, y1, x2, y2 = box
        parts.append(ink[y1:y2, left + x1:left + x2])
    return parts


def _bands(mask: np.ndarray) -> List[Tuple[int, int]]:
    rows = np.flatnonzero(mask.any(axis=1))
    if rows.size == 0:
        return []
    breaks = np.flatnonzero(np.diff(rows) > 1)
    bands = list(zip(rows[np.r_[0, breaks + 1]], rows[np.r_[breaks, rows.size - 1]] + 1))
    tallest = max(b - a for a, b in bands)
    merged: List[Tuple[int, int]] = []
    pending = None
    for top, bottom in bands:
        if pending is not None:
            top, pending = pending, None
        if bottom - top < tallest * 0.45:
            # Accents and dots belong to the next row, stray marks to the last.
            pending = top
            continue
        merged.append((top, bottom))
    if pending is not None and merged:
        merged[-1] = (merged[-1][0], bands[-1][1])
    return merged


def _row(area: np.ndarray, side: int) -> Optional[Tuple[np.ndarray, int]]:
    """Isolate one text row; return it with its vertical offset in ``area``.

    ``side`` columns at each edge were added to catch punctuation. Only marks
    staying within the row's height are taken from there, not bubble borders.
    """
    # Marks on the edge of the box that miss its middle belong to the scenery.
    count, labels, stats, _ = cv2.connectedComponentsWithStats((area > 0.5).astype(np.uint8))
    rows = area.shape[0]
    stray = [i for i in range(1, count)
             if (stats[i, 1] == 0 and stats[i, 1] + stats[i, 3] < rows * 0.35)
             or (stats[i, 1] + stats[i, 3] == rows and stats[i, 1] > rows * 0.65)]
    if stray:
        area = np.where(np.isin(labels, stray), 0, area).astype(np.float32)
    core = area[:, side:area.shape[1] - side]
    # Pieces of a neighbouring row reach into padded boxes: keep one band.
    bands = _bands(core > 0.5)
    if not bands:
        return None
    a, b = max(bands, key=lambda band: float(core[band[0]:band[1]].sum()))
    part = area[a:b].copy()
    if side:
        count, labels, stats, _ = cv2.connectedComponentsWithStats(
            (area > 0.3).astype(np.uint8), connectivity=8)
        height = b - a
        slack = max(1, int(height * 0.15))
        right_edge = area.shape[1] - side
        keep = np.zeros(count, bool)
        for index in range(1, count):
            x, y, w, h, _ = stats[index]
            within = y >= a - slack and y + h <= b + slack
            reaches_core = x < right_edge and x + w > side
            # No glyph spans the whole padded box; a clipped frame does.
            spans = y == 0 and y + h == area.shape[0]
            keep[index] = reaches_core or (within and not spans and w < height * 2)
        mask = keep[labels[a:b]] | (labels[a:b] == 0)
        # A frame crossing the row also crosses the columns meant for text.
        for index in range(1, count):
            x, y, w, h, _ = stats[index]
            if keep[index] and (y < a - slack or y + h > b + slack):
                outer = labels[a:b] == index
                outer[:, side:right_edge] = False
                mask[outer] = False
        part *= mask
    return part, a


def _frame_lines(mask: np.ndarray, row_height: float) -> np.ndarray:
    """Find thin straight runs too long to belong to lettering.

    Bubble frames and panel edges qualify; wide bright scenery does not.

    >>> mask = np.zeros((60, 60), bool)
    >>> mask[:, 5] = True
    >>> found = _frame_lines(mask, 10)
    >>> bool(found[:, 5].all()), bool(found[:, 30].any())
    (True, False)
    """
    source = mask.astype(np.uint8)
    thick = max(3, int(row_height * 0.6))
    found = np.zeros(mask.shape, bool)
    for length, size, across in ((row_height * 1.8, lambda n: (1, n), (thick, 1)),
                                 (row_height * 3.0, lambda n: (n, 1), (1, thick))):
        kernel = np.ones(size(max(5, int(length)))[::-1], np.uint8)
        runs = cv2.morphologyEx(source, cv2.MORPH_OPEN, kernel, borderValue=0)
        solid = cv2.morphologyEx(runs, cv2.MORPH_OPEN, np.ones(across[::-1], np.uint8), borderValue=0)
        lines = (runs > 0) & (solid == 0)
        # Take the antialiased rim with the line.
        found |= cv2.dilate(lines.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    return found


def _drop_scenery(alpha: np.ndarray) -> None:
    """Erase what shows through from behind the lettering, in place.

    >>> alpha = np.float32([[1, .9, .3, 0, .3, 0, .6, .6]])
    >>> _drop_scenery(alpha)
    >>> alpha.astype(float).round(1).tolist()
    [[1.0, 0.9, 0.3, 0.0, 0.0, 0.0, 0.0, 0.0]]
    """
    count, labels = cv2.connectedComponents((alpha > 0.5).astype(np.uint8))
    letters = np.zeros(alpha.shape, np.uint8)
    for label in range(1, count):
        blob = labels == label
        # Every letter reaches the full lettering colour somewhere.
        if np.percentile(alpha[blob], 90) >= 0.8:
            letters[blob] = 1
    # Faint values are only kept as the soft edge of a letter.
    alpha[cv2.dilate(letters, np.ones((3, 3), np.uint8)) == 0] = 0


def extract_source(image: np.ndarray, quads: Sequence, angle: float = 0.0) -> Optional[SourceSample]:
    """Separate the glyphs of an RGB page inside the detected line polygons.

    >>> extract_source(np.zeros((20, 20, 3), np.uint8), []) is None
    True
    """
    if image is None or not len(quads):
        return None
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    image = image[..., :3]
    polys = [np.asarray(q, np.float32).reshape(-1, 2) for q in quads]
    points = np.concatenate(polys)
    x1, y1 = points.min(axis=0)
    x2, y2 = points.max(axis=0)
    if x2 - x1 < 3 or y2 - y1 < 3:
        return None
    pad = int(max(48, (y2 - y1) * 0.25))  # exceeds any box widening
    bx1, by1 = max(int(x1) - pad, 0), max(int(y1) - pad, 0)
    bx2, by2 = min(int(x2) + pad, image.shape[1]), min(int(y2) + pad, image.shape[0])
    roi = image[by1:by2, bx1:bx2]
    if roi.size == 0:
        return None
    polys = [p - (bx1, by1) for p in polys]
    if angle:
        # Qt angles are clockwise, OpenCV angles counter-clockwise.
        center = (roi.shape[1] / 2, roi.shape[0] / 2)
        matrix = cv2.getRotationMatrix2D(center, float(angle), 1.0)
        cos, sin = abs(matrix[0, 0]), abs(matrix[0, 1])
        width = int(roi.shape[1] * cos + roi.shape[0] * sin)
        height = int(roi.shape[1] * sin + roi.shape[0] * cos)
        matrix[0, 2] += width / 2 - center[0]
        matrix[1, 2] += height / 2 - center[1]
        roi = cv2.warpAffine(roi, matrix, (width, height), flags=cv2.INTER_CUBIC,
                             borderMode=cv2.BORDER_REPLICATE)
        polys = [cv2.transform(p[None], matrix)[0] for p in polys]

    boxes = []
    for poly in polys:
        left, top = poly.min(axis=0)
        right, bottom = poly.max(axis=0)
        grow = max(3, int(round((bottom - top) * 0.2)))
        # Detectors often leave leading and trailing punctuation outside.
        side = int(max(grow, min(bottom - top, 40) * 0.9))
        boxes.append((max(int(left) - side, 0), max(int(top) - grow, 0),
                      min(int(np.ceil(right)) + side, roi.shape[1]),
                      min(int(np.ceil(bottom)) + grow, roi.shape[0]), side - grow))
    boxes.sort(key=lambda box: box[1])
    union = np.zeros(roi.shape[:2], np.uint8)
    for left, top, right, bottom, side in boxes:
        union[top:bottom, left + side:right - side] = 1
    inside = union.astype(bool)
    # The edge of a detected row is mostly background, whatever surrounds it.
    ring = cv2.dilate(union, np.ones((5, 5), np.uint8)).astype(bool) & ~cv2.erode(
        union, np.ones((5, 5), np.uint8)).astype(bool)
    if inside.sum() < 20:
        return None

    lab = cv2.cvtColor(roi, cv2.COLOR_RGB2LAB).astype(np.float32)
    data = lab[inside]
    cv2.setRNGSeed(0)
    _, _, centers = cv2.kmeans(
        data, 2, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5),
        3, cv2.KMEANS_PP_CENTERS)
    ring_data = lab[ring] if ring.any() else data
    distances = np.linalg.norm(ring_data[:, None] - centers[None], axis=2)
    background = int(np.bincount(distances.argmin(axis=1), minlength=2).argmax())
    bg, fg = centers[background], centers[1 - background]
    axis = fg - bg
    length = float(axis @ axis)
    if length < 400:  # no readable contrast
        return None
    alpha = ((lab - bg) @ axis) / length
    solid = alpha[inside & (alpha > 0.5)]
    if solid.size < 10:
        return None
    alpha = np.clip(alpha / max(float(np.percentile(solid, 80)), 0.5), 0, 1).astype(np.float32)
    wide = np.zeros(roi.shape[:2], bool)
    for left, top, right, bottom, _ in boxes:
        wide[top:bottom, left:right] = True
    row_height = float(np.median([np.ptp(p[:, 1]) for p in polys]))
    # Look for frames before cropping, while they still have their full length.
    frames = _frame_lines(alpha > 0.5, row_height)
    for poly in polys:  # lettering lies inside its detected polygon
        left, top = np.clip(poly.min(axis=0), 0, None).astype(int)
        right, bottom = np.ceil(poly.max(axis=0)).astype(int)
        frames[top:bottom, left:right] = False
    alpha[frames] = 0
    alpha[~wide] = 0
    _drop_scenery(alpha)

    if len(boxes) > 1:
        regions = boxes
    else:
        left, top, right, bottom, side = boxes[0]
        # A single polygon may hold several rows; rows outside it are noise.
        inner_top, inner_bottom = np.min(polys[0][:, 1]) - 1, np.max(polys[0][:, 1]) + 1
        # Leave a blank row around each band: _row() treats ink on the very
        # edge as scenery, which would cost "!!!" its dots.
        regions = [(left, max(top + a - 1, top), right, min(top + b + 1, bottom), side)
                   for a, b in _bands(alpha[top:bottom, left + side:right - side] > 0.5)
                   if inner_top <= top + (a + b) / 2 <= inner_bottom]

    lines: List[SourceLine] = []
    for left, top, right, bottom, side in regions:
        part = _row(alpha[top:bottom, left:right], side)
        if part is None:
            continue
        part, a = part
        box = _tight(part)
        if box is None:
            continue
        cx1, cy1, cx2, cy2 = box
        if cx2 - cx1 < 3 or cy2 - cy1 < 5:
            continue
        lines.append(SourceLine(part[cy1:cy2, cx1:cx2], left + cx1 + bx1, top + a + cy1 + by1))
    if not lines:
        return None

    core = inside & (alpha > 0.9)
    color = _snap_color(np.median(roi[core if core.any() else inside & (alpha > 0.5)], axis=0))
    line_height = float(np.median([line.ink.shape[0] for line in lines]))
    stroke_color, stroke_px = _outline(roi, lab, alpha > 0.4, fg, line_height)
    return SourceSample(lines, color, stroke_color, stroke_px)


def _outline(roi: np.ndarray, lab: np.ndarray, glyphs: np.ndarray, fill: np.ndarray,
             line_height: float) -> Tuple[Optional[List[int]], float]:
    """Report a thin, uniform band of a third colour following the glyphs."""
    limit = max(2, int(round(line_height * 0.2)))
    kernel = np.ones((3, 3), np.uint8)
    grown = glyphs.astype(np.uint8)
    rings = []
    for _ in range(limit + 4):
        wider = cv2.dilate(grown, kernel)
        rings.append(wider.astype(bool) & ~grown.astype(bool))
        grown = wider
    if limit < 2 or not all(ring.any() for ring in rings):
        return None, 0.0
    # The first ring is antialiasing, so the second one names the outline.
    reference = np.median(lab[rings[1]], axis=0)
    if np.linalg.norm(reference - fill) < 80:
        return None, 0.0
    width = 0
    for index in range(1, len(rings)):
        if np.mean(np.linalg.norm(lab[rings[index]] - reference, axis=1) < 30) < 0.75:
            break
        width = index + 1
    outer = np.median(lab[rings[-1]], axis=0)
    if width < 2 or width > limit or np.linalg.norm(outer - reference) < 45:
        return None, 0.0
    return _snap_color(np.median(roi[rings[1]], axis=0)), float(width)


def _qfont(candidate: Candidate, pixel_size: int, spacing_px: float = 0.0) -> QFont:
    font = QFont(candidate.qt_family)
    font.setPixelSize(pixel_size)
    font.setWeight(QFont.Weight(font_weight_to_qt(candidate.weight, qt6=shared.FLAG_QT6)))
    font.setItalic(candidate.italic)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if spacing_px:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing_px)
    return font


def _render(font: QFont, text: str) -> Optional[np.ndarray]:
    metrics = QFontMetricsF(font)
    margin = font.pixelSize()
    width = int(metrics.horizontalAdvance(text)) + 2 * margin
    height = int(metrics.height()) + 2 * margin
    if width <= 0 or height <= 0 or width > 20000:
        return None
    image = QImage(width, height, QImage.Format.Format_Grayscale8)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setFont(font)
    painter.setPen(QColor(255, 255, 255))
    painter.drawText(QPointF(margin, margin + metrics.ascent()), text)
    painter.end()
    bits = image.constBits()
    if hasattr(bits, 'setsize'):
        bits.setsize(image.sizeInBytes())
    gray = np.frombuffer(bits, np.uint8, image.sizeInBytes()).reshape(height, image.bytesPerLine())
    gray = gray[:, :width].astype(np.float32) / 255
    box = _tight(gray)
    if box is None:
        return None
    x1, y1, x2, y2 = box
    return gray[y1:y2, x1:x2].copy()


def _correlate(source: np.ndarray, rendered: np.ndarray) -> float:
    """Windowed correlation; small shifts absorb kerning and rounding drift."""
    height, width = source.shape
    a = cv2.GaussianBlur(cv2.copyMakeBorder(source, 3, 3, 3, 3, cv2.BORDER_CONSTANT), (0, 0), 0.6)
    b = cv2.GaussianBlur(cv2.copyMakeBorder(rendered, 3, 3, 3, 3, cv2.BORDER_CONSTANT), (0, 0), 0.6)
    step = max(int(height * 2.5), 16)
    total = weight = 0.0
    for start in range(0, width, step):
        end = min(start + step, width)
        if end - start < step // 3 and weight:
            break
        template = a[:, start:end + 6]
        area = b[:, max(start - 2, 0):min(end + 8, b.shape[1])]
        area = cv2.copyMakeBorder(area, 2, 2, 0, 0, cv2.BORDER_CONSTANT)
        if area.shape[1] < template.shape[1] or template.std() < 1e-3:
            continue
        result = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
        total += float(np.nan_to_num(result.max(), posinf=0, neginf=0)) * (end - start)
        weight += end - start
    return total / weight if weight else 0.0


def _score_line(line: SourceLine, text: str, candidate: Candidate,
                render: Callable[[Candidate, str], Optional[np.ndarray]],
                ) -> Optional[Tuple[float, float, float]]:
    """Return score, font size in page pixels and letter spacing multiplier.

    Words are compared separately where the gaps allow it, so that one bold or
    misread word cannot shift the rest of its row.
    """
    words = text.split()
    pieces = _words(line.ink, len(words))
    if pieces is None:
        pieces, words = [line.ink], [text]
    parts = []
    tallest = line.ink.shape[0]
    for piece, word in zip(pieces, words):
        rendered = render(candidate, word)
        if rendered is None:
            return None
        parts.append((piece, rendered, len(word)))
    # Dots and dashes say little about a typeface.
    solid = [p for p in parts if p[0].shape[0] >= tallest * 0.45 and p[0].shape[1] >= 4] or parts
    scale = float(np.median([piece.shape[0] / glyphs.shape[0] for piece, glyphs, _ in solid]))
    size = RENDER_PX * scale
    extra = float(np.median([
        (piece.shape[1] - glyphs.shape[1] * scale) / max(length - 1, 1) / size
        for piece, glyphs, length in solid
    ]))
    if not -0.15 < extra < 0.45:
        return None
    if abs(extra) < 0.03:
        extra = 0.0
    results = []
    for piece, glyphs, length in solid:
        height, width = piece.shape
        expected = glyphs.shape[1] * scale + max(length - 1, 0) * extra * size
        mismatch = abs(width - expected) / max(width, 1)
        if len(solid) == 1 and not 0.65 < width / max(expected, 1) < 1.5:
            return None
        resized = cv2.resize(glyphs, (width, height), interpolation=cv2.INTER_AREA)
        results.append((_correlate(piece, resized) - min(mismatch, 0.5), width))
    # Ignore the worst quarter: mixed emphasis, punctuation and OCR slips.
    results.sort(reverse=True)
    keep = results[:max(1, int(np.ceil(len(results) * 0.75)))]
    score = float(np.average([r[0] for r in keep], weights=[r[1] for r in keep]))
    return score - 0.35 * abs(extra), size, 1.0 + extra


def split_text(text: str, widths: Sequence[float], measure: Callable[[str], float]) -> List[str]:
    """Break text into rows whose relative widths follow the page.

    >>> split_text('aa bb cc', [5, 2], len)
    ['aa bb', 'cc']
    """
    words = text.split()
    rows = len(widths)
    if rows <= 1 or len(words) <= 1:
        return [' '.join(words)]
    rows = min(rows, len(words))
    widths = list(widths[:rows])
    total = measure(' '.join(words)) or 1.0
    scale = sum(widths) / total
    best: Dict[Tuple[int, int], Tuple[float, int]] = {(0, 0): (0.0, 0)}
    for row in range(1, rows + 1):
        for end in ([len(words)] if row == rows else range(row, len(words) - (rows - row) + 1)):
            options = []
            for start in range(row - 1, end):
                if (row - 1, start) not in best:
                    continue
                error = measure(' '.join(words[start:end])) * scale - widths[row - 1]
                options.append((best[row - 1, start][0] + error * error, start))
            if options:
                best[row, end] = min(options)
    result, end = [], len(words)
    for row in range(rows, 0, -1):
        start = best[row, end][1]
        result.append(' '.join(words[start:end]))
        end = start
    return result[::-1]


def lettering_features(sample: SourceSample) -> np.ndarray:
    """Small, contrast-normalized source glyphs, independent of OCR spelling."""
    glyphs = []
    for line in sample.lines:
        _, labels, stats, _ = cv2.connectedComponentsWithStats((line.ink > .7).astype(np.uint8))
        for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
            if h < 7 or h < line.size[1] * .4 or not .32 < w / h < 1.65 or area < 12:
                continue
            crop = line.ink[y:y+h, x:x+w] * (labels[y:y+h, x:x+w] == i)
            glyph = cv2.resize(crop, (12, 12), interpolation=cv2.INTER_LINEAR).ravel()
            glyph -= glyph.mean()
            norm = np.linalg.norm(glyph)
            if norm > 1:
                glyphs.append(np.r_[w, h, glyph / norm])
            if len(glyphs) >= 96:
                break
        if len(glyphs) >= 96:
            break
    return np.asarray(glyphs, np.float32).reshape(-1, 146)


def repeated_lettering(a: np.ndarray, b: np.ndarray) -> bool:
    """Require several distinct, closely matching shapes at the same size."""
    if len(a) > len(b):
        a, b = b, a
    if len(a) < 4:
        return False
    similarity = a[:, 2:] @ b[:, 2:].T
    dims = np.abs(a[:, None, :2] - b[None, :, :2])
    similarity[(dims > 1.5).any(axis=2)] = 0
    good = similarity.max(axis=1) >= .85
    # Repeating a single glyph (e.g. "AAAA!") is not independent evidence.
    distinct = []
    for glyph in a[good, 2:]:
        if all(glyph @ other < .8 for other in distinct):
            distinct.append(glyph)
    return good.mean() >= .45 and len(distinct) >= 4


def line_spacing_for(pitch: float, natural: float) -> float:
    """Express a row distance as a multiple of the font's own line height.

    >>> line_spacing_for(24, 20)
    1.2
    """
    return round(min(max(pitch / natural, 0.7), 2.5) * 20) / 20


class FontMatcher:
    """Search candidates; remember winners so repeated lettering stays fast."""

    reuse_known = True

    def __init__(self, families: Sequence[Sequence[Candidate]],
                 cancelled: Callable[[], bool] = lambda: False) -> None:
        # One group per family, the plain face first.
        self.families = [list(group) for group in families if group]
        self.cancelled = cancelled
        self._known: Dict[Candidate, int] = {}
        self._groups = {group[0]: group for group in self.families}
        self._coverage: Dict[Tuple[str, str], bool] = {}
        self._renders: Dict[Tuple[Candidate, str], Optional[np.ndarray]] = {}

    def _glyphs(self, candidate: Candidate, text: str) -> Optional[np.ndarray]:
        key = candidate, text
        if key not in self._renders:
            if candidate.path:
                from .font_library import render_file
                self._renders[key] = render_file(candidate, text, RENDER_PX)
            else:
                self._renders[key] = _render(_qfont(candidate, RENDER_PX), text)
        return self._renders[key]

    def _covers(self, candidate: Candidate, text: str) -> bool:
        if candidate.path:  # the index already picked faces by their letters
            return True
        chars = ''.join(sorted(set(''.join(text.split()))))
        key = candidate.qt_family, chars
        if key not in self._coverage:
            metrics = QFontMetricsF(_qfont(candidate, RENDER_PX))
            self._coverage[key] = all(metrics.inFontUcs4(ord(c)) for c in chars)
        return self._coverage[key]

    def _evaluate(self, sample: SourceSample, rows: Sequence[str], candidate: Candidate,
                  indices: Sequence[int]):
        results, weights = [], []
        for index in indices:
            result = _score_line(sample.lines[index], rows[index], candidate, self._glyphs)
            if result is not None:
                results.append(result)
                weights.append(sample.lines[index].size[0])
        # A stray mark may pose as a row; most rows still have to fit.
        if not results or len(results) * 2 < len(indices):
            return None
        score = float(np.average([r[0] for r in results], weights=weights))
        size = float(np.median([r[1] for r in results]))
        spacing = float(np.average([r[2] for r in results], weights=weights))
        return score, size, spacing

    def _rows(self, sample: SourceSample, text: str, candidate: Candidate) -> List[str]:
        if candidate.path:  # not loaded into Qt, which would measure a substitute
            from .font_library import file_advance
            try:
                measure = file_advance(candidate, RENDER_PX)
            except (OSError, ValueError, MemoryError):
                measure = len
        else:
            measure = QFontMetricsF(_qfont(candidate, RENDER_PX)).horizontalAdvance
        height = float(np.median([line.size[1] for line in sample.lines]))
        # A row set much larger holds fewer characters than its width suggests.
        widths = [line.size[0] * (height / line.size[1] if not 0.7 < line.size[1] / height < 1.35 else 1.0)
                  for line in sample.lines]
        return split_text(text, widths, measure)

    def _probes(self, group: Sequence[Candidate]) -> Sequence[Candidate]:
        """Faces of a family that decide whether it deserves a closer look."""
        return group[:1]

    def _refine(self, sample: SourceSample, texts: Sequence[str], group: Sequence[Candidate]):
        """Best (score, candidate, size, spacing) among the faces of a family."""
        best = None
        for candidate in group:
            penalty = (BOLD_MARGIN if candidate.weight != group[0].weight else 0.0) + (
                ITALIC_MARGIN if candidate.italic else 0.0)
            for text in texts:
                rows = self._rows(sample, text, candidate)
                count = min(len(rows), len(sample.lines))
                widest = sorted(range(count), key=lambda i: -sample.lines[i].size[0])[:3]
                result = self._evaluate(sample, rows, candidate, widest)
                if result is None:
                    continue
                score, size, spacing = result
                if best is None or score - penalty > best[0]:
                    best = score - penalty, candidate, size, spacing
                    chosen = text
            if best is not None:
                # Casing belongs to the text: the plain face has settled it.
                texts = [chosen]
        return best

    def match_regions(self, image: np.ndarray, regions: Sequence[Sequence[np.ndarray]], angle: float,
                      source_text: str, translation: str = '') -> Optional[Match]:
        """Match the first region set that fits well, else the best of all."""
        best = None
        for quads in regions:
            sample = extract_source(image, quads, angle)
            found = sample and self.match(sample, source_text, translation)
            if found and (best is None or found.score > best.score):
                best = found
            if best is not None and best.score >= CONFIDENT:
                break
        return best

    def match(self, sample: SourceSample, source_text: str, translation: str = '') -> Optional[Match]:
        # OCR often drops the space after a sentence.
        source = ' '.join(re.sub(r'([.!?,])(?=[^\W\d_])', r'\1 ', source_text).split())
        if not source:
            return None
        bare = ' '.join(w for w in source.split() if any(c.isalnum() for c in w)) or source
        texts = list(dict.fromkeys((source.upper(), source, bare.upper())))
        self._renders.clear()
        best = None
        winner = None
        tested = set()
        found: Dict[str, tuple] = {}

        def note(result) -> None:
            family = result[1].family
            if family not in found or result[0] > found[family][0]:
                found[family] = result

        # Accented letters of the translation do not matter here: the closest
        # typeface is wanted even if its accents still have to be drawn.
        # Check successful families first, before probing the entire system
        # for glyph coverage. Refit size, weight and slant per block.
        known = sorted(self._known, key=self._known.get, reverse=True)[:5] if self.reuse_known else []
        for key in known:
            if self.cancelled():
                return None
            tested.add(key)
            if not self._covers(key, source):
                continue
            result = self._refine(sample, texts, self._groups[key])
            if result:
                note(result)
            if result and (best is None or result[0] > best[0]):
                best, winner = result, key
                if best[0] >= 0.82:
                    break

        if best is None or best[0] < CONFIDENT:
            ranked = []
            for group in self.families:
                if self.cancelled():
                    return None
                if group[0] in tested or not self._covers(group[0], source):
                    continue
                score = None
                for candidate in self._probes(group):
                    for text in texts[:2]:
                        rows = self._rows(sample, text, candidate)
                        count = min(len(rows), len(sample.lines))
                        # One medium row is representative and cheap.
                        index = sorted(range(count), key=lambda i: sample.lines[i].size[0])[count // 2]
                        result = self._evaluate(sample, rows, candidate, [index])
                        if result and (score is None or result[0] > score):
                            score = result[0]
                if score is not None:
                    ranked.append((score, group))
            ranked.sort(key=lambda item: -item[0])
            for _, group in ranked[:SHORTLIST]:
                if self.cancelled():
                    return None
                result = self._refine(sample, texts, group)
                if result:
                    note(result)
                if result and (best is None or result[0] > best[0]):
                    best, winner = result, group[0]
        if best is None:
            return None

        self._renders.clear()
        score, candidate, size, spacing = best
        if score >= CONFIDENT:
            self._known[winner] = self._known.get(winner, 0) + 1
        others = sorted((r for r in found.values() if r[1].family != best[1].family), key=lambda r: -r[0])
        matches = [self.format_sample(sample, result[1], result[0], result[2], result[3])
                   for result in (best, *others[:4])]
        return replace(matches[0], alternatives=tuple(matches))

    @staticmethod
    def format_sample(sample, candidate, score, size, spacing):
        """Share lettering, but never copy another block's colour or layout."""
        size = max(1., float(round(size)))
        line_spacing, alignment, pitch = None, None, 0.0
        if len(sample.lines) > 1:
            tops = [line.top for line in sample.lines]
            pitch = float(np.median(np.diff(tops)))
            if candidate.path:
                from .font_library import file_line_height
                natural = file_line_height(candidate, max(int(size), 1))
            else:
                natural = QFontMetricsF(_qfont(candidate, max(int(size), 1))).height()
            line_spacing = line_spacing_for(pitch, natural)
            edges = np.array([[line.left, line.left + line.size[0] / 2, line.left + line.size[0]]
                              for line in sample.lines])
            spread = edges.std(axis=0)
            # Ties (equal rows) are centered, the usual comic lettering.
            alignment = 1 if spread[1] <= spread.min() + 1.5 else int(spread.argmin())
        return Match(
            candidate=replace(candidate), score=score, font_size=size,
            letter_spacing=round(spacing * 20) / 20, line_spacing=line_spacing,
            alignment=alignment, color=sample.color, stroke_color=sample.stroke_color,
            stroke_width=round(sample.stroke_px / size, 2) if sample.stroke_color else 0.0,
            pitch=pitch,
        )
