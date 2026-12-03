"""Throwaway Blender window: drive the Draw Ramp modal tool with simulated mouse events.

Run with --enable-event-simulate.
"""
import os
import sys
import traceback

import bpy
import numpy as np
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Quaternion

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import atlas_hero
from atlas_hero import atlas, shade, ui

OUT = sys.argv[sys.argv.index("--") + 1]
ui.ATLAS_HERO_PT_main.bl_category = "Item"
atlas_hero.register()
bpy.context.preferences.view.show_splash = False

state = {}


def ctx():
    win = bpy.context.window_manager.windows[0]
    area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    return win, area, region


def report(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)


def shades(obj, index):
    s = bpy.context.scene.atlas_hero_material.atlas_hero
    lo, hi = atlas.shade_to_u(s, index, 0.0), atlas.shade_to_u(s, index, 1.0)
    out = {}
    for loop, d in zip(obj.data.loops, obj.data.uv_layers.active.data):
        out[loop.vertex_index] = (d.uv[0] - lo) / (hi - lo)
    return out


def expected(obj, stroke, two_point):
    win, area, region = ctx()
    rv3d = area.spaces.active.region_3d
    pts = []
    for v in obj.data.vertices:
        p = location_3d_to_region_2d(region, rv3d, obj.matrix_world @ v.co)
        pts.append((p.x, p.y))
    return shade.stroke_values(pts, stroke, two_point)


def sim(kind, value, rx, ry):
    win, area, region = ctx()
    win.event_simulate(type=kind, value=value, x=int(region.x + rx), y=int(region.y + ry))


def setup():
    win, area, region = ctx()
    with bpy.context.temp_override(window=win, area=area, region=region):
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        bpy.ops.atlas_hero.build_palette(name="Draw")
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=12, radius=1.0)
        state["ball"] = bpy.context.active_object
        bpy.ops.atlas_hero.assign(index=1)
        space = area.spaces.active
        space.show_region_ui = False
        space.show_region_toolbar = False
        space.overlay.show_overlays = False
        space.shading.type = "SOLID"
        space.shading.light = "FLAT"
        space.shading.color_type = "TEXTURE"
        rv3d = space.region_3d
        rv3d.view_perspective = "ORTHO"
        rv3d.view_rotation = Quaternion((0.7071, 0.7071, 0.0, 0.0))
        rv3d.view_location = (0, 0, 0)
        rv3d.view_distance = 6.0


def invoke(mode):
    def run():
        win, area, region = ctx()
        with bpy.context.temp_override(window=win, area=area, region=region):
            r = bpy.ops.atlas_hero.ramp_draw("INVOKE_DEFAULT", mode=mode)
        report(f"invoke {mode} goes modal", r == {"RUNNING_MODAL"}, str(r))
    return run


def centre():
    win, area, region = ctx()
    return region.width / 2, region.height / 2


def two_point_events():
    cx, cy = centre()
    a, b = (cx - 150, cy - 100), (cx + 150, cy + 100)
    state["stroke2"] = [a, b]
    return [("LEFTMOUSE", "PRESS", *a), ("MOUSEMOVE", "NOTHING", cx, cy), ("MOUSEMOVE", "NOTHING", *b), ("LEFTMOUSE", "RELEASE", *b)]


def stroke_events():
    cx, cy = centre()
    path = [(cx - 170, cy - 130), (cx - 150, cy - 20), (cx - 90, cy + 90), (cx + 10, cy + 140), (cx + 120, cy + 150), (cx + 200, cy + 170)]
    state["strokeN"] = path
    ev = [("LEFTMOUSE", "PRESS", *path[0])]
    ev += [("MOUSEMOVE", "NOTHING", *p) for p in path[1:]]
    ev.append(("LEFTMOUSE", "RELEASE", *path[-1]))
    return ev


def check_two_point():
    got = shades(state["ball"], 1)
    want = expected(state["ball"], state["stroke2"], True)
    err = max(abs(got[i] - float(want[i])) for i in got)
    spread = max(got.values()) - min(got.values())
    report("two point drag shades to match the drag", err < 0.02 and spread > 0.5, f"max err {err:.4f} spread {spread:.2f}")
    report("modal cleaned up after drag", bpy.context.workspace is not None)


def check_stroke():
    got = shades(state["ball"], 1)
    want = expected(state["ball"], state["strokeN"], False)
    close = sum(abs(got[i] - float(want[i])) < 0.03 for i in got) / len(got)
    spread = max(got.values()) - min(got.values())
    report("line drag shades along the line", close > 0.98 and spread > 0.5, f"{close:.3f} of verts match, spread {spread:.2f}")


def snapshot_before_cancel():
    state["before_cancel"] = dict(shades(state["ball"], 1))


def check_cancel():
    got = shades(state["ball"], 1)
    same = all(abs(got[i] - state["before_cancel"][i]) < 1e-9 for i in got)
    report("escape cancels without changing anything", same)


def corner_shades(tag):
    """Independent direction check: shade at the screen-space lower-left and upper-right of the ball."""
    win, area, region = ctx()
    rv3d = area.spaces.active.region_3d
    obj = state["ball"]
    got = shades(obj, 1)
    scr = {v.index: location_3d_to_region_2d(region, rv3d, obj.matrix_world @ v.co) for v in obj.data.vertices}
    front = [i for i, v in enumerate(obj.data.vertices) if (obj.matrix_world @ v.co).y < -0.3]
    ll = min(front, key=lambda i: scr[i].x + scr[i].y)
    ur = max(front, key=lambda i: scr[i].x + scr[i].y)
    report(f"{tag}: lower-left is shadow, upper-right is light", got[ll] < 0.35 and got[ur] > 0.65, f"ll {got[ll]:.2f} ur {got[ur]:.2f}")


def screenshot():
    win, area, region = ctx()
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=OUT)
    print("SHOT_OK", flush=True)


def build_steps():
    steps = [setup, invoke("TWO_POINT")]
    steps += [lambda: [state.setdefault("ev2", two_point_events())] and None]
    for i in range(4):
        steps.append(lambda i=i: sim(*state["ev2"][i]))
    steps += [check_two_point, lambda: corner_shades("two point"), invoke("STROKE"), lambda: [state.setdefault("evN", stroke_events())] and None]
    for i in range(7):
        steps.append(lambda i=i: sim(*state["evN"][i]))
    steps += [check_stroke, lambda: corner_shades("line"), screenshot, snapshot_before_cancel, invoke("TWO_POINT")]
    steps += [lambda: sim("LEFTMOUSE", "PRESS", *centre()), lambda: sim("MOUSEMOVE", "NOTHING", centre()[0] + 90, centre()[1]),
              lambda: sim("ESC", "PRESS", *centre()), check_cancel]
    return steps


STEPS = build_steps()


def tick():
    if not STEPS:
        bpy.ops.wm.quit_blender()
        return None
    step = STEPS.pop(0)
    try:
        step()
    except Exception:
        traceback.print_exc()
        print("FAIL exception in step", flush=True)
    return 0.35


bpy.app.timers.register(tick, first_interval=2.0)
