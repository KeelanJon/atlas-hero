"""Files saved before the add-on was renamed keep their atlases under the old name.

The old properties stay registered so those files can be read, and their data is copied
to the new names when a file loads. The old data is left in place, untouched.
"""

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, PointerProperty

from . import atlas, props, variants

OLD = "palette_atlas"
OLD_FORMATS = (OLD,)  # "format" values of palette files saved under the old name


def _copy(src, dst):
    for prop in src.bl_rna.properties:
        key = prop.identifier
        if key == "rna_type":
            continue
        if prop.type == "COLLECTION":
            target = getattr(dst, key)
            target.clear()
            for item in getattr(src, key):
                _copy(item, target.add())
        else:
            setattr(dst, key, getattr(src, key))


def migrate():
    """Copy atlases and scene settings saved under the old name. Returns how many atlases were copied."""
    count = 0
    with atlas.suspend_updates(), variants._Busy():
        for mat in bpy.data.materials:
            old, new = getattr(mat, OLD, None), mat.atlas_hero
            if old is None or not old.is_atlas or new.is_atlas:
                continue
            _copy(old, new)
            count += 1
        for scene in bpy.data.scenes:
            old = getattr(scene, OLD + "_material", None)
            if old is not None and scene.atlas_hero_material is None and old.atlas_hero.is_atlas:
                scene.atlas_hero_material = old
            if scene.is_property_set(OLD + "_show_palette") and not scene.is_property_set("atlas_hero_show_palette"):
                scene.atlas_hero_show_palette = getattr(scene, OLD + "_show_palette")
    return count


@persistent
def _on_load(_dummy=None):
    migrate()


def _deferred():
    migrate()
    return None


def register():
    setattr(bpy.types.Material, OLD, PointerProperty(type=props.AtlasHeroSettings))
    setattr(bpy.types.Scene, OLD + "_material", PointerProperty(type=bpy.types.Material))
    setattr(bpy.types.Scene, OLD + "_show_palette", BoolProperty(default=False))
    bpy.app.handlers.load_post.append(_on_load)
    # Covers the file that is already open when the add-on is switched on.
    bpy.app.timers.register(_deferred, first_interval=0.0)


def unregister():
    if bpy.app.timers.is_registered(_deferred):
        bpy.app.timers.unregister(_deferred)
    bpy.app.handlers.load_post.remove(_on_load)
    delattr(bpy.types.Scene, OLD + "_show_palette")
    delattr(bpy.types.Scene, OLD + "_material")
    delattr(bpy.types.Material, OLD)
