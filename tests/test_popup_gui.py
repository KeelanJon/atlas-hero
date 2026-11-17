"""Windowed test: open the palette at the cursor with simulated keys and choose swatches from it.

Run: blender --factory-startup --enable-event-simulate --python tests/test_popup_gui.py -- shot.png
"""
import os
import sys
import traceback

import bpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import palette_atlas
from palette_atlas import atlas, viewport

OUT = sys.argv[sys.argv.index("--") + 1]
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


def centre():
    region = ctx()[2]
    return (region.width // 2, region.height // 2)


def tile(index):
    x0, y0, x1, y1 = viewport._popup["lay"].tiles[index]
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def setup():
    with override():
        bpy.ops.palette_atlas.new_atlas(name="Popup", grid="4", resolution="64")
        bpy.context.scene.palette_atlas_show_palette = False  # only the popup is under test
    settings().active_index = 0
    sim("MOUSEMOVE", "NOTHING", centre())


def check_open():
    report("shift Q opens the palette", viewport.popup_open())
    if not viewport.popup_open():
        return
    lay = viewport._popup["lay"]
    cx, cy = centre()
    mx, my = (lay.bounds[0] + lay.bounds[2]) / 2, (lay.bounds[1] + lay.bounds[3]) / 2
    report("it opens under the mouse", abs(mx - cx) < 2 and abs(my - cy) < 2, f"{mx} {my} vs {cx} {cy}")
    state["t3"] = tile(3)
    with override():
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=OUT)


def check_pixels():
    """The tiles on screen match the swatch colours."""
    win, area, region = ctx()
    img = bpy.data.images.load(OUT)
    width = img.size[0]
    pixels = img.pixels[:]
    worst = 0.0
    for index in (0, 3, 6):
        x, y = tile(index)
        i = (int(region.y + y) * width + int(region.x + x)) * 4
        got = pixels[i:i + 3]
        want = [float(c) for c in atlas.linear_to_srgb(__import__("numpy").array(settings().swatches[index].color[:]))]
        worst = max(worst, max(abs(a - b) for a, b in zip(got, want)))
    report("tile colours on screen match the swatches", worst < 0.03, f"worst difference {worst:.3f}")


def check_hover():
    report("moving over a tile highlights it", viewport._popup.get("hover") == 3, str(viewport._popup.get("hover")))


def check_click():
    report("click picks the swatch and closes", settings().active_index == 3 and not viewport.popup_open(), str(settings().active_index))


def check_hold_open():
    report("palette opens again", viewport.popup_open())
    state["t5"] = tile(5) if viewport.popup_open() else centre()


def check_release():
    report("hold, move and let go picks the swatch", settings().active_index == 5 and not viewport.popup_open(), str(settings().active_index))


def check_escape():
    report("escape closes without changing the swatch", settings().active_index == 5 and not viewport.popup_open())


def check_outside():
    report("click outside closes without changing the swatch", settings().active_index == 5 and not viewport.popup_open())


STEPS = [
    setup,
    # tap: key down and up without moving, then click a tile
    lambda: sim("Q", "PRESS", centre(), shift=True),
    lambda: sim("Q", "RELEASE", centre(), shift=True),
    check_open, check_pixels,
    lambda: sim("MOUSEMOVE", "NOTHING", state["t3"]),
    check_hover,
    lambda: sim("LEFTMOUSE", "PRESS", state["t3"]),
    lambda: sim("LEFTMOUSE", "RELEASE", state["t3"]),
    check_click,
    # hold: key down, move to a tile, key up
    lambda: sim("MOUSEMOVE", "NOTHING", centre()),
    lambda: sim("Q", "PRESS", centre(), shift=True),
    check_hold_open,
    lambda: sim("MOUSEMOVE", "NOTHING", state["t5"], shift=True),
    lambda: sim("Q", "RELEASE", state["t5"], shift=True),
    check_release,
    # escape
    lambda: sim("MOUSEMOVE", "NOTHING", centre()),
    lambda: sim("Q", "PRESS", centre(), shift=True),
    lambda: sim("Q", "RELEASE", centre(), shift=True),
    lambda: sim("ESC", "PRESS", centre()),
    check_escape,
    # click outside
    lambda: sim("Q", "PRESS", centre(), shift=True),
    lambda: sim("Q", "RELEASE", centre(), shift=True),
    lambda: sim("MOUSEMOVE", "NOTHING", (30, 30)),
    lambda: sim("LEFTMOUSE", "PRESS", (30, 30)),
    lambda: sim("LEFTMOUSE", "RELEASE", (30, 30)),
    check_outside,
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
