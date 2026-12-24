# SPDX-License-Identifier: GPL-3.0-or-later
import textwrap
import bpy
from .session import Session

session = Session()


def refresh():
    """Run on Blender's main thread, including after HTTP actions."""
    from ..ui.highlight import trigger_highlight
    with session.lock:
        step = session.lesson.steps[session.index] if session.state == "running" else None
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()
    try:
        trigger_highlight(step.highlight if step else None)
    except Exception as exc:  # a drawing failure must not break lesson navigation
        print(f"[BlenderMentor] Lesson highlight failed: {exc}")


class BLENDERMENTOR_OT_lesson(bpy.types.Operator):
    bl_idname = "blendermentor.lesson"
    bl_label = "レッスン操作"
    action: bpy.props.StringProperty()
    index: bpy.props.IntProperty()
    revision: bpy.props.IntProperty()

    def execute(self, context):
        try:
            session.apply(self.action, self.index, self.revision)
        except ValueError as exc:
            self.report({'WARNING'}, str(exc))
            return {'CANCELLED'}
        refresh()
        return {'FINISHED'}


def draw_lesson(layout, width):
    data = session.status()
    state = data["state"]
    if state == "idle":
        return
    box = layout.box()

    def button(row, text, action, index=0):
        op = row.operator("blendermentor.lesson", text=text)
        op.action, op.index, op.revision = action, index, data["revision"]

    i = data["index"]
    titles = data["steps"]
    box.label(text=f'{data["title"]}  {len(data["done"])}/{len(titles)} 完了')
    if state == "running":
        for text in [f"{i+1}. {titles[i]}", data["instruction"], " → ".join(data["shortcut"]),
                     data["explanation"], *data["hints"]]:
            for line in textwrap.wrap(text, max(10, width // 2)):
                box.label(text=line)
        row = box.row()
        if i:
            button(row, "前へ", "select", i-1)
        if i+1 < len(titles):
            button(row, "次へ", "select", i+1)
        if data["more"]:
            button(row, "ヒント", "hint")
        button(box, "完了して次へ", "complete-step")
        button(box, "中断", "pause")
    elif state == "paused":
        button(box, "再開", "resume")
    else:
        button(box, "再挑戦" if state == "completed" else "開始", "start")
    button(box, "レッスンを終了", "stop")
