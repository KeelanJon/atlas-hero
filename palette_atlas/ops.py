"""Operators: atlas and swatch management, face mapping, export."""

import colorsys
import json
import math
import os

import bmesh
import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

from . import atlas, parts, shade, variants
from .props import active_atlas

GRID_ITEMS = [
    ("2", "2 x 2 (4 swatches)", ""),
    ("4", "4 x 4 (16 swatches)", ""),
    ("8", "8 x 8 (64 swatches)", ""),
    ("16", "16 x 16 (256 swatches)", ""),
]
RESOLUTION_ITEMS = [(str(n), f"{n} px", "") for n in (32, 64, 128, 256, 512, 1024)]

# name, colour, roughness, metallic, glow, opacity
PRESETS = {
    "PLAIN": ("Colour", (0.8, 0.8, 0.8), 0.6, 0.0, 0.0, 1.0),
    "STEEL": ("Steel", (0.56, 0.57, 0.58), 0.35, 1.0, 0.0, 1.0),
    "GOLD": ("Gold", (1.0, 0.71, 0.29), 0.3, 1.0, 0.0, 1.0),
    "LEATHER": ("Leather", (0.25, 0.12, 0.06), 0.7, 0.0, 0.0, 1.0),
    "WOOD": ("Wood", (0.35, 0.2, 0.1), 0.8, 0.0, 0.0, 1.0),
    "CLOTH": ("Cloth", (0.3, 0.08, 0.08), 0.95, 0.0, 0.0, 1.0),
    "SKIN": ("Skin", (0.8, 0.5, 0.38), 0.55, 0.0, 0.0, 1.0),
    "GLOW": ("Glow", (1.0, 0.6, 0.1), 0.5, 0.0, 1.0, 1.0),
    "GLASS": ("Glass", (0.6, 0.8, 0.9), 0.05, 0.0, 0.0, 0.3),
    "STONE": ("Stone", (0.33, 0.33, 0.31), 0.9, 0.0, 0.0, 1.0),
}
# Panel group each preset's swatches are shown under.
PRESET_GROUPS = {
    "PLAIN": "", "STEEL": "Metal", "GOLD": "Metal", "LEATHER": "Leather", "WOOD": "Wood", "CLOTH": "Cloth",
    "SKIN": "Skin", "GLOW": "Glow", "GLASS": "Glass", "STONE": "Stone",
}
# Materials offered by Build Palette, with how many tones each gets by default.
BUILD_COUNTS = {
    "STEEL": 3, "GOLD": 1, "LEATHER": 2, "WOOD": 1, "CLOTH": 2, "SKIN": 0, "STONE": 0, "GLOW": 1, "GLASS": 0,
}
PRESET_ITEMS = [(key, value[0], "") for key, value in PRESETS.items()]
STARTER = ("STEEL", "GOLD", "LEATHER", "WOOD", "CLOTH", "SKIN", "GLOW", "GLASS")


def _add_swatch(settings, name, color, roughness, metallic, emission, alpha, group=""):
    sw = settings.swatches.add()
    sw.name = name
    sw.group = group
    sw.color = color
    sw.roughness = roughness
    sw.metallic = metallic
    sw.emission = emission
    sw.alpha = alpha
    return sw


def _create_atlas(context, name, grid, resolution):
    mat = bpy.data.materials.new(name)
    settings = mat.palette_atlas
    settings.is_atlas = True
    settings.grid = grid
    settings.resolution = resolution
    context.scene.palette_atlas_material = mat
    return mat


def _check_layout(operator, grid, resolution, swatch_count):
    if resolution < grid * 2:
        operator.report({"ERROR"}, "Resolution is too small for that grid")
        return False
    if swatch_count > grid * grid:
        operator.report({"ERROR"}, f"That grid holds {grid * grid} swatches; the atlas has {swatch_count}")
        return False
    return True


def _mesh_targets(context):
    """Meshes to act on: the meshes being edited, or the selected mesh objects."""
    if context.mode == "EDIT_MESH":
        return [o for o in context.objects_in_mode_unique_data if o.type == "MESH"]
    seen = set()
    out = []
    for obj in context.selected_objects:
        if obj.type == "MESH" and obj.data.name not in seen:
            seen.add(obj.data.name)
            out.append(obj)
    return out


def _ensure_slot(obj, mat):
    materials = obj.data.materials
    for i, m in enumerate(materials):
        if m == mat:
            return i
    materials.append(mat)
    return len(materials) - 1


class _AtlasOperator:
    @classmethod
    def poll(cls, context):
        return active_atlas(context) is not None


# ---------------------------------------------------------------- atlas


class PALETTE_ATLAS_OT_new_atlas(bpy.types.Operator):
    """Create a new atlas: one material and one small texture that holds every colour"""

    bl_idname = "palette_atlas.new_atlas"
    bl_label = "New Atlas"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Name", default="Atlas")
    grid: EnumProperty(name="Grid", items=GRID_ITEMS, default="8")
    resolution: EnumProperty(name="Texture Size", items=RESOLUTION_ITEMS, default="128")
    starter: BoolProperty(
        name="Starter Palette", description="Begin with a set of common materials", default=True
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        grid = int(self.grid)
        resolution = int(self.resolution)
        if not _check_layout(self, grid, resolution, 0):
            return {"CANCELLED"}
        mat = _create_atlas(context, self.name or "Atlas", grid, resolution)
        with atlas.suspend_updates():
            if self.starter:
                for key in STARTER[: grid * grid]:
                    _add_swatch(mat.palette_atlas, *PRESETS[key], group=PRESET_GROUPS[key])
            else:
                _add_swatch(mat.palette_atlas, *PRESETS["PLAIN"])
        atlas.rebuild(mat)
        return {"FINISHED"}


def _tones(color, count):
    """count variants of a scene-linear colour, running from dark to light."""
    if count <= 1:
        return [tuple(color)]
    h, sat, val = colorsys.rgb_to_hsv(*[float(c) for c in atlas.linear_to_srgb(np.array(color))])
    out = []
    for i in range(count):
        v = val * (0.65 + 0.7 * i / (count - 1))
        sv = sat
        if v > 1.0:  # too bright to show: go paler instead
            sv = sat / v
            v = 1.0
        rgb = colorsys.hsv_to_rgb(h, sv, v)
        out.append(tuple(float(c) for c in atlas.srgb_to_linear(np.array(rgb))))
    return out


class PALETTE_ATLAS_OT_build_palette(bpy.types.Operator):
    """Build a palette from what the model is made of: choose how many tones each material gets"""

    bl_idname = "palette_atlas.build_palette"
    bl_label = "Build Palette"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Name", default="Atlas")
    add_to_current: BoolProperty(
        name="Add to Current Atlas", description="Add the swatches to the atlas in use, not a new one", default=False
    )

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        if active_atlas(context) is not None:
            layout.prop(self, "add_to_current")
        if not (self.add_to_current and active_atlas(context) is not None):
            layout.prop(self, "name")
        col = layout.column(align=True)
        for key in BUILD_COUNTS:
            col.prop(self, "count_" + key.lower())

    def execute(self, context):
        counts = [(key, getattr(self, "count_" + key.lower())) for key in BUILD_COUNTS]
        total = sum(n for _key, n in counts)
        if total == 0:
            self.report({"ERROR"}, "Give at least one material a swatch")
            return {"CANCELLED"}

        mat = active_atlas(context) if self.add_to_current else None
        if mat is not None:
            settings = mat.palette_atlas
            room = settings.grid * settings.grid - len(settings.swatches)
            if total > room:
                self.report({"ERROR"}, f"The atlas has room for {room} more swatches. Pick a larger grid under Layout")
                return {"CANCELLED"}
        else:
            grid = next(g for g in (2, 4, 8, 16) if g * g >= total)
            mat = _create_atlas(context, self.name or "Atlas", grid, max(64, grid * 16))
            settings = mat.palette_atlas

        with atlas.suspend_updates():
            for key, n in counts:
                label, color, roughness, metallic, emission, alpha = PRESETS[key]
                for i, tone in enumerate(_tones(color, n) if n else ()):
                    name = label if n == 1 else f"{label} {i + 1}"
                    _add_swatch(settings, name, tone, roughness, metallic, emission, alpha, PRESET_GROUPS[key])
        atlas.rebuild(mat)
        return {"FINISHED"}


for _key, _default in BUILD_COUNTS.items():
    PALETTE_ATLAS_OT_build_palette.__annotations__["count_" + _key.lower()] = IntProperty(
        name=PRESETS[_key][0], description="Number of tones, dark to light", min=0, max=16, default=_default
    )


class PALETTE_ATLAS_OT_change_layout(_AtlasOperator, bpy.types.Operator):
    """Change the grid, texture size or margin. Mapped faces keep their swatches and shading"""

    bl_idname = "palette_atlas.change_layout"
    bl_label = "Atlas Layout"
    bl_options = {"REGISTER", "UNDO"}

    grid: EnumProperty(name="Grid", items=GRID_ITEMS, default="8")
    resolution: EnumProperty(name="Texture Size", items=RESOLUTION_ITEMS, default="128")
    margin: IntProperty(
        name="Margin",
        description="Pixels kept clear inside each swatch edge, to stop colours bleeding with mipmaps",
        default=2,
        min=0,
        max=64,
    )

    def invoke(self, context, event):
        settings = active_atlas(context).palette_atlas
        self.margin = settings.margin
        if str(settings.grid) in {item[0] for item in GRID_ITEMS}:
            self.grid = str(settings.grid)
        if str(settings.resolution) in {item[0] for item in RESOLUTION_ITEMS}:
            self.resolution = str(settings.resolution)
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        grid = int(self.grid)
        resolution = int(self.resolution)
        if not _check_layout(self, grid, resolution, len(settings.swatches)):
            return {"CANCELLED"}
        old_grid = settings.grid
        old_inset = atlas.inset_fraction(settings)
        settings.grid = grid
        settings.resolution = resolution
        settings.margin = self.margin
        new_inset = atlas.inset_fraction(settings)
        if grid != old_grid or abs(new_inset - old_inset) > 1e-9:
            atlas.remap_uvs(mat, old_grid, grid, None, old_inset, new_inset)
        atlas.rebuild(mat)
        return {"FINISHED"}


# ---------------------------------------------------------------- swatches


class PALETTE_ATLAS_OT_add_swatch(_AtlasOperator, bpy.types.Operator):
    """Add a swatch to the atlas"""

    bl_idname = "palette_atlas.add_swatch"
    bl_label = "Add Swatch"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(name="Material", items=PRESET_ITEMS, default="PLAIN")

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        if len(settings.swatches) >= settings.grid * settings.grid:
            self.report({"ERROR"}, "The atlas is full. Pick a larger grid under Layout")
            return {"CANCELLED"}
        with atlas.suspend_updates():
            _add_swatch(settings, *PRESETS[self.preset], group=PRESET_GROUPS[self.preset])
        settings.active_index = len(settings.swatches) - 1
        atlas.rebuild(mat)
        return {"FINISHED"}


class PALETTE_ATLAS_OT_remove_swatch(_AtlasOperator, bpy.types.Operator):
    """Remove the active swatch. Faces on later swatches keep their colours"""

    bl_idname = "palette_atlas.remove_swatch"
    bl_label = "Remove Swatch"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        index = settings.active_index
        count = len(settings.swatches)
        if not 0 <= index < count:
            return {"CANCELLED"}
        # Later swatches shift down one cell; move their faces along with them.
        index_map = {i: i - 1 for i in range(index + 1, count)}
        if index_map:
            atlas.remap_uvs(mat, settings.grid, settings.grid, index_map)
        settings.swatches.remove(index)
        settings.active_index = max(0, min(index, count - 2))
        atlas.rebuild(mat)
        return {"FINISHED"}


class PALETTE_ATLAS_OT_move_swatch(_AtlasOperator, bpy.types.Operator):
    """Move the active swatch in the list. Mapped faces follow"""

    bl_idname = "palette_atlas.move_swatch"
    bl_label = "Move Swatch"
    bl_options = {"REGISTER", "UNDO"}

    direction: EnumProperty(items=[("UP", "Up", ""), ("DOWN", "Down", "")])

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        index = settings.active_index
        other = index - 1 if self.direction == "UP" else index + 1
        if not (0 <= index < len(settings.swatches) and 0 <= other < len(settings.swatches)):
            return {"CANCELLED"}
        atlas.remap_uvs(mat, settings.grid, settings.grid, {index: other, other: index})
        settings.swatches.move(index, other)
        settings.active_index = other
        atlas.rebuild(mat)
        return {"FINISHED"}


# ---------------------------------------------------------------- mapping


def _atlas_faces(context, obj, bm, mat):
    """Visible faces of a mesh that use the atlas; in Edit Mode, the selected ones if any are selected."""
    slots = atlas.material_slots(obj.data, mat)
    faces = [f for f in bm.faces if f.material_index in slots and not f.hide]
    if context.mode == "EDIT_MESH" and any(f.select for f in bm.faces):
        return [f for f in faces if f.select]
    return faces


def _map_faces(faces, uv_layer, settings, index, old_slots, slot):
    """Put faces on a swatch.

    Faces already on the atlas keep their shading: they slide across to the same
    place on the new swatch's ramp. Faces new to the atlas get the base colour.
    """
    grid = settings.grid
    u0, v0, u1, v1 = atlas.cell_rect(grid, index)
    flat = (atlas.shade_to_u(settings, index, 0.5), 0.5 * (v0 + v1))
    for face in faces:
        if face.material_index in old_slots:
            old = atlas.cell_index(grid, *atlas.face_uv_center(face, uv_layer))
            ou, ov = atlas.cell_rect(grid, old)[:2]
            for loop in face.loops:
                uv = loop[uv_layer].uv
                uv.x += u0 - ou
                uv.y += v0 - ov
        else:
            for loop in face.loops:
                loop[uv_layer].uv = flat
        face.material_index = slot


def _open_bmesh(mesh):
    if mesh.is_editmode:
        return bmesh.from_edit_mesh(mesh)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.normal_update()
    return bm


def _close_bmesh(mesh, bm, changed):
    if mesh.is_editmode:
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    else:
        if changed:
            bm.to_mesh(mesh)
            mesh.update()
        bm.free()


def _assign(context, mat, index):
    """Map the target faces onto a swatch. Returns the number of faces mapped."""
    settings = mat.palette_atlas
    edit = context.mode == "EDIT_MESH"
    total = 0
    for obj in _mesh_targets(context):
        mesh = obj.data
        bm = _open_bmesh(mesh)
        faces = [f for f in bm.faces if f.select] if edit else list(bm.faces)
        if faces:
            had_uvs = bm.loops.layers.uv.active is not None
            old_slots = atlas.material_slots(mesh, mat) if had_uvs else set()
            slot = _ensure_slot(obj, mat)
            uv_layer = bm.loops.layers.uv.verify()
            _map_faces(faces, uv_layer, settings, index, old_slots, slot)
            total += len(faces)
        _close_bmesh(mesh, bm, bool(faces))
    return total


def _auto_parts_object(context, obj, mat, counter, use_angle, angle, use_seam, use_sharp, min_faces):
    """Split one mesh into pieces and give each a swatch. Returns the number of pieces."""
    settings = mat.palette_atlas
    mesh = obj.data
    bm = _open_bmesh(mesh)
    faces = [f for f in bm.faces if not f.hide]
    if mesh.is_editmode and any(f.select for f in faces):
        faces = [f for f in faces if f.select]
    groups = []
    if faces:
        had_uvs = bm.loops.layers.uv.active is not None
        old_slots = atlas.material_slots(mesh, mat) if had_uvs else set()
        slot = _ensure_slot(obj, mat)
        uv_layer = bm.loops.layers.uv.verify()
        groups = parts.merge_small(parts.split(faces, use_angle, angle, use_seam, use_sharp), min_faces)
        picks = parts.choose_swatches(groups, len(settings.swatches), counter)
        for group, index in zip(groups, picks):
            _map_faces(group, uv_layer, settings, index, old_slots, slot)
    _close_bmesh(mesh, bm, bool(faces))
    return len(groups)


def _is_untextured(obj):
    """True when a mesh object has no material on any slot."""
    return not any(m is not None for m in obj.data.materials)


class PALETTE_ATLAS_OT_assign(_AtlasOperator, bpy.types.Operator):
    """Map faces onto the active swatch: selected faces in Edit Mode, whole selected objects in Object Mode"""

    bl_idname = "palette_atlas.assign"
    bl_label = "Assign Swatch"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(default=-1, options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        mat = active_atlas(context)
        return mat is not None and len(mat.palette_atlas.swatches) > 0 and context.mode in {"EDIT_MESH", "OBJECT"}

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        index = self.index if self.index >= 0 else settings.active_index
        if not 0 <= index < len(settings.swatches):
            return {"CANCELLED"}
        settings.active_index = index
        count = _assign(context, mat, index)
        if count == 0:
            self.report({"WARNING"}, "No faces to map. Select faces, or select a mesh object")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Mapped {count} faces to {settings.swatches[index].name}")
        return {"FINISHED"}


def _bucket_active(context):
    """True when the Paint Bucket is the active tool: then the model is painted by clicking on it."""
    try:
        tool = context.workspace.tools.from_space_view3d_mode(context.mode, create=False)
    except (AttributeError, TypeError):
        return False
    return tool is not None and tool.idname == "palette_atlas.bucket"


class PALETTE_ATLAS_OT_swatch_click(_AtlasOperator, bpy.types.Operator):
    """Make this swatch active. In Edit Mode, also map the selected faces onto it, unless the Paint Bucket is in use"""

    bl_idname = "palette_atlas.swatch_click"
    bl_label = "Swatch"
    bl_options = {"REGISTER", "UNDO"}

    index: IntProperty(options={"HIDDEN"})

    @classmethod
    def description(cls, context, properties):
        mat = active_atlas(context)
        paints = context.mode == "EDIT_MESH" and not _bucket_active(context)
        action = "Click to colour the selected faces" if paints else "Click to make it active"
        if mat is not None and 0 <= properties.index < len(mat.palette_atlas.swatches):
            return f"{mat.palette_atlas.swatches[properties.index].name}. {action}"
        return action

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        if not 0 <= self.index < len(settings.swatches):
            return {"CANCELLED"}
        settings.active_index = self.index
        if context.mode == "EDIT_MESH" and not _bucket_active(context):
            _assign(context, mat, self.index)
        return {"FINISHED"}


class PALETTE_ATLAS_OT_select_faces(_AtlasOperator, bpy.types.Operator):
    """Select every face mapped to the active swatch"""

    bl_idname = "palette_atlas.select_faces"
    bl_label = "Select Faces"
    bl_options = {"REGISTER", "UNDO"}

    extend: BoolProperty(name="Extend", description="Add to the current selection", default=False)

    @classmethod
    def poll(cls, context):
        return active_atlas(context) is not None and context.mode == "EDIT_MESH"

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        target = settings.active_index
        # In vertex or edge select mode, neighbouring faces would light up too.
        context.tool_settings.mesh_select_mode = (False, False, True)
        for obj in _mesh_targets(context):
            mesh = obj.data
            slots = atlas.material_slots(mesh, mat)
            bm = bmesh.from_edit_mesh(mesh)
            bm.select_mode = {"FACE"}
            uv_layer = bm.loops.layers.uv.active
            if not self.extend:
                for elems in (bm.verts, bm.edges, bm.faces):
                    for elem in elems:
                        elem.select = False
            if uv_layer is not None and slots:
                for face in bm.faces:
                    if face.hide or face.material_index not in slots:
                        continue
                    u, v = atlas.face_uv_center(face, uv_layer)
                    if atlas.cell_index(settings.grid, u, v) == target:
                        face.select_set(True)
            bm.select_flush_mode()
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        return {"FINISHED"}


class PALETTE_ATLAS_OT_pick_swatch(_AtlasOperator, bpy.types.Operator):
    """Make the swatch under the active face the active swatch"""

    bl_idname = "palette_atlas.pick_swatch"
    bl_label = "Pick from Face"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return active_atlas(context) is not None and context.mode == "EDIT_MESH"

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        obj = context.edit_object
        bm = bmesh.from_edit_mesh(obj.data)
        face = bm.faces.active
        uv_layer = bm.loops.layers.uv.active
        if face is None or uv_layer is None:
            self.report({"WARNING"}, "No active face")
            return {"CANCELLED"}
        if face.material_index not in atlas.material_slots(obj.data, mat):
            self.report({"WARNING"}, "The active face does not use this atlas")
            return {"CANCELLED"}
        index = atlas.cell_index(settings.grid, *atlas.face_uv_center(face, uv_layer))
        if index >= len(settings.swatches):
            self.report({"WARNING"}, "The active face is on an empty cell")
            return {"CANCELLED"}
        settings.active_index = index
        return {"FINISHED"}


# ---------------------------------------------------------------- shading


def _iter_atlas_targets(context, mat, write=True):
    """Yield (obj, faces, uv_layer) for every target mesh with faces on the atlas, saving changes after each."""
    for obj in _mesh_targets(context):
        mesh = obj.data
        if not atlas.material_slots(mesh, mat):
            continue
        bm = _open_bmesh(mesh)
        uv_layer = bm.loops.layers.uv.active
        faces = _atlas_faces(context, obj, bm, mat) if uv_layer is not None else []
        if faces:
            yield obj, faces, uv_layer
        _close_bmesh(mesh, bm, bool(faces) and write)


def _shade_targets(context, mat, operator, shader):
    """Run shader(obj, faces, uv_layer) -> (done, skipped) over every target mesh."""
    done = skipped = 0
    for obj, faces, uv_layer in _iter_atlas_targets(context, mat):
        d, k = shader(obj, faces, uv_layer)
        done += d
        skipped += k
    if done == 0:
        operator.report({"WARNING"}, "No faces on this atlas to shade. Assign swatches first")
        return {"CANCELLED"}
    note = f", {skipped} on empty cells skipped" if skipped else ""
    operator.report({"INFO"}, f"Shaded {done} faces{note}")
    return {"FINISHED"}


class _ShadeOperator:
    @classmethod
    def poll(cls, context):
        return active_atlas(context) is not None and context.mode in {"EDIT_MESH", "OBJECT"}


class PALETTE_ATLAS_OT_auto_shade(_ShadeOperator, bpy.types.Operator):
    """Shade every coloured face: lighter facing the light and on raised edges, darker in creases. Objects with no material are given part tones first"""

    bl_idname = "palette_atlas.auto_shade"
    bl_label = "Auto Shade"
    bl_options = {"REGISTER", "UNDO"}

    direction: FloatProperty(
        name="Direction",
        description="How much surfaces facing up and forward are lightened",
        min=0.0,
        max=2.0,
        default=0.5,
        subtype="FACTOR",
    )
    edges: FloatProperty(
        name="Edges",
        description="How much raised corners and rims are lightened, and inner corners darkened",
        min=0.0,
        max=2.0,
        default=0.6,
        subtype="FACTOR",
    )
    occlusion: FloatProperty(
        name="Occlusion",
        description="How much creases and covered areas are darkened",
        min=0.0,
        max=2.0,
        default=0.6,
        subtype="FACTOR",
    )
    distance: FloatProperty(
        name="Occlusion Reach",
        description="How far to look for nearby surfaces, as a fraction of the size of the model",
        min=0.01,
        max=1.0,
        default=0.15,
        subtype="FACTOR",
    )
    samples: IntProperty(
        name="Occlusion Samples",
        description="Rays per vertex. More is smoother and slower",
        min=4,
        max=128,
        default=24,
    )
    smooth: IntProperty(
        name="Soften",
        description="Blur the shading across neighbouring vertices",
        min=0,
        max=10,
        default=0,
    )
    color_untextured: BoolProperty(
        name="Colour Untextured Objects",
        description="Give objects that have no material a tone per loose part before shading",
        default=True,
    )

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        objects = _mesh_targets(context)
        if self.color_untextured and len(settings.swatches) > 0:
            counter = [0]
            for obj in objects:
                if _is_untextured(obj):
                    _auto_parts_object(context, obj, mat, counter, False, 0.0, True, False, 1)
        # Atlases made before ramps existed still hold a flat texture.
        atlas.rebuild(mat)
        bvh, diagonal = None, 1.0
        if self.occlusion > 0.0:
            if context.mode == "EDIT_MESH":
                for obj in objects:
                    obj.update_from_editmode()
            bvh, diagonal = shade.build_occluder(context, objects)

        def shader(obj, faces, uv_layer):
            shades = shade.vertex_shades(
                faces,
                obj.matrix_world,
                bvh,
                diagonal,
                self.direction,
                self.occlusion,
                self.edges,
                self.distance,
                self.samples,
                self.smooth,
            )
            return shade.apply_shades(faces, uv_layer, settings, shades)

        return _shade_targets(context, mat, self, shader)


class PALETTE_ATLAS_OT_flatten(_ShadeOperator, bpy.types.Operator):
    """Remove shading: put every coloured face back on the base colour of its swatch"""

    bl_idname = "palette_atlas.flatten"
    bl_label = "Flatten"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        return _shade_targets(
            context, mat, self, lambda obj, faces, uv_layer: shade.apply_shades(faces, uv_layer, settings)
        )


# ---------------------------------------------------------------- pieces


class _PieceOptions:
    use_angle: BoolProperty(
        name="Split by Angle", description="Start a new piece where the surface bends sharply", default=False
    )
    angle: FloatProperty(
        name="Angle", description="Bend that starts a new piece", subtype="ANGLE",
        min=math.radians(1.0), max=math.radians(180.0), default=math.radians(45.0),
    )
    use_seam: BoolProperty(name="Split at Seams", description="Start a new piece at UV seams", default=True)
    use_sharp: BoolProperty(name="Split at Sharp Edges", description="Start a new piece at edges marked sharp", default=False)


class PALETTE_ATLAS_OT_auto_parts(_PieceOptions, _AtlasOperator, bpy.types.Operator):
    """Give every piece of the model its own tone from the palette. Pieces that touch get different swatches"""

    bl_idname = "palette_atlas.auto_parts"
    bl_label = "Auto Parts"
    bl_options = {"REGISTER", "UNDO"}

    min_faces: IntProperty(
        name="Smallest Piece", description="Pieces with fewer faces join their neighbour", min=1, max=1000, default=1
    )
    offset: IntProperty(
        name="Palette Offset", description="Which swatch the largest piece starts on", min=0, max=255, default=0
    )

    @classmethod
    def poll(cls, context):
        mat = active_atlas(context)
        return mat is not None and len(mat.palette_atlas.swatches) > 0 and context.mode in {"EDIT_MESH", "OBJECT"}

    def execute(self, context):
        mat = active_atlas(context)
        counter = [self.offset]
        pieces = 0
        for obj in _mesh_targets(context):
            pieces += _auto_parts_object(
                context, obj, mat, counter, self.use_angle, self.angle, self.use_seam, self.use_sharp, self.min_faces
            )
        if pieces == 0:
            self.report({"WARNING"}, "Nothing to colour. Select a mesh object")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Coloured {pieces} pieces")
        return {"FINISHED"}


class PALETTE_ATLAS_OT_select_piece(_PieceOptions, bpy.types.Operator):
    """Grow the selection from the selected faces to the whole plate or rim they belong to"""

    bl_idname = "palette_atlas.select_piece"
    bl_label = "Select Piece"
    bl_options = {"REGISTER", "UNDO"}

    use_angle: BoolProperty(
        name="Split by Angle", description="Stop where the surface bends sharply", default=True
    )

    @classmethod
    def poll(cls, context):
        return context.mode == "EDIT_MESH"

    def execute(self, context):
        context.tool_settings.mesh_select_mode = (False, False, True)
        total = 0
        for obj in _mesh_targets(context):
            mesh = obj.data
            bm = bmesh.from_edit_mesh(mesh)
            bm.select_mode = {"FACE"}
            visible = [f for f in bm.faces if not f.hide]
            seeds = {f for f in visible if f.select}
            if seeds:
                for group in parts.split(visible, self.use_angle, self.angle, self.use_seam, self.use_sharp):
                    if not seeds.isdisjoint(group):
                        for face in group:
                            face.select_set(True)
                        total += len(group)
                bm.select_flush_mode()
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        if total == 0:
            self.report({"WARNING"}, "Select a face first")
            return {"CANCELLED"}
        return {"FINISHED"}


# ---------------------------------------------------------------- ramps and checks


class PALETTE_ATLAS_OT_ramp(_ShadeOperator, bpy.types.Operator):
    """Shade the coloured faces with a gradient that runs across them in one direction"""

    bl_idname = "palette_atlas.ramp"
    bl_label = "Ramp"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Direction",
        items=[
            ("Z", "Bottom to Top", "Along the world Z axis"),
            ("X", "Left to Right", "Along the world X axis"),
            ("Y", "Front to Back", "Along the world Y axis"),
            ("VIEW", "Up the View", "From the bottom of the viewport to the top"),
            ("RADIAL", "Centre Outward", "From the middle of the selection outward"),
        ],
        default="Z",
    )
    start: FloatProperty(
        name="Start", description="Shade at the start: 0 is full shadow, 1 is full light",
        min=0.0, max=1.0, default=0.0, subtype="FACTOR",
    )
    end: FloatProperty(
        name="End", description="Shade at the end: 0 is full shadow, 1 is full light",
        min=0.0, max=1.0, default=1.0, subtype="FACTOR",
    )

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        atlas.rebuild(mat)

        axis = {"X": Vector((1, 0, 0)), "Y": Vector((0, 1, 0))}.get(self.mode, Vector((0, 0, 1)))
        if self.mode == "VIEW" and context.region_data is not None:
            axis = context.region_data.view_rotation @ Vector((0, 1, 0))

        # First pass: where is every vertex, in world space?
        coords = {}
        for obj, faces, _uv in _iter_atlas_targets(context, mat, write=False):
            matrix = obj.matrix_world
            coords[obj.name] = {v.index: matrix @ v.co for f in faces for v in f.verts}
        points = [co for per_obj in coords.values() for co in per_obj.values()]
        if not points:
            self.report({"WARNING"}, "No faces on this atlas to shade. Assign swatches first")
            return {"CANCELLED"}

        if self.mode == "RADIAL":
            lo = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
            hi = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
            centre = (lo + hi) * 0.5
            measure = lambda co: (co - centre).length
        else:
            measure = lambda co: co.dot(axis)
        values = [measure(p) for p in points]
        low = min(values)
        span = max(values) - low
        if span <= 1e-5 * max(1.0, abs(low)):
            span = math.inf  # nothing to spread across: everything gets the start shade

        def shader(obj, faces, uv_layer):
            shades = {
                index: self.start + (self.end - self.start) * (measure(co) - low) / span
                for index, co in coords[obj.name].items()
            }
            return shade.apply_shades(faces, uv_layer, settings, shades)

        return _shade_targets(context, mat, self, shader)


def _view3d(context):
    """(region, region_3d) of the 3D viewport the operator runs in, or (None, None)."""
    area = context.area
    if area is None or area.type != "VIEW_3D":
        return None, None
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    return region, area.spaces.active.region_3d


class PALETTE_ATLAS_OT_ramp_draw(_ShadeOperator, bpy.types.Operator):
    """Drag across the model to shade it: the ramp runs from where you press (shadow) to where you release (light)"""

    bl_idname = "palette_atlas.ramp_draw"
    bl_label = "Draw Ramp"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Shape",
        items=[
            ("TWO_POINT", "Two Points", "A straight gradient between where you press and where you release"),
            ("STROKE", "Along a Line", "The gradient follows the line you draw"),
        ],
        default="TWO_POINT",
    )
    start: FloatProperty(
        name="Start", description="Shade at the start: 0 is full shadow, 1 is full light",
        min=0.0, max=1.0, default=0.0, subtype="FACTOR",
    )
    end: FloatProperty(
        name="End", description="Shade at the end: 0 is full shadow, 1 is full light",
        min=0.0, max=1.0, default=1.0, subtype="FACTOR",
    )
    stroke: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return (
            active_atlas(context) is not None
            and context.mode in {"EDIT_MESH", "OBJECT"}
            and context.area is not None
            and context.area.type == "VIEW_3D"
        )

    # -- interaction

    def invoke(self, context, event):
        region, _rv3d = _view3d(context)
        if region is None:
            self.report({"WARNING"}, "Use this in a 3D viewport")
            return {"CANCELLED"}
        self._region = region
        self._points = []
        self._drawing = False
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self._draw_line, (), "WINDOW", "POST_PIXEL")
        context.window.cursor_modal_set("CROSSHAIR")
        context.workspace.status_text_set(
            "Drag across the model: press at the shadow end, release at the light end.   Right-click or Esc: cancel"
        )
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def _finish(self, context):
        if getattr(self, "_handle", None) is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._handle, "WINDOW")
            self._handle = None
        context.window.cursor_modal_restore()
        context.workspace.status_text_set(None)
        self._region.tag_redraw()

    def modal(self, context, event):
        region = self._region
        x = event.mouse_x - region.x
        y = event.mouse_y - region.y

        if event.type in {"RIGHTMOUSE", "ESC"}:
            self._finish(context)
            return {"CANCELLED"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if not (0 <= x <= region.width and 0 <= y <= region.height):
                self._finish(context)
                return {"CANCELLED"}
            self._drawing = True
            self._points = [(x, y)]
        elif event.type == "MOUSEMOVE" and self._drawing:
            if self.mode == "TWO_POINT":
                self._points = [self._points[0], (x, y)]
            else:
                px, py = self._points[-1]
                if (x - px) ** 2 + (y - py) ** 2 >= 36.0:
                    self._points.append((x, y))
            region.tag_redraw()
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE" and self._drawing:
            if self._points[-1] != (x, y):
                self._points.append((x, y))
            points = self._points
            self._finish(context)
            sx, sy = points[0]
            ex, ey = points[-1]
            if len(points) < 2 or (self.mode == "TWO_POINT" and (ex - sx) ** 2 + (ey - sy) ** 2 < 25.0):
                self.report({"WARNING"}, "Drag further to draw a ramp")
                return {"CANCELLED"}
            self.stroke = ";".join(f"{px:.1f},{py:.1f}" for px, py in points)
            return self.execute(context)
        elif event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE"} and not self._drawing:
            return {"PASS_THROUGH"}  # still allow orbiting and zooming before the drag
        return {"RUNNING_MODAL"}

    def _draw_line(self):
        if bpy.context.region != self._region or len(self._points) < 2:
            return
        import gpu
        from gpu_extras.batch import batch_for_shader

        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.0)
        shader.bind()
        shader.uniform_float("color", (1.0, 1.0, 1.0, 0.9))
        batch_for_shader(shader, "LINE_STRIP", {"pos": self._points}).draw(shader)
        gpu.state.line_width_set(1.0)
        gpu.state.blend_set("NONE")

    # -- the actual shading

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        region, rv3d = _view3d(context)
        try:
            stroke = [tuple(float(c) for c in pair.split(",")) for pair in self.stroke.split(";") if pair]
        except ValueError:
            stroke = []
        if region is None or len(stroke) < 2:
            self.report({"WARNING"}, "Draw the ramp in a 3D viewport")
            return {"CANCELLED"}
        atlas.rebuild(mat)
        two_point = self.mode == "TWO_POINT"
        off_screen = (-1e6, -1e6)

        def shader(obj, faces, uv_layer):
            matrix = obj.matrix_world
            verts = list({v.index: v for f in faces for v in f.verts}.values())
            screen = []
            for v in verts:
                p = location_3d_to_region_2d(region, rv3d, matrix @ v.co)
                screen.append((p.x, p.y) if p is not None else off_screen)
            values = shade.stroke_values(screen, stroke, two_point)
            shades = {
                v.index: self.start + (self.end - self.start) * float(t) for v, t in zip(verts, values)
            }
            return shade.apply_shades(faces, uv_layer, settings, shades)

        return _shade_targets(context, mat, self, shader)


class PALETTE_ATLAS_OT_find_errors(_AtlasOperator, bpy.types.Operator):
    """Select faces whose UVs have slipped off their swatch: across two swatches, on an empty cell, or into the margin"""

    bl_idname = "palette_atlas.find_errors"
    bl_label = "Find Errors"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return active_atlas(context) is not None and context.mode == "EDIT_MESH"

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        grid = settings.grid
        count = len(settings.swatches)
        inset = atlas.uv_inset(settings)
        eps = 1e-5
        context.tool_settings.mesh_select_mode = (False, False, True)
        found = 0
        for obj in _mesh_targets(context):
            mesh = obj.data
            slots = atlas.material_slots(mesh, mat)
            bm = bmesh.from_edit_mesh(mesh)
            bm.select_mode = {"FACE"}
            for elems in (bm.verts, bm.edges, bm.faces):
                for elem in elems:
                    elem.select = False
            uv_layer = bm.loops.layers.uv.active
            if uv_layer is not None and slots:
                for face in bm.faces:
                    if face.hide or face.material_index not in slots:
                        continue
                    index = atlas.cell_index(grid, *atlas.face_uv_center(face, uv_layer))
                    u0, v0, u1, v1 = atlas.cell_rect(grid, index)
                    bad = index >= count
                    for loop in face.loops:
                        u, v = loop[uv_layer].uv
                        if not (u0 + inset - eps <= u <= u1 - inset + eps and v0 + inset - eps <= v <= v1 - inset + eps):
                            bad = True
                            break
                    if bad:
                        face.select_set(True)
                        found += 1
            bm.select_flush_mode()
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        self.report({"INFO"}, f"{found} faces off their swatch" if found else "No errors found")
        return {"FINISHED"}


# ---------------------------------------------------------------- colour edits


class PALETTE_ATLAS_OT_adjust_colors(_AtlasOperator, bpy.types.Operator):
    """Shift the hue, saturation, brightness and contrast of swatches. Tune the values in Adjust Last Operation"""

    bl_idname = "palette_atlas.adjust_colors"
    bl_label = "Adjust Colours"
    bl_options = {"REGISTER", "UNDO"}

    scope: EnumProperty(
        name="Swatches",
        items=[
            ("ACTIVE", "Active Swatch", ""),
            ("USED", "Used by Selection", "Swatches on the selected faces, or on the selected objects in Object Mode"),
            ("ALL", "Whole Palette", ""),
        ],
        default="ALL",
    )
    hue: FloatProperty(name="Hue", min=-0.5, max=0.5, default=0.0)
    saturation: FloatProperty(name="Saturation", min=0.0, max=2.0, default=1.0)
    brightness: FloatProperty(name="Brightness", min=0.0, max=2.0, default=1.0)
    contrast: FloatProperty(name="Contrast", min=0.0, max=2.0, default=1.0)

    def _indices(self, context, mat):
        settings = mat.palette_atlas
        count = len(settings.swatches)
        if self.scope == "ACTIVE":
            return {settings.active_index} if settings.active_index < count else set()
        if self.scope == "ALL":
            return set(range(count))
        used = set()
        for _obj, faces, uv_layer in _iter_atlas_targets(context, mat, write=False):
            for face in faces:
                used.add(atlas.cell_index(settings.grid, *atlas.face_uv_center(face, uv_layer)))
        return {i for i in used if i < count}

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        indices = self._indices(context, mat)
        if not indices:
            self.report({"WARNING"}, "No swatches to adjust")
            return {"CANCELLED"}
        def adjusted(color):
            rgb = [float(c) for c in atlas.linear_to_srgb(np.array(color[:]))]
            h, s, v = colorsys.rgb_to_hsv(*rgb)
            rgb = colorsys.hsv_to_rgb(
                (h + self.hue) % 1.0, min(1.0, s * self.saturation), min(1.0, v * self.brightness)
            )
            rgb = [min(1.0, max(0.0, (c - 0.5) * self.contrast + 0.5)) for c in rgb]
            return [float(c) for c in atlas.srgb_to_linear(np.array(rgb))]

        with atlas.suspend_updates():
            for i in indices:
                sw = settings.swatches[i]
                sw.color = adjusted(sw.color)
                if sw.use_custom_ramp:
                    sw.shadow_color = adjusted(sw.shadow_color)
                    sw.light_color = adjusted(sw.light_color)
        atlas.rebuild(mat)
        return {"FINISHED"}


# ---------------------------------------------------------------- files


def _swatch_values(sw):
    """The colour and surface values of a swatch, or of a swatch in a variant, for a palette file."""
    values = {
        "color": [round(c, 6) for c in sw.color],
        "roughness": round(sw.roughness, 6),
        "metallic": round(sw.metallic, 6),
        "emission": round(sw.emission, 6),
        "alpha": round(sw.alpha, 6),
    }
    if sw.use_custom_ramp:
        values["shadow_color"] = [round(c, 6) for c in sw.shadow_color]
        values["light_color"] = [round(c, 6) for c in sw.light_color]
    return values


def _read_variants(settings, data):
    """Variants from a palette file. Each lists values in swatch order."""
    saved = data.get("variants")
    if not isinstance(saved, list) or not saved:
        return
    variants.ensure_uids(settings)
    for item in saved:
        variant = settings.variants.add()
        variant.name = str(item.get("name", "Variant"))
        variant.shadow = float(item.get("shadow", settings.shadow))
        variant.light = float(item.get("light", settings.light))
        for sw, values in zip(settings.swatches, item.get("swatches", ())):
            entry = variant.values.add()
            entry.uid = sw.uid
            entry.color = [float(c) for c in values.get("color", sw.color)][:3]
            entry.roughness = float(values.get("roughness", sw.roughness))
            entry.metallic = float(values.get("metallic", sw.metallic))
            entry.emission = float(values.get("emission", sw.emission))
            entry.alpha = float(values.get("alpha", sw.alpha))
            if "shadow_color" in values and "light_color" in values:
                entry.shadow_color = [float(c) for c in values["shadow_color"]][:3]
                entry.light_color = [float(c) for c in values["light_color"]][:3]
                entry.ramp_set = entry.use_custom_ramp = True
    live = min(max(int(data.get("active_variant", 0)), 0), len(settings.variants) - 1)
    settings.stored_variant = live
    with variants._Busy():
        settings.active_variant = live


class PALETTE_ATLAS_OT_export_json(_AtlasOperator, bpy.types.Operator, ExportHelper):
    """Save the palette to a JSON file, to start another model from it"""

    bl_idname = "palette_atlas.export_json"
    bl_label = "Save Palette"

    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def invoke(self, context, event):
        self.filepath = bpy.path.clean_name(active_atlas(context).name) + ".json"
        return super().invoke(context, event)

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        variants.sync(settings)
        data = {
            "format": "palette_atlas",
            "version": 1,
            "name": mat.name,
            "grid": settings.grid,
            "resolution": settings.resolution,
            "margin": settings.margin,
            "shadow": round(settings.shadow, 6),
            "light": round(settings.light, 6),
            "smooth": settings.smooth,
            "swatches": [{"name": sw.name, "group": sw.group, **_swatch_values(sw)} for sw in settings.swatches],
        }
        if settings.variants:
            data["active_variant"] = settings.stored_variant
            data["variants"] = []
            for i, variant in enumerate(settings.variants):
                shown = variants.view(settings, i)
                data["variants"].append(
                    {
                        "name": variant.name,
                        "shadow": round(shown.shadow, 6),
                        "light": round(shown.light, 6),
                        "swatches": [_swatch_values(sw) for sw in shown.swatches],
                    }
                )
        with open(self.filepath, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
        self.report({"INFO"}, f"Saved palette to {self.filepath}")
        return {"FINISHED"}


class PALETTE_ATLAS_OT_import_json(bpy.types.Operator, ImportHelper):
    """Create a new atlas from a saved palette file"""

    bl_idname = "palette_atlas.import_json"
    bl_label = "Load Palette"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={"HIDDEN"})

    def execute(self, context):
        try:
            with open(self.filepath, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if data.get("format") != "palette_atlas":
                raise ValueError("not an Atlas Hero palette file")
            grid = int(data["grid"])
            resolution = int(data["resolution"])
            swatches = list(data["swatches"])
        except (OSError, ValueError, KeyError, TypeError) as err:
            self.report({"ERROR"}, f"Could not read palette: {err}")
            return {"CANCELLED"}
        if not _check_layout(self, grid, resolution, len(swatches)):
            return {"CANCELLED"}

        mat = _create_atlas(context, str(data.get("name") or "Atlas"), grid, resolution)
        settings = mat.palette_atlas
        with atlas.suspend_updates():
            settings.margin = int(data.get("margin", 2))
            settings.shadow = float(data.get("shadow", 0.5))
            settings.light = float(data.get("light", 0.5))
            settings.smooth = bool(data.get("smooth", True))
            for item in swatches:
                sw = _add_swatch(
                    settings,
                    str(item.get("name", "Swatch")),
                    [float(c) for c in item.get("color", (0.8, 0.8, 0.8))][:3],
                    float(item.get("roughness", 0.6)),
                    float(item.get("metallic", 0.0)),
                    float(item.get("emission", 0.0)),
                    float(item.get("alpha", 1.0)),
                    str(item.get("group", "")),
                )
                if "shadow_color" in item and "light_color" in item:
                    sw.ramp_set = True
                    sw.shadow_color = [float(c) for c in item["shadow_color"]][:3]
                    sw.light_color = [float(c) for c in item["light_color"]][:3]
                    sw.use_custom_ramp = True
            try:
                _read_variants(settings, data)
            except (ValueError, TypeError, AttributeError) as err:
                settings.variants.clear()
                self.report({"WARNING"}, f"Variants in the file could not be read: {err}")
        atlas.rebuild(mat)
        return {"FINISHED"}


class PALETTE_ATLAS_OT_export_textures(_AtlasOperator, bpy.types.Operator):
    """Write the atlas as PNG texture maps for a game engine"""

    bl_idname = "palette_atlas.export_textures"
    bl_label = "Export Textures"

    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN"})
    filter_folder: BoolProperty(default=True, options={"HIDDEN"})
    preset: EnumProperty(
        name="Preset",
        items=[
            ("GENERIC", "Generic", "Base Color, Roughness, Metallic and Emission as separate maps"),
            ("UNITY", "Unity", "Base Color, Metallic with Smoothness in alpha, Emission"),
            ("UNREAL", "Unreal", "Base Color, ORM (occlusion, roughness, metallic), Emission"),
        ],
        default="GENERIC",
    )
    all_variants: BoolProperty(
        name="All Variants",
        description="Write one set of textures per colour variant, named after the variant. "
        "Off: only the variant being shown",
        default=True,
    )

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def _files(self, shown):
        """(suffix, pixels, colour space) for each texture of one colouring of the atlas."""
        maps = atlas.channel_maps(shown)
        rough, metal, emit, alpha = maps["roughness"], maps["metallic"], maps["emission"], maps["alpha"]
        ones = np.ones_like(rough)
        color = atlas.linear_to_srgb(maps["color"])
        glow = atlas.linear_to_srgb(maps["color"] * emit[..., None])

        def grey(a):
            return np.dstack((a, a, a, ones))

        files = [
            ("BaseColor", np.dstack((color, alpha)), "sRGB"),
            ("Emission", np.dstack((glow, ones)), "sRGB"),
        ]
        if self.preset == "UNITY":
            files.append(("MetallicSmoothness", np.dstack((metal, metal, metal, 1.0 - rough)), "Non-Color"))
        elif self.preset == "UNREAL":
            files.append(("ORM", np.dstack((ones, rough, metal, ones)), "Non-Color"))
        else:
            files.append(("Roughness", grey(rough), "Non-Color"))
            files.append(("Metallic", grey(metal), "Non-Color"))
        return files

    def execute(self, context):
        mat = active_atlas(context)
        settings = mat.palette_atlas
        stem = bpy.path.clean_name(mat.name)
        if settings.variants and self.all_variants:
            variants.ensure_uids(settings)
            sets = [
                (f"{stem}_{bpy.path.clean_name(variant.name)}", variants.view(settings, i))
                for i, variant in enumerate(settings.variants)
            ]
            if len({name.lower() for name, _shown in sets}) < len(sets):
                self.report({"ERROR"}, "Two variants would export to the same file names. Rename one")
                return {"CANCELLED"}
        else:
            sets = [(stem, settings)]

        directory = bpy.path.abspath(self.directory)
        count = 0
        try:
            os.makedirs(directory, exist_ok=True)
            for name, shown in sets:
                for suffix, pixels, colorspace in self._files(shown):
                    atlas.save_png(os.path.join(directory, f"{name}_{suffix}.png"), pixels, colorspace)
                    count += 1
        except (OSError, RuntimeError) as err:
            self.report({"ERROR"}, f"Export failed: {err}")
            return {"CANCELLED"}
        if len(sets) > 1:
            self.report({"INFO"}, f"Exported {count} textures for {len(sets)} variants to {directory}")
        else:
            self.report({"INFO"}, f"Exported {count} textures to {directory}")
        return {"FINISHED"}


# ---------------------------------------------------------------- variants


class PALETTE_ATLAS_OT_variant_add(_AtlasOperator, bpy.types.Operator):
    """Add a colour variant that starts as a copy of the current colours. Variants share the swatches, so the model needs no changes"""

    bl_idname = "palette_atlas.variant_add"
    bl_label = "New Variant"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Name", default="Variant")

    def invoke(self, context, event):
        settings = active_atlas(context).palette_atlas
        self.name = variants.unique_name(settings, f"Variant {max(len(settings.variants), 1) + 1}")
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        mat = active_atlas(context)
        first = not mat.palette_atlas.variants
        variant = variants.add(mat, self.name)
        if first:
            self.report({"INFO"}, f'Kept the colours so far as "Original". Now editing "{variant.name}"')
        return {"FINISHED"}


class PALETTE_ATLAS_OT_variant_remove(_AtlasOperator, bpy.types.Operator):
    """Remove the active colour variant. Its colours are lost; the swatches and the model stay"""

    bl_idname = "palette_atlas.variant_remove"
    bl_label = "Remove Variant"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        mat = active_atlas(context)
        return mat is not None and len(mat.palette_atlas.variants) > 0

    def execute(self, context):
        mat = active_atlas(context)
        variants.remove(mat, mat.palette_atlas.stored_variant)
        return {"FINISHED"}


classes = (
    PALETTE_ATLAS_OT_new_atlas,
    PALETTE_ATLAS_OT_build_palette,
    PALETTE_ATLAS_OT_change_layout,
    PALETTE_ATLAS_OT_add_swatch,
    PALETTE_ATLAS_OT_remove_swatch,
    PALETTE_ATLAS_OT_move_swatch,
    PALETTE_ATLAS_OT_assign,
    PALETTE_ATLAS_OT_swatch_click,
    PALETTE_ATLAS_OT_select_faces,
    PALETTE_ATLAS_OT_pick_swatch,
    PALETTE_ATLAS_OT_auto_shade,
    PALETTE_ATLAS_OT_flatten,
    PALETTE_ATLAS_OT_auto_parts,
    PALETTE_ATLAS_OT_select_piece,
    PALETTE_ATLAS_OT_ramp,
    PALETTE_ATLAS_OT_ramp_draw,
    PALETTE_ATLAS_OT_find_errors,
    PALETTE_ATLAS_OT_adjust_colors,
    PALETTE_ATLAS_OT_export_json,
    PALETTE_ATLAS_OT_import_json,
    PALETTE_ATLAS_OT_export_textures,
    PALETTE_ATLAS_OT_variant_add,
    PALETTE_ATLAS_OT_variant_remove,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
