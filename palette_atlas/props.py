"""Data model. An atlas lives on its Material, so it travels with the material."""

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from . import atlas, variants


def _swatch_changed(self, context):
    mat = self.id_data
    if isinstance(mat, bpy.types.Material) and mat.palette_atlas.is_atlas:
        atlas.rebuild(mat)


def _redraw_viewports(self, context):
    """The viewport palette shows the active swatch, so it follows these settings."""
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _custom_toggled(self, context):
    """The first time a custom gradient is switched on, start it from the automatic one."""
    mat = self.id_data
    if self.use_custom_ramp and not self.ramp_set and isinstance(mat, bpy.types.Material):
        settings = mat.palette_atlas
        _base, dark, bright = atlas.ramp_ends(self.color, settings.shadow, settings.light)
        with atlas.suspend_updates():
            self.shadow_color = [float(c) for c in atlas.srgb_to_linear(dark)]
            self.light_color = [float(c) for c in atlas.srgb_to_linear(bright)]
            self.ramp_set = True
    _swatch_changed(self, context)


def _variant_changed(self, context):
    """Clicking a variant in the list switches the whole palette to it."""
    mat = self.id_data
    if variants.busy() or not isinstance(mat, bpy.types.Material) or not self.is_atlas:
        return
    variants.switch(mat)
    _redraw_viewports(self, context)


def _atlas_changed(self, context):
    mat = self.id_data
    if isinstance(mat, bpy.types.Material) and self.is_atlas:
        atlas.rebuild(mat)


class PaletteAtlasSwatch(bpy.types.PropertyGroup):
    name: StringProperty(name="Name", default="Swatch")
    group: StringProperty(
        name="Group", description="Material family this swatch is shown under in the panel, such as Metal or Cloth"
    )
    color: FloatVectorProperty(
        name="Colour",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(0.8, 0.8, 0.8),
        update=_swatch_changed,
    )
    roughness: FloatProperty(
        name="Roughness", min=0.0, max=1.0, default=0.6, subtype="FACTOR", update=_swatch_changed
    )
    metallic: FloatProperty(
        name="Metallic", min=0.0, max=1.0, default=0.0, subtype="FACTOR", update=_swatch_changed
    )
    emission: FloatProperty(
        name="Glow",
        description="Emission strength; the glow uses the swatch colour",
        min=0.0,
        max=1.0,
        default=0.0,
        subtype="FACTOR",
        update=_swatch_changed,
    )
    alpha: FloatProperty(
        name="Opacity", min=0.0, max=1.0, default=1.0, subtype="FACTOR", update=_swatch_changed
    )
    use_custom_ramp: BoolProperty(
        name="Custom Gradient",
        description="Choose this swatch's own shadow and light colours. "
        "The atlas Shadow and Light sliders then leave it alone",
        default=False,
        update=_custom_toggled,
    )
    shadow_color: FloatVectorProperty(
        name="Shadow Colour", subtype="COLOR", size=3, min=0.0, max=1.0, default=(0.05, 0.05, 0.05),
        update=_swatch_changed,
    )
    light_color: FloatVectorProperty(
        name="Light Colour", subtype="COLOR", size=3, min=0.0, max=1.0, default=(1.0, 1.0, 1.0),
        update=_swatch_changed,
    )
    ramp_set: BoolProperty(default=False)
    # Stable id that colour variants use to find this swatch after it is moved. 0 means not given yet.
    uid: IntProperty(default=0)


class PaletteAtlasVariantSwatch(bpy.types.PropertyGroup):
    """One swatch's colour and surface values in a variant."""

    uid: IntProperty(default=0)
    color: FloatVectorProperty(subtype="COLOR", size=3, min=0.0, max=1.0, default=(0.8, 0.8, 0.8))
    roughness: FloatProperty(min=0.0, max=1.0, default=0.6)
    metallic: FloatProperty(min=0.0, max=1.0, default=0.0)
    emission: FloatProperty(min=0.0, max=1.0, default=0.0)
    alpha: FloatProperty(min=0.0, max=1.0, default=1.0)
    use_custom_ramp: BoolProperty(default=False)
    shadow_color: FloatVectorProperty(subtype="COLOR", size=3, min=0.0, max=1.0, default=(0.05, 0.05, 0.05))
    light_color: FloatVectorProperty(subtype="COLOR", size=3, min=0.0, max=1.0, default=(1.0, 1.0, 1.0))
    ramp_set: BoolProperty(default=False)


class PaletteAtlasVariant(bpy.types.PropertyGroup):
    """A named colouring of the atlas: values for every swatch, plus the Shadow and Light sliders."""

    name: StringProperty(name="Name", default="Variant")
    values: CollectionProperty(type=PaletteAtlasVariantSwatch)
    shadow: FloatProperty(min=0.0, max=1.0, default=0.5)
    light: FloatProperty(min=0.0, max=1.0, default=0.5)


class PaletteAtlasSettings(bpy.types.PropertyGroup):
    is_atlas: BoolProperty(default=False)
    # Grid and resolution change through the Layout operator, which also moves the UVs.
    grid: IntProperty(name="Grid", default=8, min=1)
    resolution: IntProperty(name="Resolution", default=128, min=1)
    # Margin also changes through the Layout operator, so shaded UVs keep their place on the ramp.
    margin: IntProperty(name="Margin", default=2, min=0, max=64)
    shadow: FloatProperty(
        name="Shadow",
        description="How dark the shadow end of every swatch is",
        min=0.0,
        max=1.0,
        default=0.5,
        subtype="FACTOR",
        update=_atlas_changed,
    )
    light: FloatProperty(
        name="Light",
        description="How bright the light end of every swatch is",
        min=0.0,
        max=1.0,
        default=0.5,
        subtype="FACTOR",
        update=_atlas_changed,
    )
    smooth: BoolProperty(
        name="Smooth Gradients",
        description="Blend shading smoothly. Turn off for hard pixel steps",
        default=True,
        update=_atlas_changed,
    )
    swatches: CollectionProperty(type=PaletteAtlasSwatch)
    active_index: IntProperty(name="Active Swatch", default=0, min=0, update=_redraw_viewports)
    next_uid: IntProperty(default=1)
    variants: CollectionProperty(type=PaletteAtlasVariant)
    active_variant: IntProperty(
        name="Active Variant",
        description="Colour variant shown on the model. Swatch edits belong to this variant",
        default=0,
        min=0,
        update=_variant_changed,
    )
    # The variant the live swatch values belong to; follows active_variant once a switch is done.
    stored_variant: IntProperty(default=0)
    base_image: PointerProperty(type=bpy.types.Image)
    pbr_image: PointerProperty(type=bpy.types.Image)


def _is_atlas_material(self, mat):
    return mat.palette_atlas.is_atlas


def active_atlas(context):
    """The atlas material chosen in the panel, or None."""
    mat = getattr(context.scene, "palette_atlas_material", None)
    if mat is not None and mat.palette_atlas.is_atlas:
        return mat
    return None


classes = (PaletteAtlasSwatch, PaletteAtlasVariantSwatch, PaletteAtlasVariant, PaletteAtlasSettings)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Material.palette_atlas = PointerProperty(type=PaletteAtlasSettings)
    bpy.types.Scene.palette_atlas_show_palette = BoolProperty(
        name="Viewport Palette",
        description="Show the swatches in the 3D viewport, where a click on a swatch picks it "
        "and, in Edit Mode, paints the selected faces",
        default=False,
        update=_redraw_viewports,
    )
    bpy.types.Scene.palette_atlas_material = PointerProperty(
        name="Atlas",
        description="Atlas material to work with",
        type=bpy.types.Material,
        poll=_is_atlas_material,
    )


def unregister():
    del bpy.types.Scene.palette_atlas_material
    del bpy.types.Scene.palette_atlas_show_palette
    del bpy.types.Material.palette_atlas
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
