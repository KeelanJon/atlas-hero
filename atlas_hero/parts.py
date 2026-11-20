"""Split a mesh into pieces (plates, rims, straps) and pick a swatch for each."""

import math


def split(faces, use_angle=False, angle=math.radians(45.0), use_seam=True, use_sharp=False):
    """Group faces into connected pieces.

    Faces joined by an edge belong to the same piece unless that edge is a seam,
    is marked sharp, or bends by more than the angle (each only when enabled).
    With everything off, a piece is one loose part of the mesh.
    """
    allowed = set(faces)
    seen = set()
    cos_limit = math.cos(angle)
    groups = []
    for start in faces:
        if start in seen:
            continue
        seen.add(start)
        stack = [start]
        group = []
        while stack:
            face = stack.pop()
            group.append(face)
            for edge in face.edges:
                if use_seam and edge.seam:
                    continue
                if use_sharp and not edge.smooth:
                    continue
                for other in edge.link_faces:
                    if other is face or other in seen or other not in allowed:
                        continue
                    if use_angle and face.normal.dot(other.normal) < cos_limit:
                        continue
                    seen.add(other)
                    stack.append(other)
        groups.append(group)
    return groups


def merge_small(groups, min_faces):
    """Fold pieces with fewer than min_faces faces into the neighbour they share the longest border with."""
    if min_faces <= 1 or len(groups) < 2:
        return groups
    owner = {face: i for i, group in enumerate(groups) for face in group}
    alive = [list(group) for group in groups]
    for i in sorted(range(len(alive)), key=lambda k: len(alive[k])):
        group = alive[i]
        if not group or len(group) >= min_faces:
            continue
        border = {}
        for face in group:
            for edge in face.edges:
                for other in edge.link_faces:
                    j = owner.get(other)
                    if j is not None and j != i:
                        border[j] = border.get(j, 0.0) + edge.calc_length()
        if not border:
            continue
        target = max(border, key=border.get)
        alive[target].extend(group)
        for face in group:
            owner[face] = target
        alive[i] = []
    return [group for group in alive if group]


def choose_swatches(groups, swatch_count, counter):
    """Swatch index per piece: work through the palette in order, never matching a touching piece when avoidable.

    The largest piece is served first. counter is a one-item list so the rotation
    carries on across several meshes.
    """
    owner = {face: i for i, group in enumerate(groups) for face in group}
    touching = [set() for _ in groups]
    for i, group in enumerate(groups):
        for face in group:
            for edge in face.edges:
                for other in edge.link_faces:
                    j = owner.get(other)
                    if j is not None and j != i:
                        touching[i].add(j)

    result = [0] * len(groups)
    assigned = [False] * len(groups)
    for i in sorted(range(len(groups)), key=lambda k: -len(groups[k])):
        taken = {result[j] for j in touching[i] if assigned[j]}
        pick = counter[0] % swatch_count
        for step in range(swatch_count):
            candidate = (counter[0] + step) % swatch_count
            if candidate not in taken:
                pick = candidate
                break
        result[i] = pick
        assigned[i] = True
        counter[0] += 1
    return result
