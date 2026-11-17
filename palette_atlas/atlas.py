"""Atlas layout maths, image generation, material setup and UV remapping.

Layout: the atlas is a square image divided into a grid x grid block of cells.
Swatch i lives in column i % grid, row i // grid, counted from the top-left.
A face is "on" a swatch when the centre of its UVs falls inside that cell, so
no extra per-face data is stored: the UVs are the mapping.
"""

import colorsys

import bmesh
import bpy
import numpy as np

EMPTY_COLOR = (0.02, 0.02, 0.02)
BASE_NODE = "PA Base Color"
PBR_NODE = "PA PBR"

_suspend = 0


class suspend_updates:
    """Hold back image rebuilds while many swatch properties change at once."""

    def __enter__(self):
        global _suspend
        _suspend += 1

    def __exit__(self, *exc):
        global _suspend
        _suspend -= 1


# ---------------------------------------------------------------- layout


def linear_to_srgb(a):
    a = np.clip(a, 0.0, 1.0)
    return np.where(a <= 0.0031308, a * 12.92, 1.055 * np.power(a, 1.0 / 2.4) - 0.055)


def cell_rect(grid, index):
    """UV rectangle (u0, v0, u1, v1) of a swatch cell."""
    col = index % grid
    row = index // grid
    size = 1.0 / grid
    u0 = col * size
    v1 = 1.0 - row * size
    return u0, v1 - size, u0 + size, v1


def cell_index(grid, u, v):
    """Swatch index of the cell containing a UV coordinate."""
    col = min(max(int(u * grid), 0), grid - 1)
    row = min(max(int((1.0 - v) * grid), 0), grid - 1)
    return row * grid + col


def srgb_to_linear(a):
    a = np.clip(a, 0.0, 1.0)
    return np.where(a <= 0.04045, a / 12.92, np.power((a + 0.055) / 1.055, 2.4))


def margin_px(settings):
    """Margin in pixels, leaving at least two pixels of ramp in each cell."""
    cell = settings.resolution // settings.grid
    return max(0, min(settings.margin, cell // 2 - 1))


def uv_inset(settings):
    """Margin in UV units."""
    return margin_px(settings) / settings.resolution


def shade_to_u(settings, index, shade):
    """U coordinate for a shade value (0 shadow, 0.5 base colour, 1 light) on a swatch."""
    u0, _, u1, _ = cell_rect(settings.grid, index)
    inset = uv_inset(settings)
    return u0 + inset + min(max(shade, 0.0), 1.0) * (u1 - u0 - 2.0 * inset)


def ramp_ends(color, shadow, light):
    """Automatic gradient for a colour: (base, shadow end, light end), as sRGB values."""
    base = linear_to_srgb(np.asarray(color[:3], dtype=np.float64))
    h, s, v = colorsys.rgb_to_hsv(*base)
    # Shadows get darker and a little richer; lights get brighter and paler.
    dark = np.array(colorsys.hsv_to_rgb(h, min(1.0, s * (1.0 + 0.35 * shadow)), v * (1.0 - 0.8 * shadow)))
    bright = np.array(colorsys.hsv_to_rgb(h, s * (1.0 - 0.6 * light), v + (1.0 - v) * 0.8 * light))
    return base, dark, bright


def swatch_ends(swatch, settings):
    """(base, shadow end, light end) of a swatch as sRGB: its own colours if it has a custom gradient."""
    if swatch.use_custom_ramp:
        return (
            linear_to_srgb(np.asarray(swatch.color[:3], dtype=np.float64)),
            linear_to_srgb(np.asarray(swatch.shadow_color[:3], dtype=np.float64)),
            linear_to_srgb(np.asarray(swatch.light_color[:3], dtype=np.float64)),
        )
    return ramp_ends(swatch.color, settings.shadow, settings.light)


def ramp_row(ends, cell, margin):
    """One pixel row of a swatch: shadow colour on the left, base in the middle, light on the right.

    ends is (base, shadow end, light end) in sRGB. The two middle pixels are exactly
    the base colour, so flat-mapped faces never drift when the gradient changes.
    Returns (cell, 3) scene-linear values.
    """
    base, dark, bright = ends

    row = np.empty((cell, 3), dtype=np.float64)
    half = (cell - 2 * margin) // 2
    centre = cell // 2
    for x in range(cell):
        if x < centre:
            steps = centre - 1 - x  # 0 on the pixel left of centre
            end = dark
        else:
            steps = x - centre
            end = bright
        frac = min(steps / (half - 1), 1.0) if half > 1 else 0.0
        row[x] = base + (end - base) * frac
    return srgb_to_linear(row).astype(np.float32)


def face_uv_center(face, uv_layer):
    n = len(face.loops)
    u = sum(loop[uv_layer].uv.x for loop in face.loops) / n
    v = sum(loop[uv_layer].uv.y for loop in face.loops) / n
    return u, v


# ---------------------------------------------------------------- images


def channel_maps(settings):
    """Per-pixel maps for every swatch property, as (res, res[, 3]) arrays.

    Row 0 is the bottom of the image, matching Blender's pixel order.
    Colour is scene-linear.
    """
    res = settings.resolution
    grid = settings.grid
    cell = res // grid

    color = np.empty((res, res, 3), dtype=np.float32)
    color[:] = EMPTY_COLOR
    rough = np.full((res, res), 0.5, dtype=np.float32)
    metal = np.zeros((res, res), dtype=np.float32)
    emit = np.zeros((res, res), dtype=np.float32)
    alpha = np.ones((res, res), dtype=np.float32)
    margin = margin_px(settings)

    for i, sw in enumerate(settings.swatches):
        if i >= grid * grid:
            break
        col = i % grid
        row = i // grid
        y1 = res - row * cell
        y0 = y1 - cell
        x0 = col * cell
        x1 = x0 + cell
        color[y0:y1, x0:x1] = ramp_row(swatch_ends(sw, settings), cell, margin)[None, :, :]
        rough[y0:y1, x0:x1] = sw.roughness
        metal[y0:y1, x0:x1] = sw.metallic
        emit[y0:y1, x0:x1] = sw.emission
        alpha[y0:y1, x0:x1] = sw.alpha

    return {"color": color, "roughness": rough, "metallic": metal, "emission": emit, "alpha": alpha}


def _ensure_image(settings, attr, name, colorspace):
    res = settings.resolution
    img = getattr(settings, attr)
    if img is not None and (img.size[0] != res or img.size[1] != res):
        bpy.data.images.remove(img)
        img = None
    if img is None:
        img = bpy.data.images.new(name, res, res, alpha=True)
        img.colorspace_settings.name = colorspace
        setattr(settings, attr, img)
    return img


def _write_pixels(img, rgba):
    img.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
    img.update()
    # Generated pixels are lost on save unless the image is packed.
    img.pack()


def rebuild(mat):
    """Regenerate the atlas images from the swatch list and wire the material."""
    if _suspend:
        return
    settings = mat.palette_atlas
    maps = channel_maps(settings)
    ones = np.ones_like(maps["alpha"])

    base = _ensure_image(settings, "base_image", mat.name + "_BaseColor", "sRGB")
    pbr = _ensure_image(settings, "pbr_image", mat.name + "_PBR", "Non-Color")

    _write_pixels(base, np.dstack((linear_to_srgb(maps["color"]), maps["alpha"])))
    # Packed data map: R roughness, G metallic, B glow strength.
    _write_pixels(pbr, np.dstack((maps["roughness"], maps["metallic"], maps["emission"], ones)))

    ensure_nodes(mat)


def ensure_nodes(mat):
    """Build the shader tree if our two texture nodes are missing, then point them at the images.

    The tree is only rebuilt when the nodes are gone, so manual edits around them survive.
    """
    settings = mat.palette_atlas
    if mat.node_tree is None:
        mat.use_nodes = True
    tree = mat.node_tree
    nodes = tree.nodes
    base = nodes.get(BASE_NODE)
    pbr = nodes.get(PBR_NODE)

    if base is None or pbr is None:
        nodes.clear()
        out = nodes.new("ShaderNodeOutputMaterial")
        out.location = (500, 0)
        bsdf = nodes.new("ShaderNodeBsdfPrincipled")
        bsdf.location = (200, 0)

        base = nodes.new("ShaderNodeTexImage")
        base.name = BASE_NODE
        base.label = "Atlas Base Color"
        base.interpolation = "Closest"
        base.location = (-500, 150)

        pbr = nodes.new("ShaderNodeTexImage")
        pbr.name = PBR_NODE
        pbr.label = "Atlas PBR (R rough, G metal, B glow)"
        pbr.interpolation = "Closest"
        pbr.location = (-500, -200)

        sep = nodes.new("ShaderNodeSeparateColor")
        sep.location = (-150, -200)

        links = tree.links
        links.new(base.outputs["Color"], bsdf.inputs["Base Color"])
        links.new(base.outputs["Alpha"], bsdf.inputs["Alpha"])
        links.new(base.outputs["Color"], bsdf.inputs["Emission Color"])
        links.new(pbr.outputs["Color"], sep.inputs["Color"])
        links.new(sep.outputs["Red"], bsdf.inputs["Roughness"])
        links.new(sep.outputs["Green"], bsdf.inputs["Metallic"])
        links.new(sep.outputs["Blue"], bsdf.inputs["Emission Strength"])
        links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    interpolation = "Linear" if settings.smooth else "Closest"
    if base.interpolation != interpolation:
        base.interpolation = interpolation
    if base.image != settings.base_image:
        base.image = settings.base_image
    if pbr.image != settings.pbr_image:
        pbr.image = settings.pbr_image


def save_png(path, rgba, colorspace):
    """Write an (h, w, 4) float array to a PNG file."""
    h, w = rgba.shape[:2]
    img = bpy.data.images.new("_palette_atlas_export", w, h, alpha=True)
    try:
        img.colorspace_settings.name = colorspace
        img.pixels.foreach_set(np.ascontiguousarray(rgba, dtype=np.float32).ravel())
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)


# ---------------------------------------------------------------- UVs


def material_slots(mesh, mat):
    return {i for i, m in enumerate(mesh.materials) if m == mat}


def inset_fraction(settings):
    """Margin as a fraction of one cell's width."""
    return margin_px(settings) / (settings.resolution // settings.grid)


def remap_uvs(mat, old_grid, new_grid, index_map=None, old_inset=0.0, new_inset=0.0):
    """Move faces to follow their swatch after the layout or swatch order changed.

    index_map maps old swatch index -> new swatch index; unlisted indices stay put.
    old_inset and new_inset are margins as a fraction of a cell; when they differ,
    each UV keeps its position along the ramp rather than its raw offset.
    Returns the number of meshes touched.
    """
    touched = 0
    old_size = 1.0 / old_grid
    new_size = 1.0 / new_grid
    old_span = max(1.0 - 2.0 * old_inset, 1e-6)
    new_span = 1.0 - 2.0 * new_inset

    def convert(local):
        return new_inset + (local - old_inset) / old_span * new_span
    for mesh in bpy.data.meshes:
        slots = material_slots(mesh, mat)
        if not slots:
            continue
        edit = mesh.is_editmode
        if edit:
            bm = bmesh.from_edit_mesh(mesh)
        else:
            bm = bmesh.new()
            bm.from_mesh(mesh)
        uv_layer = bm.loops.layers.uv.active
        if uv_layer is not None:
            for face in bm.faces:
                if face.material_index not in slots:
                    continue
                u, v = face_uv_center(face, uv_layer)
                old = cell_index(old_grid, u, v)
                new = index_map.get(old, old) if index_map else old
                if new >= new_grid * new_grid:
                    continue
                ou, ov = cell_rect(old_grid, old)[:2]
                nu, nv = cell_rect(new_grid, new)[:2]
                for loop in face.loops:
                    uv = loop[uv_layer].uv
                    uv.x = nu + convert((uv.x - ou) / old_size) * new_size
                    uv.y = nv + convert((uv.y - ov) / old_size) * new_size
            touched += 1
        if edit:
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        else:
            if uv_layer is not None:
                bm.to_mesh(mesh)
                mesh.update()
            bm.free()
    return touched
