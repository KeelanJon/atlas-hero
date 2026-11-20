"""Atlas Hero: colour atlas PBR texturing for low poly models.

One small texture holds every colour as a swatch. Faces are coloured by moving
their UVs onto a swatch, so changing a swatch recolours every face mapped to it.
"""

import bpy
from bpy.app.handlers import persistent

from . import atlas, bucket, icons, legacy, ops, props, ui, viewport


@persistent
def _restore_images(_dummy=None):
    """Regenerate atlas images that did not survive a save and reload."""
    for mat in bpy.data.materials:
        settings = mat.atlas_hero
        if not settings.is_atlas:
            continue
        base, pbr = settings.base_image, settings.pbr_image
        if base is None or pbr is None or not base.packed_file or not pbr.packed_file:
            atlas.rebuild(mat)


@persistent
def _redraw_after_undo(_scene=None, _dummy=None):
    """Undo and redo put swatch values back without redrawing the textures, so redraw them here."""
    for mat in bpy.data.materials:
        if mat.atlas_hero.is_atlas:
            atlas.rebuild(mat)


def register():
    props.register()
    legacy.register()
    icons.register()
    ops.register()
    bucket.register()
    ui.register()
    viewport.register()
    bpy.app.handlers.load_post.append(_restore_images)
    bpy.app.handlers.undo_post.append(_redraw_after_undo)
    bpy.app.handlers.redo_post.append(_redraw_after_undo)


def unregister():
    bpy.app.handlers.redo_post.remove(_redraw_after_undo)
    bpy.app.handlers.undo_post.remove(_redraw_after_undo)
    bpy.app.handlers.load_post.remove(_restore_images)
    viewport.unregister()
    ui.unregister()
    bucket.unregister()
    ops.unregister()
    icons.unregister()
    legacy.unregister()
    props.unregister()
