# SPDX-License-Identifier: GPL-3.0-or-later
import math
import textwrap
import bpy
from .monitor import Monitor
from .scene import capture
from .state import session
from .video import clock

MAX_PANEL_LINES = 40
WATCH_INTERVAL = 0.1  # seconds between main-thread checks for HTTP-made changes
OPERATOR_ACTIONS = {"start", "resume", "pause", "hint", "complete-step", "select", "stop"}
_shown_revision = None
_shown_feedback = None
monitor = Monitor(session, capture)
_highlighted = None  # (lesson, step index) whose highlight was last started


def refresh():
    """Redraw panels and update the lesson highlight. Main thread only."""
    global _shown_revision, _shown_feedback, _highlighted
    from ..ui.highlight import clear_highlight_owned_by, trigger_highlight
    with session.lock:  # read revision, step and its position as one snapshot
        _shown_revision = session.revision
        _shown_feedback = session.feedback_seq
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
    # Any exception would unregister this timer for good, so none may escape.
    try:
        monitor.tick()  # judge the current step (scene read here, on the main thread)
    except Exception as exc:
        print(f"[BlenderMentor] Lesson check failed: {exc}")
    if session.revision != _shown_revision or session.feedback_seq != _shown_feedback:
        try:
            refresh()
        except Exception as exc:
            print(f"[BlenderMentor] Lesson refresh failed: {exc}")
    return WATCH_INTERVAL


def _on_load_pre(*_args):
    """Opening another .blend pauses a running lesson.

    Otherwise the persistent timer would judge (and could complete steps
    in) a scene that has nothing to do with the lesson. The learner resumes
    explicitly.
    """
    monitor.reset()
    try:
        with session.lock:
            running = session.state == "running"
        if running:
            session.apply("pause")
    except Exception as exc:  # paused meanwhile, or no lesson: nothing to do
        print(f"[BlenderMentor] Lesson pause on file load skipped: {exc}")


_on_load_pre._bpy_persistent = True  # what bpy.app.handlers.persistent sets


def register():
    global _shown_revision, _shown_feedback
    _shown_revision = session.revision
    _shown_feedback = session.feedback_seq
    if not bpy.app.timers.is_registered(_watch_session):
        bpy.app.timers.register(_watch_session, first_interval=WATCH_INTERVAL, persistent=True)
    if _on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load_pre)


def unregister():
    if bpy.app.timers.is_registered(_watch_session):
        bpy.app.timers.unregister(_watch_session)
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)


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


def video_lines(data):
    """The video segment of the step; it plays in the browser."""
    segment = data.get("segment")
    if not segment:
        return []
    start, end = segment
    return [f"動画 {clock(start)}〜{clock(math.ceil(end))}（ブラウザのレッスン画面で再生できます）"]


def check_lines(data):
    """Panel lines for the scene check of the current step."""
    i = data["index"]
    if i in data["done"]:
        return ["✓ 自動で確認済み" if i in data["auto"] else "✓ 完了済み（手動）"]
    if not data["graded"]:
        return []
    feedback = data["feedback"]
    if feedback is None:
        return ["Blenderの操作を確認しています…"]
    if feedback["result"] == "pass":
        return ["✓ 条件を満たしました。確認が終わると次へ進みます"]
    header = "まだ条件を満たしていません" if feedback["result"] == "fail" else "今は確認できません"
    return [header, *feedback["messages"]]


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
                                   " → ".join(data["shortcut"]), data["explanation"], *data["hints"],
                                   *video_lines(data),
                                   *check_lines(data)]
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
