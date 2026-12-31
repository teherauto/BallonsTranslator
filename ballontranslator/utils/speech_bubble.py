"""Page-space dialogue balloons, independent of OCR text-flow outlines."""

from dataclasses import dataclass, field, fields, replace
from uuid import uuid4
from math import isfinite
import re

from .logger import logger as LOGGER

BUBBLE_KINDS = ('speech_ellipse', 'speech_rect', 'speech_thought', 'speech_shout')
STYLE_FIELDS = ('kind', 'fill', 'alpha', 'stroke', 'border', 'radius', 'width', 'curve', 'tail', 'lightning', 'corners')


@dataclass(frozen=True)
class SpeechBubble:
    kind: str
    x: float
    y: float
    w: float
    h: float
    tx: float
    ty: float
    width: float = 30
    curve: float = 0
    radius: float = 12
    angle: float = 0
    locked: bool = False
    tail: bool = True
    fill: str = '#ffffff'
    alpha: int = 255
    stroke: str = '#000000'
    border: int = 3
    text_id: str = ''
    # Additional page-space tips: x, y, width, bend, lightning. V2 omitted the last flag.
    tails: tuple = ()
    lightning: bool = False
    # Clockwise vertices in the unrotated unit frame, starting at top left.
    corners: tuple = ()
    bubble_id: str = field(default_factory=lambda: uuid4().hex)
    # Tail index, destination ID and relative position in its unrotated frame.
    connections: tuple = ()

    def __post_init__(self) -> None:
        if not isinstance(self.bubble_id, str) or not re.fullmatch('[a-f0-9]{32}', self.bubble_id):
            raise ValueError('invalid bubble id')
        if not isinstance(self.connections, (tuple, list)) or len(self.connections) > 16:
            raise ValueError('invalid connections')
        seen = set()
        for link in self.connections:
            if (not isinstance(link, (tuple, list)) or len(link) != 4 or
                    type(link[0]) is not int or not 0 <= link[0] <= 15 or link[0] in seen or
                    not isinstance(link[1], str) or not re.fullmatch('[a-f0-9]{32}', link[1]) or
                    link[1] == self.bubble_id or
                    any(type(v) not in (float, int) or not -1 <= v <= 1 for v in link[2:])):
                raise ValueError('invalid tail connection')
            seen.add(link[0])
        object.__setattr__(self, 'connections', tuple(map(tuple, self.connections)))
        if self.kind not in BUBBLE_KINDS:
            raise ValueError('unknown balloon type')
        if not isinstance(self.corners, (list, tuple)) or len(self.corners) not in (0, 4):
            raise ValueError('invalid corner list')
        if self.corners:
            if any(not isinstance(p, (list, tuple)) or len(p) != 2 or
                   any(type(v) not in (float, int) or not 0 <= v <= 1 for v in p)
                   for p in self.corners):
                raise ValueError('invalid corner coordinates')
            points = tuple(map(tuple, self.corners))
            # Tail rays need an interior origin and a convex boundary.
            for i, (x, y) in enumerate(points):
                u, v = points[i - 1]
                for a, b in (points[i - 2], (.5, .5)):
                    if (x - u) * (b - v) - (y - v) * (a - u) < .001:
                        raise ValueError('invalid quadrilateral')
            object.__setattr__(self, 'corners', points)
        else:
            object.__setattr__(self, 'corners', ())
        if not isinstance(self.text_id, str) or self.text_id and not re.fullmatch('[a-f0-9]{32}', self.text_id):
            raise ValueError('invalid text link')
        if not isinstance(self.tails, (list, tuple)) or len(self.tails) > 15:
            raise ValueError('invalid tail list')
        if type(self.lightning) is not bool:
            raise ValueError('invalid lightning flag')
        normalized = []
        for tip in self.tails:
            if not isinstance(tip, (list, tuple)) or len(tip) not in (4, 5) or any(
                type(v) not in (int, float) or not -1e7 <= v <= 1e7 for v in tip[:4]
            ) or not 1 <= tip[2] <= 10000 or abs(tip[3]) > 100:
                raise ValueError('invalid extra tail')
            if len(tip) == 5 and type(tip[4]) is not bool:
                raise ValueError('invalid extra lightning flag')
            normalized.append(tuple(tip) if len(tip) == 5 else (*tip, False))
        object.__setattr__(self, 'tails', tuple(normalized))
        for value in (
            self.x,
            self.y,
            self.w,
            self.h,
            self.tx,
            self.ty,
            self.width,
            self.curve,
            self.radius,
            self.angle,
        ):
            if type(value) not in (int, float) or abs(value) > 1e7 or not isfinite(value):
                raise ValueError('invalid balloon geometry')
        if min(self.w, self.h) < 8 or not 1 <= self.width <= 10000 or not 0 <= self.radius <= 10000:
            raise ValueError('invalid balloon size')
        if abs(self.curve) > 100 or abs(self.angle) > 360:
            raise ValueError('invalid balloon angle or curvature')
        if type(self.locked) is not bool or type(self.tail) is not bool:
            raise ValueError('invalid balloon flags')
        if type(self.alpha) is not int or not 0 <= self.alpha <= 255:
            raise ValueError('invalid balloon opacity')
        if type(self.border) is not int or not 0 <= self.border <= 1000:
            raise ValueError('invalid balloon border')
        for color in (self.fill, self.stroke):
            if not isinstance(color, str) or not re.fullmatch('#[0-9a-fA-F]{6}', color):
                raise ValueError('invalid balloon color')


def load_styles(data: object) -> dict:
    result = {}
    if not isinstance(data, dict):
        LOGGER.warning('Ignoring invalid speech bubble styles')
        return result
    for name, style in data.items():
        try:
            if isinstance(style, dict):
                style = {'lightning': False, 'corners': (), **style}
            if not isinstance(name, str) or not name.strip() or not isinstance(style, dict) or set(style) != set(STYLE_FIELDS):
                raise ValueError('invalid style fields')
            corners = style.pop('corners')
            base = SpeechBubble(x=0, y=0, w=10, h=10, tx=5, ty=20, **style)
            try:
                style['corners'] = replace(base, corners=corners).corners
            except ValueError as exc:
                LOGGER.warning('Ignoring corners for bubble style %r: %s', name, exc)
                style['corners'] = ()
            result[name] = style
        except (ValueError, TypeError) as exc:
            LOGGER.warning('Ignoring invalid bubble style %r: %s', name, exc)
    return result


def load_speech_bubbles(data: object) -> dict:
    """Keep valid siblings even if one optional drawing record is broken."""
    result = {}
    if not isinstance(data, dict):
        LOGGER.warning('Ignoring invalid speech_bubbles collection')
        return result
    known = {f.name for f in fields(SpeechBubble)}
    for page, records in data.items():
        if not isinstance(records, list):
            LOGGER.warning('Ignoring invalid speech bubbles for %s', page)
            continue
        links = set()
        ids = set()
        for record in records:
            try:
                if not isinstance(record, dict):
                    raise ValueError('expected a record')
                if record.keys() - known:
                    LOGGER.warning('Ignoring unknown speech bubble fields for %s', page)
                values = {k: v for k, v in record.items() if k in known}
                extras = {k: values.pop(k) for k in (
                    'text_id', 'tails', 'lightning', 'corners', 'bubble_id', 'connections'
                ) if k in values}
                for key, value in extras.items():
                    try:
                        SpeechBubble(**values, **{key: value})
                        if key == 'text_id' and value and value in links:
                            raise ValueError('duplicate text link')
                        if key == 'bubble_id' and value in ids:
                            raise ValueError('duplicate bubble id')
                        values[key] = value
                    except (TypeError, ValueError) as exc:
                        LOGGER.warning('Ignoring %s for %s: %s', key, page, exc)
                bubble = SpeechBubble(**values)
                links.add(bubble.text_id)
                ids.add(bubble.bubble_id)
            except (ValueError, TypeError) as exc:
                LOGGER.warning('Ignoring invalid speech bubble for %s: %s', page, exc)
                continue
            result.setdefault(page, []).append(bubble)
        for i, bubble in enumerate(result.get(page, [])):
            valid = tuple(link for link in bubble.connections if link[1] in ids and link[0] <= len(bubble.tails))
            if valid != bubble.connections:
                LOGGER.warning('Ignoring missing tail destinations on %s', page)
                result[page][i] = replace(bubble, connections=valid)
    return result
