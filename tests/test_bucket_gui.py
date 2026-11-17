"""Windowed test: drive the Paint Bucket tool with simulated mouse clicks.

Run: blender --factory-startup --enable-event-simulate --python tests/test_bucket_gui.py
"""
import math
import os
import sys
import traceback

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Euler

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import palette_atlas
from palette_atlas import atlas, bucket, viewport

palette_atlas.register()
bpy.context.preferences.view.show_splash = False
state = {}
results = []


def ctx():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    return win, area, region


def override():
    win, area, region = ctx()
    return bpy.context.temp_override(window=win, area=area, region=region)


def report(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def sim(kind, value, pos, **mods):
    win, area, region = ctx()
    win.event_simulate(type=kind, value=value, x=int(region.x + pos[0]), y=int(region.y + pos[1]), **mods)


def settings():
    return bpy.context.scene.palette_atlas_material.palette_atlas


def cells():
    """Swatch index per face of the cube, or None for faces not on the atlas."""
    cube = bpy.data.objects["Box"]
    mat = bpy.context.scene.palette_atlas_material
    slots = atlas.material_slots(cube.data, mat)
    uv = cube.data.uv_layers.active
    out = []
    for poly in cube.data.polygons:
        if uv is None or poly.material_index not in slots:
            out.append(None)
            continue
        u = sum(uv.data[i].uv[0] for i in poly.loop_indices) / poly.loop_total
        v = sum(uv.data[i].uv[1] for i in poly.loop_indices) / poly.loop_total
        out.append(atlas.cell_index(settings().grid, u, v))
    return out


def setup():
    win, area, region = ctx()
    with override():
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        bpy.ops.palette_atlas.new_atlas(name="Bucket", grid="4", resolution="64")
        bpy.context.scene.palette_atlas_show_palette = True  # off by default; a palette click is tested below
        bpy.ops.mesh.primitive_cube_add(size=2.0)
        bpy.context.active_object.name = "Box"
        space = area.spaces.active
        space.show_region_ui = False
        rv3d = space.region_3d
        rv3d.view_perspective = "ORTHO"
        rv3d.view_rotation = Euler((math.radians(60.0), 0.0, math.radians(45.0))).to_quaternion()
        rv3d.view_location = (0, 0, 0)
        rv3d.view_distance = 8.0
        bpy.ops.wm.tool_set_by_id(name=bucket.TOOL_ID)
        bpy.ops.ed.undo_push(message="setup")


def find_faces():
    """Screen position of the middle of each face that can be seen."""
    win, area, region = ctx()
    rv3d = area.spaces.active.region_3d
    cube = bpy.data.objects["Box"]
    seen = {}
    with override():
        report("bucket is the active tool", bucket.tool_active(bpy.context))
        for poly in cube.data.polygons:
            p = location_3d_to_region_2d(region, rv3d, cube.matrix_world @ poly.center)
            origin, direction = bucket.view_ray(region, rv3d, (p.x, p.y))
            obj, face = bucket.cast(bpy.context, origin, direction)
            if obj == cube and face == poly.index:
                seen[poly.index] = (p.x, p.y)
    state["faces"] = seen
    state["top"] = next(i for i in seen if cube.data.polygons[i].normal.z > 0.9)
    state["sides"] = [i for i in seen if i != state["top"]]
    report("three faces of the cube are in view", len(seen) == 3, str(seen))
    settings().active_index = 2


def click(face_key, **mods):
    def run():
        pos = state["faces"][state[face_key]] if isinstance(state[face_key], int) else state[face_key]
        sim("MOUSEMOVE", "NOTHING", pos)
        state["pending"] = [("LEFTMOUSE", "PRESS", pos, mods), ("LEFTMOUSE", "RELEASE", pos, mods)]
    return run


def flush():
    kind, value, pos, mods = state["pending"].pop(0)
    sim(kind, value, pos, **mods)


def check_fill():
    got = cells()
    top = state["top"]
    report("click fills the piece under the mouse", got[top] == 2 and sum(c is not None for c in got) == 1, str(got))


def do_undo():
    with override():
        bpy.ops.ed.undo()
    report("each click is one undo step", all(c is None for c in cells()), str(cells()))
    with override():
        bpy.ops.ed.redo()
    report("redo brings the fill back", cells()[state["top"]] == 2, str(cells()))
    settings().active_index = 0


def check_pick():
    report("ctrl click picks the swatch under the mouse", settings().active_index == 2, str(settings().active_index))
    settings().active_index = 4


def drag_start():
    a, b = (state["faces"][i] for i in state["sides"])
    sim("MOUSEMOVE", "NOTHING", a)
    state["pending"] = [
        ("LEFTMOUSE", "PRESS", a, {"shift": True}),
        ("MOUSEMOVE", "NOTHING", ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), {"shift": True}),
        ("MOUSEMOVE", "NOTHING", b, {"shift": True}),
        ("LEFTMOUSE", "RELEASE", b, {"shift": True}),
    ]


def check_drag():
    got = cells()
    report("shift drag paints the faces it crosses", all(got[i] == 4 for i in state["sides"]) and got[state["top"]] == 2, str(got))
    with override():
        bpy.ops.ed.undo()
    got = cells()
    report("a drag is one undo step", all(got[i] is None for i in state["sides"]) and got[state["top"]] == 2, str(got))
    with override():
        lay, _s = viewport.layout_for(bpy.context)
    x0, y0, x1, y1 = lay.tiles[5]
    state["tile"] = ((x0 + x1) / 2, (y0 + y1) / 2)
    state["before_tile"] = cells()


def check_tile():
    report("palette click picks a swatch while the bucket is active", settings().active_index == 5, str(settings().active_index))
    report("palette click paints nothing", cells() == state["before_tile"], str(cells()))
    state["empty"] = (40, ctx()[2].height - 120)
    state["before_empty"] = cells()


def check_empty():
    report("click on empty space does nothing", cells() == state["before_empty"])
    with override():
        bpy.ops.object.mode_set(mode="EDIT")
        report("bucket stays available in edit mode", bpy.ops.palette_atlas.bucket.poll())
        bpy.ops.wm.tool_set_by_id(name=bucket.TOOL_ID)
    settings().active_index = 6


def check_edit():
    with override():
        bpy.ops.object.mode_set(mode="OBJECT")
    got = cells()
    report("click fills in edit mode", got[state["top"]] == 6, str(got))


STEPS = [
    setup, find_faces,
    click("top"), flush, flush, check_fill, do_undo,
    click("top", ctrl=True), flush, flush, check_pick,
    drag_start, flush, flush, flush, flush, check_drag,
    click("tile"), flush, flush, check_tile,
    click("empty"), flush, flush, check_empty,
    click("top"), flush, flush, check_edit,
]


def tick():
    if not STEPS:
        print(f"SUMMARY: {sum(results)} passed, {len(results) - sum(results)} failed", flush=True)
        bpy.ops.wm.quit_blender()
        return None
    step = STEPS.pop(0)
    try:
        step()
    except Exception:
        traceback.print_exc()
        results.append(False)
        print("FAIL exception in step", flush=True)
    return 0.35


bpy.app.timers.register(tick, first_interval=2.0)
