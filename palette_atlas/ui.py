"""Sidebar panel: 3D Viewport > N > Palette Atlas.

One page, in the order of work: pick a swatch, paint, tune the swatch, shade.
Picking and editing a colour sit together because that is the loop used most.
Less frequent tools fold away in sections at the bottom. The big clickable
swatch tiles are drawn in the viewport (see viewport.py); the list here is the
same palette with names, for renaming and for when the viewport palette is off.
"""

import bpy

from . import bucket, icons
from .props import active_atlas


def _heading(layout, text):
    row = layout.row()
    row.enabled = False
    row.label(text=text)


def _section(layout, idname, text, closed=False):
    """A foldable section. Returns its body, or None while folded."""
    header, body = layout.panel(idname, default_closed=closed)
    header.label(text=text)
    return body


class PALETTE_ATLAS_UL_swatches(bpy.types.UIList):
    """Swatches as rows: gradient, name, group. The whole row selects."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index=0, flt_flag=0):
        row = layout.row(align=True)
        row.template_icon(icon_value=icons.ramp_icon(item, data), scale=1.2)
        row.prop(item, "name", text="", emboss=False)
        if item.group.strip():
            sub = row.row()
            sub.alignment = "RIGHT"
            sub.enabled = False
            sub.label(text=item.group)


class PALETTE_ATLAS_UL_variants(bpy.types.UIList):
    """Colour variants as rows. A click switches the palette; a double click renames."""

    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index=0, flt_flag=0):
        layout.prop(item, "name", text="", emboss=False)


class PALETTE_ATLAS_PT_main(bpy.types.Panel):
    bl_label = "Palette Atlas"
    bl_idname = "PALETTE_ATLAS_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Palette Atlas"

    def draw(self, context):
        layout = self.layout
        scene = context.scene

        row = layout.row(align=True)
        row.prop(scene, "palette_atlas_material", text="")
        row.operator("palette_atlas.build_palette", text="", icon="PRESET_NEW")
        row.operator("palette_atlas.new_atlas", text="", icon="ADD")
        row.operator("palette_atlas.import_json", text="", icon="FILE_FOLDER")

        mat = active_atlas(context)
        if mat is None:
            col = layout.column()
            col.scale_y = 1.4
            col.operator("palette_atlas.build_palette", icon="PRESET_NEW")
            _heading(layout, "Or add an empty atlas, or load one")
            return
        settings = mat.palette_atlas

        self._swatches(layout, context, settings)
        self._paint(layout, context)

        body = _section(layout, "palette_atlas_swatch", "Swatch")
        if body is not None:
            self._swatch(body, settings)
        body = _section(layout, "palette_atlas_variants", "Variants")
        if body is not None:
            self._variants(body, settings)
        body = _section(layout, "palette_atlas_shade", "Shade")
        if body is not None:
            self._shade(body, settings)
        body = _section(layout, "palette_atlas_atlas", "Atlas", closed=True)
        if body is not None:
            self._atlas(body, settings)
        body = _section(layout, "palette_atlas_export", "Check and Export", closed=True)
        if body is not None:
            self._export(body, context)

    # ------------------------------------------------------------ always visible

    def _swatches(self, layout, context, settings):
        scene = context.scene
        row = layout.row()
        row.template_list(
            "PALETTE_ATLAS_UL_swatches", "", settings, "swatches", settings, "active_index", rows=4, maxrows=7
        )
        col = row.column(align=True)
        col.operator_menu_enum("palette_atlas.add_swatch", "preset", text="", icon="ADD")
        col.operator("palette_atlas.remove_swatch", text="", icon="REMOVE")
        col.separator()
        col.operator("palette_atlas.move_swatch", text="", icon="TRIA_UP").direction = "UP"
        col.operator("palette_atlas.move_swatch", text="", icon="TRIA_DOWN").direction = "DOWN"
        col.separator()
        col.prop(scene, "palette_atlas_show_palette", text="", icon="COLOR")

        space = context.space_data
        if scene.palette_atlas_show_palette and space is not None and not getattr(space, "show_gizmo", True):
            _heading(layout, "Viewport palette is hidden: gizmos are off")
        _heading(layout, "Shift Q in the viewport: swatches at the mouse")

    def _paint(self, layout, context):
        edit = context.mode == "EDIT_MESH"
        col = layout.column(align=True)
        row = col.row(align=True)
        row.scale_y = 1.4
        row.operator(
            "palette_atlas.assign",
            text="Paint Selected Faces" if edit else "Paint Whole Object",
            icon="MATERIAL",
        )
        active = bucket.tool_active(context)
        row = col.row(align=True)
        row.scale_y = 1.4
        row.operator("palette_atlas.bucket_toggle", icon="BRUSH_DATA", depress=active)
        if active:
            row = col.row(align=True)
            row.prop(context.scene, "palette_atlas_fill", text="")
            if context.scene.palette_atlas_fill == "PIECE":
                row.prop(context.scene, "palette_atlas_fill_angle", text="Bend")
        row = col.row(align=True)
        row.operator("palette_atlas.pick_swatch", text="Pick", icon="EYEDROPPER")
        row.operator("palette_atlas.select_faces", text="Select Same", icon="RESTRICT_SELECT_OFF")
        row = col.row(align=True)
        row.operator("palette_atlas.auto_parts", icon="MOD_EXPLODE")
        row.operator("palette_atlas.select_piece", icon="FACESEL")
        if active:
            _heading(layout, "Click fills. Shift paints faces. Ctrl picks")

    # ------------------------------------------------------------ sections

    def _swatch(self, layout, settings):
        swatches = settings.swatches
        if not 0 <= settings.active_index < len(swatches):
            _heading(layout, "No swatch selected")
            return
        sw = swatches[settings.active_index]
        col = layout.column(align=True)
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(sw, "color")
        col.prop(sw, "use_custom_ramp")
        if sw.use_custom_ramp:
            col.prop(sw, "light_color", text="Light")
            col.prop(sw, "shadow_color", text="Shadow")
        col.separator()
        col.prop(sw, "roughness")
        col.prop(sw, "metallic")
        col.prop(sw, "emission")
        col.prop(sw, "alpha")
        col.separator()
        col.prop(sw, "group")

    def _variants(self, layout, settings):
        if not settings.variants:
            layout.operator("palette_atlas.variant_add", icon="ADD")
            _heading(layout, "Other colourings of the same model")
            return
        row = layout.row()
        row.template_list(
            "PALETTE_ATLAS_UL_variants", "", settings, "variants", settings, "active_variant", rows=2, maxrows=5
        )
        col = row.column(align=True)
        col.operator("palette_atlas.variant_add", text="", icon="ADD")
        col.operator("palette_atlas.variant_remove", text="", icon="REMOVE")

    def _shade(self, layout, settings):
        row = layout.row(align=True)
        row.scale_y = 1.4
        row.operator("palette_atlas.auto_shade", icon="SHADING_RENDERED")
        row.operator("palette_atlas.flatten", text="", icon="X")

        col = layout.column(align=True)
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(settings, "shadow")
        col.prop(settings, "light")
        col.prop(settings, "smooth")

        col = layout.column(align=True)
        col.operator_menu_enum("palette_atlas.ramp", "mode", text="Ramp Direction", icon="NODE_TEXTURE")
        row = col.row(align=True)
        row.operator("palette_atlas.ramp_draw", text="Two Points", icon="IPO_LINEAR").mode = "TWO_POINT"
        row.operator("palette_atlas.ramp_draw", text="Along Line", icon="GREASEPENCIL").mode = "STROKE"

    def _atlas(self, layout, settings):
        layout.operator("palette_atlas.adjust_colors", icon="COLOR")
        row = layout.row(align=True)
        info = row.row()
        info.enabled = False
        info.label(text=f"{settings.grid} x {settings.grid} grid, {settings.resolution} px")
        row.operator("palette_atlas.change_layout", text="Layout", icon="MESH_GRID")

    def _export(self, layout, context):
        col = layout.column(align=True)
        col.operator("palette_atlas.find_errors", icon="ERROR")
        if context.mode != "EDIT_MESH":
            _heading(layout, "Find Errors works in Edit Mode")
        col = layout.column(align=True)
        col.operator("palette_atlas.export_textures", icon="EXPORT")
        col.operator("palette_atlas.export_json", icon="FILE_TICK")


classes = (PALETTE_ATLAS_UL_swatches, PALETTE_ATLAS_UL_variants, PALETTE_ATLAS_PT_main)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
