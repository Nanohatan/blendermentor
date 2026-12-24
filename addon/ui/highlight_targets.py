# SPDX-License-Identifier: GPL-3.0-or-later
# BlenderMentor — Highlight target names (no bpy import; shared with the lesson loader)

# Known Blender space type → Python class name
SPACE_CLASS_MAP = {
    'VIEW_3D':           'SpaceView3D',
    'PROPERTIES':        'SpaceProperties',
    'OUTLINER':          'SpaceOutliner',
    'NODE_EDITOR':       'SpaceNodeEditor',
    'DOPESHEET_EDITOR':  'SpaceDopeSheetEditor',
    'GRAPH_EDITOR':      'SpaceGraphEditor',
    'IMAGE_EDITOR':      'SpaceImageEditor',
    'SEQUENCE_EDITOR':   'SpaceSequenceEditor',
    'TEXT_EDITOR':       'SpaceTextEditor',
    'TIMELINE':          'SpaceDopeSheetEditor',
}

# Region within an editor → Blender region type string
REGION_TARGET_MAP = {
    "header":       "HEADER",
    "toolbar":      "TOOLS",
    "tool_header":  "TOOL_HEADER",
    "sidebar":      "UI",
    "n_panel":      "UI",
}

# Injectable class map — panels, headers, and menus that support prepend/append
# The key is the target name used in AI highlight responses.
INJECTABLE_CLASS_MAP = {
    # --- Panels (Properties editor) ---
    "modifier_add_button":    "DATA_PT_modifiers",
    "material_slots":         "MATERIAL_PT_context_material",
    "render_settings":        "RENDER_PT_render",
    "output_settings":        "OUTPUT_PT_output",
    "transform_panel":        "OBJECT_PT_transform",

    # --- Headers ---
    "view3d_header":          "VIEW3D_HT_header",
    "properties_header":      "PROPERTIES_HT_header",
    "outliner_header":        "OUTLINER_HT_header",

    # --- Menus (3D Viewport) ---
    "add_menu":               "VIEW3D_MT_add",
    "mesh_add_menu":          "VIEW3D_MT_mesh_add",
    "curve_add_menu":         "VIEW3D_MT_curve_add",
    "surface_add_menu":       "VIEW3D_MT_surface_add",
    "light_add_menu":         "VIEW3D_MT_light_add",
    "object_menu":            "VIEW3D_MT_object",
    "select_menu":            "VIEW3D_MT_select_object",
    "view_menu":              "VIEW3D_MT_view",

    # --- Menus (Node/Shader Editor) ---
    "shader_add_menu":        "NODE_MT_add",
}
