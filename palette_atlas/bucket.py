"""Paint Bucket: a viewport tool that colours the model where it is clicked.

Click fills the region under the mouse with the active swatch, Shift paints
single faces (drag to keep painting), Ctrl picks the swatch under the mouse.
It is a toolbar tool rather than one long-running operator, so every click is
its own undo step and navigation, the viewport palette and the sidebar all keep
working while it is active.
"""

import itertools
import math

import bmesh
import bpy
from bpy.props import EnumProperty, FloatProperty
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from . import atlas
from .ops import _close_bmesh, _ensure_slot, _map_faces, _open_bmesh
from .props import active_atlas

TOOL_ID = "palette_atlas.bucket"

FILL_ITEMS = [
    ("PIECE", "Piece", "Fill the plate or rim under the mouse: it stops at seams, sharp edges and bends"),
    ("COLOUR", "Same Colour", "Fill the touching faces that share the colour under the mouse"),
    ("LINKED", "Linked", "Fill the whole connected part under the mouse"),
    ("FACE", "Face", "Fill only the face under the mouse"),
]


# ---------------------------------------------------------------- finding the face


def view_ray(region, rv3d, coord):
    """World-space ray (origin, direction) under a point of the viewport."""
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord).normalized()
    if not rv3d.is_perspective:
        # In orthographic views the origin can sit inside the model; start well behind it.
        origin = origin - direction * 1000.0
    return origin, direction


def mirror_matrices(obj):
    """Reflections, in the object's own space, that its Mirror modifiers show. Always starts with no reflection.

    A click on a mirrored half is found by reflecting the ray onto the real half.
    """
    result = [Matrix.Identity(4)]
    for mod in obj.modifiers:
        if mod.type != "MIRROR" or not mod.show_viewport or mod.mirror_object is not None:
            continue
        axes = [i for i in range(3) if mod.use_axis[i]]
        flips = []
        for count in range(1, len(axes) + 1):
            for combo in itertools.combinations(axes, count):
                flip = Matrix.Identity(4)
                for axis in combo:
                    flip[axis][axis] = -1.0
                flips.append(flip)
        result = result + [flip @ base for base in result for flip in flips]
    return result


def _tree(obj, trees):
    """BVH tree of the object's own mesh (no modifiers), in object space. Face indices match the mesh."""
    tree = trees.get(obj.name)
    if tree is None:
        mesh = obj.data
        if mesh.is_editmode:
            bm = bmesh.from_edit_mesh(mesh)
            bm.faces.ensure_lookup_table()
            bm.faces.index_update()
            tree = BVHTree.FromBMesh(bm)
        else:
            verts = [v.co.copy() for v in mesh.vertices]
            polys = [tuple(p.vertices) for p in mesh.polygons]
            tree = BVHTree.FromPolygons(verts, polys, all_triangles=False) if polys else None
        trees[obj.name] = tree
    return tree


def _cast_object(obj, origin, direction, trees, near=None):
    """Nearest face of one object along a world ray: (distance, face index) or None.

    near is a world-space point known to be on the displayed surface. When the ray
    misses the object's own mesh (a modifier moved the surface), the face closest
    to that point is used instead.
    """
    tree = _tree(obj, trees)
    if tree is None:
        return None
    inverse = obj.matrix_world.inverted_safe()
    local_origin = inverse @ origin
    local_direction = (inverse.to_3x3() @ direction).normalized()
    mirrors = mirror_matrices(obj)
    best = None
    for flip in mirrors:
        location, _normal, index, _dist = tree.ray_cast(flip @ local_origin, (flip.to_3x3() @ local_direction))
        if index is None:
            continue
        distance = (obj.matrix_world @ (flip @ location) - origin).length
        if best is None or distance < best[0]:
            best = (distance, index)
    if best is None and near is not None:
        local_near = inverse @ near
        for flip in mirrors:
            _location, _normal, index, dist = tree.find_nearest(flip @ local_near)
            if index is not None and (best is None or dist < best[0]):
                best = (dist, index)
        if best is not None:
            best = ((near - origin).length, best[1])
    return best


def cast(context, origin, direction, trees=None):
    """The mesh face under a world ray: (object, face index), or (None, -1).

    In Edit Mode only the meshes being edited count. In Object Mode it is whatever
    is visible under the mouse; a face behind another object is not reachable.
    """
    trees = {} if trees is None else trees
    if context.mode == "EDIT_MESH":
        best = None
        for obj in context.objects_in_mode_unique_data:
            if obj.type != "MESH":
                continue
            hit = _cast_object(obj, origin, direction, trees)
            if hit is None:
                continue
            bm = bmesh.from_edit_mesh(obj.data)
            bm.faces.ensure_lookup_table()
            if bm.faces[hit[1]].hide:
                continue
            if best is None or hit[0] < best[0]:
                best = (hit[0], obj, hit[1])
        return (best[1], best[2]) if best else (None, -1)

    depsgraph = context.evaluated_depsgraph_get()
    found, location, _normal, _index, obj, _matrix = context.scene.ray_cast(depsgraph, origin, direction)
    if not found or obj is None:
        return None, -1
    obj = obj.original
    if obj.type != "MESH":
        return None, -1
    hit = _cast_object(obj, origin, direction, trees, near=location)
    return (obj, hit[1]) if hit else (None, -1)


# ---------------------------------------------------------------- painting


def _cell(face, uv_layer, slots, grid):
    """Swatch cell a face is on, or None when it is not on the atlas."""
    if uv_layer is None or face.material_index not in slots:
        return None
    return atlas.cell_index(grid, *atlas.face_uv_center(face, uv_layer))


def region_faces(start, fill, angle, uv_layer, slots, grid):
    """Faces the bucket fills when it lands on a face."""
    if fill == "FACE":
        return [start]
    cos_limit = math.cos(angle)
    colour = _cell(start, uv_layer, slots, grid) if fill == "COLOUR" else None
    seen = {start}
    stack = [start]
    faces = []
    while stack:
        face = stack.pop()
        faces.append(face)
        for edge in face.edges:
            if fill == "PIECE" and (edge.seam or not edge.smooth):
                continue
            for other in edge.link_faces:
                if other in seen or other.hide:
                    continue
                if fill == "PIECE" and face.normal.dot(other.normal) < cos_limit:
                    continue
                if fill == "COLOUR" and _cell(other, uv_layer, slots, grid) != colour:
                    continue
                seen.add(other)
                stack.append(other)
    return faces


def paint(mat, obj, face_index, fill="PIECE", angle=math.radians(45.0), index=None):
    """Fill from one face of an object with a swatch. Returns the number of faces painted."""
    settings = mat.palette_atlas
    index = settings.active_index if index is None else index
    if not 0 <= index < len(settings.swatches):
        return 0
    mesh = obj.data
    if len(mesh.materials) == 0:
        # Keep the atlas off the first slot, so faces not painted yet stay plain instead of landing on it.
        mesh.materials.append(None)
    bm = _open_bmesh(mesh)
    bm.faces.ensure_lookup_table()
    if not 0 <= face_index < len(bm.faces):
        _close_bmesh(mesh, bm, False)
        return 0
    before = bm.loops.layers.uv.active
    old_slots = atlas.material_slots(mesh, mat) if before is not None else set()
    faces = region_faces(bm.faces[face_index], fill, angle, before, old_slots, settings.grid)
    slot = _ensure_slot(obj, mat)
    uv_layer = bm.loops.layers.uv.verify()
    _map_faces(faces, uv_layer, settings, index, old_slots, slot)
    _close_bmesh(mesh, bm, True)
    return len(faces)


def pick(mat, obj, face_index):
    """Swatch index a face is on, or -1 when it is not on this atlas or sits on an empty cell."""
    settings = mat.palette_atlas
    mesh = obj.data
    bm = _open_bmesh(mesh)
    bm.faces.ensure_lookup_table()
    index = -1
    if 0 <= face_index < len(bm.faces):
        cell = _cell(bm.faces[face_index], bm.loops.layers.uv.active, atlas.material_slots(mesh, mat), settings.grid)
        if cell is not None and cell < len(settings.swatches):
            index = cell
    _close_bmesh(mesh, bm, False)
    return index


# ---------------------------------------------------------------- operator and tool


class PALETTE_ATLAS_OT_bucket(bpy.types.Operator):
    """Colour the model under the mouse with the active swatch"""

    bl_idname = "palette_atlas.bucket"
    bl_label = "Paint Bucket"
    bl_options = {"REGISTER", "UNDO"}

    action: EnumProperty(
        items=[
            ("FILL", "Fill", "Fill the region under the mouse, as set by the tool's Fill option"),
            ("FACE", "Faces", "Paint single faces; drag to keep painting"),
            ("PICK", "Pick", "Make the swatch under the mouse the active swatch"),
        ],
        default="FILL",
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        mat = active_atlas(context)
        return (
            mat is not None
            and len(mat.palette_atlas.swatches) > 0
            and context.mode in {"OBJECT", "EDIT_MESH"}
            and context.area is not None
            and context.area.type == "VIEW_3D"
        )

    def _hit(self, context, event):
        region = context.region
        rv3d = context.region_data
        if region is None or rv3d is None or region.type != "WINDOW":
            return None, -1
        origin, direction = view_ray(region, rv3d, (event.mouse_region_x, event.mouse_region_y))
        return cast(context, origin, direction, self._trees)

    def _paint(self, context, event):
        obj, face = self._hit(context, event)
        if obj is None or (obj.name, face) == self._last:
            return 0
        self._last = (obj.name, face)
        scene = context.scene
        fill = "FACE" if self.action == "FACE" else scene.palette_atlas_fill
        count = paint(active_atlas(context), obj, face, fill, scene.palette_atlas_fill_angle)
        self._painted += count
        return count

    def invoke(self, context, event):
        self._trees = {}
        self._last = None
        self._painted = 0
        mat = active_atlas(context)
        if self.action == "PICK":
            obj, face = self._hit(context, event)
            index = pick(mat, obj, face) if obj is not None else -1
            if index < 0:
                self.report({"INFO"}, "Nothing coloured from this atlas under the mouse")
                return {"CANCELLED"}
            mat.palette_atlas.active_index = index
            return {"FINISHED"}
        self._paint(context, event)
        if self.action == "FACE":
            context.window_manager.modal_handler_add(self)
            return {"RUNNING_MODAL"}
        return {"FINISHED"} if self._painted else {"CANCELLED"}

    def modal(self, context, event):
        if event.type == "MOUSEMOVE":
            if self._paint(context, event):
                context.area.tag_redraw()
        elif (event.type == "LEFTMOUSE" and event.value == "RELEASE") or event.type in {"RIGHTMOUSE", "ESC"}:
            return {"FINISHED"} if self._painted else {"CANCELLED"}
        return {"RUNNING_MODAL"}


class PALETTE_ATLAS_OT_bucket_toggle(bpy.types.Operator):
    """Switch the Paint Bucket tool on, to colour the model by clicking on it. Click again to go back to selecting"""

    bl_idname = "palette_atlas.bucket_toggle"
    bl_label = "Paint Bucket"

    @classmethod
    def poll(cls, context):
        return (
            active_atlas(context) is not None
            and context.mode in {"OBJECT", "EDIT_MESH"}
            and context.area is not None
            and context.area.type == "VIEW_3D"
        )

    def execute(self, context):
        name = "builtin.select_box" if tool_active(context) else TOOL_ID
        bpy.ops.wm.tool_set_by_id(name=name)
        return {"FINISHED"}


class _BucketTool:
    bl_space_type = "VIEW_3D"
    bl_idname = TOOL_ID
    bl_label = "Paint Bucket"
    bl_description = (
        "Colour the model with the active swatch.\n"
        "Click: fill the region under the mouse.\n"
        "Shift click or drag: paint single faces.\n"
        "Ctrl click: pick the swatch under the mouse"
    )
    bl_icon = "brush.paint_texture.fill"
    bl_cursor = "PAINT_BRUSH"
    bl_widget = None
    bl_keymap = (
        ("palette_atlas.bucket", {"type": "LEFTMOUSE", "value": "PRESS"}, {"properties": [("action", "FILL")]}),
        (
            "palette_atlas.bucket",
            {"type": "LEFTMOUSE", "value": "PRESS", "shift": True},
            {"properties": [("action", "FACE")]},
        ),
        (
            "palette_atlas.bucket",
            {"type": "LEFTMOUSE", "value": "PRESS", "ctrl": True},
            {"properties": [("action", "PICK")]},
        ),
    )

    def draw_settings(context, layout, tool):
        scene = context.scene
        mat = active_atlas(context)
        if mat is None:
            layout.label(text="Choose an atlas in the Palette Atlas tab", icon="INFO")
            return
        settings = mat.palette_atlas
        if 0 <= settings.active_index < len(settings.swatches):
            layout.label(text=settings.swatches[settings.active_index].name, icon="BRUSH_DATA")
        layout.prop(scene, "palette_atlas_fill", text="Fill")
        if scene.palette_atlas_fill == "PIECE":
            layout.prop(scene, "palette_atlas_fill_angle", text="Bend")


class PALETTE_ATLAS_WT_bucket_object(_BucketTool, bpy.types.WorkSpaceTool):
    bl_context_mode = "OBJECT"


class PALETTE_ATLAS_WT_bucket_edit(_BucketTool, bpy.types.WorkSpaceTool):
    bl_context_mode = "EDIT_MESH"


def tool_active(context):
    """True when the Paint Bucket is the active tool of this viewport."""
    try:
        tool = context.workspace.tools.from_space_view3d_mode(context.mode, create=False)
    except (AttributeError, TypeError):
        return False
    return tool is not None and tool.idname == TOOL_ID


classes = (PALETTE_ATLAS_OT_bucket, PALETTE_ATLAS_OT_bucket_toggle)
tools = (PALETTE_ATLAS_WT_bucket_object, PALETTE_ATLAS_WT_bucket_edit)


def register():
    bpy.types.Scene.palette_atlas_fill = EnumProperty(
        name="Fill", description="How far a click with the Paint Bucket spreads", items=FILL_ITEMS, default="PIECE"
    )
    bpy.types.Scene.palette_atlas_fill_angle = FloatProperty(
        name="Bend",
        description="A piece stops where the surface bends by more than this",
        subtype="ANGLE",
        min=math.radians(1.0),
        max=math.radians(180.0),
        default=math.radians(45.0),
    )
    for cls in classes:
        bpy.utils.register_class(cls)
    for tool in tools:
        bpy.utils.register_tool(tool, separator=True)


def unregister():
    for tool in reversed(tools):
        bpy.utils.unregister_tool(tool)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
    del bpy.types.Scene.palette_atlas_fill_angle
    del bpy.types.Scene.palette_atlas_fill
