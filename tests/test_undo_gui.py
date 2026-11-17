"""Windowed test: undo and redo of a swatch colour change redraw the atlas texture.

Run: blender --factory-startup --python tests/test_undo_gui.py
Undo needs a window, so this cannot run with --background.
"""
import os
import sys
import traceback

import bpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import palette_atlas

palette_atlas.register()
bpy.context.preferences.view.show_splash = False
results = []


def check(name, cond, detail=""):
    results.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def pixel(img, x, y):
    i = (y * img.size[0] + x) * 4
    return list(img.pixels[i:i + 4])


def run():
    try:
        win = bpy.context.window_manager.windows[0]
        area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
        region = next(r for r in area.regions if r.type == "WINDOW")
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.palette_atlas.new_atlas(name="UndoAtlas", grid="4", resolution="64")
            bpy.ops.ed.undo_push(message="atlas")
            s = bpy.context.scene.palette_atlas_material.palette_atlas
            before = pixel(s.base_image, 8, 56)
            s.swatches[0].color = (1.0, 0.0, 0.0)
            bpy.ops.ed.undo_push(message="red")
            s = bpy.context.scene.palette_atlas_material.palette_atlas
            red = pixel(s.base_image, 8, 56)
            check("colour change reaches the texture", red[0] > 0.99 and red[1] < 0.01, str(red))

            bpy.ops.ed.undo()
            s = bpy.context.scene.palette_atlas_material.palette_atlas
            px = pixel(s.base_image, 8, 56)
            check("undo restores the swatch", abs(s.swatches[0].color[0] - 0.56) < 1e-4, str(tuple(s.swatches[0].color)))
            check("undo redraws the texture", all(abs(a - b) < 0.01 for a, b in zip(px, before)), f"{px} vs {before}")

            bpy.ops.ed.redo()
            s = bpy.context.scene.palette_atlas_material.palette_atlas
            px = pixel(s.base_image, 8, 56)
            check("redo redraws the texture", px[0] > 0.99 and px[1] < 0.01, str(px))

            bpy.ops.palette_atlas.variant_add(name="Blue")
            bpy.ops.ed.undo_push(message="variant")
            s = bpy.context.scene.palette_atlas_material.palette_atlas
            s.swatches[0].color = (0.0, 0.0, 1.0)
            bpy.ops.ed.undo_push(message="blue")
            bpy.ops.ed.undo()
            s = bpy.context.scene.palette_atlas_material.palette_atlas
            px = pixel(s.base_image, 8, 56)
            check("undo redraws the texture with variants", px[0] > 0.99 and px[2] < 0.01 and len(s.variants) == 2, str(px))
    except Exception:
        traceback.print_exc()
        results.append(False)
    print(f"SUMMARY: {sum(results)} passed, {len(results) - sum(results)} failed")
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(run, first_interval=2.0)
