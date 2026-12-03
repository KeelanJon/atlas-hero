import json
import os
import sys
import tempfile
import traceback

import bmesh
import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import atlas_hero
from atlas_hero import atlas

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def face_cells(obj, grid):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    uv = bm.loops.layers.uv.active
    cells = [atlas.cell_index(grid, *atlas.face_uv_center(f, uv)) for f in bm.faces]
    bm.free()
    return cells


def pixel(img, x, y):
    w = img.size[0]
    i = (y * w + x) * 4
    return list(img.pixels[i:i + 4])


def main():
    atlas_hero.register()
    tmp = tempfile.mkdtemp(prefix="pa_test_")
    scene = bpy.context.scene
    cube = bpy.data.objects["Cube"]
    bpy.context.view_layer.objects.active = cube
    cube.select_set(True)

    # --- new atlas
    r = bpy.ops.atlas_hero.new_atlas(name="TestAtlas", grid="8", resolution="128")
    mat = scene.atlas_hero_material
    s = mat.atlas_hero
    check("new atlas", r == {"FINISHED"} and mat is not None and len(s.swatches) == 8)
    check("images created", s.base_image and s.pbr_image and s.base_image.size[0] == 128)
    check("images packed", bool(s.base_image.packed_file) and bool(s.pbr_image.packed_file))
    check("nodes built", atlas.BASE_NODE in mat.node_tree.nodes and atlas.PBR_NODE in mat.node_tree.nodes)
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    linked = [i.name for i in bsdf.inputs if i.is_linked]
    check("bsdf links", set(linked) >= {"Base Color", "Alpha", "Roughness", "Metallic", "Emission Color", "Emission Strength"}, str(linked))

    # steel at cell 0 = top-left -> pixel (8, 120)
    px = pixel(s.base_image, 8, 120)
    expect = float(atlas.linear_to_srgb(__import__("numpy").array(0.56)))
    check("base pixel is sRGB steel", abs(px[0] - expect) < 0.01, f"{px[0]:.3f} vs {expect:.3f}")
    ppx = pixel(s.pbr_image, 8, 120)
    check("pbr pixel steel", abs(ppx[0] - 0.35) < 0.01 and abs(ppx[1] - 1.0) < 0.01, str(ppx))
    # glow is swatch 6 -> col 6 row 0
    ppx = pixel(s.pbr_image, 6 * 16 + 8, 120)
    check("pbr glow in blue", abs(ppx[2] - 1.0) < 0.01, str(ppx))
    # glass alpha swatch 7
    px = pixel(s.base_image, 7 * 16 + 8, 120)
    check("glass alpha", abs(px[3] - 0.3) < 0.01, str(px))
    # empty cell
    px = pixel(s.base_image, 8, 8)
    check("empty cell dark", px[0] < 0.2, str(px))

    # --- live update
    s.swatches[0].color = (1.0, 0.0, 0.0)
    px = pixel(s.base_image, 8, 120)
    check("colour change updates image", px[0] > 0.99 and px[1] < 0.01, str(px))

    # --- assign whole object
    r = bpy.ops.atlas_hero.assign(index=2)
    cells = face_cells(cube, 8)
    check("object assign", r == {"FINISHED"} and set(cells) == {2}, str(cells))
    check("material slot added", cube.data.materials[-1] == mat and all(p.material_index == len(cube.data.materials) - 1 for p in cube.data.polygons))
    uvs = [d.uv[:] for d in cube.data.uv_layers.active.data]
    u0, v0, u1, v1 = atlas.cell_rect(8, 2)
    inset = 2 / 128
    inside = all(u0 + inset - 1e-6 <= u <= u1 - inset + 1e-6 and v0 + inset - 1e-6 <= v <= v1 - inset + 1e-6 for u, v in uvs)
    check("uvs inside margin", inside)

    # --- assign selected faces in edit mode
    bpy.ops.object.mode_set(mode="EDIT")
    bm = bmesh.from_edit_mesh(cube.data)
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        f.select_set(f.index < 2)
    bm.faces.active = bm.faces[0]
    bmesh.update_edit_mesh(cube.data)
    r = bpy.ops.atlas_hero.swatch_click(index=5)
    check("swatch click sets active", s.active_index == 5)
    bpy.ops.object.mode_set(mode="OBJECT")
    cells = face_cells(cube, 8)
    check("edit assign", cells[:2] == [5, 5] and set(cells[2:]) == {2}, str(cells))

    # --- pick and select
    bpy.ops.object.mode_set(mode="EDIT")
    s.active_index = 0
    r = bpy.ops.atlas_hero.pick_swatch()
    check("pick swatch", r == {"FINISHED"} and s.active_index == 5, str(s.active_index))
    s.active_index = 2
    bpy.ops.atlas_hero.select_faces()
    bm = bmesh.from_edit_mesh(cube.data)
    sel = [f.index for f in bm.faces if f.select]
    check("select faces", sel == [2, 3, 4, 5], str(sel))
    bpy.ops.object.mode_set(mode="OBJECT")

    # --- remove swatch 0: names follow faces
    name2, name5 = s.swatches[2].name, s.swatches[5].name
    s.active_index = 0
    bpy.ops.atlas_hero.remove_swatch()
    cells = face_cells(cube, 8)
    check("remove remaps", cells[:2] == [4, 4] and set(cells[2:]) == {1} and s.swatches[1].name == name2 and s.swatches[4].name == name5, str(cells))

    # --- remove while mesh is in edit mode
    bpy.ops.object.mode_set(mode="EDIT")
    s.active_index = 0
    bpy.ops.atlas_hero.remove_swatch()
    bpy.ops.object.mode_set(mode="OBJECT")
    cells = face_cells(cube, 8)
    check("remove remaps in edit mode", cells[:2] == [3, 3] and set(cells[2:]) == {0}, str(cells))

    # --- move
    s.active_index = 0
    bpy.ops.atlas_hero.move_swatch(direction="DOWN")
    cells = face_cells(cube, 8)
    check("move remaps", set(cells[2:]) == {1} and s.swatches[1].name == name2 and s.active_index == 1, str(cells))

    # --- layout change
    r = bpy.ops.atlas_hero.change_layout(grid="4", resolution="64")
    cells = face_cells(cube, 4)
    check("layout change", r == {"FINISHED"} and s.grid == 4 and cells[:2] == [3, 3] and set(cells[2:]) == {1}, str(cells))
    check("image resized", s.base_image.size[0] == 64 and mat.node_tree.nodes[atlas.BASE_NODE].image == s.base_image)
    r = None
    try:
        r = bpy.ops.atlas_hero.change_layout(grid="2", resolution="64")
    except RuntimeError as e:
        r = "error"
    check("layout too small rejected", r in ("error", {"CANCELLED"}) and s.grid == 4, str(r))

    # --- add
    n = len(s.swatches)
    bpy.ops.atlas_hero.add_swatch(preset="GOLD")
    check("add swatch", len(s.swatches) == n + 1 and s.swatches[-1].metallic == 1.0 and s.active_index == n)

    # --- json round trip
    jpath = os.path.join(tmp, "pal.json")
    bpy.ops.atlas_hero.export_json(filepath=jpath)
    data = json.load(open(jpath))
    check("json export", data["format"] == "atlas_hero" and len(data["swatches"]) == len(s.swatches))
    bpy.ops.atlas_hero.import_json(filepath=jpath)
    mat2 = scene.atlas_hero_material
    s2 = mat2.atlas_hero
    same = all(a.name == b.name and abs(a.roughness - b.roughness) < 1e-5 and all(abs(x - y) < 1e-5 for x, y in zip(a.color, b.color)) for a, b in zip(s.swatches, s2.swatches))
    check("json import", mat2 != mat and s2.grid == 4 and len(s2.swatches) == len(s.swatches) and same and s2.base_image is not None)
    scene.atlas_hero_material = mat

    # --- texture export
    for preset, names in (("GENERIC", ["BaseColor", "Emission", "Roughness", "Metallic"]), ("UNITY", ["BaseColor", "Emission", "MetallicSmoothness"]), ("UNREAL", ["BaseColor", "Emission", "ORM"])):
        d = os.path.join(tmp, preset)
        bpy.ops.atlas_hero.export_textures(directory=d, preset=preset)
        missing = [n for n in names if not os.path.isfile(os.path.join(d, f"TestAtlas_{n}.png"))]
        check(f"export {preset}", not missing, str(missing))
    img = bpy.data.images.load(os.path.join(tmp, "UNREAL", "TestAtlas_ORM.png"))
    img.colorspace_settings.name = "Non-Color"
    # swatch 1 (name2 = Leather? whatever) -> check against data
    sw = s.swatches[1]
    px = pixel(img, 16 + 8, 64 - 8)
    check("ORM values", abs(px[0] - 1.0) < 0.01 and abs(px[1] - sw.roughness) < 0.01 and abs(px[2] - sw.metallic) < 0.01, f"{px} vs r{sw.roughness} m{sw.metallic}")
    check("no leaked export images", not any(i.name.startswith("_atlas_hero_export") for i in bpy.data.images))

    # --- ramps and shading (grid 4, res 64, margin 2 at this point: 16 px cells)
    import numpy as np
    sw = s.swatches[0]
    sw.color = (0.2, 0.3, 0.6)
    s.shadow, s.light = 0.5, 0.5
    y = 64 - 8
    left, mid_l, mid_r, right = pixel(s.base_image, 2, y), pixel(s.base_image, 7, y), pixel(s.base_image, 8, y), pixel(s.base_image, 13, y)
    base_srgb = [float(c) for c in atlas.linear_to_srgb(np.array(sw.color[:]))]
    lum = lambda p: sum(p[:3])
    check("ramp centre is base colour", all(abs(a - b) < 0.01 for a, b in zip(mid_l, base_srgb)) and all(abs(a - b) < 0.01 for a, b in zip(mid_r, base_srgb)), f"{mid_l} {base_srgb}")
    check("ramp dark to light", lum(left) < lum(mid_l) - 0.1 and lum(right) > lum(mid_r) + 0.1, f"{lum(left):.2f} {lum(mid_l):.2f} {lum(right):.2f}")
    check("margin pixels clamp", pixel(s.base_image, 0, y) == left and pixel(s.base_image, 15, y) == right)
    s.shadow, s.light = 0.0, 0.0
    check("zero shadow/light is flat", all(abs(a - b) < 0.01 for a, b in zip(pixel(s.base_image, 2, y), base_srgb)) and all(abs(a - b) < 0.01 for a, b in zip(pixel(s.base_image, 13, y), base_srgb)))
    s.shadow, s.light = 0.5, 0.5
    s.smooth = False
    check("smooth toggle sets interpolation", mat.node_tree.nodes[atlas.BASE_NODE].interpolation == "Closest")
    s.smooth = True
    check("smooth on is linear", mat.node_tree.nodes[atlas.BASE_NODE].interpolation == "Linear")

    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, location=(5, 0, 0))
    ball = bpy.context.active_object
    bpy.ops.atlas_hero.assign(index=2)
    uvl = ball.data.uv_layers.active.data
    flat_u = atlas.shade_to_u(s, 2, 0.5)
    check("new faces mapped flat", all(abs(d.uv[0] - flat_u) < 1e-6 for d in uvl))

    def shade_of(mesh, index):
        """shade t per vertex (averaged over loops), from the UVs"""
        lo, hi = atlas.shade_to_u(s, index, 0.0), atlas.shade_to_u(s, index, 1.0)
        acc = {}
        for loop, d in zip(mesh.loops, mesh.uv_layers.active.data):
            acc.setdefault(loop.vertex_index, []).append((d.uv[0] - lo) / (hi - lo))
        return {k: sum(v) / len(v) for k, v in acc.items()}

    r = bpy.ops.atlas_hero.auto_shade(direction=1.0, edges=0.0, occlusion=0.0)
    t = shade_of(ball.data, 2)
    zs = {v.index: v.co.z for v in ball.data.vertices}
    top, bottom = max(zs, key=zs.get), min(zs, key=zs.get)
    check("auto shade runs", r == {"FINISHED"})
    check("shade stays on swatch", set(face_cells(ball, 4)) == {2} and all(-1e-6 <= x <= 1 + 1e-6 for x in t.values()))
    check("direction: top light, bottom dark", t[top] > 0.9 and t[bottom] < 0.1, f"{t[top]:.2f} {t[bottom]:.2f}")

    # edges: a cube's corners are convex -> lighter than base
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_cube_add(location=(10, 0, 0))
    box = bpy.context.active_object
    bpy.ops.atlas_hero.assign(index=1)
    bpy.ops.atlas_hero.auto_shade(direction=0.0, edges=1.0, occlusion=0.0)
    t = shade_of(box.data, 1)
    check("edges: convex corners lighten", all(x > 0.7 for x in t.values()), str([round(x, 2) for x in t.values()]))

    # occlusion: a floor plane just under the box darkens the box's bottom vertices
    bpy.ops.mesh.primitive_plane_add(size=6, location=(10, 0, -1.05))
    floor = bpy.context.active_object
    box.select_set(True)
    bpy.context.view_layer.objects.active = box
    bpy.ops.atlas_hero.assign(index=1)
    bpy.ops.atlas_hero.auto_shade(direction=0.0, edges=0.0, occlusion=1.0, distance=0.2)
    t = shade_of(box.data, 1)
    zs = {v.index: v.co.z for v in box.data.vertices}
    lows = [t[i] for i in zs if zs[i] < 0]
    highs = [t[i] for i in zs if zs[i] > 0]
    check("occlusion: covered verts darken", max(lows) < 0.45 and all(abs(x - 0.5) < 1e-6 for x in highs), f"low {[round(x, 2) for x in lows]} high {[round(x, 2) for x in highs]}")
    floor.select_set(False)

    # recolour keeps shading; layout change keeps shading; flatten removes it
    bpy.ops.object.select_all(action="DESELECT")
    ball.select_set(True)
    bpy.context.view_layer.objects.active = ball
    before = shade_of(ball.data, 2)
    bpy.ops.atlas_hero.assign(index=3)
    after = shade_of(ball.data, 3)
    check("recolour keeps shading", set(face_cells(ball, 4)) == {3} and all(abs(before[k] - after[k]) < 1e-4 for k in before))
    bpy.ops.atlas_hero.change_layout(grid="8", resolution="256", margin=4)
    after = shade_of(ball.data, 3)
    check("layout change keeps shading", s.grid == 8 and s.margin == 4 and set(face_cells(ball, 8)) == {3} and all(abs(before[k] - after[k]) < 1e-4 for k in before), f"{max(abs(before[k] - after[k]) for k in before):.5f}")
    bpy.ops.atlas_hero.change_layout(grid="8", resolution="128", margin=2)
    after = shade_of(ball.data, 3)
    check("resolution change keeps shading", all(abs(before[k] - after[k]) < 1e-4 for k in before))
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    r = bpy.ops.atlas_hero.auto_shade()
    bpy.ops.object.mode_set(mode="OBJECT")
    t = shade_of(ball.data, 3)
    check("auto shade in edit mode", r == {"FINISHED"} and len({round(x, 3) for x in t.values()}) > 3)
    bpy.ops.atlas_hero.flatten()
    t = shade_of(ball.data, 3)
    check("flatten", all(abs(x - 0.5) < 1e-6 for x in t.values()))
    bpy.ops.atlas_hero.change_layout(grid="4", resolution="64", margin=2)

    # --- pieces
    import math
    import re
    n_sw = len(s.swatches)

    def fresh(kind, x, materials=True):
        bpy.ops.object.select_all(action="DESELECT")
        getattr(bpy.ops.mesh, kind)(location=(x, 0, 0))
        obj = bpy.context.active_object
        obj.data.materials.clear()
        return obj

    # two loose cubes in one mesh -> two pieces, different swatches
    a = fresh("primitive_cube_add", 20)
    bpy.ops.mesh.primitive_cube_add(location=(24, 0, 0))
    b = bpy.context.active_object
    a.select_set(True)
    bpy.context.view_layer.objects.active = a
    bpy.ops.object.join()
    r = bpy.ops.atlas_hero.auto_parts()
    cells = face_cells(a, 4)
    check("auto parts: loose parts", r == {"FINISHED"} and len(set(cells[:6])) == 1 and len(set(cells[6:])) == 1 and cells[0] != cells[6], str(cells))
    check("auto parts maps flat", all(abs(d.uv[0] - atlas.shade_to_u(s, atlas.cell_index(4, d.uv[0], d.uv[1]), 0.5)) < 1e-6 for d in a.data.uv_layers.active.data))

    # by angle on a cube -> six pieces, touching faces differ
    c = fresh("primitive_cube_add", 30)
    bpy.ops.atlas_hero.auto_parts(use_angle=True, angle=math.radians(45))
    cells = face_cells(c, 4)
    bm = bmesh.new()
    bm.from_mesh(c.data)
    clash = [e.index for e in bm.edges if cells[e.link_faces[0].index] == cells[e.link_faces[1].index]]
    bm.free()
    check("auto parts: angle split, neighbours differ", not clash and len(set(cells)) >= 3, f"{cells} clash {clash}")
    bpy.ops.atlas_hero.auto_parts(use_angle=True, angle=math.radians(45), min_faces=7)
    cells = face_cells(c, 4)
    check("auto parts: small pieces merge", len(set(cells)) == 1, str(cells))

    # select piece
    c2 = fresh("primitive_cube_add", 34)
    bpy.ops.object.mode_set(mode="EDIT")
    bm = bmesh.from_edit_mesh(c2.data)
    bm.faces.ensure_lookup_table()
    bpy.context.tool_settings.mesh_select_mode = (False, False, True)
    bm.select_mode = {"FACE"}
    for elems in (bm.verts, bm.edges, bm.faces):
        for e in elems:
            e.select = False
    bm.faces[0].select_set(True)
    bmesh.update_edit_mesh(c2.data)
    bpy.ops.atlas_hero.select_piece()
    bm = bmesh.from_edit_mesh(c2.data)
    n1 = sum(f.select for f in bm.faces)
    bpy.ops.atlas_hero.select_piece(use_angle=False)
    bm = bmesh.from_edit_mesh(c2.data)
    n2 = sum(f.select for f in bm.faces)
    check("select piece", n1 == 1 and n2 == 6, f"{n1} {n2}")

    # find errors: push one face across two swatches
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.atlas_hero.assign(index=0)
    r = bpy.ops.atlas_hero.find_errors()
    bm = bmesh.from_edit_mesh(c2.data)
    none = sum(f.select for f in bm.faces)
    bm.faces.ensure_lookup_table()
    uvl = bm.loops.layers.uv.active
    bm.faces[3].loops[0][uvl].uv.x += 0.25
    bmesh.update_edit_mesh(c2.data)
    bpy.ops.atlas_hero.find_errors()
    bm = bmesh.from_edit_mesh(c2.data)
    bm.faces.ensure_lookup_table()
    bad = [f.index for f in bm.faces if f.select]
    check("find errors", none == 0 and bad == [3], f"{none} {bad}")
    bpy.ops.object.mode_set(mode="OBJECT")

    # ramp bottom to top
    sp = fresh("primitive_uv_sphere_add", 40)
    bpy.ops.atlas_hero.assign(index=1)
    r = bpy.ops.atlas_hero.ramp(mode="Z")
    t = shade_of(sp.data, 1)
    zs = {v.index: v.co.z for v in sp.data.vertices}
    check("ramp Z", r == {"FINISHED"} and t[max(zs, key=zs.get)] > 0.99 and t[min(zs, key=zs.get)] < 0.01)
    bpy.ops.atlas_hero.ramp(mode="RADIAL", start=1.0, end=0.0)
    t = shade_of(sp.data, 1)
    check("ramp radial on sphere is uniform", max(t.values()) - min(t.values()) < 0.01 and abs(max(t.values()) - 1.0) < 0.01, f"{min(t.values()):.3f} {max(t.values()):.3f}")
    bpy.ops.atlas_hero.ramp(mode="X", start=0.2, end=0.8)
    t = shade_of(sp.data, 1)
    check("ramp start/end", abs(min(t.values()) - 0.2) < 0.01 and abs(max(t.values()) - 0.8) < 0.01, f"{min(t.values()):.2f} {max(t.values()):.2f}")

    # adjust colours
    s.swatches[1].color = (0.5, 0.25, 0.1)
    other = s.swatches[2].color[:]
    s.active_index = 1
    bpy.ops.atlas_hero.adjust_colors(scope="ACTIVE", brightness=0.5)
    v_before = max(float(x) for x in atlas.linear_to_srgb(np.array((0.5, 0.25, 0.1))))
    v_after = max(float(x) for x in atlas.linear_to_srgb(np.array(s.swatches[1].color[:])))
    check("adjust: brightness on active only", abs(v_after - 0.5 * v_before) < 0.01 and s.swatches[2].color[:] == other, f"{v_before:.3f} {v_after:.3f}")
    bpy.ops.atlas_hero.adjust_colors(scope="USED", saturation=0.0)
    c1 = s.swatches[1].color[:]
    check("adjust: used by selection", abs(c1[0] - c1[1]) < 1e-4 and abs(c1[1] - c1[2]) < 1e-4 and s.swatches[2].color[:] == other, str(c1))
    bpy.ops.atlas_hero.adjust_colors(scope="ALL", hue=0.0, saturation=1.0, brightness=1.0, contrast=1.0)
    check("adjust: identity", all(abs(x - y) < 1e-4 for x, y in zip(s.swatches[2].color[:], other)))

    # one click: untextured object is coloured then shaded; textured object is left alone
    u1 = fresh("primitive_monkey_add", 50)
    bpy.ops.mesh.primitive_cube_add(location=(54, 0, 0))
    u2 = bpy.context.active_object
    keep = bpy.data.materials.new("Keep")
    u2.data.materials.clear()
    u2.data.materials.append(keep)
    u1.select_set(True)
    r = bpy.ops.atlas_hero.auto_shade()
    t_all = [d.uv[0] for d in u1.data.uv_layers.active.data]
    check("one click colours and shades untextured", r == {"FINISHED"} and u1.data.materials[0] == mat and len(set(face_cells(u1, 4))) >= 2 and len({round(x, 3) for x in t_all}) > 5, str(set(face_cells(u1, 4))))
    check("one click leaves textured objects", list(u2.data.materials) == [keep])

    # --- drawn ramp maths
    from atlas_hero import shade as shade_mod
    t = shade_mod.stroke_values([(0, 0), (50, 30), (100, -20), (-40, 5), (300, 0)], [(0, 0), (40, 90), (100, 0)], True)
    check("two point projection", all(abs(a - b) < 1e-6 for a, b in zip(t, [0.0, 0.5, 1.0, 0.0, 1.0])), str(list(t)))
    # L-shaped stroke, 100 along x then 100 up y
    t = shade_mod.stroke_values([(0, -10), (50, 5), (100, 0), (110, 50), (95, 100), (100, 300)], [(0, 0), (100, 0), (100, 100)], False)
    check("stroke follows the line", all(abs(a - b) < 1e-6 for a, b in zip(t, [0.0, 0.25, 0.5, 0.75, 1.0, 1.0])), str(list(t)))
    t = shade_mod.stroke_values([(1, 1)], [(5, 5), (5, 5)], False)
    check("degenerate stroke is safe", list(t) == [0.0])

    # --- build palette
    before_mat = scene.atlas_hero_material
    r = bpy.ops.atlas_hero.build_palette(name="Built", count_steel=3, count_gold=1, count_leather=2, count_wood=0, count_cloth=0, count_skin=0, count_stone=0, count_glow=1, count_glass=0)
    built = scene.atlas_hero_material
    bs = built.atlas_hero
    names = [w.name for w in bs.swatches]
    lum3 = [sum(w.color[:]) for w in bs.swatches[:3]]
    check("build palette", r == {"FINISHED"} and built != before_mat and names == ["Steel 1", "Steel 2", "Steel 3", "Gold", "Leather 1", "Leather 2", "Glow"], str(names))
    check("build palette: grid fits, tones dark to light", bs.grid == 4 and bs.resolution == 64 and lum3[0] < lum3[1] < lum3[2] and bs.swatches[0].metallic == 1.0 and bs.swatches[6].emission == 1.0, f"{bs.grid} {lum3}")
    check("build palette: middle tone is the preset", all(abs(a - b) < 1e-3 for a, b in zip(bs.swatches[1].color[:], (0.56, 0.57, 0.58))))
    r = bpy.ops.atlas_hero.build_palette(add_to_current=True, count_steel=0, count_gold=0, count_leather=0, count_wood=2, count_cloth=0, count_skin=0, count_stone=0, count_glow=0, count_glass=0)
    check("build palette: add to current", scene.atlas_hero_material == built and len(bs.swatches) == 9 and bs.swatches[8].name == "Wood 2")
    try:
        r = bpy.ops.atlas_hero.build_palette(add_to_current=True, count_steel=16, count_gold=0, count_leather=0, count_wood=0, count_cloth=0, count_skin=0, count_stone=0, count_glow=0, count_glass=0)
    except RuntimeError:
        r = "error"
    check("build palette: full atlas rejected", r in ("error", {"CANCELLED"}) and len(bs.swatches) == 9, str(r))
    r = bpy.ops.atlas_hero.build_palette(name="Big", count_steel=16, count_gold=16, count_leather=16, count_wood=16, count_cloth=16, count_skin=0, count_stone=0, count_glow=0, count_glass=0)
    check("build palette: large palette picks 16 grid", scene.atlas_hero_material.atlas_hero.grid == 16 and len(scene.atlas_hero_material.atlas_hero.swatches) == 80)
    # --- swatch groups and gradient tiles
    groups = [w.group for w in bs.swatches]
    check("build palette sets groups", groups == ["Metal", "Metal", "Metal", "Metal", "Leather", "Leather", "Glow", "Wood", "Wood"], str(groups))
    gpath = os.path.join(tmp, "groups.json")
    scene.atlas_hero_material = built
    bpy.ops.atlas_hero.export_json(filepath=gpath)
    bpy.ops.atlas_hero.import_json(filepath=gpath)
    check("groups survive save and load", [w.group for w in scene.atlas_hero_material.atlas_hero.swatches] == groups)
    bpy.ops.atlas_hero.add_swatch(preset="CLOTH")
    check("added preset swatch gets its group", scene.atlas_hero_material.atlas_hero.swatches[-1].group == "Cloth")
    from atlas_hero import icons as icons_mod
    id1 = icons_mod.ramp_icon(bs.swatches[0], bs)
    id2 = icons_mod.ramp_icon(bs.swatches[0], bs)
    id3 = icons_mod.ramp_icon(bs.swatches[4], bs)
    # Preview icons do not exist without a window, so only the call itself is checked in background mode.
    check("gradient tile icons are cached by value", (id1 == id2 == id3 == 0) if bpy.app.background else (id1 == id2 and id1 != id3 and id1 > 0), f"{id1} {id2} {id3}")
    # --- custom gradient per swatch (Built atlas: grid 4, res 64 -> 16 px cells, margin 2)
    scene.atlas_hero_material = built
    cw = bs.swatches[0]
    yy = 64 - 8
    auto_left, auto_right = pixel(bs.base_image, 2, yy), pixel(bs.base_image, 13, yy)
    cw.use_custom_ramp = True
    check("custom gradient starts from the automatic one", all(abs(a - b) < 0.02 for a, b in zip(pixel(bs.base_image, 2, yy), auto_left)) and all(abs(a - b) < 0.02 for a, b in zip(pixel(bs.base_image, 13, yy), auto_right)) and cw.ramp_set)
    cw.shadow_color = (1.0, 0.0, 0.0)
    cw.light_color = (0.0, 0.0, 1.0)
    left, mid, right = pixel(bs.base_image, 2, yy), pixel(bs.base_image, 8, yy), pixel(bs.base_image, 13, yy)
    base_s = [float(c) for c in atlas.linear_to_srgb(np.array(cw.color[:]))]
    check("custom ends are exact", left[0] > 0.99 and left[2] < 0.01 and right[2] > 0.99 and right[0] < 0.01, f"{left} {right}")
    check("custom gradient keeps base in the middle", all(abs(a - b) < 0.01 for a, b in zip(mid, base_s)))
    other_left = pixel(bs.base_image, 16 + 2, yy)
    bs.shadow = 0.9
    check("atlas sliders leave custom swatches alone", pixel(bs.base_image, 2, yy) == left and pixel(bs.base_image, 16 + 2, yy) != other_left)
    bs.shadow = 0.5
    bs.active_index = 0
    bpy.ops.atlas_hero.adjust_colors(scope="ACTIVE", hue=0.5)
    check("adjust colours shifts custom ends too", cw.shadow_color[0] < 0.01 and cw.shadow_color[1] > 0.99 and cw.shadow_color[2] > 0.99, str(cw.shadow_color[:]))
    bpy.ops.atlas_hero.adjust_colors(scope="ACTIVE", hue=0.5)
    cpath = os.path.join(tmp, "custom.json")
    bpy.ops.atlas_hero.export_json(filepath=cpath)
    saved = json.load(open(cpath))["swatches"]
    bpy.ops.atlas_hero.import_json(filepath=cpath)
    lw = scene.atlas_hero_material.atlas_hero.swatches
    check("custom gradient survives save and load", "shadow_color" in saved[0] and "shadow_color" not in saved[1] and lw[0].use_custom_ramp and lw[0].shadow_color[0] > 0.99 and lw[0].shadow_color[1] < 0.01 and not lw[1].use_custom_ramp, str(lw[0].shadow_color[:]))
    cw.use_custom_ramp = False
    check("turning custom off restores automatic", all(abs(a - b) < 0.02 for a, b in zip(pixel(bs.base_image, 2, yy), auto_left)))
    check("viewport palette is off by default", scene.atlas_hero_show_palette is False)

    # --- viewport palette layout
    from atlas_hero import viewport

    vg = viewport.swatch_groups(bs.swatches)
    lay = viewport.build_layout(vg, 20, 30, 2000, 1.0)
    rects = list(lay.tiles.values())
    bx0, by0, bx1, by1 = lay.bounds
    check("palette has a tile per swatch", sorted(lay.tiles) == list(range(len(bs.swatches))) and lay.columns == 4)
    check("palette tiles are square and inside it", all(abs((r[2] - r[0]) - 34) < 1e-6 and abs((r[3] - r[1]) - 34) < 1e-6 and bx0 < r[0] and r[2] < bx1 and by0 < r[1] and r[3] < by1 for r in rects))
    overlap = any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3] for n, a in enumerate(rects) for b in rects[n + 1:])
    check("palette tiles do not overlap", not overlap)
    hits = [lay.hit((r[0] + r[2]) / 2, (r[1] + r[3]) / 2) for r in rects]
    check("palette click finds the tile", hits == list(lay.tiles))
    check("palette background and outside", lay.hit(bx0 + 1, by0 + 1) == -1 and lay.hit(bx0 - 5, by0) is None and lay.hit(bx1 + 5, by1) is None)
    check("palette anchors bottom left", bx0 == 20 and by0 == 30)
    first, last = lay.tiles[0], lay.tiles[len(bs.swatches) - 1]
    check("palette reads top to bottom", first[1] > last[1])
    plain = {"": list(range(20))}
    tall = viewport.build_layout(plain, 0, 0, 4000, 1.0)
    short = viewport.build_layout(plain, 0, 0, tall.bounds[3] * 0.7, 1.0)
    check("short viewport gets a wider palette", tall.columns == 4 and short.columns > 4 and short.bounds[3] <= tall.bounds[3] * 0.7 + 1e-6 and len(short.tiles) == 20, f"{short.columns} {short.bounds}")
    big = viewport.build_layout(vg, 0, 0, 4000, 2.0)
    check("palette follows interface scale", abs((big.tiles[0][2] - big.tiles[0][0]) - 68) < 1e-6)
    check("palette strip runs shadow to light", len(viewport._strip(bs.swatches[1], bs)) == viewport.STEPS and sum(viewport._strip(bs.swatches[1], bs)[0][:3]) < sum(viewport._strip(bs.swatches[1], bs)[-1][:3]))
    scene.atlas_hero_material = mat

    # --- colour variants
    import numpy as np

    def close(a, b, tol=1e-4):
        return all(abs(x - y) < tol for x, y in zip(a, b))

    bpy.ops.atlas_hero.new_atlas(name="VarAtlas", grid="4", resolution="64")
    vm = scene.atlas_hero_material
    vs = vm.atlas_hero
    check("atlas starts without variants", len(vs.variants) == 0)
    orig0 = tuple(vs.swatches[0].color)
    orig_rough = vs.swatches[0].roughness
    r = bpy.ops.atlas_hero.variant_add(name="Blue")
    check("first variant keeps the original", r == {"FINISHED"} and [v.name for v in vs.variants] == ["Original", "Blue"] and vs.active_variant == 1 and vs.stored_variant == 1)
    check("new variant starts as a copy", close(vs.swatches[0].color, orig0))
    vs.swatches[0].color = (0.0, 0.0, 1.0)
    vs.swatches[0].roughness = 0.1
    vs.shadow = 0.9
    vs.active_variant = 0
    check("switching back restores colours", close(vs.swatches[0].color, orig0) and abs(vs.swatches[0].roughness - orig_rough) < 1e-5 and abs(vs.shadow - 0.5) < 1e-5 and vs.stored_variant == 0, f"{tuple(vs.swatches[0].color)} {vs.shadow}")
    px = pixel(vs.base_image, 8, 56)
    expect = [float(c) for c in atlas.linear_to_srgb(np.array(orig0))]
    check("switching redraws the texture", close(px[:3], expect, 0.01), f"{px} vs {expect}")
    vs.active_variant = 1
    px = pixel(vs.base_image, 8, 56)
    check("switching forward restores edits", close(vs.swatches[0].color, (0, 0, 1)) and abs(vs.swatches[0].roughness - 0.1) < 1e-5 and abs(vs.shadow - 0.9) < 1e-5 and px[2] > 0.99 and px[0] < 0.01, str(px))
    vs.active_variant = 1
    check("choosing the live variant again changes nothing", close(vs.swatches[0].color, (0, 0, 1)))

    bpy.ops.atlas_hero.add_swatch(preset="GOLD")
    n = len(vs.swatches)
    vs.active_variant = 0
    check("swatch added later is in every variant", len(vs.swatches) == n and vs.swatches[-1].metallic == 1.0 and vs.swatches[-1].name == "Gold")
    vs.active_index = 0
    bpy.ops.atlas_hero.move_swatch(direction="DOWN")
    vs.active_variant = 1
    check("variant colours follow a moved swatch", close(vs.swatches[1].color, (0, 0, 1)) and not close(vs.swatches[0].color, (0, 0, 1)))
    uids = [sw.uid for sw in vs.swatches]
    check("swatch ids are unique", all(u > 0 for u in uids) and len(set(uids)) == len(uids), str(uids))

    sw = vs.swatches[2]
    sw.use_custom_ramp = True
    sw.light_color = (1.0, 0.0, 1.0)
    vs.active_variant = 0
    check("custom gradient belongs to its variant", not vs.swatches[2].use_custom_ramp)
    vs.active_variant = 1
    check("custom gradient comes back", vs.swatches[2].use_custom_ramp and close(vs.swatches[2].light_color, (1, 0, 1)))

    vd = os.path.join(tmp, "variants")
    r = bpy.ops.atlas_hero.export_textures(directory=vd, preset="GENERIC")
    names = sorted(os.listdir(vd))
    check("export writes a set per variant", r == {"FINISHED"} and len(names) == 8 and "VarAtlas_Original_BaseColor.png" in names and "VarAtlas_Blue_Roughness.png" in names, str(names))
    blue = bpy.data.images.load(os.path.join(vd, "VarAtlas_Blue_BaseColor.png"))
    plain = bpy.data.images.load(os.path.join(vd, "VarAtlas_Original_BaseColor.png"))
    pb, po = pixel(blue, 16 + 8, 56), pixel(plain, 16 + 8, 56)
    check("exported variants hold their own colours", pb[2] > 0.98 and pb[0] < 0.02 and close(po[:3], expect, 0.02), f"{pb} {po}")
    check("export leaves the live variant alone", vs.stored_variant == 1 and close(vs.swatches[1].color, (0, 0, 1)))
    vd1 = os.path.join(tmp, "variant_single")
    bpy.ops.atlas_hero.export_textures(directory=vd1, preset="UNREAL", all_variants=False)
    check("export can write only the shown variant", sorted(os.listdir(vd1)) == ["VarAtlas_BaseColor.png", "VarAtlas_Emission.png", "VarAtlas_ORM.png"], str(os.listdir(vd1)))
    vs.variants[0].name = "blue"
    try:
        bpy.ops.atlas_hero.export_textures(directory=os.path.join(tmp, "variant_clash"), preset="GENERIC")
        refused = False
    except RuntimeError as err:
        refused = "same file names" in str(err)
    check("export refuses clashing variant names", refused and not os.path.isdir(os.path.join(tmp, "variant_clash")))
    vs.variants[0].name = "Original"

    vpath = os.path.join(tmp, "variants.json")
    bpy.ops.atlas_hero.export_json(filepath=vpath)
    vdata = json.load(open(vpath))
    check("palette file holds variants", [v["name"] for v in vdata.get("variants", [])] == ["Original", "Blue"] and vdata["active_variant"] == 1 and len(vdata["variants"][0]["swatches"]) == len(vs.swatches))
    bpy.ops.atlas_hero.import_json(filepath=vpath)
    s3 = scene.atlas_hero_material.atlas_hero
    ok = len(s3.variants) == 2 and s3.active_variant == 1 and s3.stored_variant == 1 and close(s3.swatches[1].color, (0, 0, 1)) and s3.swatches[2].use_custom_ramp
    s3.active_variant = 0
    ok = ok and close(s3.swatches[1].color, orig0) and not s3.swatches[2].use_custom_ramp and abs(s3.shadow - 0.5) < 1e-5
    s3.active_variant = 1
    ok = ok and close(s3.swatches[1].color, (0, 0, 1)) and close(s3.swatches[2].light_color, (1, 0, 1)) and abs(s3.shadow - 0.9) < 1e-5
    check("palette file round trip keeps variants", ok)
    # --- files and palettes saved under the old name
    from atlas_hero import legacy, variants
    vdata["format"] = "palette_atlas"
    opath = os.path.join(tmp, "old_format.json")
    json.dump(vdata, open(opath, "w"))
    before = len(bpy.data.materials)
    bpy.ops.atlas_hero.import_json(filepath=opath)
    check("palette file saved under the old name still loads", len(bpy.data.materials) == before + 1)
    src = scene.atlas_hero_material
    old_mat = bpy.data.materials.new("OldName")
    with atlas.suspend_updates(), variants._Busy():
        legacy._copy(src.atlas_hero, old_mat.palette_atlas)
    scene.atlas_hero_material = None
    scene.palette_atlas_material = old_mat
    scene.property_unset("atlas_hero_show_palette")
    scene.palette_atlas_show_palette = True
    copied = legacy.migrate()
    a, b = src.atlas_hero, old_mat.atlas_hero
    same = (
        b.is_atlas and b.grid == a.grid and b.resolution == a.resolution and b.base_image == a.base_image
        and len(b.swatches) == len(a.swatches) and len(b.variants) == len(a.variants) == 2
        and b.active_variant == a.active_variant and b.stored_variant == a.stored_variant
        and all(close(x.color, y.color) and x.uid == y.uid and x.name == y.name for x, y in zip(a.swatches, b.swatches))
        and all(len(x.values) == len(y.values) and close(x.values[1].color, y.values[1].color) for x, y in zip(a.variants, b.variants))
    )
    check("atlas saved under the old name is converted", copied == 1 and same, str(copied))
    check("old scene settings are converted", scene.atlas_hero_material == old_mat and scene.atlas_hero_show_palette)
    check("old data is left in place", old_mat.palette_atlas.is_atlas and len(old_mat.palette_atlas.swatches) == len(a.swatches))
    old_mat.atlas_hero.swatches[0].name = "Changed"
    check("conversion runs once", legacy.migrate() == 0 and old_mat.atlas_hero.swatches[0].name == "Changed")
    scene.atlas_hero_show_palette = False
    bpy.data.materials.remove(old_mat)
    bpy.data.materials.remove(src)
    scene.atlas_hero_material = vm

    bpy.ops.atlas_hero.variant_add(name="Blue")
    check("variant names stay unique", [v.name for v in vs.variants] == ["Original", "Blue", "Blue 2"] and vs.stored_variant == 2)
    bpy.ops.atlas_hero.variant_remove()
    check("removing a variant shows its neighbour", [v.name for v in vs.variants] == ["Original", "Blue"] and vs.stored_variant == 1 and vs.active_variant == 1 and close(vs.swatches[1].color, (0, 0, 1)))
    vs.active_variant = 0
    bpy.ops.atlas_hero.variant_remove()
    px = pixel(vs.base_image, 16 + 8, 56)
    check("removing the first variant shows the next", [v.name for v in vs.variants] == ["Blue"] and vs.stored_variant == 0 and close(vs.swatches[1].color, (0, 0, 1)) and px[2] > 0.99, str(px))
    bpy.ops.atlas_hero.variant_remove()
    check("removing the last variant keeps the colours", len(vs.variants) == 0 and close(vs.swatches[1].color, (0, 0, 1)) and not bpy.ops.atlas_hero.variant_remove.poll())
    scene.atlas_hero_material = mat

    # --- paint bucket
    import math
    from mathutils import Vector
    from atlas_hero import bucket

    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.atlas_hero.new_atlas(name="BucketAtlas", grid="4", resolution="64")
    bm_ = scene.atlas_hero_material
    bset = bm_.atlas_hero
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(20.0, 500.0, 0.0))
    box = bpy.context.active_object
    bpy.context.view_layer.update()
    down = Vector((0.0, 0.0, -1.0))
    obj_hit, top = bucket.cast(bpy.context, Vector((20.0, 500.0, 10.0)), down)
    check("bucket finds the face under a ray", obj_hit == box and top >= 0 and box.data.polygons[top].normal.z > 0.9, f"{obj_hit.name if obj_hit else None} {top} box={box.name}")
    miss, _f = bucket.cast(bpy.context, Vector((40.0, 500.0, 10.0)), down)
    check("bucket misses empty space", miss is None)

    bset.active_index = 2
    n = bucket.paint(bm_, box, top, "FACE")
    cells = face_cells(box, 4)
    slot = list(box.data.materials).index(bm_)
    on = [p.material_index == slot for p in box.data.polygons]
    check("bucket paints one face", n == 1 and cells[top] == 2 and on.count(True) == 1 and on[top], f"{n} {cells} {on}")
    check("unpainted faces stay off the atlas", box.data.materials[0] is None and slot == 1)
    check("bucket picks the swatch under the mouse", bucket.pick(bm_, box, top) == 2 and bucket.pick(bm_, box, (top + 1) % 6) == -1)

    n = bucket.paint(bm_, box, top, "PIECE", math.radians(45.0), index=1)
    cells = face_cells(box, 4)
    on = [p.material_index == slot for p in box.data.polygons]
    check("piece fill stops at a sharp bend", n == 1 and cells[top] == 1 and on.count(True) == 1)
    n = bucket.paint(bm_, box, top, "PIECE", math.radians(120.0), index=3)
    on = [p.material_index == slot for p in box.data.polygons]
    check("piece fill spreads past gentle bends", n == 6 and all(on) and set(face_cells(box, 4)) == {3})
    bucket.paint(bm_, box, top, "FACE", index=0)
    side = next(i for i in range(6) if i != top and abs(box.data.polygons[i].normal.z) < 0.1)
    n = bucket.paint(bm_, box, side, "COLOUR", index=2)
    cells = face_cells(box, 4)
    check("same colour fill leaves other colours", n == 5 and cells[top] == 0 and cells.count(2) == 5, str(cells))
    n = bucket.paint(bm_, box, top, "LINKED", index=1)
    check("linked fill takes the whole part", n == 6 and set(face_cells(box, 4)) == {1})

    # mirrored half: only x > 0 is real geometry
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(31.0, 500.0, 0.0))
    half = bpy.context.active_object
    half.location = (30.0, 500.0, 0.0)
    for v in half.data.vertices:
        v.co.x += 1.0
    half.modifiers.new("Mirror", "MIRROR")
    bpy.context.view_layer.update()
    real_obj, real = bucket.cast(bpy.context, Vector((31.0, 500.0, 10.0)), down)
    mirror_obj, mirrored = bucket.cast(bpy.context, Vector((29.0, 500.0, 10.0)), down)
    check("bucket reaches the mirrored half", real_obj == half and mirror_obj == half and real == mirrored and real >= 0, f"{real} {mirrored}")
    check("mirror reflections listed", len(bucket.mirror_matrices(half)) == 2 and len(bucket.mirror_matrices(box)) == 1)

    # edit mode
    bpy.ops.object.select_all(action="DESELECT")
    box.select_set(True)
    bpy.context.view_layer.objects.active = box
    bpy.ops.object.mode_set(mode="EDIT")
    obj_hit, etop = bucket.cast(bpy.context, Vector((20.0, 500.0, 10.0)), down)
    n = bucket.paint(bm_, box, etop, "FACE", index=3) if obj_hit else 0
    blocked, _f = bucket.cast(bpy.context, Vector((31.0, 500.0, 10.0)), down)
    bpy.ops.object.mode_set(mode="OBJECT")
    cells = face_cells(box, 4)
    check("bucket works in edit mode", obj_hit == box and etop == top and n == 1 and cells[top] == 3 and cells.count(1) == 5, str(cells))
    check("edit mode ignores meshes not being edited", blocked is None)
    check("bucket tool and settings registered", hasattr(scene, "atlas_hero_fill") and scene.atlas_hero_fill == "PIECE" and hasattr(bpy.ops.atlas_hero, "bucket_toggle"))
    bpy.ops.object.select_all(action="DESELECT")
    cube.select_set(True)
    bpy.context.view_layer.objects.active = cube
    scene.atlas_hero_material = mat

    # --- palette at the cursor
    pg = {"Metal": [0, 1, 2], "Cloth": [3, 4, 5, 6, 7]}
    pop = viewport.popup_layout(pg, 600, 400, 1200, 800, 1.0)
    cx, cy = (pop.bounds[0] + pop.bounds[2]) / 2, (pop.bounds[1] + pop.bounds[3]) / 2
    check("popup palette is centred on the mouse", abs(cx - 600) < 1 and abs(cy - 400) < 1 and len(pop.tiles) == 8, f"{cx} {cy}")
    corner = viewport.popup_layout(pg, 2, 798, 1200, 800, 1.0)
    check("popup palette stays inside the viewport", corner.bounds[0] >= 0 and corner.bounds[3] <= 800 and corner.bounds[1] >= 0 and corner.bounds[2] <= 1200, str(corner.bounds))
    check("popup palette can be hit", pop.hit(*[(a + b) / 2 for a, b in zip(pop.tiles[4][:2], pop.tiles[4][2:])]) == 4 and pop.hit(5, 5) is None)
    check("popup operator registered", hasattr(bpy.types, "ATLAS_HERO_OT_popup") and not viewport.popup_open())

    # every icon named in the panel exists
    icons_ok = set(bpy.types.UILayout.bl_rna.functions["operator"].parameters["icon"].enum_items.keys())
    src = open(os.path.join(ROOT, "atlas_hero", "ui.py"), encoding="utf-8").read()
    missing = [i for i in re.findall(r'icon="([A-Z_0-9]+)"', src) if i not in icons_ok]
    check("panel icons exist", not missing, str(missing))

    # --- save and reload
    bpath = os.path.join(tmp, "t.blend")
    bpy.ops.wm.save_as_mainfile(filepath=bpath)
    bpy.ops.wm.open_mainfile(filepath=bpath)
    mat = bpy.data.materials["TestAtlas"]
    s = mat.atlas_hero
    check("reload keeps data", s.is_atlas and len(s.swatches) > 0 and bpy.context.scene.atlas_hero_material == mat)
    px = pixel(s.base_image, 8, 56)
    check("reload keeps pixels", s.base_image.size[0] == 64 and px[3] > 0.99 and max(px[:3]) > 0.05, str(px))

    atlas_hero.unregister()
    check("unregister", not hasattr(bpy.types.Material, "atlas_hero"))


try:
    main()
except Exception:
    traceback.print_exc()
    results.append(("exception", False, ""))

failed = [r for r in results if not r[1]]
print(f"\nSUMMARY: {len(results) - len(failed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)
