# SPDX-License-Identifier: GPL-3.0-or-later
"""Scene snapshot for lesson checks. Blender main thread only.

capture() copies what lesson/checks.py needs into plain Python data, so
no bpy object outlives the call: undo, file loads and deletions between
two snapshots cannot leave dangling references.
"""
import math

import bpy

MAX_OBJECTS = 2000     # visible objects judged at most
MAX_SCANNED = 10000    # objects looked at per snapshot (hidden ones included)
# Modal operators that move or reshape things while the learner drags or
# types a value (G/R/S, Shift+D, extrude ...). While one runs, the scene is
# in an intermediate state and is not judged.
INTERACTIVE_PREFIXES = ("TRANSFORM_OT_", "MESH_OT_", "OBJECT_OT_")


def _vector(values, scale=1.0):
    return [float(v) * scale for v in values]


def interactive_operator_running(window_manager):
    """True while an interactive modal operator runs in any window.

    Window.modal_operators exists in Blender 4.2+ (the add-on's minimum);
    without it this returns False and the monitor's settling time is the
    only guard.
    """
    for window in getattr(window_manager, "windows", ()):
        for op in getattr(window, "modal_operators", ()):
            if operator_id(getattr(op, "bl_idname", "")).startswith(INTERACTIVE_PREFIXES):
                return True
    return False


def operator_id(name):
    """"transform.translate" or "TRANSFORM_OT_translate" -> "TRANSFORM_OT_translate"."""
    if "_OT_" not in name and "." in name:
        group, _, rest = name.partition(".")
        return f"{group.upper()}_OT_{rest}"
    return name


def _object(ob, active_name, view_layer):
    location, rotation, scale = ob.matrix_world.decompose()
    entry = {
        "name": ob.name,
        "type": ob.type,
        "selected": bool(ob.select_get(view_layer=view_layer)),
        "active": ob.name == active_name,
        "location": _vector(location),
        "rotation": _vector(rotation.to_euler("XYZ"), 180.0 / math.pi),
        "scale": _vector(scale),
        "dimensions": _vector(ob.dimensions),
    }
    if ob.type == "MESH":
        # Mesh data is stale while the object is in Edit Mode.
        # A linked duplicate shares the mesh being edited through another
        # object: Mesh.is_editmode covers it, ob.mode only covers the editor.
        editing = ob.mode == "EDIT" or getattr(ob.data, "is_editmode", False) is True
        entry["mesh"] = None if editing else {
            "vertices": len(ob.data.vertices), "faces": len(ob.data.polygons)}
    return entry


def capture(context=None):
    """Snapshot of the visible objects, or None when the scene cannot be read."""
    context = context or bpy.context
    view_layer = getattr(context, "view_layer", None)
    if view_layer is None:
        return None
    if interactive_operator_running(context.window_manager):
        # Judged as "busy" anyway: skip reading the scene.
        return {"mode": context.mode, "active": None, "busy": True, "objects": []}
    objects = []
    for scanned, ob in enumerate(view_layer.objects):
        if scanned >= MAX_SCANNED:
            return None
        if ob.visible_get(view_layer=view_layer):
            objects.append(ob)
            if len(objects) > MAX_OBJECTS:
                return None
    active = view_layer.objects.active
    active_name = active.name if active else None
    return {
        "mode": context.mode,
        "active": active_name,
        "busy": False,
        "objects": [_object(ob, active_name, view_layer) for ob in objects],
    }
