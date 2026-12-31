"""Recognise the source lettering's font and apply it to translated blocks."""

from __future__ import annotations

import copy
from itertools import groupby
import math
import os.path as osp
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from qtpy.QtCore import QObject, Qt, QThread, Signal
from qtpy.QtGui import QFontMetricsF
from qtpy.QtWidgets import QMessageBox, QProgressDialog, QWidget

from ..utils import config as C
from ..utils import shared
from ..utils.config import pcfg
from ..utils.font_match import (
    CONFIDENT, Candidate, FontMatcher, Match, extract_source, lettering_features,
    repeated_lettering, source_regions,
)
from ..utils.font_registry import normalize_key
from ..utils.fontformat import FontFormat, LineSpacingType, TextTransformStack, VerticalAlignment
from ..utils.io_utils import imread
from ..utils.logger import logger as LOGGER
from ..utils.text_effects import SolidPaint, with_primary_stroke
from ..utils.textblock import TextBlock
from .text_engine.font_family import font_family_for_qt
from .text_engine.item import TextBlkItem


PICTURE_FONTS = re.compile(
    r'dingbat|wingding|webding|emoji|marlett|mdl2|fluent icons|awesome|symbols?\b|mt extra|d050000l',
    re.IGNORECASE)


def font_candidates() -> List[List[Candidate]]:
    """Build recognition candidates without changing the manual font picker."""
    families = []
    legacy = {normalize_key(name) for name in shared.LEGACY_FONTS} if shared.ON_WINDOWS else set()
    for entry in shared.FONT_REGISTRY.entries(False, pcfg.excluded_fonts):
        # Dingbat and icon fonts answer for Latin characters with pictures.
        if PICTURE_FONTS.search(entry.canonical_family):
            continue
        weights = entry.weights or [400]
        regular = min(weights, key=lambda weight: abs(weight - 400))
        group = []
        for weight, italic in ((regular, False), (regular, True), (700, False), (700, True)):
            family = entry.storage_family_for_weight(weight)
            qt_family = font_family_for_qt(family, weight)
            # Probing legacy system faces with QFontMetricsF repeatedly fails
            # under DirectWrite. Check resolved names too, before rendering.
            if legacy and entry.source == 'system' and any(
                normalize_key(name) in legacy for name in (family, qt_family)
            ):
                continue
            candidate = Candidate(family, qt_family, weight, italic)
            if candidate not in group:
                group.append(candidate)
        if group:
            families.append(group)
    return families


def style_family_key(family: str) -> str:
    """Name the family a style belongs to; weight and slant do not count.

    >>> style_family_key('Comic Neue') == style_family_key('comic neue')
    True
    """
    registry = shared.FONT_REGISTRY
    if registry is not None:
        entry = registry.resolve_family(family).entry
        if entry is not None:
            family = entry.canonical_family
    return family.casefold()


def missing_style_formats(formats: Sequence[FontFormat], styles: Sequence[FontFormat]) -> List[FontFormat]:
    """Return one new style per recognised family that no style uses yet.

    >>> used = [FontFormat(font_family='A')]
    >>> found = [FontFormat(font_family=name, font_size=size) for name, size in (('a', 9), ('B', 9), ('B', 30))]
    >>> [(style._style_name, style.font_size) for style in missing_style_formats(found, used)]
    [('B', 9)]
    """
    known = {style_family_key(style.font_family) for style in styles}
    created = []
    for fontformat in formats:
        key = style_family_key(fontformat.font_family)
        if key in known:
            continue
        known.add(key)
        style = fontformat.deepcopy()
        style._style_name = style.font_family
        created.append(style)
    return created


def apply_match(blk: TextBlock, match: Match) -> None:
    """Give ``blk`` the recognised font and formatting; keep other effects."""
    fontformat = blk.fontformat
    fontformat.font_family = match.candidate.family
    fontformat.font_weight = match.candidate.weight
    fontformat.italic = match.candidate.italic
    fontformat.font_size = match.font_size
    fontformat.letter_spacing = match.letter_spacing
    if match.line_spacing is not None:
        fontformat.line_spacing = match.line_spacing
        fontformat.line_spacing_type = LineSpacingType.Proportional
    if match.alignment is not None:
        fontformat.alignment = match.alignment
    fontformat.frgb = list(match.color)
    if match.stroke_color is not None and match.stroke_width > 0:
        fontformat.text_effects = with_primary_stroke(
            fontformat.text_effects, enabled=True, width=match.stroke_width,
            paint=SolidPaint(tuple(match.stroke_color)), position='outside',
        )
    # Saved HTML would override the recognised format.
    blk.rich_text = ''
    # The pipeline restores the detected size over font_size when rendering.
    blk._detected_font_size = match.font_size


def fit_box(blk: TextBlock) -> None:
    """Resize around the box centre so the translation fits at its font size.

    The width only grows when the longest word needs it.
    """
    probe_blk = copy.deepcopy(blk)
    probe_blk.angle = 0
    probe_blk.fontformat.text_transform = TextTransformStack()
    probe_blk.fontformat.vertical_alignment = VerticalAlignment.Top
    probe = TextBlkItem(probe_blk, 0)
    x, y, width, height = (float(v) for v in blk.bounding_rect())
    padding = probe.padding() * 2

    font = probe.document().defaultFont()
    metrics = QFontMetricsF(font)
    spacing = (blk.fontformat.letter_spacing - 1) * blk.fontformat.font_size
    longest = max(
        (metrics.horizontalAdvance(word) + spacing * len(word) for word in blk.translation.split()),
        default=0.0,
    )
    new_width = math.ceil(max(width, longest + 2 * probe.document().documentMargin() + 2))
    probe.set_size(new_width + padding, max(height, 4000) + padding, set_layout_maxsize=True)
    new_height = math.ceil(probe.layout.minSize()[0])
    if new_height <= 0:
        return
    blk._bounding_rect = [
        int(round(x + (width - new_width) / 2)), int(round(y + (height - new_height) / 2)),
        new_width, new_height,
    ]
    blk.sync_xyxy_from_bounding_rect()


@dataclass
class FontMatchJob:
    image_path: str
    blk: TextBlock
    match: Optional[Match] = None


class FontMatchThread(QThread):
    progressed = Signal(int)

    def __init__(self, jobs: List[FontMatchJob], families: List[List[Candidate]], parent: QObject) -> None:
        super().__init__(parent)
        self.jobs = jobs
        self.families = families

    def run(self) -> None:
        matcher = FontMatcher(self.families, self.isInterruptionRequested)
        done = 0
        for path, page in groupby(self.jobs, key=lambda job: job.image_path):
            if self.isInterruptionRequested():
                return
            jobs = list(page)
            try:
                image = imread(path)
                self._match_page(matcher, image, jobs, done)
            except Exception:
                LOGGER.exception(f'Font recognition failed on {path}')
            done += len(jobs)

    def _match_page(self, matcher, image, jobs, done):
        samples = []
        for job in jobs:
            if self.isInterruptionRequested():
                return
            try:
                blk = job.blk
                regions = source_regions(blk.lines, blk.bounding_rect(), blk.angle)
                sample = extract_source(image, regions[0], blk.angle)
                if sample is None:
                    job.match = matcher.match_regions(image, regions[1:], blk.angle, blk.get_text(), blk.translation)
                    done += 1
                else:
                    samples.append((job, sample, lettering_features(sample), regions[1:]))
            except Exception:
                LOGGER.exception(f'Font recognition failed on {job.image_path}')

        # The richest reference goes first. Compare each member directly to
        # that reference, never chain weak links between different typefaces.
        groups = []
        for entry in sorted(samples, key=lambda e: -len(e[2])):
            if self.isInterruptionRequested():
                return
            for group in groups:
                if repeated_lettering(entry[2], group[0][2]):
                    group.append(entry)
                    break
            else:
                groups.append([entry])

        for group in groups:
            # A Hungarian accent in one bubble must not cause a random switch
            # of typeface for that bubble alone.
            needed = ''.join(sorted(set(''.join(
                j.blk.translation or j.blk.get_text() for j, _, _, _ in group))))
            # Medium-length samples give enough evidence without paying the
            # cost of testing a long paragraph against every installed face.
            for job, sample, _, fallback in sorted(group, key=lambda e: abs(len(e[2]) - 25)):
                if self.isInterruptionRequested():
                    return
                self.progressed.emit(done)
                try:
                    match = matcher.match(sample, job.blk.get_text(), needed)
                    if len(group) == 1 and fallback and (not match or match.score < CONFIDENT):
                        alt = matcher.match_regions(image, fallback, job.blk.angle, job.blk.get_text(), needed)
                        if alt and (not match or alt.score > match.score):
                            match = alt
                except Exception:
                    LOGGER.exception(f'Font recognition failed on {job.image_path}')
                    continue
                job.match = match
                if match and match.score >= CONFIDENT:
                    for member, source, _, _ in group:
                        member.match = matcher.format_sample(
                            source, match.candidate, match.score, match.font_size, match.letter_spacing)
                    break
            done += len(group)

class FontMatchController(QObject):
    """Run recognition for the selected blocks or the whole project."""

    def __init__(self, mainwindow: QWidget) -> None:
        super().__init__(mainwindow)
        self.mainwindow = mainwindow
        self.worker: Optional[FontMatchThread] = None
        self.dialog: Optional[QProgressDialog] = None

    def recognise_selection(self) -> None:
        self._start(selection_only=True)

    def recognise_document(self) -> None:
        self._start(selection_only=False)

    def _info(self, text: str) -> None:
        QMessageBox.information(self.mainwindow, self.tr('Font Recognition'), text)

    def _collect_jobs(self, selection_only: bool) -> Tuple[List[FontMatchJob], int]:
        project = self.mainwindow.imgtrans_proj
        if selection_only:
            blocks = [(project.current_img, item.blk) for item in self.mainwindow.canvas.selected_text_items()]
        else:
            blocks = [(page, blk) for page, page_blocks in project.pages.items() for blk in page_blocks]
        jobs, skipped = [], 0
        for page, blk in blocks:
            if blk.vertical or blk.src_is_vertical or not ''.join(blk.text).strip():
                skipped += 1
                continue
            jobs.append(FontMatchJob(osp.join(project.directory, page), blk))
        return jobs, skipped

    def _start(self, selection_only: bool) -> None:
        window = self.mainwindow
        if window.imgtrans_proj.directory is None or window.imgtrans_proj.current_img is None:
            self._info(self.tr('Open a project first.'))
            return
        modules = window.module_manager
        if (self.worker is not None and self.worker.isRunning()
                or modules.imgtrans_thread.isRunning() or modules.inpainterBusy()):
            self._info(self.tr('Wait for the current run to finish, or stop it.'))
            return
        window.st_manager.formatpanel.resolve_text_transform_edits_for_history_change()
        # Typed text and moved boxes live in the scene until published.
        window.st_manager.updateTextBlkList()
        jobs, skipped = self._collect_jobs(selection_only)
        if not jobs:
            if selection_only and not window.canvas.selected_text_items():
                self._info(self.tr('Select one or more text boxes first.'))
            else:
                self._info(self.tr('No horizontal text boxes with recognised source text were found.'))
            return

        self.skipped = skipped
        self.dialog = QProgressDialog(
            self.tr('Recognising fonts...'), self.tr('Cancel'), 0, len(jobs), window)
        self.dialog.setWindowTitle(self.tr('Font Recognition'))
        self.dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.dialog.setMinimumDuration(0)
        self.dialog.setAutoClose(False)
        self.dialog.setAutoReset(False)
        self.dialog.setValue(0)
        self.worker = FontMatchThread(jobs, font_candidates(), self)
        self.worker.progressed.connect(self.dialog.setValue)
        self.worker.finished.connect(self._on_finished)
        self.dialog.canceled.connect(self._cancel)
        self.worker.start()
        self.dialog.show()

    def _cancel(self) -> None:
        if self.worker is not None:
            self.worker.requestInterruption()
            # Stay modal until the current box is done.
            self.dialog.setLabelText(self.tr('Cancelling...'))
            self.dialog.show()

    def _on_finished(self) -> None:
        thread, self.worker = self.worker, None
        cancelled = thread.isInterruptionRequested()
        self.dialog.canceled.disconnect(self._cancel)
        self.dialog.close()
        self.dialog.deleteLater()
        self.dialog = None
        thread.deleteLater()
        # Blocks finished before cancelling keep their result.
        matched = [job for job in thread.jobs if job.match is not None and job.match.score >= CONFIDENT]
        created = self._apply(matched) if matched else []

        total = len(thread.jobs)
        lines = [self.tr('Fonts recognised: {0} of {1} text boxes.').format(len(matched), total)]
        doubtful = {}
        for job in thread.jobs:
            if job.match is not None and job.match.score < CONFIDENT:
                page = osp.basename(job.image_path)
                doubtful[page] = doubtful.get(page, 0) + 1
        if doubtful:
            pages = ', '.join(f'{page} ({count})' for page, count in list(doubtful.items())[:8])
            if len(doubtful) > 8:
                pages += ', ...'
            lines.append(self.tr('Uncertain matches left unchanged: {0}').format(pages))
        if cancelled:
            lines.append(self.tr('Recognition was cancelled.'))
        if self.skipped:
            lines.append(self.tr('Skipped (vertical or without source text): {0}').format(self.skipped))
        if created:
            lines.append(self.tr('New text styles: {0}').format(', '.join(s._style_name for s in created)))
        self._info('\n'.join(lines))

    def _apply(self, jobs: List[FontMatchJob]) -> List[FontFormat]:
        window = self.mainwindow
        window.st_manager.updateTextBlkList()
        for job in jobs:
            blk = job.blk
            apply_match(blk, job.match)
            # An editable bubble shape already defines the wrapping area.
            if blk.translation.strip() and not blk.bubble_layout:
                fit_box(blk)

        created = missing_style_formats([job.blk.fontformat for job in jobs], C.text_styles)
        panel = window.textPanel.formatpanel.textstyle_panel
        for style in created:
            panel.add_style(style)

        current = {id(blk) for blk in window.imgtrans_proj.current_block_list()}
        if any(id(job.blk) in current for job in jobs):
            selected = {id(item.blk) for item in window.canvas.selected_text_items()}
            window.st_manager.updateSceneTextitems()
            for item in window.st_manager.textblk_item_list:
                if id(item.blk) in selected:
                    item.setSelected(True)
        window.imgtrans_proj.save()
        window.canvas.setProjSaveState(True)
        return created
