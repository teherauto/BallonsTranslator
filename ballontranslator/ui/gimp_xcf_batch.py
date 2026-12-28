"""Run only inside GIMP's python-fu-eval interpreter, not the Qt process."""

import json
import os
from pathlib import Path
import traceback
import unicodedata

import gi

gi.require_version('Gimp', '3.0')
gi.require_version('Gegl', '0.4')
from gi.repository import Gegl, Gimp, Gio


def require(ok, operation):
    if not ok:
        raise RuntimeError(operation)
    return ok


def color(rgb, alpha=255):
    return Gegl.Color.new(f'{rgb}{alpha:02x}')


def insert(image, layer, parent, name, visible=True):
    require(image.insert_layer(layer, parent, 0), name)
    require(layer.set_name(name), name)
    layer.set_visible(visible)
    return layer


def group(image, name, visible=True):
    return insert(image, Gimp.GroupLayer.new(image, name), None, name, visible)


def raster(image, folder, key, parent, name):
    layer = Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE, image,
                                 Gio.File.new_for_path(str(folder / (key + '.png'))))
    return insert(image, require(layer, key), parent, name)


def vector(image, parent, record):
    path = Gimp.Path.new(image, record['name'])
    require(image.insert_path(path, None, 0), 'insert_path')
    for stroke in record['strokes']:
        require(path.stroke_new_from_points(Gimp.PathStrokeType.BEZIER, stroke, True), 'stroke')
    path.set_visible(False)
    layer = insert(image, Gimp.VectorLayer.new(image, path), parent, record['name'])
    require(layer.set_fill_color(color(record['fill'], record['alpha'])), 'fill')
    require(layer.set_enable_fill(record['alpha'] > 0), 'enable_fill')
    if record['border']:
        # GIMP 3.2.2 defaults to pixels but rejects setting the pixel unit.
        unit = layer.get_stroke_width_unit()
        width = float(record['border'])
        if unit.get_id() != Gimp.Unit.pixel().get_id():
            width *= unit.get_factor() / image.get_resolution()[1]
        require(layer.set_stroke_width(width), 'stroke_width')
        require(layer.set_stroke_color(color(record['stroke'])), 'stroke_color')
        require(layer.set_stroke_join_style(Gimp.JoinStyle.ROUND), 'stroke_join')
    require(layer.set_enable_stroke(bool(record['border'])), 'enable_stroke')
    require(layer.refresh(), 'refresh')


def font_key(name):
    return ''.join(c for c in unicodedata.normalize('NFC', name.casefold())
                   if not c.isspace() and c not in '-_')


def font_index(resources):
    exact, compact = {}, {}
    for resource in resources:
        name = resource.get_name().strip().casefold()
        exact[name] = resource
        key = font_key(name)
        # Never guess between two different names that collapse to one key.
        compact[key] = None if key in compact else resource
    return exact, compact


def text_layer(image, parent, record, fonts, warnings):
    exact, compact = fonts
    font = None
    for name in record['font_names']:
        font = exact.get(name.casefold()) or compact.get(font_key(name))
        if font is not None:
            break
    if font is None:
        warnings.add(record['font'])
        font = Gimp.context_get_font()
    layer = Gimp.TextLayer.new(image, record['text'], font, record['size'], Gimp.Unit.pixel())
    insert(image, require(layer, 'text'), parent, record['name'])
    require(layer.set_color(color(record['color'])), 'text color')
    justify = Gimp.TextJustification
    require(layer.set_justification((justify.LEFT, justify.CENTER, justify.RIGHT)[record['align']]), 'align')
    if record['vertical']:
        layer.set_base_direction(Gimp.TextDirection.TTB_RTL)
    layer.set_letter_spacing(record['tracking'])
    layer.set_line_spacing(record['leading'])
    layer.set_opacity(record['opacity'] * 100)
    if record['outline']:
        width, rgb = record['outline']
        layer.set_outline(Gimp.TextOutline.STROKE_FILL)
        layer.set_outline_width(width, Gimp.Unit.pixel())
        layer.set_outline_color(color(rgb))
    x, y, w, h = record['rect']
    # Dynamic text boxes grow as the user types, rather than clipping overflow.
    x0 = x + (w - layer.get_width()) * record['align'] / 2
    y0 = y + (h - layer.get_height()) * record['valign'] / 2
    require(layer.set_offsets(round(x0), round(y0)), 'offsets')
    # GIMP 3.2.2 transform_rotate() irreversibly switches native text to
    # rasterized mode, even though is_text_layer() still reports True.
    require(layer.is_text_layer() and not layer.is_rasterized(), 'non-editable text')
    layer.set_name(record['name'])


def export(folder):
    if not hasattr(Gimp, 'VectorLayer'):
        raise RuntimeError('GIMP 3.2+ required')
    data = json.loads((folder / 'page.json').read_text(encoding='utf-8'))
    names = data['names']
    image = Gimp.Image.new(data['width'], data['height'], Gimp.ImageBaseType.RGB)
    warnings = set()
    try:
        image.undo_disable()
        original = raster(image, folder, 'original', None, names['original'])
        cleanup = group(image, names['cleanup'])
        cleaned = raster(image, folder, 'clean', cleanup, names['clean'])
        mask = cleaned.create_mask(Gimp.AddMaskType.BLACK)
        require(cleaned.add_mask(mask), 'add_mask')
        buf = mask.get_buffer()
        buf.set(buf.get_extent(), 'Y u8', (folder / 'mask.raw').read_bytes())
        buf.flush()
        del buf
        mask.update(0, 0, data['width'], data['height'])
        cleaned.set_edit_mask(False)
        if data['alpha']:
            original.set_visible(False)
            cleaned.set_apply_mask(False)
        archive = group(image, names['masks'], False)
        raster(image, folder, 'mask', archive, names['mask'])
        drawing = group(image, names['drawing'])
        if (folder / 'residual.png').exists():
            raster(image, folder, 'residual', drawing, names['residual'])
        if data['marks']:
            # An isolated group confines erase-mode layers to preceding marks.
            marks = insert(image, Gimp.GroupLayer.new(image, names['paint']), drawing, names['paint'])
            require(marks.set_mode(Gimp.LayerMode.NORMAL), 'isolated paint group')
            for index, mark in enumerate(data['marks'], 1):
                label = names['eraser' if mark['erase'] else 'mark'] + f' {index:03}'
                mode = Gimp.LayerMode.ERASE if mark['erase'] else Gimp.LayerMode.NORMAL
                layer = Gimp.Layer.new(image, label, mark['w'], mark['h'], Gimp.ImageType.RGBA_IMAGE, 100., mode)
                insert(image, layer, marks, label)
                layer.set_offsets(*mark['pos'])
                buf = layer.get_buffer()
                buf.set(buf.get_extent(), "R'G'B'A u8", (folder / mark['file']).read_bytes())
                buf.flush()
                del buf
                layer.update(0, 0, mark['w'], mark['h'])
        bubbles = group(image, names['bubbles'])
        for record in data['bubbles']:
            vector(image, bubbles, record)
        if data['texts']:
            ref = group(image, names['reference'], False)
            raster(image, folder, 'reference', ref, names['appearance'])
        translations = group(image, names['translations'])
        fonts = font_index(Gimp.fonts_get_list(''))
        for record in data['texts']:
            text_layer(image, translations, record, fonts, warnings)
        image.undo_enable()
        output = Gio.File.new_for_path(str(folder / 'page.xcf'))
        require(Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, image, output), 'XCF')
    finally:
        image.delete()
    (folder / 'done.json').write_text(json.dumps(sorted(warnings)), encoding='utf-8')


if __name__ == '__main__':
    root = Path(os.environ['BT_XCF_WORK'])
    try:
        export(root)
    except Exception:
        (root / 'error.txt').write_text(traceback.format_exc(), encoding='utf-8')
        raise
