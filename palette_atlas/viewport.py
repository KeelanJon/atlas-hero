"""The swatch palette drawn in the 3D viewport: every tile is its gradient, and the tile itself is the button.

Blender's panels cannot make a picture clickable, so the palette is a gizmo that
draws itself and answers the mouse. A click runs the same operator as before:
make the swatch active and, in Edit Mode, paint the selected faces.
"""

import math

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import atlas
from .props import active_atlas

TILE = 34  # pixels at interface scale 1
GAP = 3
PAD = 8
HEADING = 17
NAME_ROW = 20
COLUMNS = 4
MAX_COLUMNS = 16
STEPS = 12  # colour steps drawn up each tile; even, so the middle is the exact base colour
MARGIN = 12

_strips = {}
_texture = {}


def swatch_groups(swatches):
    """Swatch indices by group name, in first-seen order."""
    groups = {}
    for i, sw in enumerate(swatches):
        groups.setdefault(sw.group.strip(), []).append(i)
    return groups


class Layout:
    """Where everything in the palette sits, in region pixels."""

    __slots__ = ("bounds", "tiles", "headings", "name_pos", "columns")

    def hit(self, x, y):
        """Swatch index under a point, -1 for the palette background, None outside the palette."""
        x0, y0, x1, y1 = self.bounds
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return None
        for index, (tx0, ty0, tx1, ty1) in self.tiles.items():
            if tx0 <= x <= tx1 and ty0 <= y <= ty1:
                return index
        return -1


def build_layout(groups, left, bottom, max_height, scale=1.0):
    """Lay the palette out upwards from its bottom-left corner.

    groups is {name: [swatch index, ...]}. Tiles sit four to a row; more per row
    only when the palette would otherwise be taller than max_height.
    """
    tile, gap, pad = TILE * scale, GAP * scale, PAD * scale
    heading, name_row = HEADING * scale, NAME_ROW * scale
    show_headings = len(groups) > 1 or any(groups)
    columns = COLUMNS
    while True:
        rows = sum(math.ceil(len(indices) / columns) for indices in groups.values())
        height = 2 * pad + name_row + rows * (tile + gap) + (len(groups) * heading if show_headings else 0)
        if height <= max_height or columns >= MAX_COLUMNS:
            break
        columns += 1
    width = 2 * pad + columns * tile + (columns - 1) * gap

    lay = Layout()
    lay.columns = columns
    lay.bounds = (left, bottom, left + width, bottom + height)
    lay.tiles = {}
    lay.headings = []
    y = bottom + height - pad - name_row
    lay.name_pos = (left + pad, y + 6 * scale)
    for name, indices in groups.items():
        if show_headings:
            y -= heading
            lay.headings.append(((name or "Other").upper(), left + pad, y + 5 * scale))
        for n, index in enumerate(indices):
            column = n % columns
            if column == 0:
                y -= tile + gap
            x = left + pad + column * (tile + gap)
            lay.tiles[index] = (x, y + gap, x + tile, y + gap + tile)
    return lay


def _anchor(context):
    """Bottom-left corner clear of the toolbar and asset shelf, and the height available."""
    region = context.region
    left = bottom = 0
    for other in context.area.regions:
        if other.type == "WINDOW" or other.width <= 1 or other.height <= 1:
            continue
        if other.alignment == "LEFT":
            left = max(left, other.x + other.width - region.x)
        elif other.alignment == "BOTTOM":
            bottom = max(bottom, other.y + other.height - region.y)
    left = left if 0 < left < region.width / 2 else 0
    bottom = bottom if 0 < bottom < region.height / 2 else 0
    return left, bottom


def layout_for(context):
    mat = active_atlas(context)
    if mat is None or not mat.palette_atlas.swatches:
        return None, None
    settings = mat.palette_atlas
    scale = context.preferences.system.ui_scale
    left, bottom = _anchor(context)
    margin = MARGIN * scale
    lay = build_layout(
        swatch_groups(settings.swatches),
        left + margin,
        bottom + margin,
        context.region.height - bottom - 2 * margin - 40 * scale,
        scale,
    )
    return lay, settings


def _strip(swatch, settings):
    """Display colours up a tile, shadow at the bottom to light at the top."""
    ends = atlas.swatch_ends(swatch, settings)
    key = tuple(round(float(c), 4) for end in ends for c in end)
    strip = _strips.get(key)
    if strip is None:
        if len(_strips) > 2000:
            _strips.clear()
        ramp = atlas.linear_to_srgb(atlas.ramp_row(ends, STEPS, 0))
        strip = _strips[key] = [(float(r), float(g), float(b), 1.0) for r, g, b in ramp]
    return strip


def _rects(shader, rects, color):
    verts, indices = [], []
    for x0, y0, x1, y1 in rects:
        base = len(verts)
        verts.extend(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
        indices.extend(((base, base + 1, base + 2), (base, base + 2, base + 3)))
    if verts:
        shader.uniform_float("color", color)
        batch_for_shader(shader, "TRIS", {"pos": verts}, indices=indices).draw(shader)


def _frame(rect, grow, width):
    """Four thin rectangles outlining rect."""
    x0, y0, x1, y1 = rect[0] - grow, rect[1] - grow, rect[2] + grow, rect[3] + grow
    return (
        (x0, y0, x1, y0 + width),
        (x0, y1 - width, x1, y1),
        (x0, y0, x0 + width, y1),
        (x1 - width, y0, x1, y1),
    )


class PALETTE_ATLAS_GT_palette(bpy.types.Gizmo):
    bl_idname = "PALETTE_ATLAS_GT_palette"

    __slots__ = ("hover",)

    def setup(self):
        self.hover = -1
        self.target_set_operator("palette_atlas.swatch_click").index = -1

    def test_select(self, context, location):
        lay, _settings = layout_for(context)
        index = lay.hit(location[0], location[1]) if lay is not None else None
        hover = -1 if index is None else index
        if hover != getattr(self, "hover", -1):
            self.hover = hover
            self.target_set_operator("palette_atlas.swatch_click").index = hover
            context.region.tag_redraw()
        # Anywhere on the palette takes the click, so it never falls through to the model behind.
        return -1 if index is None else 0

    def draw(self, context):
        lay, settings = layout_for(context)
        if lay is None:
            return
        scale = context.preferences.system.ui_scale
        swatches = settings.swatches
        hover = getattr(self, "hover", -1) if self.is_highlight else -1

        gpu.state.depth_test_set("NONE")
        gpu.state.blend_set("ALPHA")
        flat = gpu.shader.from_builtin("UNIFORM_COLOR")
        flat.bind()
        _rects(flat, [lay.bounds], (0.09, 0.09, 0.1, 0.9))

        # The gradients go to the screen as one small texture: a column per swatch,
        # shadow at the bottom. Texture filtering does the blending.
        order = list(lay.tiles)
        strips = [_strip(swatches[index], settings) for index in order]
        key = tuple(id(strip) for strip in strips)
        if _texture.get("key") != key:
            data = [c for step in range(STEPS) for strip in strips for c in strip[step]]
            if bpy.app.version < (5, 0, 0):
                # Before 5.0 the viewport converts texture colours for display itself.
                data = [c if n % 4 == 3 else float(atlas.srgb_to_linear(c)) for n, c in enumerate(data)]
            _texture["key"] = key
            _texture["strips"] = strips  # keeps the ids in key alive
            _texture["tex"] = gpu.types.GPUTexture(
                (len(order), STEPS), format="RGBA16F", data=gpu.types.Buffer("FLOAT", len(data), data)
            )
        verts, coords, indices = [], [], []
        v0, v1 = 0.5 / STEPS, 1.0 - 0.5 / STEPS
        for n, index in enumerate(order):
            x0, y0, x1, y1 = lay.tiles[index]
            u = (n + 0.5) / len(order)
            base = len(verts)
            verts.extend(((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
            coords.extend(((u, v0), (u, v0), (u, v1), (u, v1)))
            indices.extend(((base, base + 1, base + 2), (base, base + 2, base + 3)))
        image = gpu.shader.from_builtin("IMAGE")
        image.bind()
        image.uniform_sampler("image", _texture["tex"])
        # Blending is off for the tiles: with it on, the edge shared by a tile's two triangles shows as a seam.
        gpu.state.blend_set("NONE")
        batch_for_shader(image, "TRIS", {"pos": verts, "texCoord": coords}, indices=indices).draw(image)
        gpu.state.blend_set("ALPHA")

        flat.bind()
        line = max(1.0, round(2 * scale))
        if hover in lay.tiles and hover != settings.active_index:
            _rects(flat, _frame(lay.tiles[hover], line, line), (1.0, 1.0, 1.0, 0.55))
        if settings.active_index in lay.tiles:
            rect = lay.tiles[settings.active_index]
            _rects(flat, _frame(rect, 2 * line, line), (0.09, 0.09, 0.1, 1.0))
            _rects(flat, _frame(rect, line, line), (1.0, 1.0, 1.0, 1.0))
        gpu.state.blend_set("NONE")

        font = 0
        blf.size(font, 10 * scale)
        blf.color(font, 0.62, 0.62, 0.65, 1.0)
        for text, x, y in lay.headings:
            blf.position(font, x, y, 0)
            blf.draw(font, text)
        shown = hover if hover in lay.tiles else settings.active_index
        if 0 <= shown < len(swatches):
            blf.size(font, 12 * scale)
            blf.color(font, 1.0, 1.0, 1.0, 1.0)
            blf.position(font, lay.name_pos[0], lay.name_pos[1], 0)
            blf.draw(font, swatches[shown].name)


class PALETTE_ATLAS_GGT_palette(bpy.types.GizmoGroup):
    bl_idname = "PALETTE_ATLAS_GGT_palette"
    bl_label = "Palette Atlas Swatches"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options = {"PERSISTENT"}

    @classmethod
    def poll(cls, context):
        if not getattr(context.scene, "palette_atlas_show_palette", False):
            return False
        if context.mode not in {"OBJECT", "EDIT_MESH"}:
            return False
        mat = active_atlas(context)
        return mat is not None and len(mat.palette_atlas.swatches) > 0

    def setup(self, context):
        self.gizmos.new(PALETTE_ATLAS_GT_palette.bl_idname)


classes = (PALETTE_ATLAS_GT_palette, PALETTE_ATLAS_GGT_palette)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    _strips.clear()
    _texture.clear()
