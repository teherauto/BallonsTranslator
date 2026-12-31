# Draw panel

Read this before changing drawing tools, canvas gestures, inpaint scheduling,
or drawing save/export behavior. Drawing shares the scene, cursors, and history
routing with the [text engine](text_engine.md); changes must preserve both modes.

## Ownership

| Concern | Owner |
| --- | --- |
| Tool selection, settings, accumulated masks, completion handling | [`DrawingPanel`](../../ballontranslator/ui/drawingpanel.py) |
| Input, gesture state, cancellation, previews, history routing | [`CustomGV` and `Canvas`](../../ballontranslator/ui/canvas.py) |
| Brush/shape rasterization and drawing composition | [`image_edit.py`](../../ballontranslator/ui/image_edit.py) |
| Reversible drawing and image/mask edits | [`drawing_commands.py`](../../ballontranslator/ui/drawing_commands.py) |
| Rect-tool blob selection model | [`BlobSelection`](../../ballontranslator/utils/blob_selection.py) |
| Inpainter preparation, scheduling, request validity | [`ModuleManager`](../../ballontranslator/ui/module_manager.py) |
| Saved tool preferences | [`DrawPanelConfig`](../../ballontranslator/utils/config.py) |
| Page changes and saving | [`MainWindow`](../../ballontranslator/ui/mainwindow.py), [`ProjImgTrans`](../../ballontranslator/utils/proj_imgtrans.py) |

Extend these owners rather than adding parallel gesture, composition, or
scheduling paths.

## State transitions

The selected tool, active gesture, retained mask, and outstanding inpaint request
have different lifetimes. A completed Ctrl-held mask survives mouse release;
an inpaint request can finish after the user changes tools or pages. A selected
tool can also be temporarily disabled while work is pending. Do not infer one
state from another.

Review press, move, release, cancellation, and asynchronous completion together.
Small changes to one handler can otherwise affect a later, unrelated action.

| Boundary | Contract to preserve |
| --- | --- |
| Mouse release | Only the initiating button can finish a gesture. A late release must not reuse a retained mask or turn it into an erase operation. |
| Tool or brush-mode change | Clear the old gesture and incompatible pending state without forgetting physically held modifiers. Broad canvas cleanup is not interchangeable with tool cleanup. |
| Modifier release | Ctrl accumulates inpaint masks as well as constraining Shift segments. Releasing it during an active stroke must wait for mouse release before submission. |
| Escape, history changes, mode exit, hide/deactivation, page replacement | Cancel applicable gestures and invalidate their anchors so later input cannot commit stale work. Application shortcuts and scene handlers must agree on cancellation. |
| Inpaint completion or failure | Restore input only for the tool that is still selected and visible. A temporary busy state must not discard a valid line anchor; completion must not reactivate a tool the user left. |
| Leaving the view | Hide guides, and keep modifier-key events from recreating them outside the canvas. |

Keep brush, shape-fill, and text-creation gestures independent. Paint and eraser
anchors must not connect to each other, and magic wand must remain outside the
brush-segment path. Coordinate conversion must agree between mouse events,
keyboard-driven previews, and committed pixels at every zoom level.

Speech bubble connections belong to the source tail, not the text box or a
saved style. A tip dropped inside another body stores its page-local bubble ID
and a normalized anchor. Resolve only on the current page. Canvas and XCF
share the merged outer contour and paint of the earliest member in drawing
order; individual hit areas and text flow remain independent. Verify multi-hop
chains, moving either end, dragging a tip out, deletion/undo and project reload.

The Selection Tool uses Rectangle, Lasso, and Polygon gestures owned by
`Canvas`. Gestures produce page-local geometry; `DrawingPanel` rasterizes
non-rectangular selections into the same cropped-mask request as rectangles.
Edge Extraction, Threshold Segmentation, and Use Existing Mask retain method
IDs 0, 1, and 2. The saved `rectool_*`/`recttool_*` preferences and tool ID 3
remain compatible; `selection_shape` defaults to `rectangle` for older settings.

Selection boundaries clip extracted masks before and after morphology and clip
background-fill regions. Restoration and completed backend results affect only
selected pixels, including requests without mask extraction. Outside pixels
and existing masks survive replacement/erosion inside the crop. The scheduler
freezes the selection boundary with its source snapshot and returns it to the
drawing owner without passing it to backend APIs.

Selection-mask post-processing uses a signed radius only in Use Existing Mask
mode. Its values down to `-25` erode the selected mask, and an erosion may remove
it completely. The other mask methods accept only zero or positive dilation.
When Existing Mask erosion removes pixels, the corresponding inpainted pixels
return to the original image; the final mask replaces the old mask inside the
selection.

Polygon drafts retain confirmed vertices separately from the hover endpoint.
Only the initiating button may extend/finish a gesture; a polygon can close at
its first vertex, on double-click, or on Enter. Escape, tool/shape changes,
history, hiding/deactivation, and page replacement discard drafts. Selection
guides carry `CONTROL_ITEM_DATA_KEY` and are excluded from exports. Shape
selection is disabled during submitted inference and restored on completion.

Magic Wand selects a region from image colors at one click. Circle and Rectangle
Brush share **Mask Region Mode**, which replaces the independent Flood Fill
shape. `DrawPanelConfig` migrates its old saved shape value to Circle Brush with
region mode enabled; older settings default to the normal brush mode.

A bare Shift press in the drawing window toggles region mode once, including
after focus moves to the page list or brush controls. TitleBar routes it through
the existing main-window hook with the same window scope as P/T shortcuts;
DrawingPanel ignores requests when inpaint brushes are inactive or hidden.
Text editors, other windows, popups, and modal dialogs keep their normal input.
Key release and key auto-repeat do not toggle it. Ctrl+Shift retains the ordinary
inpaint line shortcut outside
region mode. Toggling the mode sets displayed mask opacity to 20%, without
changing mask pixels or export alpha. The checkbox exposes the same state and
is disabled during a submitted inpaint operation.

`MaskRegionIndex` indexes four-connected on/off components from a mask snapshot
in the selection-preview worker. Hover reads the component under the pointer;
active strokes contribute only dirty brush rectangles and accumulate touched
component IDs. Circle and Rectangle use their normal footprints; rectangle
region strokes sweep the tip through each segment so the latest endpoint and
intervening regions are included. The preview item is a control guide excluded
from exports. Page/mask updates invalidate the index and outstanding previews;
mode exit and hiding release the index, and cancelled gestures do not recreate
a preview until the pointer moves again.

The live brush stroke remains visible above the component preview and is
excluded from export. Region cursor icons sit beyond the brush footprint's
bottom-right corner; the hotspot remains at the footprint center.

| Region operation | Preview and commit contract |
| --- | --- |
| Hover over mask-off | Magic-wand addition color and a bucket cursor. |
| Hover over mask-on | Orange deletion preview and a bucket cursor. |
| Left-button stroke | Addition preview includes every touched mask-off component. Ctrl retains completed strokes until release submits inpainting. |
| Right-button stroke | Deletion preview includes every touched mask-on component. Release restores their original pixels and clears their mask through canvas undo. |
| Any added component touches any page edge | Reject the entire accumulated addition. Show only rejected components with a red rejection color and prohibition cursor and highlight the responsible page edges; submit no inference or partial edit. |

Button press fixes the preview operation. Cursor feedback follows the hovered
pixel; addition on mask-on and clearing on mask-off hide the operation icon. Switching direction discards incompatible accumulated
strokes. Preview and submission use the same component and edge rules, and a
submission reuses the available index for the matching source snapshot.

While a rect-tool preview holds an editable blob selection,
`Canvas.blob_selection_active` routes left and right press, move, and release
to `DrawingPanel`, which owns the box, freehand, add, and remove gesture.
Middle-button panning still reaches the view, and the `O` key switches the box
rule only in this state. The selection exists only for the stroke detectors
(`canny_flood`, `connected_canny_flood`), lives exactly as long as the preview,
and stays undilated so the dilate slider applies on top of it. The background
fill paints the balloon rather than the mask, so an edited selection that
removes a detected blob or adds one outside the balloon must use the inpainter.

## Asynchronous work

Drawing requests use their own inpainter/profile selection while sharing module
resources with the full-page pipeline. Keep requests on the existing scheduler:
freeze settings and input when submitted, then validate the source before both
starting and applying work. Page identity alone is insufficient because undo
can change pixels in the same image object.

Submitting a rectangle consumes the selection once, even while its preview
remains visible. With **Use mask** enabled, the rectangle bounds both RGB
context and alpha sampling. With it disabled, LLM providers receive only the
selection without a mask. Local inpainters mask the entire selection and can
read surrounding RGB pixels even at page corners. Keep extra context outside
the edit mask and undo region.

Qwen uses the same area ratio and per-side padding limits for drawing, selected
blocks and full pages. Its local edits sample transparency within the tool's
original 2.5× window independently of RGB padding. Other local inpainters
keep rectangle alpha sampling inside the selection.

Tool/page changes and late worker results must be safe in either order. Discard
obsolete results without terminating native inference. Preparation completion
is not necessarily thread completion; preserve the continuation path that waits
for the worker to become available.

Preview work has a separate lifetime from inference. Invalidate obsolete previews
when their inputs change, avoid copying entire pages on every pointer movement,
and keep workers independent of widget lifetime.

## History and persistence

Editable speech bubbles are vector siblings of the Shape Fill previews under
the drawing layer. They sit above raster marks and below text. They are not
OCR flow outlines, and never enter the flattened inpainted image. The final
scene render includes the committed paths but excludes handles and live drafts.
The optional project field `speech_bubbles` maps page names to ordered records
in image pixels. Keep this data independent of text detection and translation.

With any bubble tool active, drag empty space to create a bubble or drag
its body to move it. Square handles resize it. The top round handle rotates;
the other round handles adjust tail width, curvature and tip. Right click
deselects instead of erasing. Edit Bubble accepts a tip angle in page axes
(0 right, 90 down) and a length measured from the body edge. An unlocked tail
moves with its body; pinning preserves the tip's page position. Apply Style
copies the current Shape Fill colors, alpha and border onto the selection.
Each completed gesture is one drawing-history command. Test page switching,
project round trips and export without guides in `tests/test_shape_fill.py`.

Thought balloons use a scalloped edge and a trail of circles. Shouts use
spikes. Add Tail appends another independently draggable tip, width and bend;
Remove Last Tail removes them in reverse order. Pinning affects all tips.
Pick a tail by number or drag one of its handles. Lightning Tail switches
only that tail to an angular bolt, including on thought balloons. Older
records without a lightning flag keep their original appearance.
My Styles saves the shape, fill, border, corner radius and primary tail
appearance in the user configuration, not the page, position or text link.

Auto-create Text Box is opt-in. Text Box also creates or links one existing
block (nearest first by default). The page-local link uses the block's
`speech_text_id`, not its position in the list. The text engine wraps inside
the safe body, not the tails. Drawing edits own the paired frame in drawing
history; text moves update the balloon in text history. Unlink and Delete
preserve text. Duplicating either side does not copy the link. Verify paired
history, persistence and text reflow in `tests/test_canvas_save_state.py`.

For the one-way GIMP archive, see [XCF export](xcf_export.hu.md).

Pen and raster shape edits belong to the drawing layer; inpaint and restoration belong
to the page image and mask. Keep those targets separate and route commands through
the canvas so undo and dirty-state accounting stay consistent. Shape fill must
not acquire an inpainting dependency.

Display and saving consume the same drawing composite. Changes must invalidate
it even when an existing image is edited in place. Guides must be excluded from
export, but hiding a guide does not cancel a gesture or remove its live pixels.

Review opacity must not alter saved pixels; intrinsic stroke/fill alpha must
survive saving. Bordered shape previews use the same page-clipped rasterizer as
committed shapes, composing fill and border before review opacity is applied.
Preview and drawing-layer display use smooth raster sampling at canvas zoom;
preview crops include a transparent sampling margin within the page. Saved
pixels remain at page resolution.
Check both the saved inpainted image and final result, and restore
temporary render state even when export fails. Persist tool preferences, not
anchors, pressed buttons, or previews.

## Verification

Follow [repository verification](../../AGENTS.md#verification). Exercise real
input sequences, including both release orders for overlapping mouse buttons,
held modifiers across tool changes, cancellation during a stroke, and late
inpaint completion after page/history changes. Include save/reload and export
failure paths when changing drawing pixels or render state.

| Area | Tests |
| --- | --- |
| Brush and shape gestures | `tests/test_brush_lines.py`, `tests/test_shape_fill.py` |
| Selection gestures, bounds, cancellation, compositing and undo | `tests/test_selection_tool.py` |
| Stroke cleanup and cursor handoff | `tests/test_canvas_stroke_lifecycle.py`, `tests/test_canvas_cursor_lifecycle.py` |
| Inpaint scheduling and drawing profiles | `tests/test_canvas_inpaint_lifecycle.py`, `tests/test_drawing_inpainter.py` |
| Wand selection and preview lifetime | `tests/test_inpaint_magic_wand.py`, `tests/test_magic_wand_canvas.py` |
| Mask Region Mode, preview and component editing | `tests/test_mask_region_mode.py`, `tests/test_inpaint_magic_wand.py` |

| Rect-tool blob selection | `tests/test_blob_selection.py` |
| Configuration and save/export | `tests/test_drawpanel_config.py`, `tests/test_editing_layer_opacity.py` |

Shared scene-event changes also need coverage for path ordering, text alpha-mask
editing, and text-transform undo. Verify binding-sensitive behavior under both
PyQt5 and PyQt6; report any native behavior that offscreen tests cannot establish.
