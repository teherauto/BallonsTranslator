"""Page-space dialogue balloons, independent of OCR text-flow outlines."""

from dataclasses import dataclass, fields
from math import isfinite
import re

from .logger import logger as LOGGER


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

    def __post_init__(self) -> None:
        if self.kind not in ('speech_ellipse', 'speech_rect'):
            raise ValueError('unknown balloon type')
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
        for record in records:
            try:
                if not isinstance(record, dict):
                    raise ValueError('expected a record')
                if record.keys() - known:
                    LOGGER.warning('Ignoring unknown speech bubble fields for %s', page)
                bubble = SpeechBubble(**{k: v for k, v in record.items() if k in known})
            except (ValueError, TypeError) as exc:
                LOGGER.warning('Ignoring invalid speech bubble for %s: %s', page, exc)
                continue
            result.setdefault(page, []).append(bubble)
    return result
