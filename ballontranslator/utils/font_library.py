"""Search a large folder of font files through a precomputed glyph index.

Loading thousands of fonts into Qt is impractical, so every face is drawn once
with Pillow and stored as small normalised glyph bitmaps. A query compares the
letters cut from the page with those bitmaps; only the best few faces are then
rendered and compared in detail by :class:`~.font_match.FontMatcher`.
Nothing here touches Qt, so it can run in a worker thread.
"""

from __future__ import annotations

from functools import lru_cache
import io
import json
import os
import os.path as osp
import re
import sys
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .font_match import Candidate, FontMatcher, Match, SourceSample, split_text
from .font_registry import _parse_os2_weight, _sfnt_offsets
from .logger import logger as LOGGER

CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789!?&'
CELL = 16
INDEX_PX = 48
SHARD = 1000
FONT_SUFFIXES = ('.ttf', '.otf', '.ttc')
SHORTLIST = 60
# Dingbat and icon fonts answer for Latin characters with pictures.
PICTURE_FONTS = re.compile(
    r'dingbat|wingding|webding|emoji|marlett|mdl2|fluent icons|awesome|symbols?\b|mt extra|d050000l',
    re.IGNORECASE)


def system_font_dirs() -> List[str]:
    """Return the operating system's font folders that exist.

    >>> all(osp.isdir(folder) for folder in system_font_dirs())
    True
    """
    home = osp.expanduser('~')
    if sys.platform == 'win32':
        folders = [osp.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts'),
                   osp.join(os.environ.get('LOCALAPPDATA', home), 'Microsoft', 'Windows', 'Fonts')]
    elif sys.platform == 'darwin':
        folders = ['/System/Library/Fonts', '/Library/Fonts', osp.join(home, 'Library/Fonts')]
    else:
        folders = ['/usr/share/fonts', '/usr/local/share/fonts', osp.join(home, '.fonts'),
                   osp.join(home, '.local/share/fonts')]
    return [folder for folder in folders if osp.isdir(folder)]


def list_fonts(folders: Iterable[str]) -> Dict[str, Tuple[int, int]]:
    """Map every font file below ``folders`` to its size and modification time."""
    found = {}
    for folder in folders:
        for root, _, names in os.walk(folder):
            for name in names:
                if name.startswith('._') or not name.lower().endswith(FONT_SUFFIXES):
                    continue
                path = osp.abspath(osp.join(root, name))
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                found[path] = (stat.st_size, stat.st_mtime_ns)
    return found


@lru_cache(maxsize=256)
def _font(path: str, face: int, size: int) -> ImageFont.FreeTypeFont:
    # Reading the bytes ourselves copes with any file name on Windows.
    with open(path, 'rb') as stream:
        data = io.BytesIO(stream.read())
    return ImageFont.truetype(data, size, index=face)


def _draw(font: ImageFont.FreeTypeFont, text: str) -> Optional[np.ndarray]:
    left, top, right, bottom = font.getbbox(text)
    width, height = int(right - left) + 8, int(bottom - top) + 8
    if width <= 8 or height <= 8 or width > 20000 or height > 2000:
        return None
    image = Image.new('L', (width, height), 0)
    ImageDraw.Draw(image).text((4 - left, 4 - top), text, fill=255, font=font)
    return _crop(np.asarray(image, np.float32) / 255)


def _crop(ink: np.ndarray) -> Optional[np.ndarray]:
    ys, xs = np.nonzero(ink > 0.5)
    if not xs.size:
        return None
    return ink[ys.min():ys.max() + 1, xs.min():xs.max() + 1].copy()


def render_file(candidate: Candidate, text: str, pixel_size: int) -> Optional[np.ndarray]:
    """Draw ``text`` with an unregistered face, faking bold and slant as Qt does."""
    try:
        font = _font(candidate.path, candidate.face, pixel_size)
        ink = _draw(font, text)
    except (OSError, ValueError, MemoryError):
        return None
    if ink is None:
        return None
    if candidate.synthetic_bold:
        grow = max(2, round(pixel_size / 32))
        ink = cv2.dilate(cv2.copyMakeBorder(ink, grow, grow, grow, grow, cv2.BORDER_CONSTANT),
                         np.ones((grow, grow), np.uint8))
    if candidate.synthetic_italic:
        ink = _shear(ink, 0.2)
    return _crop(ink)


def file_advance(candidate: Candidate, pixel_size: int) -> Callable[[str], float]:
    return _font(candidate.path, candidate.face, pixel_size).getlength


def file_line_height(candidate: Candidate, pixel_size: int) -> float:
    return float(sum(_font(candidate.path, candidate.face, pixel_size).getmetrics()))


def _shear(ink: np.ndarray, slant: float) -> np.ndarray:
    """Lean the top of ``ink`` to the right by ``slant`` pixels per row."""
    height, width = ink.shape
    shift = int(np.ceil(abs(slant) * height))
    matrix = np.float32([[1, -slant, max(slant, 0) * height], [0, 1, 0]])
    return cv2.warpAffine(ink, matrix, (width + shift, height), flags=cv2.INTER_LINEAR)


def _cell(ink: np.ndarray) -> np.ndarray:
    shrink = min(ink.shape) >= CELL
    resized = cv2.resize(ink, (CELL, CELL), interpolation=cv2.INTER_AREA if shrink else cv2.INTER_LINEAR)
    return np.clip(resized * 255, 0, 255).astype(np.uint8).reshape(-1)


def describe(path: str, face: int) -> Tuple[dict, np.ndarray, np.ndarray]:
    """Return a face's names, its glyph cells and their (aspect, height) pairs.

    Missing glyphs keep a zero aspect.
    """
    font = _font.__wrapped__(path, face, INDEX_PX)
    family, style = font.getname()
    cells = np.zeros((len(CHARS), CELL * CELL), np.uint8)
    geometry = np.zeros((len(CHARS), 2), np.float32)
    notdef = _draw(font, '\U0010fffd')
    for index, char in enumerate(CHARS):
        ink = _draw(font, char)
        if ink is None or (notdef is not None and ink.shape == notdef.shape
                           and np.array_equal(ink, notdef)):
            continue
        cells[index] = _cell(ink)
        geometry[index] = ink.shape[1] / ink.shape[0], ink.shape[0]
    capitals = geometry[:26, 1][geometry[:26, 1] > 0]
    if capitals.size:
        geometry[:, 1] /= float(np.median(capitals))
    return {'family': family or osp.splitext(osp.basename(path))[0], 'style': style or ''}, cells, geometry


def _weight(path: str, face: int, style: str) -> int:
    try:
        with open(path, 'rb') as stream:
            data = stream.read()
        weight = _parse_os2_weight(data, _sfnt_offsets(data)[face])
    except Exception:
        weight = None
    if not weight or not 100 <= weight <= 1000:
        weight = 700 if 'bold' in style.lower() else 400
    return int(weight)


def _read_json(path: str, default):
    try:
        with open(path, encoding='utf-8') as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def _write_json(path: str, value) -> None:
    with open(path + '.tmp', 'w', encoding='utf-8') as stream:
        json.dump(value, stream)
    os.replace(path + '.tmp', path)


def _shards(index_dir: str) -> List[str]:
    if not osp.isdir(index_dir):
        return []
    return sorted(osp.join(index_dir, name[:-5]) for name in os.listdir(index_dir)
                  if name.startswith('shard_') and name.endswith('.json'))


def build_index(index_dir: str, folders: Sequence[str],
                progress: Callable[[int, int], None] = lambda done, total: None,
                cancelled: Callable[[], bool] = lambda: False) -> Tuple[int, int]:
    """Add new or changed font files to the index; return (faces, unreadable).

    Finished shards are kept, so a cancelled or interrupted run resumes.
    """
    os.makedirs(index_dir, exist_ok=True)
    files = list_fonts(folders)
    _write_json(osp.join(index_dir, 'files.json'), {path: list(key) for path, key in files.items()})
    done = {}
    for shard in _shards(index_dir):
        for path, size, mtime in _read_json(shard + '.json', {}).get('files', []):
            done[path] = (size, mtime)
    # A file that killed the previous run is not tried again.
    marker = osp.join(index_dir, 'current.json')
    crashed = _read_json(marker, None)
    todo = [path for path, key in sorted(files.items()) if done.get(path) != key and path != crashed]

    entries, cells, geometry, handled = [], [], [], []
    number = len(_shards(index_dir))

    def flush() -> None:
        nonlocal number
        if not handled:
            return
        name = osp.join(index_dir, f'shard_{number:05d}')
        shape = (0, len(CHARS))
        np.save(name + '_cells.npy', np.stack(cells, axis=1) if cells else np.zeros((*shape[::-1], CELL * CELL), np.uint8))
        np.save(name + '_geom.npy', np.stack(geometry, axis=1) if geometry else np.zeros((len(CHARS), 0, 2), np.float32))
        # Written last: a shard exists only once its JSON does.
        _write_json(name + '.json', {'entries': entries, 'files': handled})
        number += 1
        for items in (entries, cells, geometry, handled):
            items.clear()

    for position, path in enumerate(todo):
        if cancelled():
            break
        progress(position, len(todo))
        _write_json(marker, path)
        size, mtime = files[path]
        faces = 8 if path.lower().endswith('.ttc') else 1
        for face in range(faces):
            try:
                names, glyphs, shape = describe(path, face)
            except Exception as error:
                if not face:
                    LOGGER.debug(f'Cannot index font {path}: {error}')
                break
            if PICTURE_FONTS.search(names['family']) or not (shape[:, 0] > 0).any():
                continue
            italic = any(word in names['style'].lower() for word in ('italic', 'oblique'))
            entries.append(dict(names, path=path, face=face, size=size, mtime=mtime,
                                weight=_weight(path, face, names['style']), italic=italic))
            cells.append(glyphs)
            geometry.append(shape)
        handled.append([path, size, mtime])
        if len(handled) >= SHARD:
            flush()
    flush()
    if osp.exists(marker):
        os.remove(marker)
    index = FontIndex.load(index_dir)
    readable = {entry['path'] for entry in index.entries}
    return len(index.entries), len(set(files) - readable)


class FontIndex:
    def __init__(self, entries: List[dict], cells: np.ndarray, geometry: np.ndarray) -> None:
        self.entries = entries
        self.cells = cells  # chars x faces x pixels
        self.geometry = geometry  # chars x faces x (aspect, height)

    @classmethod
    def load(cls, index_dir: str) -> 'FontIndex':
        """Load the faces of files still present in the last scanned folders."""
        live = {path: tuple(key) for path, key in _read_json(osp.join(index_dir, 'files.json'), {}).items()}
        entries, cells, geometry = [], [], []
        for shard in reversed(_shards(index_dir)):
            stored = _read_json(shard + '.json', {}).get('entries', [])
            keep = [i for i, entry in enumerate(stored)
                    if live.get(entry['path']) == (entry['size'], entry['mtime'])]
            if not keep:
                continue
            entries.extend(stored[i] for i in keep)
            cells.append(np.load(shard + '_cells.npy')[:, keep])
            geometry.append(np.load(shard + '_geom.npy')[:, keep])
        if not entries:
            return cls([], np.zeros((len(CHARS), 0, CELL * CELL), np.uint8),
                       np.zeros((len(CHARS), 0, 2), np.float32))
        return cls(entries, np.concatenate(cells, axis=1), np.concatenate(geometry, axis=1))

    def rank(self, glyphs: Sequence[Tuple[str, np.ndarray, float]], limit: int = SHORTLIST,
             excluded: Set[str] = frozenset(), preferred: Sequence[str] = (),
             include: Iterable[Tuple[str, int]] = ()) -> List[dict]:
        """Return the faces whose letters best resemble ``(char, ink, height)``.

        ``preferred`` folders win near ties, e.g. installed copies of a font.
        """
        if not glyphs or not self.entries:
            return []
        variants = []
        # Comic lettering is often slanted artificially; try it straightened too.
        for slant, penalty in ((0.0, 0.0), (-0.2, 0.01)):
            columns = []
            for char, ink, height in glyphs:
                if slant:
                    ink = _crop(_shear(ink, slant))
                    if ink is None:
                        continue
                index = CHARS.index(char)
                vector = _cell(ink).astype(np.float32)
                vector -= vector.mean()
                vector /= np.linalg.norm(vector) or 1.0
                cells = self.cells[index].astype(np.float32)
                cells -= cells.mean(axis=1, keepdims=True)
                norms = np.linalg.norm(cells, axis=1)
                norms[norms == 0] = 1.0
                aspect, relative = self.geometry[index, :, 0], self.geometry[index, :, 1]
                missing = aspect <= 0
                score = (cells @ vector) / norms
                score -= 0.3 * np.minimum(np.abs(np.log(np.where(missing, 1, aspect) * ink.shape[0]
                                                        / ink.shape[1])), 1.0)
                score -= 0.15 * np.minimum(np.abs(relative - height), 0.5)
                score[missing] = -0.5
                columns.append(score)
            if columns:
                table = np.stack(columns)
                # Ignore the worst quarter: segmentation and OCR slips.
                keep = max(1, int(np.ceil(len(columns) * 0.75)))
                variants.append(np.sort(table, axis=0)[-keep:].mean(axis=0) - penalty)
        total = np.max(variants, axis=0)
        if preferred:
            roots = tuple(osp.normcase(osp.abspath(folder)) + os.sep for folder in preferred)
            total = total + 0.002 * np.array(
                [osp.normcase(entry['path']).startswith(roots) for entry in self.entries])
        result, seen = [], set()
        include = set(include)
        order = np.argsort(-total, kind='stable')
        if include:
            wanted = [i for i in order if (self.entries[i]['path'], self.entries[i]['face']) in include]
            order = [*order[:limit * 4], *wanted]
        else:
            order = order[:limit * 4]
        for index in order:
            entry = self.entries[index]
            if len(result) >= limit and (entry['path'], entry['face']) not in include:
                continue
            key = entry['family'].casefold(), entry['style'].casefold()
            if key in seen or entry['family'].casefold() in excluded:
                continue
            seen.add(key)
            result.append(dict(entry, score=float(total[index])))
        return result


def _segments(ink: np.ndarray) -> List[Tuple[int, int, np.ndarray]]:
    """Cut a row into letters as ``(left, right, ink)``; marks join their letter."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats((ink > 0.5).astype(np.uint8), connectivity=8)
    groups: List[List[int]] = []
    spans: List[List[int]] = []
    for index in sorted(range(1, count), key=lambda i: stats[i, 0]):
        left, right = stats[index, 0], stats[index, 0] + stats[index, 2]
        if spans and min(right, spans[-1][1]) - left > 0.5 * min(right - left, spans[-1][1] - spans[-1][0]):
            groups[-1].append(index)
            spans[-1][1] = max(spans[-1][1], right)
        else:
            groups.append([index])
            spans.append([left, right])
    segments = []
    soft = cv2.dilate((ink > 0.5).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    for members, (left, right) in zip(groups, spans):
        mask = cv2.dilate(np.isin(labels, members).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        glyph = _crop(np.where(mask & soft, ink, 0).astype(np.float32))
        # Periods, commas and dashes say little about a typeface.
        if glyph is not None and glyph.shape[0] >= ink.shape[0] * 0.45:
            segments.append((int(left), int(right), glyph))
    return segments


def _split_touching(segments: list, wanted: int) -> list:
    """Cut the widest segments at their thinnest column until ``wanted`` remain."""
    segments = list(segments)
    while len(segments) < wanted:
        index = max(range(len(segments)), key=lambda i: segments[i][2].shape[1])
        left, right, glyph = segments[index]
        width = glyph.shape[1]
        if width < 8:
            break
        low, high = int(width * 0.3), int(width * 0.7)
        cut = low + int(np.argmin(glyph[:, low:high].sum(axis=0)))
        parts = [_crop(glyph[:, :cut]), _crop(glyph[:, cut:])]
        if parts[0] is None or parts[1] is None:
            break
        segments[index:index + 1] = [(left, left + cut, parts[0]), (left + cut, right, parts[1])]
    return segments


def source_glyphs(sample: SourceSample, text: str, limit: int = 40) -> List[Tuple[str, np.ndarray, float]]:
    """Pair the letters cut from the page with the recognised text.

    Words whose letter count cannot be reconciled are left out.

    >>> source_glyphs(SourceSample([], [0, 0, 0]), 'ABC')
    []
    """
    words = [word for word in (''.join(c for c in w if c in CHARS) for w in text.split()) if word]
    rows = [(line, _segments(line.ink)) for line in sample.lines]
    rows = [(line, segments) for line, segments in rows if segments]
    if not words or not rows:
        return []
    assigned = split_text(' '.join(words), [len(segments) for _, segments in rows],
                          lambda part: len(part.replace(' ', '')))
    result = []
    for (line, segments), row in zip(rows, assigned):
        row_words = row.split()
        if sum(map(len, row_words)) != len(segments) and len(row_words) > 1:
            gaps = sorted(range(1, len(segments)),
                          key=lambda i: segments[i - 1][1] - segments[i][0])[:len(row_words) - 1]
            edges = [0, *sorted(gaps), len(segments)]
            pieces = [segments[a:b] for a, b in zip(edges, edges[1:])]
        else:
            pieces = [segments]
            row_words = [''.join(row_words)]
        pairs = []
        for word, piece in zip(row_words, pieces):
            if piece and len(word) - 2 <= len(piece) < len(word):
                piece = _split_touching(piece, len(word))
            if len(piece) == len(word):
                pairs.extend((char, segment[2]) for char, segment in zip(word, piece))
        if pairs:
            height = float(np.median([ink.shape[0] for _, ink in pairs]))
            result.extend((char, ink, ink.shape[0] / height) for char, ink in pairs)
    # The biggest letters carry the most detail.
    result.sort(key=lambda item: -item[1].size)
    return result[:limit]


def face_group(entry: dict) -> List[Candidate]:
    """Offer a face as it is, then with the styles it lacks faked."""
    base = Candidate(entry['family'], entry['family'], entry['weight'], entry['italic'],
                     path=entry['path'], face=entry['face'])
    group = [base]
    bold = entry['weight'] < 600
    if not entry['italic']:
        group.append(Candidate(base.family, base.family, base.weight, True, base.path, base.face,
                               synthetic_italic=True))
    if bold:
        group.append(Candidate(base.family, base.family, 700, base.italic, base.path, base.face,
                               synthetic_bold=True))
    if bold and not entry['italic']:  # shouted words are often both
        group.append(Candidate(base.family, base.family, 700, True, base.path, base.face,
                               synthetic_bold=True, synthetic_italic=True))
    return group


class LibraryMatcher(FontMatcher):
    """Let the index choose which faces deserve the detailed comparison."""

    # Every shortlisted face is compared: a merely good earlier winner must
    # not hide a closer one in a large library.
    reuse_known = False
    # How much the letter-by-letter index result counts beside the detailed one.
    index_weight = 1.0
    reuse_bonus = 0.1

    def __init__(self, index: FontIndex, cancelled: Callable[[], bool] = lambda: False,
                 excluded: Sequence[str] = (), preferred: Sequence[str] = ()) -> None:
        super().__init__([], cancelled)
        self.index = index
        self.excluded = {name.casefold() for name in excluded}
        self.preferred = list(preferred)
        self._winners: Dict[str, List[Candidate]] = {}
        self._offsets: Dict[Tuple[str, int], float] = {}

    def _probes(self, group):
        # The last variant is the boldest and most slanted one. Probing only
        # the upright regular would drop the right family for shouted words.
        return group if len(group) < 2 else (group[0], group[-1])

    def _refine(self, sample: SourceSample, texts, group):
        result = super()._refine(sample, texts, group)
        if result is None:
            return None
        return (result[0] + self._offsets.get((group[0].path, group[0].face), 0.0), *result[1:])

    def match(self, sample: SourceSample, source_text: str, translation: str = '') -> Optional[Match]:
        found: Dict[Tuple[str, int], dict] = {}
        source = ' '.join(re.sub(r'([.!?,])(?=[^\W\d_])', r'\1 ', source_text).split())
        winners = {(g[0].path, g[0].face): g for g in self._winners.values()}
        evidence = 0
        for text in dict.fromkeys((source.upper(), source)):
            glyphs = source_glyphs(sample, text)
            evidence = max(evidence, len(glyphs))
            limit = SHORTLIST if text == source.upper() else SHORTLIST // 3
            for entry in self.index.rank(glyphs, limit, self.excluded, self.preferred,
                                         include=winners):
                key = entry['path'], entry['face']
                if key not in found or entry['score'] > found[key]['score']:
                    found[key] = entry
        groups = [face_group(entry) for entry in found.values()]
        groups += [group for key, group in winners.items() if key not in found]
        top = max((entry['score'] for entry in found.values()), default=0.0)
        self._offsets = {key: self.index_weight * (entry['score'] - top) for key, entry in found.items()}
        # A few letters prove little; lettering usually repeats within a book.
        doubt = max(0.0, 1.0 - evidence / 20)
        for key in winners:
            self._offsets[key] = self._offsets.get(key, 0.0) + self.reuse_bonus * doubt
        self.families = groups
        match = super().match(sample, source_text, translation)
        if match is not None:
            for group in groups:
                if (group[0].path, group[0].face) == (match.candidate.path, match.candidate.face):
                    self._winners[match.candidate.family] = group
        return match
