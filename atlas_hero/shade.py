"""Auto shade: work out how light each vertex should be, then slide UVs along the swatch ramps.

A shade value is 0 (full shadow), 0.5 (the swatch's base colour) or 1 (full light).
Three signals feed it, all measured in world space:
  direction  - surfaces facing the light are lighter
  occlusion  - creases and covered areas are darker
  edges      - raised corners and rims are lighter, inner corners darker
"""

import math

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import atlas

LIGHT_DIR = Vector((0.0, -0.35, 1.0)).normalized()  # from above, slightly in front
UP = Vector((0.0, 0.0, 1.0))


def _hemisphere(count):
    """Evenly spread directions over the hemisphere around +Z, skipping the horizon."""
    golden = math.pi * (3.0 - math.sqrt(5.0))
    out = []
    for i in range(count):
        z = 1.0 - 0.9 * (i + 0.5) / count
        r = math.sqrt(1.0 - z * z)
        a = i * golden
        out.append(Vector((r * math.cos(a), r * math.sin(a), z)))
    return out


def build_occluder(context, objects):
    """BVH of the evaluated target objects in world space, plus the model's diagonal size."""
    depsgraph = context.evaluated_depsgraph_get()
    verts = []
    polys = []
    for obj in objects:
        evaluated = obj.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        matrix = obj.matrix_world
        offset = len(verts)
        verts.extend(matrix @ v.co for v in mesh.vertices)
        polys.extend([offset + i for i in p.vertices] for p in mesh.polygons)
        evaluated.to_mesh_clear()
    if not verts or not polys:
        return None, 1.0
    lo = Vector((min(v.x for v in verts), min(v.y for v in verts), min(v.z for v in verts)))
    hi = Vector((max(v.x for v in verts), max(v.y for v in verts), max(v.z for v in verts)))
    return BVHTree.FromPolygons(verts, polys), max((hi - lo).length, 1e-6)


def vertex_shades(faces, matrix, bvh, diagonal, direction, occlusion, edges, distance, samples, smooth):
    """Shade value per vertex index, for the vertices of the given faces."""
    normal_matrix = matrix.to_3x3().inverted_safe().transposed()
    verts = {v.index: v for f in faces for v in f.verts}
    use_occlusion = occlusion > 0.0 and bvh is not None
    rays = _hemisphere(samples) if use_occlusion else ()
    reach = distance * diagonal
    lift = 1e-4 * diagonal

    world = {}
    normals = {}
    for index, v in verts.items():
        world[index] = matrix @ v.co
        n = normal_matrix @ v.normal
        normals[index] = n.normalized() if n.length_squared > 1e-12 else UP.copy()

    shades = {}
    for index, v in verts.items():
        co = world[index]
        n = normals[index]
        total = direction * n.dot(LIGHT_DIR)

        if use_occlusion:
            rotation = UP.rotation_difference(n)
            origin = co + n * lift
            hits = 0
            for ray in rays:
                if bvh.ray_cast(origin, rotation @ ray, reach)[0] is not None:
                    hits += 1
            total -= occlusion * 2.0 * hits / len(rays)

        if edges > 0.0:
            acc = 0.0
            count = 0
            for edge in v.link_edges:
                other = edge.other_vert(v)
                delta = co - (matrix @ other.co)
                if delta.length_squared > 1e-12:
                    acc += delta.normalized().dot(n)
                    count += 1
            if count:
                # About 0.35 on a right-angle edge and 0.58 on a cube corner; negative when concave.
                total += edges * max(-1.0, min(1.0, 2.0 * acc / count))

        shades[index] = 0.5 + 0.5 * max(-1.0, min(1.0, total))

    for _ in range(smooth):
        blurred = {}
        for index, v in verts.items():
            near = [shades[e.other_vert(v).index] for e in v.link_edges if e.other_vert(v).index in shades]
            blurred[index] = 0.5 * shades[index] + 0.5 * sum(near) / len(near) if near else shades[index]
        shades = blurred
    return shades


def apply_shades(faces, uv_layer, settings, shades=None):
    """Slide each face's UVs along its swatch ramp. With no shades, flatten to the base colour.

    Returns (faces shaded, faces skipped because they sit on an empty cell).
    """
    grid = settings.grid
    count = len(settings.swatches)
    done = 0
    skipped = 0
    for face in faces:
        index = atlas.cell_index(grid, *atlas.face_uv_center(face, uv_layer))
        if index >= count:
            skipped += 1
            continue
        _, v0, _, v1 = atlas.cell_rect(grid, index)
        v_mid = 0.5 * (v0 + v1)
        for loop in face.loops:
            shade = shades[loop.vert.index] if shades is not None else 0.5
            loop[uv_layer].uv = (atlas.shade_to_u(settings, index, shade), v_mid)
        done += 1
    return done, skipped


def stroke_values(points, stroke, two_point):
    """Position of each 2D point along a drawn stroke, from 0 at its start to 1 at its end.

    points is an (n, 2) array of screen positions; stroke is a list of (x, y).
    With two_point, only the first and last stroke points count and points are
    projected onto the straight line between them. Otherwise each point takes
    the position of the nearest spot on the stroke, measured along its length.
    """
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    line = np.asarray(stroke, dtype=np.float64).reshape(-1, 2)
    if two_point:
        line = line[[0, -1]]
    a = line[:-1]
    d = line[1:] - a
    lengths = np.hypot(d[:, 0], d[:, 1])
    keep = lengths > 1e-9
    a, d, lengths = a[keep], d[keep], lengths[keep]
    if len(a) == 0 or len(pts) == 0:
        return np.zeros(len(pts))
    before = np.concatenate(([0.0], np.cumsum(lengths)[:-1]))
    total = lengths.sum()

    rel = pts[:, None, :] - a[None, :, :]                       # (n, m, 2)
    along = (rel * d[None, :, :]).sum(axis=2) / (lengths**2)[None, :]
    along = np.clip(along, 0.0, 1.0)
    nearest = a[None, :, :] + along[:, :, None] * d[None, :, :]
    gap = ((pts[:, None, :] - nearest) ** 2).sum(axis=2)
    best = gap.argmin(axis=1)
    rows = np.arange(len(pts))
    return (before[best] + along[rows, best] * lengths[best]) / total
