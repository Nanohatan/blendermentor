# SPDX-License-Identifier: GPL-3.0-or-later
import textwrap
import bpy
from .state import session

MAX_PANEL_LINES = 40
WATCH_INTERVAL = 0.1  # seconds between main-thread checks for HTTP-made changes
OPERATOR_ACTIONS = {"start", "resume", "pause", "hint", "complete-step", "select", "stop"}
_shown_revision = None
_highlighted = None  # (lesson, step index) whose highlight was last started


def refresh():
    """Redraw panels and update the lesson highlight. Main thread only."""
    global _shown_revision, _highlighted
    from ..ui.highlight import clear_highlight_owned_by, trigger_highlight
    with session.lock:  # read revision, step and its position as one snapshot
        _shown_revision = session.revision
        step = session.current_step()
        position = (id(session.lesson), session.index)
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()
    # Pulse when a step is shown (not on every hint), and only ever clear a
    # highlight the lesson itself started, so chat highlights survive.
    shown = position if step and step.highlight else None
    try:
        if shown is None:
            clear_highlight_owned_by("lesson")
        elif shown != _highlighted:
            trigger_highlight(step.highlight, owner="lesson")
    except Exception as exc:  # a drawing failure must not break lesson navigation
        print(f"[BlenderMentor] Lesson highlight failed: {exc}")
    _highlighted = shown


def _watch_session():
    """Persistent main-thread timer.

    HTTP request threads only change the session; they never call bpy. This
    timer notices the new revision and refreshes the UI on the main thread,
    replacing bpy.app.timers.register calls from request threads (Blender's
    timer list is not locked, see the M1 fix report).
    """
    if session.revision != _shown_revision:
        try:
            refresh()
        except Exception as exc:  # an exception would unregister this timer for good
            print(f"[BlenderMentor] Lesson refresh failed: {exc}")
    return WATCH_INTERVAL


def register():
    global _shown_revision
    _shown_revision = session.revision
    if not bpy.app.timers.is_registered(_watch_session):
        bpy.app.timers.register(_watch_session, first_interval=WATCH_INTERVAL, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_watch_session):
        bpy.app.timers.unregister(_watch_session)


class BLENDERMENTOR_OT_lesson(bpy.types.Operator):
    """Lesson buttons in the BlenderMentor panel"""
    bl_idname = "blendermentor.lesson"
    bl_label = "レッスン操作"
    bl_description = "レッスンの進捗を操作します"
    bl_options = {'INTERNAL'}
    action: bpy.props.StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    index: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})
    revision: bpy.props.IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def execute(self, context):
        # Loading needs file contents and is done from the companion page only.
        if self.action not in OPERATOR_ACTIONS:
            self.report({'WARNING'}, "不明な操作です")
            return {'CANCELLED'}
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
        lines = [line for text in [f"{i+1}. {titles[i]}", data["instruction"],
                                   " → ".join(data["shortcut"]), data["explanation"], *data["hints"]]
                 for line in textwrap.wrap(text, max(10, width // 2))]
        # Every label is a widget rebuilt on each redraw; long lessons are read in the browser.
        for line in lines[:MAX_PANEL_LINES]:
            box.label(text=line)
        if len(lines) > MAX_PANEL_LINES:
            box.label(text="…続きはブラウザのレッスン画面で確認してください")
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
