"""Recognise the source lettering's font and apply it to translated blocks."""

from __future__ import annotations

import copy
from itertools import groupby
import math
import os
import os.path as osp
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from qtpy.QtCore import QObject, Qt, QThread, Signal
from qtpy.QtGui import QFontDatabase, QFontMetricsF
from qtpy.QtWidgets import QFileDialog, QInputDialog, QMessageBox, QProgressDialog, QWidget

from ..utils import config as C
from ..utils import shared
from ..utils.config import pcfg, save_config
from ..utils.font_library import (
    PICTURE_FONTS, FontIndex, LibraryMatcher, build_index, system_font_dirs,
)
from ..utils.font_match import (
    CONFIDENT, Candidate, FontMatcher, Match, _qfont, extract_source, lettering_features,
    line_spacing_for, repeated_lettering, source_regions,
)
from ..utils.font_refresh import refresh_font_registry, scan_custom_fonts
from ..utils.font_registry import load_custom_group_table, load_system_alias_table, normalize_key
from ..utils.fontformat import FontFormat, LineSpacingType, TextTransformStack, VerticalAlignment
from ..utils.io_utils import imread
from ..utils.logger import logger as LOGGER
from ..utils.text_effects import SolidPaint, with_primary_stroke
from ..utils.textblock import TextBlock
from .text_engine.font_family import font_family_for_qt, register_qt_font_family_aliases
from .text_engine.item import TextBlkItem
from .text_engine.layout import clear_font_metrics_cache


def index_dir() -> str:
    return osp.join(shared.PROGRAM_PATH, 'config', 'font_index')


def program_fonts_dir() -> str:
    return osp.join(shared.PROGRAM_PATH, 'fonts')


def local_font_dirs() -> List[str]:
    """Folders whose fonts the program can use without copying them."""
    folders = system_font_dirs()
    if osp.isdir(program_fonts_dir()):
        folders.append(program_fonts_dir())
    return folders


def _register_fonts(path: str) -> None:
    """Load one new file from the program's font folder and republish the list."""
    registry = shared.FONT_REGISTRY
    files = {known: None for known in registry.registrations}
    fingerprints = {known: item.fingerprint for known, item in registry.registrations.items()}
    files.update(scan_custom_fonts(Path(path).parent, fingerprints))
    overrides = osp.join(shared.PROGRAM_PATH, 'config', 'font_registry_overrides.json')
    if not osp.exists(overrides):
        overrides = osp.join(shared.PROGRAM_PATH, 'resources', 'font_registry_overrides.json')
    registry = refresh_font_registry(
        QFontDatabase, registry, pcfg.display_lang,
        load_custom_group_table(overrides, pcfg.display_lang),
        load_system_alias_table(overrides, pcfg.display_lang), files,
    )
    families = set(QFontDatabase.families())
    register_qt_font_family_aliases(families, QFontDatabase.styles)
    clear_font_metrics_cache()
    shared.FONT_REGISTRY = registry
    shared.FONT_FAMILIES = families


def install_candidate(candidate: Candidate) -> Optional[Candidate]:
    """Make a library face usable, copying it into ``fonts`` when necessary.

    An installed family of the same name is used instead of a copy.
    Return ``None`` when the program cannot load the file.
    """
    if not candidate.path:
        return candidate
    registry = shared.FONT_REGISTRY
    family = candidate.family
    entry = registry.resolve_family(family).entry
    if entry is None:
        folder = osp.join(program_fonts_dir(), 'recognised')
        os.makedirs(folder, exist_ok=True)
        stem, suffix = osp.splitext(osp.basename(candidate.path))
        target, number = osp.join(folder, stem + suffix), 1
        while osp.exists(target) and osp.getsize(target) != osp.getsize(candidate.path):
            number += 1
            target = osp.join(folder, f'{stem}_{number}{suffix}')
        shutil.copyfile(candidate.path, target)
        _register_fonts(target)
        registry = shared.FONT_REGISTRY
        registration = registry.registrations.get(str(Path(target).resolve()))
        if registration is None or not registration.faces:
            return None
        face = registration.faces[min(candidate.face, len(registration.faces) - 1)]
        family = face.canonical_family
        entry = registry.resolve_family(family).entry
    if entry is not None:
        family = entry.storage_family_for_weight(candidate.weight)
    return Candidate(family, font_family_for_qt(family, candidate.weight), candidate.weight, candidate.italic)


def install_match(match: Match) -> Optional[Match]:
    candidate = install_candidate(match.candidate)
    if candidate is None:
        return None
    line_spacing = match.line_spacing
    if match.candidate.path and match.pitch:
        natural = QFontMetricsF(_qfont(candidate, max(int(match.font_size), 1))).height()
        line_spacing = line_spacing_for(match.pitch, natural)
    return replace(match, candidate=candidate, line_spacing=line_spacing)


def missing_letters(candidate: Candidate, text: str) -> str:
    """List the letters of ``text`` the font cannot draw itself."""
    metrics = QFontMetricsF(_qfont(candidate, 64))
    return ''.join(sorted({c for c in text if c.isalpha() and not metrics.inFontUcs4(ord(c))}))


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


class FontIndexThread(QThread):
    progressed = Signal(int, int)

    def __init__(self, folders: List[str], parent: QObject) -> None:
        super().__init__(parent)
        self.folders = folders
        self.result: Optional[Tuple[int, int]] = None
        self.error = ''

    def run(self) -> None:
        try:
            self.result = build_index(
                index_dir(), self.folders, self.progressed.emit, self.isInterruptionRequested)
        except Exception as error:
            LOGGER.exception('Indexing the font library failed')
            self.error = str(error)


class FontMatchThread(QThread):
    progressed = Signal(int)

    def __init__(self, jobs: List[FontMatchJob], families: List[List[Candidate]], parent: QObject,
                 library: bool = False, index: Optional[FontIndex] = None) -> None:
        super().__init__(parent)
        self.jobs = jobs
        self.families = families
        self.library = library
        self.index = index

    def run(self) -> None:
        if self.library:
            try:
                if self.index is None:
                    self.index = FontIndex.load(index_dir())
                matcher = LibraryMatcher(
                    self.index, self.isInterruptionRequested, pcfg.excluded_fonts, local_font_dirs())
            except Exception:
                LOGGER.exception('Cannot load the font library index')
                return
        else:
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
                        alternatives = tuple(matcher.format_sample(
                            source, a.candidate, a.score, a.font_size, a.letter_spacing)
                            for a in match.alternatives or (match,))
                        member.match = replace(alternatives[0], alternatives=alternatives)
                    break
            done += len(group)

class FontMatchController(QObject):
    """Run recognition for the selected blocks or the whole project."""

    def __init__(self, mainwindow: QWidget) -> None:
        super().__init__(mainwindow)
        self.mainwindow = mainwindow
        self.worker: Optional[QThread] = None
        self.dialog: Optional[QProgressDialog] = None
        self.index: Optional[FontIndex] = None
        self.found: Dict[int, Tuple[TextBlock, Match]] = {}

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

    def _busy(self) -> bool:
        modules = self.mainwindow.module_manager
        if (self.worker is not None and self.worker.isRunning()
                or modules.imgtrans_thread.isRunning() or modules.inpainterBusy()):
            self._info(self.tr('Wait for the current run to finish, or stop it.'))
            return True
        return False

    def _progress_dialog(self, label: str, maximum: int) -> QProgressDialog:
        dialog = QProgressDialog(label, self.tr('Cancel'), 0, maximum, self.mainwindow)
        dialog.setWindowTitle(self.tr('Font Recognition'))
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.setValue(0)
        dialog.canceled.connect(self._cancel)
        return dialog

    def index_library(self) -> None:
        if self._busy():
            return
        folder = QFileDialog.getExistingDirectory(
            self.mainwindow, self.tr('Choose the font library folder'), pcfg.font_library_dir)
        if not folder:
            return
        self.library_dir = folder
        self.index = None
        self.dialog = self._progress_dialog(self.tr('Indexing fonts...'), 0)
        self.worker = FontIndexThread([folder, *local_font_dirs()], self)
        self.worker.progressed.connect(self._on_index_progress)
        self.worker.finished.connect(self._on_indexed)
        self.worker.start()
        self.dialog.show()

    def _on_index_progress(self, done: int, total: int) -> None:
        if self.dialog is not None and not self.worker.isInterruptionRequested():
            self.dialog.setMaximum(total)
            self.dialog.setValue(done)

    def _close_dialog(self) -> None:
        self.dialog.canceled.disconnect(self._cancel)
        self.dialog.close()
        self.dialog.deleteLater()
        self.dialog = None

    def _on_indexed(self) -> None:
        thread, self.worker = self.worker, None
        cancelled = thread.isInterruptionRequested()
        self._close_dialog()
        thread.deleteLater()
        if thread.result is None:
            self._info(self.tr('Indexing failed: {0}').format(thread.error))
            return
        pcfg.font_library_dir = self.library_dir
        save_config()
        faces, unreadable = thread.result
        lines = [self.tr('Fonts in the index: {0}.').format(faces)]
        if cancelled:
            lines.append(self.tr('Indexing was cancelled; index the folder again to continue.'))
        elif unreadable:
            lines.append(self.tr('Files without usable Latin letters: {0}').format(unreadable))
        self._info('\n'.join(lines))

    def forget_library(self) -> None:
        if self._busy():
            return
        pcfg.font_library_dir = ''
        self.index = None
        save_config()
        self._info(self.tr('Font recognition now searches only the installed fonts.'))

    def choose_candidate(self) -> None:
        """Replace the recognised font with one of the runners-up."""
        window = self.mainwindow
        if self._busy():
            return
        items = window.canvas.selected_text_items()
        known = [self.found[id(item.blk)] for item in items
                 if id(item.blk) in self.found and self.found[id(item.blk)][0] is item.blk]
        if not known:
            self._info(self.tr('Recognise the font of the selected box first.'))
            return
        matches = known[0][1].alternatives
        labels = []
        for number, match in enumerate(matches, 1):
            candidate = match.candidate
            style = ' Bold' * (candidate.weight >= 600) + ' Italic' * candidate.italic
            source = f'  ({osp.basename(candidate.path)})' if candidate.path else ''
            labels.append(f'{number}. {candidate.family}{style}{source}')
        label, accepted = QInputDialog.getItem(
            window, self.tr('Font Recognition'), self.tr('Font for the selected boxes:'), labels, 0, False)
        if not accepted:
            return
        match = matches[labels.index(label)]
        window.st_manager.updateTextBlkList()
        jobs = [FontMatchJob(osp.join(window.imgtrans_proj.directory, window.imgtrans_proj.current_img),
                             blk, replace(match, score=1.0)) for blk, _ in known]
        created = self._apply(jobs)
        for job in jobs:
            self.found[id(job.blk)] = (job.blk, replace(match, alternatives=matches))
        if created:
            self._info(self.tr('New text styles: {0}').format(', '.join(s._style_name for s in created)))

    def _start(self, selection_only: bool) -> None:
        window = self.mainwindow
        if window.imgtrans_proj.directory is None or window.imgtrans_proj.current_img is None:
            self._info(self.tr('Open a project first.'))
            return
        if self._busy():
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
        library = bool(pcfg.font_library_dir) and osp.exists(osp.join(index_dir(), 'files.json'))
        self.dialog = self._progress_dialog(self.tr('Recognising fonts...'), len(jobs))
        families = [] if library else font_candidates()
        self.worker = FontMatchThread(jobs, families, self, library, self.index)
        self.worker.progressed.connect(self.dialog.setValue)
        self.worker.finished.connect(self._on_finished)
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
        self._close_dialog()
        thread.deleteLater()
        self.index = thread.index
        # Blocks finished before cancelling keep their result.
        for job in thread.jobs:
            if job.match is not None:
                self.found[id(job.blk)] = (job.blk, job.match)
        matched = [job for job in thread.jobs if job.match is not None and job.match.score >= CONFIDENT]
        created = self._apply(matched) if matched else []
        matched = [job for job in matched if job.match is not None]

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
        lacking = {}
        for job in matched:
            letters = missing_letters(job.match.candidate, job.blk.translation)
            if letters:
                family = job.match.candidate.family
                lacking[family] = ''.join(sorted(set(lacking.get(family, '') + letters)))
        if lacking:
            lines.append(self.tr('Letters missing from the fonts: {0}').format(
                '; '.join(f'{family}: {letters}' for family, letters in lacking.items())))
        self._info('\n'.join(lines))

    def _apply(self, jobs: List[FontMatchJob]) -> List[FontFormat]:
        window = self.mainwindow
        window.st_manager.updateTextBlkList()
        installed = {}
        for job in jobs:
            candidate = job.match.candidate
            key = candidate.path, candidate.face, candidate.weight, candidate.italic
            try:
                if candidate.path and key in installed:
                    match = replace(job.match, candidate=installed[key])
                    if match.pitch:
                        natural = QFontMetricsF(_qfont(installed[key], max(int(match.font_size), 1))).height()
                        match = replace(match, line_spacing=line_spacing_for(match.pitch, natural))
                else:
                    match = install_match(job.match)
                    if match is not None:
                        installed[key] = match.candidate
            except Exception:
                LOGGER.exception(f'Cannot load the recognised font {candidate.path}')
                match = None
            job.match = match
            if match is None:
                continue
            blk = job.blk
            apply_match(blk, match)
            # An editable bubble shape already defines the wrapping area.
            if blk.translation.strip() and not blk.bubble_layout:
                fit_box(blk)

        jobs = [job for job in jobs if job.match is not None]
        if installed:
            window.on_fonts_refreshed()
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
