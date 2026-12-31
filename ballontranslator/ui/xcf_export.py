"""Snapshot Qt objects on their owner thread; let GIMP write native XCF."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import traceback

import numpy as np
from PIL import Image
from qtpy.QtCore import QRectF, QThread, Qt, QCoreApplication, QTimer
from qtpy.QtGui import QFont, QImage, QPainter, QPainterPath, QRawFont
from qtpy.QtWidgets import (QGraphicsScene, QFileDialog, QMessageBox, QDialog,
                            QProgressBar, QPushButton, QLabel, QVBoxLayout)

from ballontranslator.utils.font_registry import _parse_name_table
from ballontranslator.utils.fontformat import font_weight_from_qt
from ballontranslator.utils.io_utils import imread
from ballontranslator.utils.text_effects import SolidPaint, StrokeEffect
from .misc import pixmap2ndarray
from .speech_bubbles import page_paths
from .text_engine.item import TextBlkItem
from .text_engine.rendering.indexing import _utf16_slice


def tr(source: str) -> str:
    return QCoreApplication.translate('XcfExport', source)


def layer_names() -> dict:
    return dict(original=tr('Original image'), cleanup=tr('Retouching'),
                clean=tr('Inpainted image'), masks=tr('Erasure masks'), mask=tr('Original mask'),
                drawing=tr('Drawings'), residual=tr('Changes outside the mask'), paint=tr('Brush and shapes'),
                mark=tr('Drawing'), eraser=tr('Eraser'),
                bubbles=tr('Speech bubbles'), reference=tr('Text reference (hidden)'),
                appearance=tr('Original text appearance'), translations=tr('Translation'))


def gimp_command() -> str:
    """Prefer a console binary. A manual file picker covers custom installations."""
    override = os.environ.get('BT_GIMP_EXECUTABLE')
    if override and Path(override).is_file():
        return override
    names = ('gimp-console-3.2', 'gimp-console-3', 'gimp-console', 'gimp-3.2', 'gimp-3', 'gimp')
    for name in names:
        executable = shutil.which(name)
        if executable:
            return executable
    if sys.platform == 'win32':
        for key in ('ProgramFiles', 'LOCALAPPDATA', 'ProgramFiles(x86)'):
            if key not in os.environ:
                continue
            for root in (Path(os.environ[key]), Path(os.environ[key]) / 'Programs'):
                for exe in ('gimp-console-*.exe', 'gimp-3*.exe'):
                    for binary in sorted(root.glob('GIMP 3*/bin/' + exe), reverse=True):
                        return str(binary)
    for app in ('GIMP.app', 'GIMP-3.2.app', 'GIMP 3.app'):
        binary = Path('/Applications') / app / 'Contents/MacOS/gimp'
        if binary.is_file():
            return str(binary)
    return ''


def bezier_strokes(path: QPainterPath) -> list:
    """Convert Qt moves, lines and cubics to GIMP in/anchor/out triples."""
    contours = []
    i = 0
    while i < path.elementCount():
        p = path.elementAt(i)
        if p.isMoveTo():
            nodes = []
            contours.append(nodes)
        if p.isCurveTo():
            ctrl, end = path.elementAt(i + 1), path.elementAt(i + 2)
            nodes[-1][4:] = [p.x, p.y]
            nodes.append([ctrl.x, ctrl.y, end.x, end.y, end.x, end.y])
            i += 2
        else:
            nodes.append([p.x, p.y] * 3)
        i += 1
    strokes = []
    for nodes in contours:
        if len(nodes) > 1 and nodes[0][2:4] == nodes[-1][2:4]:
            nodes[0][:2] = nodes.pop()[:2]
        if len(nodes) >= 2:
            strokes.append([value for node in nodes for value in node])
    if not strokes:
        raise ValueError('Empty bubble path')
    return strokes


def rgb(values) -> str:
    return '#' + ''.join(f'{int(v):02x}' for v in values)


def font_candidates(font, family, weight, italic):
    """Prefer the actual face over generic English style suffixes."""
    font = QFont(font)
    font.setItalic(italic)
    raw = QRawFont.fromFont(font)
    families = [family, font.family()]
    faces = []
    if raw.isValid():
        try:
            table = raw.fontTable(b'name')
        except TypeError:
            table = raw.fontTable('name')
        names = _parse_name_table(bytes(table))

        def values(*ids):
            return list(dict.fromkeys(n['value'] for n in names if n['name_id'] in ids))

        # Don't export an unrelated Qt fallback when the requested font is absent.
        aliases = [raw.familyName(), *values(1, 16, 4, 6)]
        if any(f.casefold() == a.casefold() for f in families for a in aliases):
            families.extend([raw.familyName(), *values(1, 16)])
            if raw.styleName():
                faces.extend(f'{f} {raw.styleName()}' for f in families)
            for fid, sid in ((16, 17), (1, 2)):
                faces.extend(f'{f} {s}' for f in values(fid) for s in values(sid))
            faces.extend(values(4, 6))

    styles = {100: ['Thin'], 200: ['ExtraLight', 'UltraLight'], 300: ['Light'],
              400: ['Regular', 'Book', 'Normal', 'Roman'], 500: ['Medium'],
              600: ['SemiBold', 'DemiBold'], 700: ['Bold'],
              800: ['ExtraBold', 'UltraBold'], 900: ['Black', 'Heavy']}
    weights = styles.get(weight, [])
    if weight >= 600 and weight != 700:
        weights = weights + ['Bold']
    slants = ['Italic', 'Oblique'] if italic else []
    suffixes = [f'{w} {s}' for w in weights for s in slants] + slants + weights
    # A synthetic bold/italic face may be installed only in GIMP.
    preferred = [f'{f} {s}' for s in suffixes for f in families]
    if raw.isValid() and ((raw.style() != QFont.Style.StyleNormal) != italic
                          or int(font_weight_from_qt(raw.weight())) != weight):
        faces = preferred + faces
    else:
        faces.extend(preferred)
    faces.extend(families)
    faces.extend(f'{f} {s}' for s in styles[400] for f in families)
    return list(dict.fromkeys(f.strip() for f in faces if f.strip()))


def text_record(item: TextBlkItem, index: int) -> dict:
    fmt = item.blk.fontformat
    text = item.toPlainText()
    if not fmt.vertical:
        rows = []
        block = item.document().firstBlock()
        while block.isValid():
            layout = block.layout()
            lines = [layout.lineAt(i) for i in range(layout.lineCount())]
            rows.extend([_utf16_slice(block.text(), line.textStart(), line.textLength())
                         for line in lines] or [block.text()])
            block = block.next()
        wrapped = '\n'.join(rows)
        if wrapped.replace('\n', '') == text.replace('\n', ''):
            text = wrapped
    size = max(1., float(fmt.font_size))
    outline = next(([size * effect.width, rgb(effect.paint.color)]
                    for effect in fmt.text_effects.effects if isinstance(effect, StrokeEffect)
                    and effect.enabled and effect.width and isinstance(effect.paint, SolidPaint)), None)
    angle = f' [{item.rotation():g}°]' if item.rotation() else ''
    return dict(name=f'{index:03}{angle} · {" ".join(text.split())[:50]}', text=text,
                font=fmt.font_family or 'Sans-serif', size=size,
                font_names=font_candidates(item.document().defaultFont(), fmt.font_family or 'Sans-serif',
                                           int(fmt.font_weight), bool(fmt.italic)),
                color=rgb(fmt.frgb), opacity=float(fmt.text_effects.overall_opacity),
                align=int(fmt.alignment), valign=int(fmt.vertical_alignment), vertical=bool(fmt.vertical),
                rect=list(map(float, item.absBoundingRect())),
                tracking=float(fmt.letter_spacing - 1) * size * .5,
                leading=float(fmt.line_spacing if fmt.line_spacing_type else (fmt.line_spacing - 1.2) * size),
                outline=outline)


def snapshot(project, page: str, canvas) -> tuple:
    """Do not switch pages, save the project or use preview opacities."""
    scene = QGraphicsScene()
    scene.imgtrans_proj = project
    mirrored = page in project.mirrored_pages
    records = []
    for index, block in enumerate(project.pages[page], 1):
        if not (block.translation or block.rich_text):
            continue
        item = TextBlkItem(deepcopy(block), index - 1, show_rect=False)
        scene.addItem(item)
        item.set_ui_guide_suppressed(True)
        item.effect_renderer.project_assets_changed()
        item.set_export_effect_render(True)
        if item.toPlainText().strip():
            records.append(text_record(item, index))
    paint = []
    if page == project.current_img:
        h, w = project.img_array.shape[:2]
        layer = canvas.drawingLayer
        for key, image in layer.qimg_dict.items():
            info = layer.drawing_items_info[key]
            erase = info['compose'] == QPainter.CompositionMode.CompositionMode_DestinationOut
            paint.append((QImage(image), list(map(int, info['pos'])), erase))
    else:
        with Image.open(Path(project.directory) / page) as source:
            w, h = source.size
    reference = None
    if mirrored:
        for record in records:
            x, _, width, _ = record['rect']
            record['rect'][0] = w - x - width
        for item in scene.items():
            if isinstance(item, TextBlkItem):
                box = item.absBoundingRect(qrect=True)
                item.moveBy(w - 2 * box.center().x(), 0)
    if records:
        reference = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        if reference.isNull():
            raise MemoryError(page)
        reference.fill(Qt.GlobalColor.transparent)
        painter = QPainter(reference)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            area = QRectF(0, 0, w, h)
            scene.render(painter, area, area)
        finally:
            painter.end()
        for item in scene.items():
            if isinstance(item, TextBlkItem):
                if item.export_effect_error:
                    raise item.export_effect_error
                item.geometry_controller.release_render_resources()
    scene.clear()
    drawings = project.speech_bubbles.get(page, [])
    paths, _ = page_paths(drawings)
    bubbles = [
        dict(name=f"{tr('Bubble')} {index:03}", strokes=bezier_strokes(path),
             fill=b.fill, stroke=b.stroke, alpha=b.alpha, border=b.border)
        for index, (b, path) in enumerate(zip(drawings, paths), 1) if not path.isEmpty()
    ]
    if mirrored:
        for bubble in bubbles:
            for stroke in bubble['strokes']:
                stroke[::2] = [w - x for x in stroke[::2]]
    return dict(width=w, height=h, mirrored=mirrored, texts=records, bubbles=bubbles,
                names=layer_names()), reference, paint


def stage_page(project, page: str, snapshot_data: tuple, folder: Path) -> None:
    data, reference, paint = snapshot_data
    if page == project.current_img:
        original, clean, mask = project.img_array, project.inpainted_array, project.mask_array
    else:
        original = imread(str(Path(project.directory) / page))
        clean = project.load_inpainted_by_imgname(page)
        mask = project.load_mask_by_imgname(page)
    if original is None:
        raise OSError(page)
    if clean is None:
        clean = original
    size = data['width'], data['height']
    if mask is None:
        mask = np.zeros(original.shape[:2], dtype=np.uint8)
    if data['mirrored']:
        original, clean, mask = (np.flip(array, axis=1) for array in (original, clean, mask))
    mask_image = Image.fromarray(mask).convert('L')
    if mask_image.size != size:
        mask_image = mask_image.resize(size, Image.Resampling.NEAREST)
    mask_image.save(folder / 'mask.png')
    Image.fromarray(original).save(folder / 'original.png')
    Image.fromarray(clean).save(folder / 'clean.png')
    data['alpha'] = original.shape[2] == 4 or clean.shape[2] == 4
    # Keep the source mask verbatim above. The active working mask includes
    # even partially marked pixels; do not apply the inpaint blend twice.
    coverage = np.asarray(mask_image) > 0
    (folder / 'mask.raw').write_bytes((coverage.astype(np.uint8) * 255).tobytes())
    if not data['alpha']:
        extra = np.any(clean != original, axis=2) & ~coverage
        if extra.any():
            residual = Image.fromarray(clean)
            residual.putalpha(Image.fromarray(extra.astype(np.uint8) * 255))
            residual.save(folder / 'residual.png')
    data['marks'] = []
    for i, (image, pos, erase) in enumerate(paint):
        if image.isNull():
            continue
        pixels = pixmap2ndarray(image)
        if data['mirrored']:
            pixels = pixels[:, ::-1]
            pos = [size[0] - pos[0] - image.width(), pos[1]]
        key = f'mark-{i}.raw'
        (folder / key).write_bytes(pixels.tobytes())
        data['marks'].append(dict(file=key, pos=pos, w=image.width(), h=image.height(), erase=erase))
    if reference is not None:
        Image.fromarray(pixmap2ndarray(reference)).save(folder / 'reference.png')
    (folder / 'page.json').write_text(json.dumps(data), encoding='utf-8')


def run_gimp(executable: str, folder: Path) -> list:
    env = os.environ.copy()
    for key in ('PYTHONHOME', 'PYTHONPATH', 'VIRTUAL_ENV', 'GI_TYPELIB_PATH', 'QT_PLUGIN_PATH'):
        env.pop(key, None)
    env['BT_XCF_WORK'] = str(folder.resolve())
    env['BT_XCF_SCRIPT'] = str(Path(__file__).with_name('gimp_xcf_batch.py').resolve())
    script = "import os,runpy; runpy.run_path(os.environ['BT_XCF_SCRIPT'],run_name='__main__')"
    command = [executable, '-n']
    if 'console' not in Path(executable).name.lower():
        command.append('-i')
    command.extend(['--batch-interpreter=python-fu-eval', '-b', script, '--quit'])
    proc = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=900, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    done = folder / 'done.json'
    if proc.returncode or not done.is_file():
        error = folder / 'error.txt'
        message = error.read_text(encoding='utf-8') if error.exists() else proc.stdout.decode(errors='replace')
        raise RuntimeError(message[-1600:] or 'GIMP 3.2+ / python-fu-eval')
    with (folder / 'page.xcf').open('rb') as stream:
        if stream.read(9) != b'gimp xcf ':
            raise ValueError('Invalid XCF')
    return json.loads(done.read_text(encoding='utf-8'))


class PageWriter(QThread):
    def __init__(self, project, page: str, data: tuple, executable: str, output: Path) -> None:
        super().__init__()
        self.project, self.page, self.data = project, page, data
        self.executable, self.output = executable, output
        self.error = ''
        self.missing = []

    def run(self) -> None:
        try:
            with TemporaryDirectory(dir=self.output.parent, prefix='.bt-xcf-') as tmp:
                folder = Path(tmp)
                stage_page(self.project, self.page, self.data, folder)
                self.missing = run_gimp(self.executable, folder)
                # Single-file replacement was confirmed by the save dialog;
                # batch destinations are always in a newly created directory.
                (folder / 'page.xcf').replace(self.output)
        except Exception:
            self.error = traceback.format_exc()


class ExportProgress(QDialog):
    """One page in memory at a time. Keep the project modal until IO stops."""

    def __init__(self, window, executable: str, jobs: list) -> None:
        super().__init__(window)
        self.owner = window
        self.jobs = jobs
        self.executable = executable
        self.worker = None
        self.error = ''
        self.stopping = False
        self.missing = set()
        self.setWindowTitle(tr('GIMP XCF export'))
        self.setMinimumWidth(400)
        layout = QVBoxLayout(self)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.progress = QProgressBar()
        self.progress.setRange(0, len(jobs))
        self.progress.setValue(0)
        self.cancel = QPushButton(tr('Stop after this page'))
        self.cancel.clicked.connect(self.reject)
        for widget in (self.label, self.progress, self.cancel):
            layout.addWidget(widget)
        QTimer.singleShot(0, self.next_page)

    def reject(self) -> None:
        self.stopping = True
        self.cancel.setEnabled(False)

    def next_page(self) -> None:
        n = self.progress.value()
        if self.stopping or n == len(self.jobs):
            self.accept()
            return
        page, output = self.jobs[n]
        self.label.setText(f'{n+1} / {len(self.jobs)}   {page}')
        try:
            project = self.owner.imgtrans_proj
            data = snapshot(project, page, self.owner.canvas)
            self.worker = PageWriter(project, page, data, self.executable, output)
            self.worker.finished.connect(self.page_done)
            self.worker.start()
        except Exception:
            self.error = traceback.format_exc()
            self.accept()

    def page_done(self) -> None:
        self.worker.wait()
        self.error = self.worker.error
        self.missing.update(self.worker.missing)
        self.worker = None
        if self.error:
            self.accept()
            return
        self.progress.setValue(self.progress.value() + 1)
        QTimer.singleShot(0, self.next_page)


def batch_jobs(pages: list, directory: Path) -> list:
    """Preserve equal stems and avoid overwriting any previous export."""
    target = directory / 'XCF'
    number = 1
    while target.exists():
        number += 1
        target = directory / f'XCF ({number})'
    target.mkdir()
    used = set()
    jobs = []
    for page in pages:
        stem = Path(page).stem
        name = stem
        n = 1
        while name.casefold() in used:
            n += 1
            name = f'{stem} ({n})'
        used.add(name.casefold())
        jobs.append((page, target / (name + '.xcf')))
    return jobs


def export_xcf(window, all_pages: bool) -> None:
    project = window.imgtrans_proj
    title = tr('GIMP XCF export')
    if not project.img_valid:
        QMessageBox.information(window, title, tr('Open a project first.'))
        return
    manager = window.module_manager
    if (manager.imgtrans_thread.isRunning() or manager.inpainterBusy()
            or window.auto_tate_chu_yoko_thread.isRunning()):
        QMessageBox.information(window, title, tr('Wait for processing to finish.'))
        return
    executable = gimp_command()
    if not executable:
        executable, _ = QFileDialog.getOpenFileName(window, tr('Select the GIMP 3.2+ executable'))
        if not executable:
            return
    if not window.imsave_thread.wait_for_saves(window):
        return
    if window.imsave_thread.failed_paths:
        QMessageBox.warning(window, title, tr('An image failed to save. Save the page again before exporting.'))
        return
    if all_pages:
        directory = QFileDialog.getExistingDirectory(window, tr('Choose a parent folder for XCF files'), project.directory)
        if not directory:
            return
        jobs = batch_jobs(list(project.pages), Path(directory))
        destination = jobs[0][1].parent
    else:
        default = Path(project.current_img_path()).with_suffix('.xcf')
        filename, _ = QFileDialog.getSaveFileName(window, title, str(default), 'GIMP XCF (*.xcf)')
        if not filename:
            return
        destination = Path(filename)
        if destination.suffix.lower() != '.xcf':
            destination = Path(filename + '.xcf')
            if destination.exists() and QMessageBox.question(
                window, title, tr('Replace existing XCF file?')
            ) != QMessageBox.StandardButton.Yes:
                return
        jobs = [(project.current_img, destination)]
    window.canvas.balloons.cancel()
    window.st_manager.formatpanel.resolve_text_transform_edits_for_save()
    window.st_manager.updateTextBlkList()
    dialog = ExportProgress(window, executable, jobs)
    try:
        dialog.exec_()
        status = f'{dialog.progress.value()} / {len(jobs)}\n{destination}'
        if dialog.error:
            raise RuntimeError(f'{status}\n{dialog.label.text()}\n{dialog.error}')
        if dialog.missing:
            status += '\n\n' + tr('Substituted fonts:') + ' ' + ', '.join(sorted(dialog.missing))
        QMessageBox.information(window, title, status)
    finally:
        dialog.deleteLater()
