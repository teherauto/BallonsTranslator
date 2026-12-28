"""Interactive, page-local balloons. Only committed geometry belongs to the project."""

from dataclasses import replace
from math import atan2, degrees, hypot

from qtpy.QtCore import QPointF, QRectF, Qt, QObject, Signal
from qtpy.QtGui import QColor, QPainterPath, QPen, QTransform
from qtpy.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGraphicsPathItem,
    QSpinBox,
    QComboBox,
)

try:
    from qtpy.QtGui import QUndoCommand
except ImportError:
    from qtpy.QtWidgets import QUndoCommand

from ballontranslator.utils.config import pcfg
from ballontranslator.utils.speech_bubble import SpeechBubble
from .image_edit import ImageEditMode
from .text_engine.shape_control import CONTROL_ITEM_DATA_KEY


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
    return replace(body, tx=tip.x(), ty=tip.y())


def body_path(b: SpeechBubble) -> QPainterPath:
    c = center(b)
    body = QPainterPath()
    rect = QRectF(b.x, b.y, b.w, b.h)
    if b.kind == 'speech_ellipse':
        body.addEllipse(rect)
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


def geometry(b: SpeechBubble, scale: float = 1) -> tuple[QPainterPath, dict]:
    """Intersect parallel rays with the rotated body to attach both tail edges."""
    c = center(b)
    body = body_path(b)
    handles = {
        (i, j): c + rotate(QPointF(i * b.w / 2, j * b.h / 2), b.angle)
        for i in (-1, 0, 1)
        for j in (-1, 0, 1)
        if i or j
    }
    handles['rotate'] = c + rotate(QPointF(0, -b.h / 2 - 24 / scale), b.angle)
    if not b.tail:
        return body, handles
    tip = handles['tip'] = QPointF(b.tx, b.ty)
    if body.contains(tip) or tip == c:
        return body, handles
    d = tip - c
    axis = d / hypot(d.x(), d.y())
    normal = QPointF(-axis.y(), axis.x())
    half = min(b.width / 2, min(b.w, b.h) * 0.46)

    def edge(offset: float) -> QPointF:
        start = c + normal * offset
        return start + axis * reach(body, start, axis)

    left = handles['left'] = edge(-half)
    right = handles['right'] = edge(half)
    root = edge(0)
    bend = normal * (b.curve / 100 * hypot(tip.x() - root.x(), tip.y() - root.y()))
    handles['curve'] = (root + tip + bend) / 2
    tail = QPainterPath(left)
    tail.quadTo((left + tip) / 2 + bend, tip)
    tail.quadTo((right + tip) / 2 + bend, right)
    tail.lineTo(c)
    tail.closeSubpath()
    # A single outline avoids a line across the base of the tail.
    return body.united(tail), handles


class BubbleEdit(QUndoCommand):
    def __init__(self, editor, records: list, selection: int) -> None:
        super().__init__(editor.tr('Edit speech bubble'))
        self.editor = editor
        self.page = editor.canvas.imgtrans_proj.current_img
        self.before = editor.records, editor.index
        self.after = records, selection

    def apply(self, records: list, index: int) -> None:
        project = self.editor.canvas.imgtrans_proj
        if records:
            project.speech_bubbles[self.page] = records
        else:
            project.speech_bubbles.pop(self.page, None)
        if project.current_img == self.page:
            self.editor.refresh(index if self.editor.active() else -1)

    def redo(self) -> None:
        self.apply(*self.after)

    def undo(self) -> None:
        self.apply(*self.before)


class SpeechBubbleEditor(QObject):
    selection_changed = Signal(bool)

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.canvas = canvas
        self.items = []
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
            and pcfg.drawpanel.shape_fill_shape in ('speech_rect', 'speech_ellipse')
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
        for item, b in zip(self.items, records):
            self.paint(item, b)
        self.select(index)

    def paint(self, item: QGraphicsPathItem, b: SpeechBubble) -> None:
        path, handles = geometry(b, self.canvas.scale_factor)
        color = QColor(b.fill)
        color.setAlpha(b.alpha)
        pen = QPen(QColor(b.stroke), b.border) if b.border else QPen(Qt.PenStyle.NoPen)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        item.setPen(pen)
        item.setBrush(color)
        item.setPath(path)
        item.show()
        if item is self.preview:
            self.draw_guides(handles)

    def select(self, index: int) -> None:
        self.index = index
        self.update_guides()
        self.selection_changed.emit(self.selected())

    def update_guides(self) -> None:
        self.draw_guides(
            geometry(self.records[self.index], self.canvas.scale_factor)[1] if self.selected() else {}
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
        self.preview.hide()
        if 0 <= self.index < len(self.items):
            self.items[self.index].show()
        self.update_guides()
        return True

    def clear(self) -> None:
        self.cancel()
        self.select(-1)

    def commit(self, records: list, index: int) -> None:
        if records != self.records:
            self.canvas.push_draw_command(BubbleEdit(self, records, index))

    def change(self, value: SpeechBubble) -> None:
        records = self.records.copy()
        records[self.index] = value
        self.commit(records, self.index)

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
            copy = replace(b, x=b.x + 12, y=b.y + 12, tx=b.tx + 12, ty=b.ty + 12)
            self.commit(self.records + [copy], len(self.records))
        elif action == 'copy':
            self.clipboard = b
        elif action == 'delete':
            self.commit(self.records[: self.index] + self.records[self.index + 1 :], -1)
        elif action == 'style':
            self.change(replace(b, **self.style()))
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

    def press(self, p: QPointF) -> None:
        if self.drag is not None:
            return
        hits = [(p - v).manhattanLength() for v in self.handles.values()]
        if hits and min(hits) < 9 / self.canvas.scale_factor:
            op = list(self.handles)[hits.index(min(hits))]
        else:
            self.select(
                next((i for i in reversed(range(len(self.items))) if self.items[i].path().contains(p)), -1)
            )
            op = 'move' if self.index >= 0 else 'new'
        self.drag = (op, p)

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
            c = center(b)
            tip = QPointF(b.tx, b.ty)
            if delta.isNull():
                return b
            if op == 'move':
                b = transform_body(b, c + delta, b.w, b.h, b.angle)
            elif op == 'rotate':
                b = transform_body(b, c, b.w, b.h, degrees(atan2(p.x() - c.x(), c.y() - p.y())))
            elif op == 'tip':
                b = replace(b, tx=p.x(), ty=p.y())
            elif op in ('left', 'right', 'curve'):
                d = tip - c
                n = QPointF(-d.y(), d.x()) / max(0.001, hypot(d.x(), d.y()))
                if op == 'curve':
                    base = geometry(replace(b, curve=0))[1]['curve']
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
            self.items[self.index].hide()
        self.paint(self.preview, b)
        return b

    def release(self, p: QPointF) -> None:
        op, _ = self.drag
        result = self.move(p)
        self.cancel()
        if result is not None:
            if op == 'new':
                self.commit(self.records + [result], len(self.records))
            else:
                self.change(result)

    def edit(self, b: SpeechBubble) -> None:
        dialog = QDialog(self.canvas.gv)
        dialog.setWindowTitle(self.tr('Speech bubble'))
        layout = QFormLayout(dialog)
        kind = QComboBox(dialog)
        kind.addItem(self.tr('Elliptical bubble'), 'speech_ellipse')
        kind.addItem(self.tr('Rectangular bubble'), 'speech_rect')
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
                    body = replace(body, tx=tip.x(), ty=tip.y())
                self.change(body)
        finally:
            dialog.deleteLater()
