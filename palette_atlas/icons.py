"""Preview icons that show each swatch as its shadow-to-light gradient."""

import bpy.utils.previews

from . import atlas

SIZE = 32
_previews = None


def ramp_icon(swatch, settings):
    """Icon id of a swatch tile: its gradient drawn bottom (shadow) to top (light). Cached by value."""
    if _previews is None:
        return 0
    ends = atlas.swatch_ends(swatch, settings)
    key = "_".join("{:.3f}".format(float(c)) for end in ends for c in end)
    preview = _previews.get(key)
    if preview is None:
        if len(_previews) > 2000:
            _previews.clear()
        ramp = atlas.linear_to_srgb(atlas.ramp_row(ends, SIZE, 0))
        pixels = []
        for y in range(SIZE):
            r, g, b = (float(c) for c in ramp[y])
            pixels.extend((r, g, b, 1.0) * SIZE)
        preview = _previews.new(key)
        preview.icon_size = (SIZE, SIZE)
        preview.icon_pixels_float = pixels
        # Large tiles are drawn from the image slot, small buttons from the icon slot.
        preview.image_size = (SIZE, SIZE)
        preview.image_pixels_float = pixels
    return preview.icon_id


def register():
    global _previews
    _previews = bpy.utils.previews.new()


def unregister():
    global _previews
    if _previews is not None:
        bpy.utils.previews.remove(_previews)
        _previews = None
