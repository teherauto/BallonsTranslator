"""Interactive, page-local balloons. Only committed geometry belongs to the project."""

from dataclasses import replace
from math import atan2, degrees, hypot, cos, sin, pi
from typing import TYPE_CHECKING
from uuid import uuid4

from qtpy.QtCore import QPointF, QRectF, Qt, QObject, Signal
from qtpy.QtGui import QColor, QPainterPath, QPainterPathStroker, QPen, QTransform
from qtpy.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGraphicsPathItem,
    QSpinBox,
    QComboBox,
    QInputDialog,
    QMessageBox,
)

try:
    from qtpy.QtGui import QUndoCommand
except ImportError:
    from qtpy.QtWidgets import QUndoCommand

from ballontranslator.utils.config import pcfg
from ballontranslator.utils.speech_bubble import SpeechBubble, BUBBLE_KINDS, STYLE_FIELDS
from ballontranslator.utils.bubble_shape import BubbleShape
from ballontranslator.utils.textblock import TextBlock
from ballontranslator.utils.fontformat import TextAlignment, VerticalAlignment
from .image_edit import ImageEditMode
from .text_engine.shape_control import CONTROL_ITEM_DATA_KEY

if TYPE_CHECKING:
    from .text_engine.item import TextBlkItem


def rotate(p: QPointF, angle: float) -> QPointF:
    return QTransform().rotate(angle).map(p)


def center(b: SpeechBubble) -> QPointF:
    return QPointF(b.x + b.w / 2, b.y + b.h / 2)


def transform_body(b: SpeechBubble, c: QPointF, w: float, h: float, angle: float) -> SpeechBubble:
    tip = QPointF(b.tx, b.ty)
    body = replace(b, x=c.x() - w / 2, y=c.y() - h / 2, w=w, h=h, angle=angle)
    if not b.locked:
        offset = tip - center(b)
        if (w, h) != (b.w, b.h) and not offset.isNull():
            # Keep the protruding length rather than letting a larger body
            # swallow a free tail. A pinned tip stays at its page coordinate.
            axis = offset / hypot(offset.x(), offset.y())
            old = reach(body_path(b), center(b), axis)
            new = reach(body_path(body), c, rotate(axis, angle - b.angle))
            offset += axis * (new - old)
        tip = c + rotate(offset, angle - b.angle)
    tails = []
    for x, y, width, curve, lightning in b.tails:
        extra = transform_body(replace(b, tx=x, ty=y, tails=()), c, w, h, angle)
        tails.append((extra.tx, extra.ty, width, curve, lightning))
    return replace(body, tx=tip.x(), ty=tip.y(), tails=tuple(tails))


CORNER_KEYS = ((-1, -1), (1, -1), (1, 1), (-1, 1))
UNIT_RECT = ((0, 0), (1, 0), (1, 1), (0, 1))


def move_corner(b: SpeechBubble, index: int, delta: QPointF) -> SpeechBubble:
    """Refit the local frame without moving the other three page-space vertices."""
    points = [QPointF(x * b.w, y * b.h) for x, y in b.corners or UNIT_RECT]
    points[index] += rotate(delta, -b.angle)
    xs, ys = zip(*((p.x(), p.y()) for p in points))
    left, top = min(xs), min(ys)
    w, h = max(xs) - left, max(ys) - top
    if min(w, h) < 8:
        return b
    corners = tuple(((x - left) / w, (y - top) / h) for x, y in zip(xs, ys))
    c = center(b) + rotate(QPointF(left + (w - b.w) / 2, top + (h - b.h) / 2), b.angle)
    try:
        return replace(b, x=c.x() - w / 2, y=c.y() - h / 2, w=w, h=h,
                       corners=() if corners == UNIT_RECT else corners)
    except ValueError:
        return b  # Reject a crossed or collapsed preview.


def quad_path(corners: tuple, w: float, h: float, radius: float) -> QPainterPath:
    points = [QPointF(x * w, y * h) for x, y in corners]
    path = QPainterPath()
    for i, p in enumerate(points):
        incoming, outgoing = points[i - 1] - p, points[(i + 1) % 4] - p
        a, d = hypot(incoming.x(), incoming.y()), hypot(outgoing.x(), outgoing.y())
        r = min(radius, a / 2, d / 2)
        start = p + incoming * (r / a)
        if i:
            path.lineTo(start)
        else:
            path.moveTo(start)
        if r:
            path.quadTo(p, p + outgoing * (r / d))
    path.closeSubpath()
    return path


def body_path(b: SpeechBubble) -> QPainterPath:
    c = center(b)
    body = QPainterPath()
    rect = QRectF(b.x, b.y, b.w, b.h)
    if b.kind == 'speech_ellipse':
        body.addEllipse(rect)
    elif b.kind in ('speech_thought', 'speech_shout'):
        thought = b.kind == 'speech_thought'
        count = 12 if thought else 18
        def point(i: float, radius: float) -> QPointF:
            a = i * 2 * pi / count
            return c + QPointF(cos(a) * b.w, sin(a) * b.h) * (radius / 2)
        inner = .87 if thought else .73
        body.moveTo(point(0, inner))
        for i in range(count):
            if thought:
                body.quadTo(point(i + .5, 1.16), point(i + 1, inner))
            else:
                body.lineTo(point(i + .5, 1 if i % 2 else .92))
                body.lineTo(point(i + 1, inner))
        body.closeSubpath()
    elif b.corners:
        body = quad_path(b.corners, b.w, b.h, b.radius).translated(b.x, b.y)
    else:
        radius = min(b.radius, b.w / 2, b.h / 2)
        body.addRoundedRect(rect, radius, radius)
    return QTransform().translate(c.x(), c.y()).rotate(b.angle).translate(-c.x(), -c.y()).map(body)


def reach(body: QPainterPath, start: QPointF, axis: QPointF) -> float:
    """Distance along a unit ray from inside a convex balloon to its border."""
    bounds = body.boundingRect()
    lo, hi = 0.0, bounds.width() + bounds.height()
    for _ in range(22):
        mid = (lo + hi) / 2
        if body.contains(start + axis * mid):
            lo = mid
        else:
            hi = mid
    return lo


def text_shape(b: SpeechBubble) -> BubbleShape:
    """Flow inside the body, excluding the tail, scallops, outline and spikes."""
    factor = {'speech_thought': .86, 'speech_shout': .71}.get(b.kind, 1)
    w, h = (max(2., n * factor - b.border - 4) for n in (b.w, b.h))
    frame = QRectF(0, 0, w, h)
    frame.moveCenter(center(b))
    path = QPainterPath()
    unit = QRectF(0, 0, 1, 1)
    if b.kind == 'speech_rect':
        radius = min(max(0, b.radius - (b.w - w) / 2), w / 2, h / 2)
        if b.corners:
            path = QTransform.fromScale(1 / w, 1 / h).map(quad_path(b.corners, w, h, radius))
        elif not radius:
            return BubbleShape.rectangle(frame.getRect())
        else:
            path.addRoundedRect(unit, radius / w, radius / h)
    else:
        path.addEllipse(unit)
    points = [path.elementAt(i) for i in range(path.elementCount())]
    nodes = []
    i = 0
    while i < len(points):
        p = points[i]
        if p.isCurveTo():
            nodes[-1][4:] = [p.x, p.y]
            ctrl, end = points[i + 1:i + 3]
            nodes.append([end.x, end.y, ctrl.x, ctrl.y, end.x, end.y])
            i += 3
        else:
            nodes.append([p.x, p.y] * 3)
            i += 1
    if nodes[-1][:2] == nodes[0][:2]:
        nodes[0][2:4] = nodes.pop()[2:4]
    return BubbleShape(frame.getRect(), nodes)


def connection_tip(target: SpeechBubble, x: float, y: float) -> QPointF:
    tip = center(target) + rotate(QPointF(x * target.w, y * target.h), target.angle)
    return tip if body_path(target).contains(tip) else center(target)


def bridge(body: QPainterPath, c: QPointF, tip: QPointF, width: float, curve: float,
           lightning: bool, target: SpeechBubble) -> tuple[QPainterPath, dict]:
    """Stroke a constant-width centerline into both bodies before merging their outlines."""
    d = tip - c
    if d.isNull() or body.contains(tip):
        return QPainterPath(), {'tip': tip}
    axis = d / hypot(d.x(), d.y())
    normal = QPointF(-axis.y(), axis.x())
    root = c + axis * reach(body, c, axis)
    span = tip - root
    length = hypot(span.x(), span.y())
    bend = normal * (curve * length / 100)
    mid = (root + tip + bend) / 2
    half = min(width / 2, .42 * min(target.w, target.h),
               .9 * reach(body, c, normal), .9 * reach(body, c, -normal))
    line = QPainterPath(c)
    line.lineTo(root)
    if lightning:
        zig = normal * min(half, length * .18)
        line.lineTo(mid - span * .14 + zig)
        line.lineTo(mid + span * .14 - zig)
        line.lineTo(tip)
    else:
        line.quadTo(mid + bend / 2, tip)
    stroker = QPainterPathStroker()
    stroker.setWidth(max(.01, half * 2))
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    controls = {'tip': tip, 'curve': mid}
    for key, sign in (('left', -1), ('right', 1)):
        start = c + normal * (sign * half)
        controls[key] = start + axis * reach(body, start, axis)
    return stroker.createStroke(line), controls


def geometry(b: SpeechBubble, scale: float = 1, targets: dict | None = None) -> tuple[QPainterPath, dict]:
    """Intersect parallel rays with the rotated body to attach both tail edges."""
    c = center(b)
    body = body_path(b)
    handles = {
        (i, j): c + rotate(QPointF(i * b.w / 2, j * b.h / 2), b.angle)
        for i in (-1, 0, 1)
        for j in (-1, 0, 1)
        if i or j
    }
    if b.kind == 'speech_rect' and b.corners:
        for key, (x, y) in zip(CORNER_KEYS, b.corners):
            handles[key] = c + rotate(QPointF((x - .5) * b.w, (y - .5) * b.h), b.angle)
        for i, key in enumerate(((0, -1), (1, 0), (0, 1), (-1, 0))):
            handles[key] = (handles[CORNER_KEYS[i]] + handles[CORNER_KEYS[(i + 1) % 4]]) / 2
    handles['rotate'] = handles[0, -1] + rotate(QPointF(0, -24 / scale), b.angle)
    if not b.tail:
        return body, handles
    path = body
    links = {i: (targets[uid], x, y) for i, uid, x, y in b.connections if targets and uid in targets}
    primary = (b.tx, b.ty, b.width, b.curve, b.lightning)
    for i, (x, y, width, curve, lightning) in enumerate((primary, *b.tails)):
        if i in links:
            target, u, v = links[i]
            tail, controls = bridge(body, c, connection_tip(target, u, v), width, curve, lightning, target)
        else:
            tail, controls = tail_path(body, c, QPointF(x, y), width, curve, b, lightning)
        if not tail.isEmpty():
            path = path.united(tail)
        handles.update({f'{i}:{key}' if i else key: p for key, p in controls.items()})
    return path, handles


def page_paths(records: list[SpeechBubble], previous: list[QPainterPath] | None = None,
               changed: int = -1) -> tuple[list[QPainterPath], list[QPainterPath]]:
    """Keep separate hit areas but paint a chain with its first member's outline and fill."""
    targets = {b.bubble_id: b for b in records}
    if previous is None:
        hits = [geometry(b, targets=targets)[0] for b in records]
    else:
        # During a drag only this body and incoming bridges can change shape.
        hits = previous.copy()
        dest = records[changed].bubble_id
        for i, b in enumerate(records):
            if i == changed or any(link[1] == dest for link in b.connections):
                hits[i] = geometry(b, targets=targets)[0]
    paths = hits.copy()
    neighbors = {uid: set() for uid in targets}
    for b in records:
        if b.tail:
            for _, uid, _, _ in b.connections:
                if uid in targets:
                    neighbors[b.bubble_id].add(uid)
                    neighbors[uid].add(b.bubble_id)
    indices = {b.bubble_id: i for i, b in enumerate(records)}
    for i, b in enumerate(records):
        pending = list(neighbors.pop(b.bubble_id, ()))
        while pending:
            uid = pending.pop()
            if uid not in neighbors:
                continue
            pending.extend(neighbors.pop(uid))
            j = indices[uid]
            paths[i] = paths[i].united(paths[j])
            paths[j] = QPainterPath()
    return paths, hits


def tail_path(body: QPainterPath, c: QPointF, tip: QPointF, width: float, curve: float,
              b: SpeechBubble, lightning: bool) -> tuple[QPainterPath, dict]:
    handles = {'tip': tip}
    if body.contains(tip) or tip == c:
        return QPainterPath(), handles
    d = tip - c
    axis = d / hypot(d.x(), d.y())
    normal = QPointF(-axis.y(), axis.x())
    limit = {'speech_shout': .35, 'speech_thought': .43}.get(b.kind, .46)
    half = min(width / 2, min(b.w, b.h) * limit)
    if b.kind == 'speech_rect' and b.corners:
        # Both parallel rays must start inside even when a side tilts inward.
        half = min(half, .98 * reach(body, c, normal), .98 * reach(body, c, -normal))

    def edge(offset: float) -> QPointF:
        start = c + normal * offset
        return start + axis * reach(body, start, axis)

    left = handles['left'] = edge(-half)
    right = handles['right'] = edge(half)
    root = edge(0)
    bend = normal * (curve / 100 * hypot(tip.x() - root.x(), tip.y() - root.y()))
    handles['curve'] = (root + tip + bend) / 2
    if lightning:
        # Keep the two notches in the tail's local frame. The bend handle
        # shifts the waist without moving the attachment or the pinned tip.
        along = tip - root
        length = max(.001, hypot(along.x(), along.y()))
        across = normal * min(half, length * .43)
        waist = handles['curve']
        # Shear each segment toward its own endpoint; translating all four
        # corners equally would collapse the point at high curvature.
        step = min(.16, half / length)
        upper, lower = (along + bend) * step, (along - bend) * step
        bolt = QPainterPath(left)
        bolt.lineTo(waist + upper * .52 - across * 1.32)
        bolt.lineTo(waist + lower * .18 + across * .08)
        bolt.lineTo(tip)
        bolt.lineTo(waist - lower * .55 + across * 1.32)
        bolt.lineTo(waist - upper * .20 - across * .08)
        bolt.lineTo(right)
        bolt.lineTo(c)
        bolt.closeSubpath()
        return bolt, handles
    if b.kind == 'speech_thought':
        dots = QPainterPath()
        distance = hypot(tip.x() - root.x(), tip.y() - root.y())
        for t in (.24, .67, 1.):
            r = min(half, distance * .22) * (1.12 - .75 * t)
            dots.addEllipse(root + (tip - root) * t + bend * (2 * t * (1 - t)), r, r)
        dots.setFillRule(Qt.FillRule.WindingFill)
        return dots, handles
    tail = QPainterPath(left)
    tail.quadTo((left + tip) / 2 + bend, tip)
    tail.quadTo((right + tip) / 2 + bend, right)
    tail.lineTo(c)
    tail.closeSubpath()
    # A single outline avoids a line across the base of the tail.
    return tail, handles


class BubbleEdit(QUndoCommand):
    def __init__(self, editor, records: list, selection: int, create: bool = False) -> None:
        super().__init__(editor.tr('Edit speech bubble'))
        self.editor = editor
        self.page = editor.canvas.imgtrans_proj.current_img
        self.before_index = editor.index
        self.after_index = selection
        self.slot = selection if selection >= 0 else editor.index
        self.old = editor.records[self.slot] if len(records) <= len(editor.records) else None
        self.new = records[self.slot] if len(records) >= len(editor.records) else None
        self.incoming = {
            b.bubble_id: b.connections for b in editor.records
            if self.new is None and any(link[1] == self.old.bubble_id for link in b.connections)
        }
        self.create = create
        self.detached = None
        self.previous = None
        self.paired = bool(self.new and self.new.text_id)
        if self.paired and self.old and self.old.text_id == self.new.text_id:
            # Changing a tail or paint alone must not reset manual text formatting.
            self.paired = any(getattr(self.new, k) != getattr(self.old, k)
                              for k in ('x', 'y', 'w', 'h', 'angle', 'kind', 'radius', 'border', 'corners'))
        if self.paired and not create:
            item = editor.linked(self.new)
            if item is not None:
                self.previous = (item.blk.bubble_shape, item.blk.bubble_layout,
                                 item.absBoundingRect(qrect=True), item.rotation(), item.blk.bubble_group)

    def apply(self, forward: bool) -> None:
        project = self.editor.canvas.imgtrans_proj
        if project.current_img != self.page:
            return
        before, after = (self.old, self.new) if forward else (self.new, self.old)
        records = self.editor.records.copy()
        offset = QPointF()
        if before and after and before.text_id and before.text_id == after.text_id:
            # A text-mode move may have happened since this drawing command.
            offset = center(records[self.slot]) - center(before)
            if not offset.isNull():
                after = transform_body(after, center(after) + offset, after.w, after.h, after.angle)
        records[self.slot:self.slot + int(before is not None)] = [] if after is None else [after]
        for i, b in enumerate(records):
            if b.bubble_id in self.incoming:
                links = self.incoming[b.bubble_id]
                if forward:
                    links = tuple(link for link in links if link[1] != self.old.bubble_id)
                records[i] = replace(b, connections=links)
        if records:
            project.speech_bubbles[self.page] = records
        else:
            project.speech_bubbles.pop(self.page, None)
        index = self.after_index if forward else self.before_index
        self.editor.refresh(index if self.editor.active() else -1)
        if not self.paired:
            return
        manager = self.editor.manager
        item = self.editor.linked(self.new)
        if self.create:
            if forward and item is None:
                if self.detached:
                    item, pair = self.detached
                    item.idx = pair.idx = len(manager.textblk_item_list)
                    manager.recoverTextblkItemList([item], [pair])
                    self.detached = None
                else:
                    item = self.editor.create_text(self.new)
            elif not forward and item is not None:
                pair = manager.pairwidget_list[item.idx]
                # Never discard a translation entered in the independent text history.
                if item.document().isEmpty() and not pair.e_source.toPlainText():
                    self.detached = item, pair
                    manager.deleteTextblkItemList([item], [pair])
                self.editor.text_touched = True
                return
        if item is None:
            return
        if forward:
            self.editor.fit(item, after)
        elif self.previous:
            shape, enabled, rect, angle, group = self.previous
            if not offset.isNull():
                rect = rect.translated(offset)
                if shape:
                    shape = shape.translated(offset.x(), offset.y())
            item.setAngle(angle)
            item.set_bubble_shape(shape, enabled, rect)
            item.blk.bubble_group = group
        self.editor.text_touched = True

    def redo(self) -> None:
        self.apply(True)

    def undo(self) -> None:
        self.apply(False)


class SpeechBubbleEditor(QObject):
    selection_changed = Signal(bool)
    styles_changed = Signal()
    tail_selected = Signal(int)

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.canvas = canvas
        self.manager = None
        self.text_touched = False
        self.moving_text = None
        self.items = []
        self.hit_paths = []
        self.chain_preview = False
        self.index = -1
        self.clipboard = None
        self.drag = None
        self.handles = {}
        self.preview = self.item(1)
        self.guides = [self.item(2), self.item(3), self.item(4)]

    def item(self, z: int) -> QGraphicsPathItem:
        item = QGraphicsPathItem(self.canvas.drawingLayer)
        item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        item.setZValue(z)
        if z:
            item.setData(CONTROL_ITEM_DATA_KEY, True)
            item.hide()
        return item

    @property
    def records(self) -> list:
        project = self.canvas.imgtrans_proj
        if project is None or not project.img_valid:
            return []
        return project.speech_bubbles.get(project.current_img, [])

    def active(self) -> bool:
        return (
            self.canvas.drawMode()
            and self.canvas.image_edit_mode == ImageEditMode.ShapeFillTool
            and pcfg.drawpanel.shape_fill_shape in BUBBLE_KINDS
        )

    def selected(self) -> bool:
        return self.active() and 0 <= self.index < len(self.records)

    def refresh(self, index: int = -1) -> None:
        self.cancel()
        records = self.records
        while len(self.items) > len(records):
            self.canvas.removeItem(self.items.pop())
        while len(self.items) < len(records):
            self.items.append(self.item(0))
        self.paint_page(records)
        self.select(index)

    def paint_page(self, records: list[SpeechBubble], changed: int = -1) -> None:
        paths, self.hit_paths = page_paths(records, self.hit_paths if changed >= 0 else None, changed)
        for item, b, path in zip(self.items, records, paths):
            self.paint(item, b, path)

    def paint(self, item: QGraphicsPathItem, b: SpeechBubble, path: QPainterPath) -> None:
        color = QColor(b.fill)
        color.setAlpha(b.alpha)
        pen = QPen(QColor(b.stroke), b.border) if b.border else QPen(Qt.PenStyle.NoPen)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        item.setPen(pen)
        item.setBrush(color)
        item.setPath(path)
        item.show()

    def select(self, index: int) -> None:
        self.index = index
        self.update_guides()
        self.selection_changed.emit(self.selected())

    def update_guides(self) -> None:
        self.draw_guides(
            geometry(self.records[self.index], self.canvas.scale_factor,
                     {b.bubble_id: b for b in self.records})[1] if self.selected() else {}
        )

    def draw_guides(self, handles: dict) -> None:
        self.handles = handles
        for guide in self.guides:
            guide.hide()
        if not handles:
            return
        frame, boxes, dots = (QPainterPath() for _ in range(3))
        frame.moveTo(handles[-1, -1])
        for key in ((1, -1), (1, 1), (-1, 1), (-1, -1)):
            frame.lineTo(handles[key])
        frame.moveTo(handles[0, -1])
        frame.lineTo(handles['rotate'])
        r = 4 / self.canvas.scale_factor
        for key, p in handles.items():
            if isinstance(key, tuple):
                boxes.addRect(QRectF(p.x() - r, p.y() - r, 2 * r, 2 * r))
            else:
                dots.addEllipse(p, r, r)
        for guide, path, color in zip(self.guides, (frame, boxes, dots), ('transparent', 'white', '#ffad35')):
            pen = QPen(QColor('#1877cf'), 1)
            pen.setCosmetic(True)
            guide.setPen(pen)
            guide.setBrush(QColor(color))
            guide.setPath(path)
            guide.show()

    def cancel(self) -> bool:
        if self.drag is None:
            return False
        self.drag = None
        if self.moving_text:
            item, pos = self.moving_text
            item.setPos(pos)
            self.moving_text = None
        self.preview.hide()
        if self.chain_preview:
            self.chain_preview = False
            self.paint_page(self.records)
        if 0 <= self.index < len(self.items):
            self.items[self.index].show()
        self.update_guides()
        return True

    def clear(self) -> None:
        self.cancel()
        self.select(-1)

    def commit(self, records: list, index: int, create: bool = False) -> None:
        if records != self.records:
            self.canvas.push_draw_command(BubbleEdit(self, records, index, create))

    def linked(self, b: SpeechBubble) -> 'TextBlkItem | None':
        if b.text_id and self.manager is not None:
            return next((it for it in self.manager.textblk_item_list if it.blk.speech_text_id == b.text_id), None)
        return None

    def create_text(self, b: SpeechBubble) -> 'TextBlkItem':
        shape = text_shape(b)
        x, y, w, h = shape.frame
        fmt = self.manager.formatpanel.global_format.deepcopy()
        fmt.alignment = TextAlignment.Center
        fmt.vertical_alignment = VerticalAlignment.Center
        block = TextBlock([x, y, x+w, y+h], _bounding_rect=list(shape.frame), fontformat=fmt,
                          angle=b.angle, bubble_shape=shape, bubble_layout=True, speech_text_id=b.text_id)
        block.set_lines_by_xywh(list(shape.frame))
        return self.manager.addTextBlock(block, preserve_layout=True)

    @staticmethod
    def fit(item: 'TextBlkItem', b: SpeechBubble) -> None:
        shape = text_shape(b)
        item.blk.bubble_group = None
        item.setAngle(b.angle)
        item.set_bubble_shape(shape, True, QRectF(*shape.frame))
        item._old_pos = item.pos()

    def follow_text(self, item: 'TextBlkItem') -> None:
        """Text move commands own their undo, so do not push a second draw command."""
        for i, b in enumerate(self.records):
            if b.text_id == item.blk.speech_text_id:
                c = item.absBoundingRect(qrect=True).center()
                if (c - center(b)).manhattanLength() > .001:
                    moved = transform_body(b, c, b.w, b.h, b.angle)
                    self.records[i] = moved
                    if i < len(self.items):
                        if any(record.connections for record in self.records):
                            self.paint_page(self.records, i)
                            self.update_guides()
                        else:
                            self.hit_paths[i] = geometry(moved)[0]
                            self.paint(self.items[i], moved, self.hit_paths[i])
                    if item.blk.bubble_shape:
                        item.blk.bubble_shape = replace(item.blk.bubble_shape, frame=tuple(item.absBoundingRect()))
                break

    def assign(self, b: SpeechBubble, item: 'TextBlkItem | None' = None) -> None:
        if self.manager is None:
            return
        if item is not None and not item.blk.speech_text_id:
            item.blk.speech_text_id = uuid4().hex
        key = item.blk.speech_text_id if item is not None else uuid4().hex
        records = self.records.copy()
        records[self.index] = replace(b, text_id=key)
        self.commit(records, self.index, create=item is None)

    def choose_text(self, b: SpeechBubble) -> None:
        taken = {r.text_id for r in self.records if r.text_id}
        choices = {}
        for item in self.manager.textblk_item_list:
            if item.blk.speech_text_id not in taken:
                label = item.toPlainText() or self.manager.pairwidget_list[item.idx].e_source.toPlainText()
                choices[f'{item.idx+1}. {" ".join(label.split())[:64]}'] = item
        if not choices:
            QMessageBox.information(self.canvas.gv, self.tr('Speech bubble'), self.tr('No unlinked text boxes.'))
            return
        nearest = min(choices, key=lambda k: (choices[k].absBoundingRect(qrect=True).center() - center(b)).manhattanLength())
        label, ok = QInputDialog.getItem(self.canvas.gv, self.tr('Link text box'), self.tr('Text box'),
                                         list(choices), list(choices).index(nearest), False)
        if ok and label in choices:
            self.assign(b, choices[label])

    def change(self, value: SpeechBubble) -> None:
        records = self.records.copy()
        records[self.index] = value
        self.commit(records, self.index)

    def set_lightning(self, index: int, enabled: bool) -> None:
        if not self.selected() or self.drag is not None:
            return
        b = self.records[self.index]
        if index == 0:
            self.change(replace(b, lightning=enabled))
        elif 0 < index <= len(b.tails):
            tails = list(b.tails)
            tails[index - 1] = (*tails[index - 1][:4], enabled)
            self.change(replace(b, tails=tuple(tails)))

    def apply_saved_style(self, name: str) -> None:
        style = pcfg.drawpanel.bubble_styles.get(name)
        if style is not None and self.selected() and self.drag is None:
            self.change(replace(self.records[self.index], **style))

    def action(self, action: str) -> bool:
        if not self.active() or not self.canvas.imgtrans_proj.img_valid or self.drag is not None:
            return False
        if action == 'paste':
            b = self.clipboard
            if b is None:
                return False
        elif self.selected():
            b = self.records[self.index]
        else:
            return False
        if action in ('duplicate', 'paste'):
            copy = transform_body(replace(b, locked=False, text_id=''), center(b) + QPointF(12, 12), b.w, b.h, b.angle)
            copy = replace(copy, locked=b.locked, bubble_id=uuid4().hex, connections=())
            self.commit(self.records + [copy], len(self.records))
        elif action == 'copy':
            self.clipboard = b
        elif action == 'delete':
            self.commit(self.records[: self.index] + self.records[self.index + 1 :], -1)
        elif action == 'style':
            self.change(replace(b, **self.style()))
        elif action == 'unlink':
            self.change(replace(b, text_id=''))
        elif action in ('new_text', 'link') and self.manager is not None:
            if self.linked(b) is not None:
                QMessageBox.information(self.canvas.gv, self.tr('Speech bubble'), self.tr('Unlink the current text box first.'))
            elif action == 'new_text':
                self.assign(b)
            else:
                self.choose_text(b)
        elif action == 'save_style':
            name, ok = QInputDialog.getText(self.canvas.gv, self.tr('Save style'), self.tr('Style name'))
            name = name.strip()
            if ok and name:
                styles = pcfg.drawpanel.bubble_styles
                if name in styles and QMessageBox.question(self.canvas.gv, self.tr('Save style'),
                        self.tr('Overwrite existing style?')) != QMessageBox.StandardButton.Yes:
                    return False
                styles[name] = {k: getattr(b, k) for k in STYLE_FIELDS}
                self.styles_changed.emit()
        elif action == 'delete_style':
            styles = pcfg.drawpanel.bubble_styles
            if not styles:
                QMessageBox.information(self.canvas.gv, self.tr('Speech bubble'), self.tr('No saved styles.'))
                return False
            name, ok = QInputDialog.getItem(self.canvas.gv, self.tr('Bubble styles'), self.tr('Style name'), sorted(styles), 0, False)
            if ok and name in styles and QMessageBox.question(
                self.canvas.gv, self.tr('Bubble styles'), self.tr('Delete this style?')
            ) == QMessageBox.StandardButton.Yes:
                del styles[name]
                self.styles_changed.emit()
        elif action == 'add_tail':
            if not b.tail:
                self.change(replace(b, tail=True))
            elif len(b.tails) < 15:
                angle = 125 + len(b.tails) * 73
                tip = center(b) + rotate(QPointF(.95 * b.w * cos(angle*pi/180), .95 * b.h * sin(angle*pi/180)), b.angle)
                self.change(replace(b, tails=(*b.tails, (tip.x(), tip.y(), b.width, b.curve, b.lightning))))
                self.tail_selected.emit(len(b.tails) + 1)
        elif action == 'remove_tail':
            self.change(replace(b, tails=b.tails[:-1], tail=bool(b.tails),
                                connections=tuple(link for link in b.connections if link[0] < len(b.tails))))
        elif action == 'edit':
            self.edit(b)
        else:
            return False
        return True

    @staticmethod
    def style() -> dict:
        cfg = pcfg.drawpanel
        return dict(
            fill=cfg.shape_fill_color,
            alpha=cfg.shape_fill_alpha,
            stroke=cfg.shape_border_color,
            border=cfg.shape_border_width if cfg.shape_border_enabled else 0,
        )

    def press(self, p: QPointF, ctrl: bool = False) -> None:
        if self.drag is not None:
            return
        hits = [(p - v).manhattanLength() for v in self.handles.values()]
        if hits and min(hits) < 9 / self.canvas.scale_factor:
            op = list(self.handles)[hits.index(min(hits))]
            if ctrl and op in CORNER_KEYS and self.records[self.index].kind == 'speech_rect':
                op = CORNER_KEYS.index(op)
            if isinstance(op, str) and op != 'rotate':
                self.tail_selected.emit(int(op.split(':')[0]) if ':' in op else 0)
        else:
            hits = [i for i in reversed(range(len(self.hit_paths))) if self.hit_paths[i].contains(p)]
            self.select(next((i for i in hits if body_path(self.records[i]).contains(p)), hits[0] if hits else -1))
            op = 'move' if self.index >= 0 else 'new'
        self.drag = (op, p)
        if op == 'move':
            item = self.linked(self.records[self.index])
            if item is not None:
                self.moving_text = item, item.pos()

    def move(self, p: QPointF) -> SpeechBubble | None:
        op, start = self.drag
        delta = p - start
        if op == 'new':
            rect = QRectF(start, p).normalized()
            if min(rect.width(), rect.height()) < 8 or not rect.intersects(self.canvas.baseLayer.rect()):
                self.preview.hide()
                self.draw_guides({})
                return None
            x, y, w, h = rect.getRect()
            ty = y + h * 1.45
            if ty > self.canvas.baseLayer.rect().bottom():
                ty = y - h * 0.45
            b = SpeechBubble(
                pcfg.drawpanel.shape_fill_shape,
                x,
                y,
                w,
                h,
                x + w * 0.75,
                ty,
                width=min(10000, max(3, min(w, h) * 0.32)),
                **self.style(),
            )
        else:
            b = self.records[self.index]
            original = b
            extra = None
            if isinstance(op, str) and ':' in op:
                number, op = op.split(':')
                extra = int(number) - 1
                x, y, width, curve, lightning = b.tails[extra]
                b = replace(b, tx=x, ty=y, width=width, curve=curve, lightning=lightning, tails=())
            c = center(b)
            tip = QPointF(b.tx, b.ty)
            tail_index = 0 if extra is None else extra + 1
            links = original.connections
            if op in ('left', 'right', 'curve'):
                for index, uid, u, v in links:
                    if index == tail_index:
                        target = next((t for t in self.records if t.bubble_id == uid), None)
                        if target is not None:
                            tip = connection_tip(target, u, v)
                            b = replace(b, tx=tip.x(), ty=tip.y())
            if self.moving_text:
                item, pos = self.moving_text
                item.setPos(pos + delta)
            if delta.isNull():
                return original
            if isinstance(op, int):
                b = move_corner(b, op, delta)
            elif op == 'move':
                b = transform_body(b, c + delta, b.w, b.h, b.angle)
            elif op == 'rotate':
                angle = degrees(atan2(p.x() - c.x(), c.y() - p.y()))
                if b.kind == 'speech_rect' and b.corners:
                    angle += b.angle - degrees(atan2(start.x() - c.x(), c.y() - start.y()))
                    angle = (angle + 180) % 360 - 180
                b = transform_body(b, c, b.w, b.h, angle)
            elif op == 'tip':
                links = tuple(link for link in links if link[0] != tail_index)
                for target in reversed(self.records):
                    if target is not original and body_path(target).contains(p):
                        local = rotate(p - center(target), -target.angle)
                        links += ((tail_index, target.bubble_id, local.x() / target.w, local.y() / target.h),)
                        break
                b = replace(b, tx=p.x(), ty=p.y())
            elif op in ('left', 'right', 'curve'):
                d = tip - c
                n = QPointF(-d.y(), d.x()) / max(0.001, hypot(d.x(), d.y()))
                if op == 'curve':
                    base = geometry(replace(b, curve=0))[1].get('curve', (c + tip) / 2)
                    curve = (
                        100
                        * QPointF.dotProduct(p - base, n)
                        / max(1, hypot(tip.x() - base.x(), tip.y() - base.y()))
                    )
                    b = replace(b, curve=max(-100, min(100, curve)))
                else:
                    b = replace(b, width=max(1, min(10000, 2 * abs(QPointF.dotProduct(p - c, n)))))
            else:
                i, j = op
                local = rotate(delta, -b.angle)
                w, h = max(8, b.w + i * local.x()), max(8, b.h + j * local.y())
                shift = rotate(QPointF(i * (w - b.w) / 2, j * (h - b.h) / 2), b.angle)
                b = transform_body(b, c + shift, w, h, b.angle)
            if extra is not None:
                tails = list(original.tails)
                tails[extra] = (b.tx, b.ty, b.width, b.curve, b.lightning)
                b = replace(original, tails=tuple(tails))
            if op == 'tip':
                b = replace(b, connections=links)
        if op != 'new' and (self.chain_preview or b.connections or original.connections or
                            any(link[1] == b.bubble_id for t in self.records for link in t.connections)):
            self.chain_preview = True
            self.preview.hide()
            records = self.records.copy()
            records[self.index] = b
            self.paint_page(records, self.index)
            self.draw_guides(geometry(b, self.canvas.scale_factor, {t.bubble_id: t for t in records})[1])
        else:
            if op != 'new':
                self.items[self.index].hide()
            path, handles = geometry(b, self.canvas.scale_factor)
            self.paint(self.preview, b, path)
            self.draw_guides(handles)
        return b

    def release(self, p: QPointF) -> None:
        op, _ = self.drag
        result = self.move(p)
        self.cancel()
        if result is not None:
            if op == 'new':
                create = pcfg.drawpanel.bubble_auto_text and self.manager is not None
                if create:
                    result = replace(result, text_id=uuid4().hex)
                self.commit(self.records + [result], len(self.records), create=create)
            else:
                self.change(result)

    def edit(self, b: SpeechBubble) -> None:
        dialog = QDialog(self.canvas.gv)
        dialog.setWindowTitle(self.tr('Speech bubble'))
        layout = QFormLayout(dialog)
        kind = QComboBox(dialog)
        kind.addItem(self.tr('Elliptical bubble'), 'speech_ellipse')
        kind.addItem(self.tr('Rectangular bubble'), 'speech_rect')
        kind.addItem(self.tr('Thought bubble'), 'speech_thought')
        kind.addItem(self.tr('Shout bubble'), 'speech_shout')
        kind.setCurrentIndex(kind.findData(b.kind))
        layout.addRow(self.tr('Shape'), kind)
        d = QPointF(b.tx, b.ty) - center(b)
        direction = degrees(atan2(d.y(), d.x()))
        axis = rotate(QPointF(1, 0), direction)
        length = max(0, hypot(d.x(), d.y()) - reach(body_path(b), center(b), axis))
        values = dict(vars(b), length=length, direction=direction)
        boxes = {}
        for key, label, low, high in (
            ('w', self.tr('Width (px)'), 8, 10000000),
            ('h', self.tr('Height (px)'), 8, 10000000),
            ('angle', self.tr('Rotation (°)'), -360, 360),
            ('radius', self.tr('Corner radius (px)'), 0, 10000),
            ('width', self.tr('Tail width (px)'), 1, 10000),
            ('curve', self.tr('Curvature (%)'), -100, 100),
            ('length', self.tr('Tail length (px)'), 0, 1000000),
            ('direction', self.tr('Tail angle (°)'), -180, 180),
        ):
            box = boxes[key] = QSpinBox(dialog)
            box.setRange(low, high)
            box.setValue(round(values[key]))
            box.setObjectName(key)
            layout.addRow(label, box)
        tail = QCheckBox(self.tr('Show tail'), dialog)
        tail.setChecked(b.tail)
        lock = QCheckBox(self.tr('Pin tip to page'), dialog)
        lock.setChecked(b.locked)
        layout.addRow(tail)
        layout.addRow(lock)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr('Cancel'))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        try:
            if dialog.exec_():
                changes = {k: box.value() for k, box in boxes.items() if box.value() != round(values[k])}
                body = transform_body(
                    replace(b, locked=lock.isChecked()),
                    center(b),
                    changes.pop('w', b.w),
                    changes.pop('h', b.h),
                    changes.pop('angle', b.angle),
                )
                polar_edit = 'length' in changes or 'direction' in changes
                angle = changes.pop('direction', direction + (0 if body.locked else body.angle - b.angle))
                length = changes.pop('length', length)
                body = replace(body, kind=kind.currentData(), tail=tail.isChecked(), **changes)
                if polar_edit:
                    axis = rotate(QPointF(1, 0), angle)
                    tip = center(body) + axis * (reach(body_path(body), center(body), axis) + length)
                    body = replace(body, tx=tip.x(), ty=tip.y(),
                                   connections=tuple(link for link in body.connections if link[0] != 0))
                self.change(body)
        finally:
            dialog.deleteLater()
