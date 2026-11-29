import hashlib
import math
import os
import struct
import threading
import time
import traceback
import wave
from kivy.app import App
from kivy.lang import Builder
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.animation import Animation
from kivy.base import ExceptionHandler, ExceptionManager
from kivy.graphics import Color, Rectangle, Line, Ellipse
from kivy.graphics.texture import Texture
from kivy.uix.widget import Widget
from kivy.utils import escape_markup
from kivy.core.window import Window
from kivy.metrics import dp
from kivy.properties import ListProperty, StringProperty, NumericProperty
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.screenmanager import FadeTransition, Screen
from kivy.uix.textinput import TextInput

from engine import Game, ASSESS, attr_tier, tier_points, DAY_NAMES, parse_days, week_id, mastery_rank, due_from, hours_text, today_str, tomorrow_str, CATS, norm_cat, SHOP, TITLES, hp_max, rank_for, exp_needed, log_line, days_text, habits_to_text, text_to_habits, quests_to_text, text_to_quests

import loader
import updater
try:
    import notifier
except ImportError:
    notifier = None
try:
    import reps
except ImportError:
    reps = None
try:
    import runtrack
except ImportError:
    runtrack = None

Window.softinput_mode = "below_target"

THEMES = {
    "System": dict(acc=[0.25, 0.85, 1, 1], txt=[0.6, 0.95, 1, 1], btn=[0.05, 0.18, 0.35, 1], pbg=[0.02, 0.05, 0.12, 1],
                   lt=[0.7, 1, 1, 1], panel=[0.03, 0.07, 0.16, 0.95], bg=[0.01, 0.02, 0.06, 1]),
    "Shadow": dict(acc=[0.65, 0.35, 1, 1], txt=[0.85, 0.7, 1, 1], btn=[0.2, 0.08, 0.38, 1], pbg=[0.06, 0.02, 0.12, 1],
                   lt=[0.9, 0.8, 1, 1], panel=[0.08, 0.04, 0.16, 0.95], bg=[0.03, 0.01, 0.07, 1]),
    "Monarch": dict(acc=[1, 0.78, 0.25, 1], txt=[1, 0.9, 0.6, 1], btn=[0.3, 0.2, 0.04, 1], pbg=[0.1, 0.07, 0.02, 1],
                    lt=[1, 0.95, 0.8, 1], panel=[0.12, 0.09, 0.03, 0.95], bg=[0.05, 0.03, 0.01, 1]),
}
T = {k: tuple(v) for k, v in THEMES["System"].items()}  # the colours the Python-built widgets use right now

# system sounds are generated as small tone files the first time they are needed
SFX = {"ding": [(880, .09), (1320, .15)], "quest": [(660, .09), (880, .09), (1320, .22)],
       "level": [(523, .1), (659, .1), (784, .1), (1047, .35)], "bad": [(220, .18), (165, .3)],
       "alarm": [(990, .12), (0, .05), (990, .12), (0, .05), (990, .22)], "chime": [(784, .18), (988, .18), (1175, .4)]}


def explain_update_error(e):
    t = str(e)
    low = t.lower()
    if "404" in t:
        return t + "\nA file is missing from your GitHub repo (or the repo is private).\nUpload every file from the newest zip into SoloSystem/SoloSystem on the main branch."
    if "certificate" in low or "ssl" in low:
        return t + "\nThe phone could not verify GitHub's certificate. Check the phone's date and time."
    if any(w in low for w in ("timed out", "network", "name or service", "unreachable", "urlopen", "temporary failure")):
        return t + "\nNo internet connection, or GitHub could not be reached."
    return t


def make_wav(path, notes, vol=0.45, rate=22050):
    frames = bytearray()
    for freq, dur in notes:
        n = int(rate * dur)
        for i in range(n):
            env = min(1.0, i / (rate * 0.01), (n - i) / (rate * 0.03))  # soft start and end, no clicks
            v = math.sin(2 * math.pi * freq * i / rate) * env * vol if freq else 0.0
            frames += struct.pack("<h", int(v * 32767))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


class CamView(Widget):
    """The live camera picture (grey) with the detected body drawn on top. Green = seen clearly, red = unsure."""
    BONES = (("l_shoulder", "r_shoulder"), ("l_shoulder", "l_elbow"), ("l_elbow", "l_wrist"), ("r_shoulder", "r_elbow"),
             ("r_elbow", "r_wrist"), ("l_shoulder", "l_hip"), ("r_shoulder", "r_hip"), ("l_hip", "r_hip"),
             ("l_hip", "l_knee"), ("l_knee", "l_ankle"), ("r_hip", "r_knee"), ("r_knee", "r_ankle"))
    GROUPS = (("shoulders", ("l_shoulder", "r_shoulder")), ("elbows", ("l_elbow", "r_elbow")), ("wrists", ("l_wrist", "r_wrist")),
              ("hips", ("l_hip", "r_hip")), ("knees", ("l_knee", "r_knee")), ("ankles", ("l_ankle", "r_ankle")))

    def __init__(self, **kw):
        super().__init__(**kw)
        self.tex = None
        self.frame_id = None
        self.up = (3, 4)  # size of the upright picture
        self.box = (0, 0, 0, 0)
        with self.canvas.before:
            Color(0, 0, 0, 1)
            self.bg = Rectangle()
        with self.canvas:
            Color(1, 1, 1, 1)
            self.pic = Rectangle(size=(0, 0))
        self.bind(pos=self.relayout, size=self.relayout)

    @staticmethod
    def coords(rot, mirror):
        """Texture corners (bottom-left, bottom-right, top-right, top-left) that turn the sensor picture upright."""
        out = []
        for X, Y in ((0, 1), (1, 1), (1, 0), (0, 0)):
            if mirror:
                X = 1 - X
            if rot == 90:
                u, v = Y, 1 - X
            elif rot == 180:
                u, v = 1 - X, 1 - Y
            elif rot == 270:
                u, v = 1 - Y, X
            else:
                u, v = X, Y
            out += [u, v]
        return out

    def relayout(self, *a):
        self.bg.pos, self.bg.size = self.pos, self.size
        uw, uh = self.up
        s = min(self.width / uw, self.height / uh)
        rw, rh = uw * s, uh * s
        self.box = (self.x + (self.width - rw) / 2, self.y + (self.height - rh) / 2, rw, rh)
        self.pic.pos = self.box[:2]
        self.pic.size = (rw, rh) if self.tex is not None else (0, 0)

    def point(self, cam, p):
        """(screen x, screen y, clearly inside the picture) for one body point."""
        uw, uh = self.up
        X, Y = p[0] / uw, p[1] / uh
        ok = p[2] >= 0.5 and 0 <= X <= 1 and 0 <= Y <= 1
        if cam.front:
            X = 1 - X
        x0, y0, rw, rh = self.box
        return x0 + X * rw, y0 + (1 - Y) * rh, ok

    def current(self, cam):
        return getattr(cam, "landmarks", {}) if time.time() - getattr(cam, "lm_time", 0.0) < 1.0 else {}

    def check(self, cam):
        """(text, whole_body_ok) for the line under the picture."""
        lm = self.current(cam)
        if not lm:
            return "[color=ff6666]No body found yet[/color]", False
        seen = lambda names: any(n in lm and self.point(cam, lm[n])[2] for n in names)
        missing = [label for label, names in self.GROUPS if not seen(names)]
        if missing:
            return "[color=ffcc44]Not seen: %s - move the phone back[/color]" % ", ".join(missing), False
        return "[color=66ff99]Whole body in view - good[/color]", True

    def update(self, cam):
        fr = getattr(cam, "frame", None)
        if fr is None:
            return
        grey, w, h = fr
        if self.tex is None or tuple(self.tex.size) != (w, h):
            self.tex = Texture.create(size=(w, h), colorfmt="luminance")
            self.pic.texture = self.tex
        if fr is not self.frame_id:
            self.frame_id = fr
            self.tex.blit_buffer(grey, colorfmt="luminance", bufferfmt="ubyte")
        rot = getattr(cam, "rotation", 0) % 360
        self.up = (h, w) if rot in (90, 270) else (w, h)
        self.relayout()
        self.pic.tex_coords = self.coords(rot, cam.front)  # front camera is shown like a mirror
        lm = self.current(cam)
        self.canvas.after.clear()
        with self.canvas.after:
            for a, b in self.BONES:
                if a in lm and b in lm:
                    pa, pb = self.point(cam, lm[a]), self.point(cam, lm[b])
                    if pa[2] and pb[2]:
                        Color(0.3, 1, 0.5, 1)
                        Line(points=[pa[0], pa[1], pb[0], pb[1]], width=dp(2))
            for name, p in lm.items():
                x, y, ok = self.point(cam, p)
                Color(*((0.3, 1, 0.5, 1) if ok else (1, 0.3, 0.3, 1)))
                Ellipse(pos=(x - dp(4), y - dp(4)), size=(dp(8), dp(8)))


class Bar(Widget):
    """A thin progress bar (value 0..1)."""
    value = NumericProperty(0)

    def __init__(self, **kw):
        super().__init__(**kw)
        with self.canvas:
            Color(0.55, 0.3, 1, 1)
            self._rect = Rectangle(pos=self.pos, size=(1, 1))
        self.bind(pos=self._draw, size=self._draw, value=self._draw)
        self._draw()

    def _draw(self, *a):
        self._rect.pos = (self.x, self.y + dp(4))
        self._rect.size = (max(self.width * self.value, 1), max(self.height - dp(8), 1))


class Cell(Label):
    """A calendar day with a coloured background."""
    bg = ListProperty([0.1, 0.1, 0.18, 1])

    def __init__(self, **kw):
        super().__init__(**kw)
        self.color = (0.8, 0.95, 1, 1)
        with self.canvas.before:
            self._color = Color(*self.bg)
            self._rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._draw, size=self._draw, bg=self._draw)
        self._draw()

    def _draw(self, *a):
        self._color.rgba = self.bg
        self._rect.pos = (self.x + dp(1), self.y + dp(1))
        self._rect.size = (max(self.width - dp(2), 0), max(self.height - dp(2), 0))


class ErrorHandler(ExceptionHandler):
    """A bug in one button should show a message, not close the whole app."""

    def handle_exception(self, inst):
        if isinstance(inst, (SystemExit, KeyboardInterrupt)):
            return ExceptionManager.RAISE
        try:
            App.get_running_app().report_error(inst)
            return ExceptionManager.PASS
        except Exception:
            return ExceptionManager.RAISE

KV = """
<Panel@BoxLayout>:
    canvas.before:
        Color:
            rgba: app.panel
        Rectangle:
            pos: self.pos
            size: self.size
        Color:
            rgba: app.acc
        Line:
            rectangle: self.x, self.y, self.width, self.height
            width: 1.3
<L@Label>:
    color: app.txt
    markup: True
<SB@Button>:
    background_normal: ''
    background_color: app.btn
    color: app.txt
    bold: True
<TI@TextInput>:
    background_color: app.pbg
    foreground_color: app.lt
    cursor_color: app.acc

<StatusScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(10)
        L:
            text: '[b][ STATUS ][/b]'
            font_size: '24sp'
            size_hint_y: None
            height: dp(40)
        Panel:
            orientation: 'vertical'
            padding: dp(12)
            L:
                text: app.name_text
                font_size: '20sp'
            L:
                text: app.level_text
                font_size: '18sp'
            L:
                text: app.rank_text
                font_size: '30sp'
                color: 1, 0.85, 0.3, 1
            L:
                text: app.exp_text
            ProgressBar:
                max: 100
                value: app.exp_pct
                size_hint_y: None
                height: dp(14)
            L:
                text: app.hp_text
                color: 1, 0.45, 0.45, 1
            ProgressBar:
                max: 100
                value: app.hp_pct
                size_hint_y: None
                height: dp(14)
        Panel:
            padding: dp(12)
            L:
                text: app.stats_text
                halign: 'center'
                valign: 'middle'
                text_size: self.size
        L:
            text: app.extra_text
            size_hint_y: None
            height: dp(48)
        BoxLayout:
            size_hint_y: None
            height: dp(44)
            spacing: dp(6)
            SB:
                text: 'HISTORY'
                on_release: app.open_history()
            SB:
                text: 'WEEKLY REPORT'
                on_release: app.open_report()

<LogScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ LOG HABIT ][/b]'
            font_size: '24sp'
            size_hint_y: None
            height: dp(40)
        TI:
            id: habit_in
            hint_text: 'e.g. did a workout / scrolling tiktok'
            multiline: False
            size_hint_y: None
            height: dp(44)
            on_text_validate: app.log_habit(self.text); self.text = ''
        SB:
            text: 'REGISTER'
            size_hint_y: None
            height: dp(48)
            on_release: app.log_habit(habit_in.text); habit_in.text = ''
        L:
            text: app.result_text
            size_hint_y: None
            height: dp(36)
        L:
            text: 'Tap an entry to undo or rename it'
            font_size: '12sp'
            size_hint_y: None
            height: dp(20)
        ScrollView:
            GridLayout:
                id: log_box
                cols: 1
                spacing: dp(6)
                size_hint_y: None
                height: self.minimum_height

<QuestScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ DAILY QUEST ][/b]'
            font_size: '24sp'
            size_hint_y: None
            height: dp(36)
        L:
            text: app.timer_text
            color: 1, 0.4, 0.4, 1
            size_hint_y: None
            height: dp(28)
        SB:
            text: 'START GPS RUN TRACKER'
            size_hint_y: None
            height: dp(48)
            on_release: app.open_run()
        SB:
            text: 'CAMERA REP COUNTER'
            size_hint_y: None
            height: dp(48)
            on_release: app.open_camera()
        ScrollView:
            GridLayout:
                id: quest_box
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height

<TasksScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ TASKS ][/b]'
            font_size: '22sp'
            size_hint_y: None
            height: dp(40)
        ScrollView:
            GridLayout:
                id: task_box
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height

<JournalScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ JOURNAL BOOK ][/b]'
            font_size: '22sp'
            size_hint_y: None
            height: dp(40)
        SB:
            text: '+ WRITE NEW ENTRY'
            size_hint_y: None
            height: dp(52)
            on_release: app.write_journal()
        ScrollView:
            GridLayout:
                id: journal_box
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
        SB:
            text: 'BACK'
            size_hint_y: None
            height: dp(48)
            on_release: app.go('tasks')

<PlannerScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ TOMORROW PLANNER ][/b]'
            font_size: '22sp'
            size_hint_y: None
            height: dp(40)
        SB:
            text: '+ ADD TO TOMORROW'
            size_hint_y: None
            height: dp(52)
            on_release: app.add_plan_dialog()
        ScrollView:
            GridLayout:
                id: planner_box
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
        SB:
            text: 'BACK'
            size_hint_y: None
            height: dp(48)
            on_release: app.go('tasks')

<HistoryScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ HISTORY ][/b]'
            font_size: '22sp'
            size_hint_y: None
            height: dp(40)
        ScrollView:
            GridLayout:
                id: hist_box
                cols: 1
                spacing: dp(6)
                size_hint_y: None
                height: self.minimum_height
        SB:
            text: 'BACK'
            size_hint_y: None
            height: dp(48)
            on_release: app.go('status')

<PageScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b]' + app.page_title + '[/b]'
            font_size: '22sp'
            size_hint_y: None
            height: dp(40)
        SB:
            text: app.page_add_text
            size_hint_y: None
            height: dp(52)
            on_release: app.page_add()
        ScrollView:
            GridLayout:
                id: page_box
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height
        SB:
            text: 'BACK'
            size_hint_y: None
            height: dp(48)
            on_release: app.go('tasks')

<ReportScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ WEEKLY SYSTEM REPORT ][/b]'
            font_size: '20sp'
            size_hint_y: None
            height: dp(40)
        ScrollView:
            GridLayout:
                id: report_box
                cols: 1
                spacing: dp(6)
                size_hint_y: None
                height: self.minimum_height
        SB:
            text: 'BACK'
            size_hint_y: None
            height: dp(48)
            on_release: app.go('status')

<ShopScreen>:
    BoxLayout:
        orientation: 'vertical'
        padding: dp(12)
        spacing: dp(8)
        L:
            text: '[b][ SHOP & TITLES ][/b]'
            font_size: '24sp'
            size_hint_y: None
            height: dp(40)
        L:
            text: app.gold_text
            color: 1, 0.85, 0.3, 1
            size_hint_y: None
            height: dp(28)
        ScrollView:
            GridLayout:
                id: shop_box
                cols: 1
                spacing: dp(8)
                size_hint_y: None
                height: self.minimum_height

<AdminScreen>:
    ScrollView:
        GridLayout:
            cols: 1
            spacing: dp(8)
            padding: dp(12)
            size_hint_y: None
            height: self.minimum_height
            L:
                text: '[b][ ADMIN ][/b]'
                font_size: '24sp'
                size_hint_y: None
                height: dp(40)
            TI:
                id: amount_in
                hint_text: 'EXP amount'
                input_filter: 'int'
                multiline: False
                size_hint_y: None
                height: dp(44)
            BoxLayout:
                size_hint_y: None
                height: dp(44)
                spacing: dp(8)
                SB:
                    text: '+ EXP'
                    on_release: app.admin_exp(amount_in.text, 1)
                SB:
                    text: '- EXP'
                    on_release: app.admin_exp(amount_in.text, -1)
                SB:
                    text: 'SET LEVEL'
                    on_release: app.admin_level(amount_in.text)
            BoxLayout:
                size_hint_y: None
                height: dp(44)
                spacing: dp(8)
                SB:
                    text: '+ GOLD'
                    on_release: app.admin_gold(amount_in.text)
                SB:
                    text: 'FULL HEAL'
                    on_release: app.admin_heal()
            L:
                text: 'Habit rules  (keywords, comma separated | EXP value | Physical / Mental / Spiritual)'
                text_size: self.width, None
                halign: 'left'
                valign: 'middle'
                size_hint_y: None
                height: dp(46)
            TI:
                id: habits_in
                size_hint_y: None
                height: dp(260)
            L:
                text: 'Daily quests  (name | reward | penalty | punishment | target | unit | category | growth per attribute tier)'
                text_size: self.width, None
                halign: 'left'
                valign: 'middle'
                size_hint_y: None
                height: dp(46)
            TI:
                id: quests_in
                size_hint_y: None
                height: dp(160)
            SB:
                text: 'SAVE RULES + QUESTS'
                size_hint_y: None
                height: dp(48)
                on_release: app.admin_save(habits_in.text, quests_in.text)
            SB:
                text: 'RE-ISSUE TODAY\\'S QUESTS'
                size_hint_y: None
                height: dp(48)
                on_release: app.admin_reissue()
            L:
                text: '[b]Add a daily quest[/b]'
                size_hint_y: None
                height: dp(28)
            TI:
                id: q_name
                hint_text: 'Quest name (e.g. Pull-ups)'
                multiline: False
                size_hint_y: None
                height: dp(44)
            TI:
                id: q_target
                hint_text: 'Target amount (e.g. 50)'
                input_filter: 'float'
                multiline: False
                size_hint_y: None
                height: dp(44)
            TI:
                id: q_unit
                hint_text: 'Unit (reps, km, minutes...)'
                multiline: False
                size_hint_y: None
                height: dp(44)
            TI:
                id: q_reward
                hint_text: 'Reward EXP (e.g. 40)'
                input_filter: 'int'
                multiline: False
                size_hint_y: None
                height: dp(44)
            TI:
                id: q_penalty
                hint_text: 'Penalty EXP if failed (e.g. 30)'
                input_filter: 'int'
                multiline: False
                size_hint_y: None
                height: dp(44)
            TI:
                id: q_punish
                hint_text: 'Punishment if failed'
                multiline: False
                size_hint_y: None
                height: dp(44)
            TI:
                id: q_cat
                hint_text: 'Category: Physical, Mental or Spiritual'
                multiline: False
                size_hint_y: None
                height: dp(44)
            SB:
                text: 'ADD QUEST'
                size_hint_y: None
                height: dp(48)
                on_release: app.admin_add_quest(q_name.text, q_target.text, q_unit.text, q_reward.text, q_penalty.text, q_punish.text, q_cat.text)
            TI:
                id: name_in
                hint_text: 'Player name'
                multiline: False
                size_hint_y: None
                height: dp(44)
            TI:
                id: pin_in
                hint_text: 'New admin PIN'
                password: True
                multiline: False
                size_hint_y: None
                height: dp(44)
            SB:
                text: 'SAVE NAME / PIN'
                size_hint_y: None
                height: dp(48)
                on_release: app.admin_profile(name_in.text, pin_in.text)
            SB:
                text: 'FULL RESET'
                background_color: 0.4, 0.05, 0.05, 1
                size_hint_y: None
                height: dp(48)
                on_release: app.admin_reset()
            L:
                text: app.update_text
                text_size: self.width, None
                halign: 'center'
                size_hint_y: None
                height: dp(44)
            SB:
                text: 'EXPORT BACKUP'
                size_hint_y: None
                height: dp(48)
                on_release: app.export_backup()
            SB:
                text: 'RESTORE BACKUP'
                size_hint_y: None
                height: dp(48)
                on_release: app.restore_backup()
            SB:
                text: 'AUTO-BACKUPS'
                size_hint_y: None
                height: dp(48)
                on_release: app.auto_backups_dialog()
            SB:
                text: 'TOGGLE QUEST GROWTH'
                size_hint_y: None
                height: dp(48)
                on_release: app.toggle_scaling()
            SB:
                text: 'TOGGLE SOUND'
                size_hint_y: None
                height: dp(48)
                on_release: app.toggle_sound()
            SB:
                text: 'UNLOCK ALL THEMES (test)'
                size_hint_y: None
                height: dp(48)
                on_release: app.toggle_unlock_themes()
            SB:
                text: 'CAMERA CHECK'
                size_hint_y: None
                height: dp(48)
                on_release: app.camera_check()
            SB:
                text: 'VIEW LAST ERROR'
                size_hint_y: None
                height: dp(48)
                on_release: app.view_error()
            SB:
                text: 'TEST NOTIFICATION'
                size_hint_y: None
                height: dp(48)
                on_release: app.test_notification()
            SB:
                text: 'UPDATE DETAILS'
                size_hint_y: None
                height: dp(48)
                on_release: app.update_details()
            SB:
                text: 'CHECK FOR UPDATES'
                size_hint_y: None
                height: dp(48)
                on_release: app.check_updates()
            SB:
                text: 'REVERT TO BUILT-IN CODE'
                size_hint_y: None
                height: dp(48)
                on_release: app.admin_revert()
            SB:
                text: 'LOCK ADMIN'
                size_hint_y: None
                height: dp(48)
                on_release: app.lock_admin()

BoxLayout:
    orientation: 'vertical'
    canvas.before:
        Color:
            rgba: app.bg
        Rectangle:
            pos: self.pos
            size: self.size
    SB:
        text: app.emg_text
        size_hint_y: None
        height: dp(34) if app.emg_text else 0
        opacity: 1 if app.emg_text else 0
        disabled: not app.emg_text
        background_color: 0.5, 0.08, 0.08, 1
        font_size: '13sp'
        on_release: sm.current = 'quests'
    SB:
        text: app.focus_text
        size_hint_y: None
        height: dp(34) if app.focus_text else 0
        opacity: 1 if app.focus_text else 0
        disabled: not app.focus_text
        background_color: 0.05, 0.3, 0.2, 1
        font_size: '13sp'
        on_release: app.open_focus_timer()
    ScreenManager:
        id: sm
        StatusScreen:
            name: 'status'
        LogScreen:
            name: 'log'
        TasksScreen:
            name: 'tasks'
        PageScreen:
            name: 'page'
        JournalScreen:
            name: 'journal'
        PlannerScreen:
            name: 'planner'
        HistoryScreen:
            name: 'history'
        ReportScreen:
            name: 'report'
        QuestScreen:
            name: 'quests'
        ShopScreen:
            name: 'shop'
        AdminScreen:
            name: 'admin'
    BoxLayout:
        size_hint_y: None
        height: dp(56)
        spacing: dp(2)
        SB:
            font_size: '12sp'
            text: 'STATUS'
            on_release: sm.current = 'status'
        SB:
            font_size: '12sp'
            text: 'LOG'
            on_release: sm.current = 'log'
        SB:
            font_size: '12sp'
            text: 'TASKS'
            on_release: sm.current = 'tasks'
        SB:
            font_size: '12sp'
            text: 'QUESTS'
            on_release: sm.current = 'quests'
        SB:
            font_size: '12sp'
            text: 'SHOP'
            on_release: sm.current = 'shop'
        SB:
            font_size: '12sp'
            text: 'ADMIN'
            on_release: app.open_admin()
"""


class StatusScreen(Screen):
    pass


class LogScreen(Screen):
    pass


class QuestScreen(Screen):
    pass


class AdminScreen(Screen):
    pass


class TasksScreen(Screen):
    pass


class PageScreen(Screen):
    pass


class JournalScreen(Screen):
    pass


class PlannerScreen(Screen):
    pass


class HistoryScreen(Screen):
    pass


class ReportScreen(Screen):
    pass


class ShopScreen(Screen):
    pass


class SoloSystemApp(App):
    name_text = StringProperty("")
    level_text = StringProperty("")
    rank_text = StringProperty("")
    exp_text = StringProperty("")
    exp_pct = NumericProperty(0)
    stats_text = StringProperty("")
    extra_text = StringProperty("")
    timer_text = StringProperty("")
    result_text = StringProperty("")
    log_text = StringProperty("")
    hp_text = StringProperty("")
    hp_pct = NumericProperty(0)
    gold_text = StringProperty("")
    page_title = StringProperty("")
    page_add_text = StringProperty("")
    focus_text = StringProperty("")
    emg_text = StringProperty("")
    update_text = StringProperty("")
    acc = ListProperty([0.25, 0.85, 1, 1])
    txt = ListProperty([0.6, 0.95, 1, 1])
    btn = ListProperty([0.05, 0.18, 0.35, 1])
    pbg = ListProperty([0.02, 0.05, 0.12, 1])
    lt = ListProperty([0.7, 1, 1, 1])
    panel = ListProperty([0.03, 0.07, 0.16, 0.95])
    bg = ListProperty([0.01, 0.02, 0.06, 1])

    admin_unlocked = False
    _after_log = None

    def build(self):
        self.title = "The System"
        ExceptionManager.add_handler(ErrorHandler())
        self.beat()
        self.g = Game(os.path.join(self.user_data_dir, "system.json"))
        self.root_widget = Builder.load_string(KV)
        self.root_widget.ids.sm.transition = FadeTransition(duration=0.15)
        self.apply_theme(self.g.d.get("theme", "System"))
        Clock.schedule_once(lambda dt: self.check_cycle(), 0.5)
        Clock.schedule_once(lambda dt: loader.confirm(), 2)
        Clock.schedule_once(lambda dt: self.check_active_run(), 3)
        Clock.schedule_once(lambda dt: self.check_update_crash(), 4)
        Clock.schedule_once(lambda dt: self.auto_backup(), 8)
        Clock.schedule_interval(lambda dt: self.auto_backup(), 3600)
        Clock.schedule_once(lambda dt: self.check_updates(auto=True), 4)
        Clock.schedule_interval(lambda dt: self.update_timer(), 1)
        Clock.schedule_interval(lambda dt: self.check_cycle(), 30)
        Clock.schedule_interval(self.banner_tick, 1)
        Clock.schedule_once(lambda dt: self.timer_notification(bool(self.g.d.get("focus"))), 5)
        return self.root_widget

    def on_start(self):
        try:  # Android 13+ notification permission
            from android.permissions import request_permissions
            request_permissions(["android.permission.POST_NOTIFICATIONS"])
        except Exception:
            pass
        try:  # background quest watcher (keeps notifications working when the app is closed)
            from android import AndroidService
            AndroidService("The System", "Watching your quests").start(self.user_data_dir)
        except Exception:
            pass

    def notify(self, title, text):
        try:
            notifier.send(title, text)
        except Exception:
            try:
                from plyer import notification
                notification.notify(title=title, message=text, app_name="The System", timeout=10)
            except Exception:
                pass

    def test_notification(self):
        try:
            if notifier is None:
                raise RuntimeError("notifier.py is missing - install the newest APK")
            try:
                from android.permissions import request_permissions
                request_permissions(["android.permission.POST_NOTIFICATIONS"])
            except ImportError:
                pass
            if notifier.enabled() is False:
                self.dialog("[ NOTIFICATIONS ]", "Notifications are turned off for this app.\nOpen settings and switch them on.",
                            [("OPEN SETTINGS", lambda v: notifier.open_settings()), ("BACK", lambda v: None)],
                            size=(0.9, 0.45))
                return
            notifier.send("[SYSTEM] Test", "If you can read this in your notification bar, alerts work.")
            self.popup("[ TEST ]", "Test notification sent.\\nPull down your notification bar to look.")
        except Exception as e:
            self.popup("[ NOTIFICATIONS ]", "Could not send: %s" % e)

    _last_error_popup = 0.0

    def report_error(self, inst):
        text = "".join(traceback.format_exception(type(inst), inst, inst.__traceback__))
        try:
            with open(os.path.join(self.user_data_dir, "last_error.txt"), "w") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + text)
        except Exception:
            pass
        now = time.time()
        if now - self._last_error_popup > 5:  # do not bury the screen in popups
            self._last_error_popup = now
            summary = escape_markup(text.strip().splitlines()[-1][:200])
            Clock.schedule_once(lambda dt: self.popup(
                "[ ERROR ]", "Something went wrong, but the app kept running:\n[b]%s[/b]\n\nADMIN > VIEW LAST ERROR shows the details." % summary,
                (1, 0.3, 0.3, 1)), 0)

    def camera_check(self):
        try:
            import camera_pose
            lines = camera_pose.diagnose() if hasattr(camera_pose, "diagnose") else [
                "camera_pose.py is an OLD copy (it has no 'diagnose').", "Upload the newest camera_pose.py to GitHub, then press CHECK FOR UPDATES."]
            try:
                lines.append("CAMERA permission: " + {True: "granted", False: "NOT granted", None: "unknown"}[notifier.has_permission("android.permission.CAMERA")])
            except Exception:
                pass
        except ImportError:
            lines = ["camera_pose.py: MISSING - upload the newest files to GitHub, build, and install the APK"]
        lines.append("reps.py: " + ("found" if reps is not None else "MISSING"))
        lines.append("runtrack.py: " + ("found" if runtrack is not None else "MISSING"))
        self.popup("[ CAMERA CHECK ]", "\n".join(lines))

    def view_error(self):
        try:
            with open(os.path.join(self.user_data_dir, "last_error.txt")) as f:
                text = f.read()
        except Exception:
            text = "No error has been recorded."

        def copy(v):
            Clipboard.copy(text)
            self.popup("[ ERROR ]", "Copied! Paste it to me.")
            return False
        self.dialog("[ LAST ERROR ]", "Copy this and send it over.", [("COPY", copy), ("CLOSE", lambda v: None)],
                    hint="", text_in=text, readonly=True, multiline=True, height=dp(260), size=(0.95, 0.85))

    def beat(self):
        try:
            with open(os.path.join(self.user_data_dir, "alive.txt"), "w") as f:
                f.write(str(time.time()))
        except Exception:
            pass

    def on_resume(self):
        self.beat()
        try:
            self.g.reload()  # the background service may have changed the save while the app was paused
            self.check_cycle()
        except Exception:
            pass

    def on_stop(self):
        loader.confirm()

    def check_updates(self, auto=False):
        def work():
            try:
                msg, changed = updater.check()
                if not changed:
                    msg += "\nYour app already has the same files as your GitHub repo.\nIf you expected something new, upload the newest files to SoloSystem/SoloSystem (main branch)."
            except Exception as e:
                msg, changed = "Update check failed: %s" % explain_update_error(e), False
            Clock.schedule_once(lambda dt: self.update_done(msg, changed, auto), 0)
        threading.Thread(target=work, daemon=True).start()

    def update_done(self, msg, changed, auto):
        self.update_text = msg
        if changed or not auto:
            self.popup("[ UPDATE ]", msg)

    def check_update_crash(self):
        """If the last downloaded update could not start, the loader went back to the built-in code and left a note."""
        path = os.path.join(loader.base_dir(), "update_error.txt")
        try:
            with open(path) as f:
                text = f.read()
            os.remove(path)
        except Exception:
            return
        try:
            with open(os.path.join(self.user_data_dir, "last_error.txt"), "w") as f:
                f.write("UPDATE COULD NOT START\n" + text)
        except Exception:
            pass
        lines = [l for l in text.strip().splitlines() if l.strip()]
        self.popup("[ UPDATE ]", "The downloaded update could not start, so the app went back to the built-in version:\n[b]%s[/b]\n\nADMIN > VIEW LAST ERROR shows the details. Send them to me." %
                   escape_markup(lines[-1][:200] if lines else "unknown error"), (1, 0.3, 0.3, 1))

    def update_details(self):
        """Compares every live-updatable file with the copy on GitHub and shows the result."""
        self.update_text = "Comparing with GitHub..."

        def work():
            lines = ["Running code: " + ("LIVE (downloaded from GitHub)" if loader.is_live() else "BUILT-IN (inside the APK)")]
            for name in loader.UPDATE_FILES:
                try:
                    src = updater.fetch(name)
                    mine = updater.current_source(name)
                    lines.append("%s\n    GitHub %s | your app %s  ->  %s" % (
                        name, hashlib.sha1(src.encode("utf-8")).hexdigest()[:7], hashlib.sha1(mine.encode("utf-8")).hexdigest()[:7] if mine else "none",
                        "same" if src == mine else "DIFFERENT (press CHECK FOR UPDATES)"))
                except Exception as e:
                    lines.append("%s\n    %s" % (name, "NOT FOUND on GitHub - upload it" if "404" in str(e) else explain_update_error(e).splitlines()[0]))
            text = "\n".join(lines)
            Clock.schedule_once(lambda dt: self.show_update_details(text), 0)
        threading.Thread(target=work, daemon=True).start()

    def show_update_details(self, text):
        self.update_text = "Details ready."

        def copy(v):
            Clipboard.copy(text)
            self.popup("[ UPDATE ]", "Copied!")
            return False
        self.dialog("[ UPDATE DETAILS ]", "Your app compared with your GitHub repo:", [("COPY", copy), ("CLOSE", lambda v: None)],
                    hint="", text_in=text, readonly=True, multiline=True, height=dp(280), size=(0.95, 0.88))

    def admin_revert(self):
        loader.discard()
        self.update_text = "Reverted to built-in code. Restart the app."
        self.popup("[ UPDATE ]", "Live updates removed.\nClose the app and open it again to use the built-in code.")

    # ---------- helpers ----------
    _widget_last = None

    def push_widget(self):
        try:
            text = self.g.widget_text()
            if text != self._widget_last:
                self._widget_last = text
                notifier.push_widget(text)  # only works in builds made with the widget option
        except Exception:
            pass

    _sounds = {}

    def play(self, name):
        if not name or not self.g.d.get("sound", True):
            return
        try:
            snd = self._sounds.get(name)
            if snd is None:
                path = os.path.join(self.user_data_dir, "sfx_%s.wav" % name)
                if not os.path.exists(path):
                    make_wav(path, SFX[name])
                from kivy.core.audio import SoundLoader
                snd = self._sounds[name] = SoundLoader.load(path)
            if snd:
                snd.stop()
                snd.volume = 0.7
                snd.play()
        except Exception:
            pass

    def fade_in(self, pop):
        pop.opacity = 0
        pop.open()
        Animation(opacity=1, duration=0.2).start(pop)

    def tween(self, prop, target, steps=10):
        """Slides a number (the EXP / HP bars) to its new value."""
        start = getattr(self, prop)
        if abs(target - start) < 0.5:
            setattr(self, prop, target)
            return
        self._tw = getattr(self, "_tw", {})
        token = self._tw[prop] = object()
        count = [0]

        def step(dt):
            if self._tw.get(prop) is not token:
                return False
            count[0] += 1
            setattr(self, prop, start + (target - start) * count[0] / float(steps))
            return count[0] < steps
        Clock.schedule_interval(step, 0.04)

    def apply_theme(self, name):
        th = THEMES.get(name) or THEMES["System"]
        T.update({k: tuple(v) for k, v in th.items()})
        self.acc, self.txt, self.btn, self.pbg = list(th["acc"]), list(th["txt"]), list(th["btn"]), list(th["pbg"])
        self.lt, self.panel, self.bg = list(th["lt"]), list(th["panel"]), list(th["bg"])

    def equip_theme(self, name):
        if name not in self.g.unlocked_themes():
            return
        self.g.d["theme"] = name
        self.g.save()
        self.apply_theme(name)
        self.refresh()
        self.play("ding")
        self.popup("[ THEME ]", "%s theme equipped." % name)

    def toggle_sound(self):
        self.g.d["sound"] = not self.g.d.get("sound", True)
        self.g.save()
        self.play("ding")
        self.popup("[ ADMIN ]", "System sounds are now %s." % ("ON" if self.g.d["sound"] else "OFF"))

    def toggle_unlock_themes(self):
        self.g.d["unlock_themes"] = not self.g.d.get("unlock_themes", False)
        self.g.save()
        self.refresh()
        self.popup("[ ADMIN ]", "All themes are now %s (for testing)." % ("UNLOCKED" if self.g.d["unlock_themes"] else "tied to your rank again"))

    _report_week = ""
    _assess_shown = False

    def vibrate(self, ms=400):
        try:
            notifier.vibrate(ms)
        except Exception:
            pass

    def popup(self, title, text, color=None):
        color = color or T["acc"]
        if "LEVEL UP" in text:
            self.play("level")
            title, color = "[ LEVEL UP ]", (1, 0.85, 0.3, 1)
            text = text.replace("LEVEL UP!", "[b]LEVEL UP![/b]")
            self.vibrate()
        lab = Label(text=text, markup=True, color=T["lt"], halign="center")
        lab.bind(width=lambda w, v: setattr(w, "text_size", (v - 20, None)))
        self.fade_in(Popup(title=title, content=lab, size_hint=(0.88, 0.45), title_color=color,
                           separator_color=color, background_color=T["pbg"]))

    def screen(self, name):
        return self.root_widget.ids.sm.get_screen(name)

    def refresh(self):
        d = self.g.d
        need = exp_needed(d["level"])
        self.name_text = "[b]%s[/b]  <%s>" % (d["name"], d["title"])
        pend = self.g.pending_trial_rank()
        self.level_text = "LEVEL  %d" % d["level"] + ("   (Promotion Trial: Rank %s)" % pend if pend else "")
        self.rank_text = "RANK  %s" % self.g.current_rank()
        self.exp_text = "EXP  %d / %d" % (d["exp"], need)
        self.tween("exp_pct", d["exp"] * 100.0 / need)
        hm = hp_max(d["level"])
        self.hp_text = "HP  %d / %d" % (d["hp"], hm)
        self.tween("hp_pct", d["hp"] * 100.0 / hm)
        self.gold_text = "GOLD  %d" % d["gold"]
        a = d["attrs"]
        tot = sum(a.values()) or 1
        cols = {"Physical": "ff6b6b", "Mental": "6bb6ff", "Spiritual": "c08bff"}
        self.stats_text = "\n\n".join(
            "[color=%s]%s Attributes[/color]\n[size=28sp][b]%d[/b][/size]   (%d%%)\n[size=12sp]quest level %d   -   next growth at %d[/size]" % (
                cols[k], k, a[k], round(a[k] * 100.0 / tot), attr_tier(a[k]), tier_points(attr_tier(a[k]) + 1))
            for k in CATS)
        self.extra_text = "Streak: %d days   |   Pending punishments: %d\nBuild 2.3 (%s)" % (d["streak"], len(d["punishments"]), updater.code_label())
        self.log_text = ""
        self.build_quests()
        self.build_shop()
        self.build_tasks()
        self.build_page()
        self.build_journal()
        self.build_planner()
        self.build_log()
        self.push_widget()

    def mkbtn(self, text, cb, dis=False, color=None):
        color = color or T["btn"]
        b = Button(text=text, size_hint_y=None, height=dp(64), background_normal="", disabled=dis,
                   background_color=color, color=T["txt"], halign="center")
        b.bind(width=lambda w, v: setattr(w, "text_size", (v - 16, None)))
        if cb:
            b.bind(on_release=cb)
        return b

    def build_shop(self):
        box = self.screen("shop").ids.shop_box
        box.clear_widgets()
        d = self.g.d
        box.add_widget(Label(text="[b]ITEMS[/b]", markup=True, size_hint_y=None, height=dp(28), color=(1, 0.85, 0.3, 1)))
        for key, (name, desc, cost) in SHOP.items():
            box.add_widget(self.mkbtn("%s - %s\nCost: %d gold" % (name, desc, cost), lambda w, k=key: self.buy(k)))
        box.add_widget(Label(text="[b]MY REWARDS  (real life, you set the price)[/b]", markup=True, size_hint_y=None, height=dp(28), color=(1, 0.85, 0.3, 1)))
        for r in d["rewards"]:
            box.add_widget(self.task_row("%s\nCost: %d gold" % (r["name"], r["cost"]), lambda r=r: self.confirm_reward(r),
                                         lambda r=r: (self.g.remove_reward(r["id"]), self.refresh())))
        box.add_widget(self.mkbtn("+ ADD REWARD", lambda w: self.add_reward_dialog()))
        box.add_widget(Label(text="[b]THEMES  (unlock with your rank)[/b]", markup=True, size_hint_y=None, height=dp(28), color=(1, 0.85, 0.3, 1)))
        unlocked, need = self.g.unlocked_themes(), {"Shadow": "Reach Rank D", "Monarch": "Reach Rank S"}
        for name in THEMES:
            if name in unlocked:
                on = name == d.get("theme", "System")
                box.add_widget(self.mkbtn("%s%s theme" % ("[ON]  " if on else "", name), lambda w, n=name: self.equip_theme(n),
                                          color=(0.05, 0.3, 0.2, 1) if on else None))
            else:
                box.add_widget(self.mkbtn("???  %s theme\n%s" % (name, need.get(name, "")), None, dis=True))
        box.add_widget(Label(text="[b]TITLES (tap to equip)[/b]", markup=True, size_hint_y=None, height=dp(28), color=(1, 0.85, 0.3, 1)))
        for name, desc, cond in TITLES:
            if name in d["titles"]:
                mark = "[EQUIPPED]  " if name == d["title"] else ""
                box.add_widget(self.mkbtn("%s%s\n%s" % (mark, name, desc), lambda w, n=name: self.equip(n),
                                          color=(0.05, 0.3, 0.2, 1) if mark else T["btn"]))
            else:
                box.add_widget(self.mkbtn("???  LOCKED\n%s" % desc, None, dis=True))

    def buy(self, key):
        msg = self.g.buy(key)
        self.refresh()
        self.popup("[ SHOP ]", msg)

    def equip(self, name):
        self.g.d["title"] = name
        self.g.save()
        self.refresh()

    def quest_button(self, i, key="quests"):
        q = self.g.d[key][i]
        mark = "[X]" if q["done"] else "[  ]"
        tgt = q.get("target", 1)
        if tgt > 1:
            label = "%s  %s   %g / %g %s\n(+%d EXP | fail: -%d EXP)" % (
                mark, q["name"], q.get("progress", 0), tgt, q.get("unit", ""), q["reward"], q["penalty"])
        else:
            label = "%s  %s   (+%d EXP | fail: -%d EXP)" % (mark, q["name"], q["reward"], q["penalty"])
        b = Button(text=label, size_hint_y=None, height=dp(60), background_normal="", disabled=q["done"],
                   background_color=(0.05, 0.3, 0.2, 1) if q["done"] else T["btn"],
                   color=T["txt"], halign="center")
        b.bind(width=lambda w, v: setattr(w, "text_size", (v - 16, None)))
        b.bind(on_release=lambda w, idx=i, k=key: self.quest_tapped(idx, k))
        return b

    def build_quests(self):
        box = self.screen("quests").ids.quest_box
        box.clear_widgets()
        d = self.g.d
        e = d.get("emergency")
        if e:
            left = max(0, e["expires"] - time.time())
            box.add_widget(self.mkbtn("EMERGENCY!  %s\n%s left    (+%d EXP   |   fail: -%d EXP)" % (
                e["name"].replace("EMERGENCY: ", ""), hours_text(left), e["reward"], e["penalty"]), lambda w: self.dialog(
                "[ EMERGENCY QUEST ]", "Did you really do it?\n[b]%s[/b]" % e["name"].replace("EMERGENCY: ", ""),
                [("YES, DONE", lambda v: self.claim_emergency()), ("BACK", lambda v: None)], size=(0.9, 0.4)), color=(0.5, 0.08, 0.08, 1)))
        if d.get("rest_cycle"):
            box.add_widget(Label(text="[b]REST DAY[/b]  -  no quests today. Your streak is safe.", markup=True,
                                 size_hint_y=None, height=dp(44), color=(0.6, 1, 0.7, 1)))
        cat = lambda q: norm_cat(q.get("stat", ""))
        groups = [("PROMOTION TRIAL", lambda q: q.get("trial")),
                  ("PHYSICAL", lambda q: not q.get("trial") and cat(q) == "Physical"),
                  ("MENTAL", lambda q: not q.get("trial") and cat(q) == "Mental"),
                  ("SPIRITUAL", lambda q: not q.get("trial") and cat(q) == "Spiritual"),
                  ("OTHER", lambda q: not q.get("trial") and not cat(q))]
        for title, test in groups:
            idxs = [i for i, q in enumerate(d["quests"]) if test(q)]
            if not idxs:
                continue
            done = sum(1 for i in idxs if d["quests"][i]["done"])
            box.add_widget(self.header("%s    %d / %d" % (title, done, len(idxs))))
            for i in idxs:
                box.add_widget(self.quest_button(i))
        if d.get("wquests"):
            done = sum(1 for q in d["wquests"] if q["done"])
            box.add_widget(self.header("WEEKLY QUESTS    %d / %d" % (done, len(d["wquests"]))))
            for i in range(len(d["wquests"])):
                box.add_widget(self.quest_button(i, "wquests"))
        for i, p in enumerate(d["punishments"]):
            b = Button(text="PENALTY: %s\n(tap when completed)" % p, size_hint_y=None, height=dp(70),
                       background_normal="", background_color=(0.4, 0.05, 0.08, 1), halign="center",
                       color=(1, 0.8, 0.8, 1))
            b.bind(width=lambda w, v: setattr(w, "text_size", (v - 16, None)))
            b.bind(on_release=lambda w, idx=i: self.confirm_punishment(idx))
            box.add_widget(b)

    def update_timer(self):
        r = int(self.g.remaining())
        self.timer_text = "TIME LEFT  %02d:%02d:%02d" % (r // 3600, r % 3600 // 60, r % 60)

    def check_cycle(self):
        try:  # heartbeat so the background service stays quiet while the app is open
            with open(os.path.join(self.user_data_dir, 'alive.txt'), 'w') as f:
                f.write(str(__import__('time').time()))
        except Exception:
            pass
        msgs = self.g.tick()
        self.refresh()
        if msgs:
            self.popup("[ DAILY REPORT ]", "\n\n".join(msgs), (1, 0.3, 0.3, 1))
        if self.g.arrived:
            self.g.arrived = False
            self.g.d["unseen_arrival"] = False
            self.notify("QUEST ARRIVED", "Daily quests issued. You have 24 hours. Failure has consequences.")
            if not msgs:
                self.popup("[ QUEST ARRIVED ]", "Daily quests issued.\nComplete them within 24 hours\nor face the Penalty Zone.")
        d = self.g.d
        if self.g.d.get("unseen_arrival"):  # a quest arrived while the app was closed
            self.g.d["unseen_arrival"] = False
            self.g.save()
            if not msgs:
                self.popup("[ QUEST ARRIVED ]", "A new Daily Quest has arrived.\nComplete it within 24 hours\nor face the Penalty Zone.")
        left = self.g.warning_due()
        if left is not None:
            txt = "%s left to finish your daily quests!\nUnfinished: %s" % (hours_text(left), self.g.unfinished_text())
            self.notify("[SYSTEM] Warning", txt)
            self.popup("[ WARNING ]", txt, (1, 0.3, 0.3, 1))
        for m in self.g.emergency_tick():
            self.refresh()
            if m.startswith("EMERGENCY QUEST:"):
                self.play("alarm")
                self.vibrate(700)
                self.notify("[SYSTEM] EMERGENCY QUEST", m)
                self.popup("[ EMERGENCY QUEST ]", m, (1, 0.3, 0.3, 1))
            else:
                self.popup("[ EMERGENCY FAILED ]", m, (1, 0.3, 0.3, 1))
        if self.g.focus_left() == 0:
            self.focus_complete()
        if self.g.report_due() and self._report_week != week_id():
            self._report_week = week_id()
            self.notify("[SYSTEM] Weekly report", "Your Weekly System Report is ready.")
            self.dialog("[ WEEKLY SYSTEM REPORT ]", "Your weekly report is ready.", [("OPEN REPORT", lambda v: self.open_report()), ("LATER", lambda v: None)], size=(0.9, 0.35))
        kind = self.g.assessment_due()
        if kind and not self._assess_shown:
            self._assess_shown = True
            self.g.mark_assess_prompted()
            self.assess_prompt(kind)
        due = self.g.due_todos()
        if due:
            self.refresh()
            self.notify("REMINDER", "; ".join(t["text"] for t in due))
            self.popup("[ REMINDER ]", "Time to do:\n[b]%s[/b]\n\nTap it in the TASKS tab when it is done." %
                       "\n".join(t["text"] for t in due))

    # ---------- player actions ----------
    def log_habit(self, text):
        text = text.strip()
        if not text:
            return
        self._after_log = None
        self.ask_done(text)

    def ask_done(self, text):
        self.dialog("[ SYSTEM ]", "Did you already do this?\n[b]%s[/b]" % text,
                    [("YES, I DID IT", lambda v: self.process_habit(text, back=lambda: self.ask_done(text))),
                     ("NOT YET  (add to to-do)", lambda v: self.new_todo_flow(text, back=lambda: self.ask_done(text))),
                     ("BACK", lambda v: self.restore_log_text(text))], size=(0.9, 0.55))

    def restore_log_text(self, text):
        self.screen("log").ids.habit_in.text = text

    def _back_button(self, box, pop, back):
        b = Button(text="BACK", background_normal="", background_color=(0.25, 0.1, 0.1, 1),
                   color=(1, 0.8, 0.8, 1), size_hint_y=None, height=dp(44))
        b.bind(on_release=lambda w: (pop.dismiss(), back() if back else None))
        box.add_widget(b)

    def process_habit(self, text, back=None):
        h = self.g.detect(text)
        if h is None:
            self.ask_classify(text, back)
            return
        cat = norm_cat(h.get("stat", ""))
        if h["value"] > 0 and not cat:
            self.ask_category(text, lambda c: self._log_known(h, text, c), back)
            return
        self.show_result(self.g.apply_habit(text, h["value"], cat))

    def show_result(self, msgs):
        self.result_text = msgs[0]
        self.play("ding" if msgs[0].startswith("[GOOD]") else "bad" if msgs[0].startswith("[BAD]") else None)
        cb, self._after_log = self._after_log, None
        if cb:
            cb()
        self.refresh()
        if self.root_widget.ids.sm.current != "log":
            self.popup("[ LOGGED ]", "\n".join(msgs))
        elif len(msgs) > 1:
            self.popup("[ SYSTEM ]", "\n".join(msgs[1:]))

    def ask_classify(self, text, back=None):
        box = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(8))
        box.add_widget(Label(text="Unknown habit. Classify it:\n[b]%s[/b]" % text, markup=True,
                             color=T["lt"]))
        pop = Popup(title="[ SYSTEM ]", content=box, size_hint=(0.9, 0.75), title_color=T["acc"],
                    separator_color=T["acc"], background_color=T["pbg"])
        for label, val in (("EXCELLENT  +40", 40), ("GOOD  +20", 20), ("NEUTRAL  0", 0), ("BAD  -10", -10), ("SEVERE  -40", -40)):
            b = Button(text=label, background_normal="", background_color=T["btn"],
                       color=T["txt"], size_hint_y=None, height=dp(44))
            b.bind(on_release=lambda w, v=val: self.classified(pop, text, v, back))
            box.add_widget(b)
        self._back_button(box, pop, back)
        pop.open()

    def classified(self, pop, text, val, back=None):
        pop.dismiss()
        if val > 0:
            self.ask_category(text, lambda c: self._log_new(text, val, c), back=lambda: self.ask_classify(text, back))
        else:
            self._log_new(text, val, "")

    def _log_new(self, text, val, cat):
        self.g.add_rule(text, val, cat)
        self.show_result(self.g.apply_habit(text, val, cat))

    def _log_known(self, h, text, cat):
        h["stat"] = cat
        self.show_result(self.g.apply_habit(text, h["value"], cat))

    def ask_category(self, text, callback, back=None, prompt=""):
        box = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(8))
        box.add_widget(Label(text=(prompt or "Which kind of habit is this?\n[b]%s[/b]" % text), markup=True, color=T["lt"]))
        pop = Popup(title="[ SYSTEM ]", content=box, size_hint=(0.9, 0.7), title_color=T["acc"],
                    separator_color=T["acc"], background_color=T["pbg"])
        for cat in CATS:
            b = Button(text=cat.upper(), background_normal="", background_color=T["btn"],
                       color=T["txt"], size_hint_y=None, height=dp(48))
            b.bind(on_release=lambda w, c=cat: (pop.dismiss(), callback(c)))
            box.add_widget(b)
        self._back_button(box, pop, back)
        pop.open()

    def quest_tapped(self, i, key="quests"):
        q = self.g.d[key][i]
        if q.get("target", 1) > 1 and q.get("progress", 0) < q["target"]:
            self.ask_amount(i, key)
        else:  # a plain quest: ask first, in case it was an accidental tap
            self.dialog("[ QUEST ]", "Did you really finish\n[b]%s[/b] ?" % q["name"],
                        [("YES, I FINISHED IT", lambda v: self.finish_quest(i, key)), ("BACK", lambda v: None)], size=(0.9, 0.4))

    def confirm_progress(self, i, amount, whole=False, key="quests"):
        q = self.g.d[key][i]
        unit = q.get("unit", "")
        left = q.get("target", 1) - q.get("progress", 0)
        if whole:
            text = "Mark [b]%s[/b] as FULLY done?\nThat adds the remaining %g %s." % (q["name"], amount, unit)
        else:
            text = "Add [b]%g %s[/b] to [b]%s[/b] ?" % (amount, unit, q["name"])
            if amount >= left:
                text += "\nThis finishes the quest."
        self.dialog("[ QUEST ]", text, [("YES, I DID IT", lambda v: self.apply_progress(i, amount, key)),
                                         ("BACK", lambda v: self.ask_amount(i, key))], size=(0.9, 0.45))

    def confirm_punishment(self, i):
        p = self.g.d["punishments"][i]
        self.dialog("[ PENALTY ZONE ]", "Did you really complete this penalty?\n[b]%s[/b]" % p,
                    [("YES, DONE", lambda v: self.finish_punishment(i)), ("BACK", lambda v: None)], size=(0.9, 0.4))

    def ask_amount(self, i, key="quests"):
        q = self.g.d[key][i]
        target, done = q.get("target", 1), q.get("progress", 0)
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
        box.add_widget(Label(text="[b]%s[/b]\n%g / %g %s done" % (q["name"], done, target, q.get("unit", "")),
                             markup=True, color=T["lt"]))
        inp = TextInput(hint_text="Amount to add (e.g. 20)", input_filter="float", multiline=False,
                        size_hint_y=None, height=dp(44), background_color=T["pbg"],
                        foreground_color=T["lt"], cursor_color=(0.3, 0.9, 1, 1))
        box.add_widget(inp)
        row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(8))
        pop = Popup(title="[ ADD PROGRESS ]", content=box, size_hint=(0.9, 0.5), title_color=T["acc"],
                    separator_color=T["acc"], background_color=T["pbg"])

        def add(*a):
            try:
                n = float(inp.text)
            except ValueError:
                return
            pop.dismiss()
            self.confirm_progress(i, n, key=key)

        def full(*a):
            pop.dismiss()
            self.confirm_progress(i, target - done, whole=True, key=key)
        for text, cb in (("ADD", add), ("COMPLETE ALL", full)):
            b = Button(text=text, background_normal="", background_color=T["btn"], color=T["txt"])
            b.bind(on_release=cb)
            row.add_widget(b)
        inp.bind(on_text_validate=add)
        box.add_widget(row)
        pop.open()

    def apply_progress(self, i, amount, key="quests"):
        msgs = self.g.add_progress(i, amount, key)
        self.refresh()
        if msgs:
            if any("Quest complete" in m for m in msgs):
                self.play("quest")
            self.popup("[ QUEST ]", "\n".join(msgs))

    def finish_quest(self, i, key="quests"):
        msgs = self.g.complete_quest(i, key)
        self.refresh()
        if msgs:
            self.play("quest")
            self.popup("[ QUEST ]", "\n".join(msgs))

    def finish_punishment(self, i):
        self.g.complete_punishment(i)
        self.refresh()

    # ---------- routine + to-do ----------
    def dialog(self, title, text, buttons, hint=None, size=(0.9, 0.5), multiline=False, height=dp(44),
               text_in="", readonly=False):
        """Popup with optional text box. Each button callback gets the typed text; return False to keep it open."""
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
        box.add_widget(Label(text=text, markup=True, color=T["lt"], halign="center"))
        inp = None
        if hint is not None:
            inp = TextInput(hint_text=hint, text=text_in, readonly=readonly, multiline=multiline, size_hint_y=None,
                            height=height,
                            background_color=T["pbg"], foreground_color=T["lt"],
                            cursor_color=(0.3, 0.9, 1, 1))
            box.add_widget(inp)
        pop = Popup(title=title, content=box, size_hint=size, title_color=T["acc"],
                    separator_color=T["acc"], background_color=T["pbg"])

        def press(w, cb):
            if cb(inp.text if inp is not None else "") is not False:
                pop.dismiss()
        for label, cb in buttons:
            b = Button(text=label, size_hint_y=None, height=dp(48), background_normal="",
                       background_color=T["btn"], color=T["txt"])
            b.bind(on_release=lambda w, cb=cb: press(w, cb))
            box.add_widget(b)
        self.fade_in(pop)

    def ask_reminder(self, text, back=None, prefill="", level="mid"):
        def save(v, tomorrow):
            due = due_from(v, tomorrow)
            if due is None:
                self.popup("[ REMINDER ]", "Type a time like 07:30 or 6:15pm.")
                return False
            self.save_todo(text, due, level)
        self.dialog("[ TO-DO ]", "When should I remind you?\n[b]%s[/b]" % text,
                    [("REMIND ME  (next time it hits)", lambda v: save(v, False)),
                     ("REMIND TOMORROW", lambda v: save(v, True)),
                     ("NO REMINDER", lambda v: self.save_todo(text, None, level)),
                     ("BACK", lambda v: back() if back else None)],
                    hint="Time, e.g. 07:30 or 6:15pm", text_in=prefill, size=(0.92, 0.8))

    def new_todo_flow(self, text, back=None, prefill=""):
        """what -> how hard -> reminder time"""
        def pick(level):
            self.ask_reminder(text, back=lambda: self.new_todo_flow(text, back, prefill), prefill=prefill, level=level)
        self.ask_difficulty(text, pick, back)

    def ask_difficulty(self, text, cb, back=None):
        self.dialog("[ TO-DO ]", "How hard is it?\n[b]%s[/b]\nHard tasks are listed first." % text,
                    [("HARD", lambda v: cb("hard")), ("MEDIUM", lambda v: cb("mid")), ("EASY", lambda v: cb("easy")),
                     ("BACK", lambda v: back() if back else None)], size=(0.9, 0.6))

    def save_todo(self, text, due, level="mid"):
        self.g.add_todo(text, due, level)
        self.refresh()
        when = "no reminder" if not due else "reminder " + time.strftime("%b %d, %H:%M", time.localtime(due))
        self.popup("[ TO-DO ]", "Saved: [b]%s[/b]\n(%s, %s)\nFind it in TASKS, then TO-DO LIST." % (text, {"hard": "hard", "mid": "medium", "easy": "easy"}[level], when))

    def header(self, text):
        return Label(text="[b]%s[/b]" % text, markup=True, size_hint_y=None, height=dp(30), color=(1, 0.85, 0.3, 1))

    def task_row(self, text, on_tap, on_del, disabled=False, color=None, extra=None):
        color = color or T["btn"]
        row = BoxLayout(size_hint_y=None, height=dp(62), spacing=dp(4))
        main = Button(text=text, background_normal="", background_color=color, color=T["txt"],
                      disabled=disabled, halign="center")
        main.bind(width=lambda w, v: setattr(w, "text_size", (v - 16, None)))
        main.bind(on_release=lambda w: on_tap())
        x = Button(text="X", size_hint_x=None, width=dp(48), background_normal="",
                   background_color=(0.4, 0.05, 0.08, 1), color=(1, 0.8, 0.8, 1))
        x.bind(on_release=lambda w: on_del())
        row.add_widget(main)
        if extra:
            ex = Button(text=extra[0], size_hint_x=None, width=dp(66), background_normal="",
                        background_color=(0.1, 0.3, 0.5, 1), color=T["txt"])
            ex.bind(on_release=lambda w: extra[1]())
            row.add_widget(ex)
        row.add_widget(x)
        return row

    def build_tasks(self):
        box = self.screen("tasks").ids.task_box
        box.clear_widgets()
        d = self.g.d
        left = sum(1 for r in d["routines"] if not self.g.routine_done_today(r))
        hard = sum(1 for t in d["todos"] if t.get("level") == "hard")
        items = [
            ("OPEN ROUTINE\n%d left today (of %d)" % (left, len(d["routines"])), lambda w: self.open_page("routine")),
            ("OPEN TO-DO LIST\n%d open (%d hard)" % (len(d["todos"]), hard), lambda w: self.open_page("todo")),
            ("OPEN MASTERY\n%d skills" % len(d["mastery"]), lambda w: self.open_page("mastery")),
            ("OPEN FOCUS TIMER\n%s" % ("session running" if d.get("focus") else "%d min focused today" % d["history"].get(today_str(), {}).get("focus", 0)),
             lambda w: self.open_page("focus")),
            ("OPEN FLEX QUESTS\nrest days, weekly and emergency quests", lambda w: self.open_page("flex")),
            ("OPEN QUIT TRACKER\n%d targets" % len(d["quits"]), lambda w: self.open_page("quit")),
            ("OPEN JOURNAL BOOK\n%d entries" % len(d["journal"]), lambda w: self.open_journal()),
            ("OPEN TOMORROW PLANNER\n%d planned for tomorrow" % len(self.g.plans_for(tomorrow_str())), lambda w: self.open_planner()),
        ]
        for text, cb in items:
            box.add_widget(self.mkbtn(text, cb))

    page_kind = "routine"

    def open_page(self, kind):
        self.page_kind = kind
        self.refresh()
        self.go("page")

    def page_add(self):
        {"routine": self.add_routine_dialog, "todo": self.add_todo_dialog, "quit": self.add_quit_dialog,
         "mastery": self.add_mastery_dialog, "focus": lambda: self.focus_duration(None), "flex": self.add_weekly_dialog}[self.page_kind]()

    def build_page(self):
        names = {"routine": ("[ ROUTINE ]", "+ ADD ROUTINE"), "todo": ("[ TO-DO LIST ]", "+ ADD TO-DO"),
                 "quit": ("[ QUIT TRACKER ]", "+ ADD SOMETHING TO QUIT"), "mastery": ("[ MASTERY ]", "+ ADD A SKILL TO MASTER"),
                 "focus": ("[ FOCUS TIMER ]", "+ JUST FOCUS (no target)"), "flex": ("[ FLEX QUESTS ]", "+ ADD A WEEKLY QUEST")}
        self.page_title, self.page_add_text = names[self.page_kind]
        box = self.screen("page").ids.page_box
        box.clear_widgets()
        getattr(self, "page_" + self.page_kind)(box)

    def page_routine(self, box):
        box.add_widget(self.header("Tap one to log it  (once a day)"))
        for r in self.g.d["routines"]:
            done = self.g.routine_done_today(r)
            box.add_widget(self.task_row(("[X]  " if done else "[  ]  ") + r["text"], lambda r=r: self.tap_routine(r),
                                         lambda r=r: (self.g.remove_routine(r["id"]), self.refresh()),
                                         disabled=done, color=(0.05, 0.3, 0.2, 1) if done else T["btn"]))

    def page_todo(self, box):
        box.add_widget(self.header("Hard tasks first"))
        now = time.time()
        tag = {"hard": "[HARD]", "mid": "[MEDIUM]", "easy": "[EASY]"}
        color = {"hard": (0.45, 0.1, 0.12, 1), "mid": (0.42, 0.33, 0.05, 1), "easy": (0.08, 0.35, 0.2, 1)}
        for t in self.g.todos_sorted():
            lvl, due = t.get("level", "mid"), t.get("due")
            when = "No reminder" if not due else ("OVERDUE  " if due <= now else "Remind: ") + time.strftime("%b %d, %H:%M", time.localtime(due))
            box.add_widget(self.task_row("%s  %s\n%s" % (tag.get(lvl, "[MEDIUM]"), t["text"], when), lambda t=t: self.tap_todo(t),
                                         lambda t=t: (self.g.remove_todo(t["id"]), self.refresh()), color=color.get(lvl, color["mid"])))

    def page_quit(self, box):
        now = time.time()
        for q in self.g.d["quits"]:
            best = max(q.get("best", 0), now - q["since"])
            box.add_widget(self.task_row("%s\n%s clean   (best %s)" % (q["name"], days_text(now - q["since"]), days_text(best)),
                                         lambda q=q: self.dialog("[ QUIT TRACKER ]", "Did you slip on [b]%s[/b]?\nThis restarts the counter." % q["name"],
                                                                 [("YES, I SLIPPED", lambda v: (self.g.slip_quit(q["id"]), self.refresh())),
                                                                  ("BACK", lambda v: None)], size=(0.9, 0.4)),
                                         lambda q=q: (self.g.remove_quit(q["id"]), self.refresh()), color=(0.2, 0.12, 0.4, 1)))

    def page_mastery(self, box):
        self.g.roll_mastery()
        box.add_widget(self.header("Tap a skill to add today's practice"))
        for m in self.g.d["mastery"]:
            cell = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(86), spacing=dp(2))
            text = "%s  -  %s\n%.1f%%    today %d / %d min    streak %d" % (
                m["name"], mastery_rank(m["percent"]), m["percent"], m["today"], m["minutes"], m["streak"])
            cell.add_widget(self.task_row(text, lambda m=m: self.practice_dialog(m),
                                          lambda m=m: self.dialog("[ MASTERY ]", "Delete [b]%s[/b] and all its progress?" % m["name"],
                                                                  [("YES, DELETE", lambda v: (self.g.remove_mastery(m["id"]), self.refresh())),
                                                                   ("BACK", lambda v: None)], size=(0.9, 0.4)),
                                          color=(0.05, 0.3, 0.2, 1) if m["met"] else (0.15, 0.15, 0.4, 1)))
            cell.add_widget(Bar(value=m["percent"] / 100.0, size_hint_y=None, height=dp(18)))
            box.add_widget(cell)

    # ---------- focus timer ----------
    def page_focus(self, box):
        f = self.g.d.get("focus")
        mins = self.g.d["history"].get(today_str(), {}).get("focus", 0)
        box.add_widget(self.header("Focus today: %d min     Total: %d min" % (mins, self.g.d["counts"].get("focus_min", 0))))
        if f:
            left = int(max(0, f["end"] - time.time()))
            box.add_widget(self.mkbtn("SESSION RUNNING: %s\n%02d:%02d left - tap to open the timer" % (f.get("label") or "Focus", left // 60, left % 60),
                                      lambda w: self.open_focus_timer(), color=(0.05, 0.3, 0.2, 1)))
            return
        box.add_widget(self.header("Tap what you are focusing on"))
        for m in self.g.d["mastery"]:
            box.add_widget(self.mkbtn("MASTERY: %s\nthe minutes go to your mastery" % m["name"],
                                      lambda w, m=m: self.focus_duration(("mastery", m["id"], m["name"]))))
        for q in self.g.d["quests"]:
            if not q["done"] and q.get("unit") == "minutes" and q.get("target", 1) > 1:
                box.add_widget(self.mkbtn("QUEST: %s\n%g / %g minutes" % (q["name"], q.get("progress", 0), q["target"]),
                                          lambda w, q=q: self.focus_duration(("quest", q["name"], q["name"]))))

    def focus_duration(self, target):
        kind, ref, label = target or ("none", None, "")

        def go(mins):
            self.g.start_focus(mins, kind, ref, label)
            self.timer_notification(True)
            self.refresh()
            self.open_focus_timer()

        def typed(v):
            try:
                n = int(float(v))
            except ValueError:
                return False
            if not 1 <= n <= 240:
                return False
            go(n)
        self.dialog("[ FOCUS TIMER ]", "How long?\n%s" % (("[b]%s[/b]" % label) if label else "No target - just focus time"),
                    [("25 MIN", lambda v: go(25)), ("45 MIN", lambda v: go(45)), ("60 MIN", lambda v: go(60)),
                     ("START TYPED MINUTES", typed), ("BACK", lambda v: None)], hint="minutes (1-240)", size=(0.92, 0.78))

    def open_focus_timer(self):
        if not self.g.d.get("focus"):
            return
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
        self.focus_label = Label(text="", font_size="34sp", halign="center", color=T["lt"])
        box.add_widget(self.focus_label)
        for text, cb in (("FINISH EARLY (keep the time so far)", self.focus_complete), ("CANCEL (discard)", self.focus_cancel), ("HIDE (keeps running)", self.focus_hide)):
            b = Button(text=text, size_hint_y=None, height=dp(48), background_normal="", background_color=T["btn"], color=T["txt"])
            b.bind(on_release=lambda w, cb=cb: cb())
            box.add_widget(b)
        self.focus_pop = Popup(title="[ FOCUS ]", content=box, size_hint=(0.92, 0.65), auto_dismiss=False, title_color=T["acc"],
                               separator_color=T["acc"], background_color=T["pbg"])
        self.focus_pop.open()
        Clock.schedule_interval(self.focus_tick, 1)
        self.focus_tick(0)

    def focus_tick(self, dt):
        left = self.g.focus_left()
        if left is None:
            return False
        f = self.g.d["focus"]
        left = int(left)
        self.focus_label.text = "%02d:%02d\n%s" % (left // 60, left % 60, f.get("label") or "Focus")
        if left <= 0:
            self.focus_complete()
            return False

    def banner_tick(self, dt):
        """The coloured bars at the top of every screen: the focus countdown and a running emergency quest."""
        g = getattr(self, "g", None)
        if g is None:
            return
        left = g.focus_left()
        if left is None:
            self.focus_text = ""
        elif left <= 0:
            self.focus_text = ""
            self.focus_complete()
        else:
            s = int(left)
            self.focus_text = "FOCUS  %02d:%02d   %s   (tap to open)" % (s // 60, s % 60, g.d["focus"].get("label") or "")
        e = g.d.get("emergency")
        if e and e["expires"] > time.time():
            s = int(e["expires"] - time.time())
            self.emg_text = "EMERGENCY  %02d:%02d   %s" % (s // 60, s % 60, e["name"].replace("EMERGENCY: ", ""))
        else:
            self.emg_text = ""

    def timer_notification(self, on):
        """An ongoing notification that counts down by itself, so you see the timer outside the app too."""
        try:
            if on and self.g.d.get("focus"):
                f = self.g.d["focus"]
                notifier.show_timer("[SYSTEM] Focus: %s" % (f.get("label") or "session"), "Counting down. Tap to open the app.", f["end"])
            else:
                notifier.clear_timer()
        except Exception:
            pass

    # ---------- system assessment ----------
    def assess_prompt(self, kind):
        text = ("SYSTEM ASSESSMENT\nAnswer %d quick questions so the System can set your quests at the right difficulty.\nYour answers stay on your phone." % len(ASSESS)
                if kind == "first" else "A month has passed.\nRe-assess so your quests match how strong you are now?")

        def never(v):
            self.g.d["assess_never"] = True
            self.g.save()
        self.dialog("[ SYSTEM ]", text, [("START", lambda v: self.assess_ask(0, {})), ("LATER", lambda v: None), ("NO THANKS", never)], size=(0.92, 0.5))

    def assess_ask(self, i, answers):
        if i >= len(ASSESS):
            self.assess_review(answers)
            return
        key, question, opts = ASSESS[i]
        buttons = [(label, (lambda v, idx=idx: self.assess_ask(i + 1, dict(answers, **{key: idx})))) for idx, (label, val) in enumerate(opts)]
        buttons.append(("BACK", lambda v: self.assess_ask(i - 1, answers) if i > 0 else None))
        self.dialog("[ ASSESSMENT %d / %d ]" % (i + 1, len(ASSESS)), question, buttons, size=(0.94, min(0.92, 0.3 + 0.085 * len(buttons))))

    def assess_review(self, answers):
        text = "Your starting quests:\n" + "\n".join(self.g.assess_lines(answers))
        self.dialog("[ ASSESSMENT RESULT ]", text, [("APPLY", lambda v: self.assess_apply(answers)), ("REDO", lambda v: self.assess_ask(0, {})), ("CANCEL", lambda v: None)],
                    size=(0.94, 0.82))

    def assess_apply(self, answers):
        lines = self.g.apply_assessment(answers)
        self.refresh()
        self.play("quest")
        self.popup("[ ASSESSMENT ]", "Your quests are calibrated.\n" + "\n".join(lines[:4]))

    def popup_alerts_dialog(self):
        allowed = None
        try:
            import overlay
            allowed = overlay.can_draw()
        except Exception:
            pass
        on = self.g.d.get("popup_alerts", True)
        state = "NOT allowed yet" if allowed is False else "allowed" if allowed else "unknown (needs the newest APK)"
        self.dialog("[ POP-UP ALERTS ]", "System-style windows over other apps,\nso alerts appear without opening the app.\nPermission: %s\nSwitch: %s" % (state, "ON" if on else "OFF"),
                    [("ALLOW IN SETTINGS", lambda v: self._overlay_settings()), ("TEST POP-UP", lambda v: self._test_overlay()),
                     ("TURN %s" % ("OFF" if on else "ON"), lambda v: self._toggle_popups()), ("BACK", lambda v: None)], size=(0.92, 0.72))

    def _overlay_settings(self):
        try:
            import overlay
            overlay.open_settings()
        except Exception as e:
            self.popup("[ POP-UP ALERTS ]", "Could not open Settings: %s\nIt needs the newest APK." % e)

    def _test_overlay(self):
        try:
            import overlay
            if overlay.can_draw() is False:
                self.popup("[ POP-UP ALERTS ]", "Not allowed yet.\nTap ALLOW IN SETTINGS and switch on\n\"Display over other apps\".")
                return
            overlay.show("[SYSTEM] Test", "If you can read this, pop-up alerts work.\nPress the home button and test again to see it over other apps.", (("OK", None),), 20)
        except Exception as e:
            self.popup("[ POP-UP ALERTS ]", "Could not show the pop-up: %s" % e)

    def _toggle_popups(self):
        self.g.d["popup_alerts"] = not self.g.d.get("popup_alerts", True)
        self.g.save()
        self.popup("[ POP-UP ALERTS ]", "Pop-up alerts are now %s." % ("ON" if self.g.d["popup_alerts"] else "OFF"))

    def focus_hide(self):
        Clock.unschedule(self.focus_tick)
        self.focus_pop.dismiss()

    def focus_cancel(self):
        Clock.unschedule(self.focus_tick)
        self.focus_pop.dismiss()
        self.g.cancel_focus()
        self.timer_notification(False)
        self.refresh()

    def focus_complete(self):
        Clock.unschedule(self.focus_tick)
        try:
            self.focus_pop.dismiss()
        except Exception:
            pass
        mins, msgs = self.g.finish_focus()
        self.timer_notification(False)
        self.refresh()
        if mins:
            self.play("chime")
            self.vibrate()
            self.notify("[SYSTEM] Focus complete", "%d minutes counted." % mins)
        self.popup("[ FOCUS ]", "\n".join(msgs))

    # ---------- flexible quests ----------
    def claim_emergency(self):
        msgs = self.g.finish_emergency()
        self.refresh()
        if msgs:
            self.play("quest")
            self.popup("[ EMERGENCY QUEST ]", "\n".join(msgs))

    def page_flex(self, box):
        d = self.g.d
        box.add_widget(self.header("SYSTEM ASSESSMENT"))
        p = d.get("profile")
        box.add_widget(self.mkbtn("Calibrate your quests to you\n%s   (tap to %s)" % (("last done " + p["date"]) if p else "not done yet", "redo" if p else "start"), lambda w: self.assess_ask(0, {})))
        box.add_widget(self.header("REST DAYS"))
        days = ", ".join(DAY_NAMES[i].upper() for i in d["rest_days"]) or "none"
        box.add_widget(self.mkbtn("Rest days: %s\nno quests, no penalties, streak kept   (tap to change)" % days, lambda w: self.rest_days_dialog()))
        box.add_widget(self.mkbtn("TAKE A REST DAY NOW\nonce every 7 days, before you start today's quests", lambda w: self.dialog(
            "[ REST DAY ]", "Skip today's quests?\nYour streak stays safe.", [("YES, REST TODAY", lambda v: self.do_rest_now()), ("BACK", lambda v: None)], size=(0.9, 0.4))))
        box.add_widget(self.header("EMERGENCY QUESTS"))
        box.add_widget(self.mkbtn("Surprise quests: %s\nabout one every other day, with a 1 hour limit   (tap to switch)" % ("ON" if d.get("emg_on", True) else "OFF"),
                                  lambda w: self.toggle_emergency()))
        box.add_widget(self.header("POP-UP ALERTS"))
        box.add_widget(self.mkbtn("System-style pop-ups over other apps\nso alerts appear without opening the app   (tap to set up)", lambda w: self.popup_alerts_dialog()))
        box.add_widget(self.header("WEEKLY QUEST TEMPLATES  (Monday to Sunday)"))
        for t in d["wtemplates"]:
            box.add_widget(self.task_row("%s\n%g %s a week   (+%d EXP)" % (t["name"], t["target"], t["unit"], t["reward"]), lambda: None,
                                         lambda t=t: self.dialog("[ WEEKLY QUEST ]", "Delete [b]%s[/b]?" % t["name"],
                                                                 [("YES, DELETE", lambda v: (self.g.remove_wtemplate(t["name"]), self.refresh())), ("BACK", lambda v: None)], size=(0.9, 0.4))))

    def rest_days_dialog(self):
        def save(v):
            self.g.set_rest_days(parse_days(v))
            self.refresh()
        self.dialog("[ REST DAYS ]", "Which weekdays are rest days?\nExample:  sat, sun      (empty = none)",
                    [("SAVE", save), ("BACK", lambda v: None)], hint="sat, sun", text_in=", ".join(DAY_NAMES[i] for i in self.g.d["rest_days"]), size=(0.9, 0.5))

    def do_rest_now(self):
        msg = self.g.rest_now()
        self.refresh()
        self.popup("[ REST DAY ]", msg)

    def toggle_emergency(self):
        self.g.d["emg_on"] = not self.g.d.get("emg_on", True)
        self.g.save()
        self.refresh()

    def add_weekly_dialog(self):
        def save(v):
            parts = [p.strip() for p in v.split("|")]
            try:
                name, target, unit, reward = parts[0], float(parts[1]), parts[2], int(parts[3])
                if not name or target < 1 or reward < 1:
                    raise ValueError
            except (ValueError, IndexError):
                self.popup("[ WEEKLY QUEST ]", "Type it like:  Gym visits | 4 | times | 100\n(name | amount for the week | unit | reward EXP)")
                return False
            self.ask_category(name, lambda c: (self.g.add_wtemplate(name, target, unit, reward, c), self.refresh()),
                              back=self.add_weekly_dialog, prompt="What kind of quest is this?\n[b]%s[/b]" % name)
        self.dialog("[ WEEKLY QUEST ]", "A quest you have a whole week for.\nFormat:  name | amount | unit | reward EXP",
                    [("NEXT", save), ("BACK", lambda v: None)], hint="Gym visits | 4 | times | 100", size=(0.92, 0.6))

    def add_routine_dialog(self):
        self.dialog("[ ROUTINE ]", "Something you do every day.\nIt logs with one tap.",
                    [("ADD", self.save_routine), ("BACK", lambda v: None)], hint="e.g. Meditate, Brush teeth")

    def add_quit_dialog(self):
        self.dialog("[ QUIT TRACKER ]", "What do you want to quit?\nLogging a bad habit with this name restarts it.",
                    [("ADD", self.save_quit), ("BACK", lambda v: None)], hint="e.g. TikTok")

    def add_todo_dialog(self):
        self.dialog("[ TO-DO ]", "What do you need to do?", [("NEXT", self.todo_next), ("BACK", lambda v: None)], hint="e.g. Run 5 km")

    def add_mastery_dialog(self):
        def save(v):
            parts = [p.strip() for p in v.split("|")]
            try:
                name = parts[0]
                minutes = int(parts[1]) if len(parts) > 1 and parts[1] else 60
                days = int(parts[2]) if len(parts) > 2 and parts[2] else 365
                if not name or minutes < 1 or days < 1:
                    raise ValueError
            except ValueError:
                self.popup("[ MASTERY ]", "Type it like:  Coding | 60 | 365\n(skill | minutes a day | days to master)")
                return False
            self.ask_category(name, lambda c: self.save_mastery(name, minutes, days, c),
                              back=self.add_mastery_dialog, prompt="What kind of skill is this?\n[b]%s[/b]" % name)
        self.dialog("[ MASTERY ]", "What do you want to master?\nFormat:  skill | minutes a day | days to master\nExample:  Coding | 60 | 365",
                    [("NEXT", save), ("BACK", lambda v: None)], hint="Coding | 60 | 365", size=(0.92, 0.6))

    def save_mastery(self, name, minutes, days, cat):
        self.g.add_mastery(name, minutes, days, cat)
        self.refresh()
        self.popup("[ MASTERY ]", "Added: [b]%s[/b]\nPractice %d min a day for about %d days to reach 100%%." % (name, minutes, days))

    def practice_dialog(self, m):
        def save(v):
            try:
                mins = int(round(float(v)))
            except ValueError:
                return False
            if mins < 1:
                return False
            msgs = self.g.practice(m["id"], mins)
            self.refresh()
            self.popup("[ MASTERY ]", "\n".join(msgs) or "Practice added.")
        self.dialog("[ MASTERY ]", "[b]%s[/b]\nHow many minutes did you just practice?\n(goal today: %d min)" % (m["name"], m["minutes"]),
                    [("ADD", save), ("BACK", lambda v: None)], hint="minutes, e.g. 60", size=(0.9, 0.55))

    def go(self, name):
        self.root_widget.ids.sm.current = name

    def save_quit(self, v):
        if not v.strip():
            return False
        self.g.add_quit(v)
        self.refresh()

    def build_log(self):
        box = self.screen("log").ids.log_box
        box.clear_widgets()
        if not self.g.d["log"]:
            box.add_widget(Label(text="No habits logged yet.", size_hint_y=None, height=dp(50), color=T["txt"]))
        for i, e in enumerate(self.g.d["log"][:60]):
            box.add_widget(self.mkbtn(log_line(e), lambda w, i=i: self.log_entry_menu(i)))

    def log_entry_menu(self, i):
        e = self.g.d["log"][i]
        self.dialog("[ LOG ]", log_line(e), [("UNDO  (reverse the EXP)", lambda v: self.undo_entry(i)),
                                              ("RENAME", lambda v: self.rename_entry(i)), ("BACK", lambda v: None)], size=(0.92, 0.6))

    def undo_entry(self, i):
        msg = self.g.undo_log(i)
        self.refresh()
        self.popup("[ LOG ]", msg)

    def rename_entry(self, i):
        e = self.g.d["log"][i]
        if isinstance(e, str):
            self.popup("[ LOG ]", "Entries from older versions can only be removed.")
            return

        def save(v):
            if not v.strip():
                return False
            self.g.rename_log(i, v)
            self.refresh()
        self.dialog("[ LOG ]", "Rename this entry (EXP stays the same).", [("SAVE", save), ("BACK", lambda v: self.log_entry_menu(i))],
                    hint="", text_in=e["text"])

    def add_reward_dialog(self):
        def save(v):
            name, sep, cost = v.rpartition("|")
            if not sep or not name.strip() or not cost.strip().isdigit() or int(cost) <= 0:
                self.popup("[ REWARD ]", "Type it like:  Movie night | 300")
                return False
            self.g.add_reward(name, int(cost))
            self.refresh()
        self.dialog("[ REWARD ]", "Add a real-life reward and its price in gold.\nExample:  1 hour of gaming | 200",
                    [("ADD", save), ("BACK", lambda v: None)], hint="Name | price", size=(0.92, 0.55))

    def confirm_reward(self, r):
        self.dialog("[ REWARD ]", "Spend [b]%d gold[/b] on:\n[b]%s[/b] ?" % (r["cost"], r["name"]),
                    [("YES, CLAIM IT", lambda v: self.claim_reward(r)), ("BACK", lambda v: None)], size=(0.9, 0.4))

    def claim_reward(self, r):
        msg = self.g.redeem_reward(r["id"])
        self.refresh()
        self.popup("[ REWARD ]", msg)

    # ---------- weekly system report ----------
    def wrapped(self, text, height, color=None):
        lab = Label(text=text, markup=True, size_hint_y=None, height=height, color=color or T["txt"], halign="center")
        lab.bind(width=lambda w, v: setattr(w, "text_size", (v - 16, None)))
        return lab

    def open_report(self):
        self.g.mark_report_seen()
        self.build_report()
        self.go("report")

    def build_report(self):
        r = self.g.weekly_report()
        box = self.screen("report").ids.report_box
        box.clear_widgets()
        box.add_widget(self.wrapped("[b]HUNTER GRADE[/b]\n[size=56sp][b]%s[/b][/size]" % r["grade"], dp(120), (1, 0.85, 0.3, 1)))
        box.add_widget(self.wrapped("%s  -  %s" % (r["from"].strftime("%b %d"), r["to"].strftime("%b %d")), dp(26)))
        change = ""
        if r["prev_exp"]:
            change = "   (%+d%% vs last week)" % round((r["exp"] / float(r["prev_exp"]) - 1) * 100)
        box.add_widget(self.header("THIS WEEK"))
        box.add_widget(self.wrapped("EXP gained: %d%s\nHabits logged: %d     Quests done: %d\nPerfect days: %d / 7     Active days: %d / 7\nFocus time: %d min" % (
            r["exp"], change, r["habits"], r["quests"], r["perfect"], r["active"], r["focus"]), dp(112)))
        a = r["attrs"]
        box.add_widget(self.header("ATTRIBUTES"))
        box.add_widget(self.wrapped("Physical +%d     Mental +%d     Spiritual +%d\nStrongest: %s     Needs work: %s" % (
            a["Physical"], a["Mental"], a["Spiritual"], r["strongest"], r["weakest"]), dp(60)))
        if r["best_exp"]:
            box.add_widget(self.header("BEST DAY"))
            box.add_widget(self.wrapped("%s  -  %d EXP" % (r["best_day"].strftime("%A, %b %d"), r["best_exp"]), dp(30)))
        box.add_widget(self.header("COACH"))
        for tip in r["tips"] or ["Keep it up. Nothing to fix this week."]:
            box.add_widget(self.wrapped(tip, dp(54)))
        for m in self.g.d["mastery"]:
            box.add_widget(self.wrapped("Mastery  %s:  %.1f%%  (%s)" % (m["name"], m["percent"], mastery_rank(m["percent"])), dp(30)))

    def open_history(self):
        self.build_history()
        self.go("history")

    def build_history(self):
        import datetime
        box = self.screen("history").ids.hist_box
        box.clear_widgets()
        d, hist, c = self.g.d, self.g.d["history"], self.g.d["counts"]
        light = T["txt"]
        box.add_widget(Label(text="Habits logged: %d     Quests done: %d\nStreak: %d days (best %d)     Deaths: %d     Rewards claimed: %d" % (
            c["habits"], c["quests"], d["streak"], d["best_streak"], c["deaths"], len(d["redeemed"])),
            size_hint_y=None, height=dp(56), color=light))
        today = datetime.date.today()
        days = [today - datetime.timedelta(days=i) for i in range(13, -1, -1)]
        vals = [hist.get(x.isoformat(), {}).get("exp", 0) for x in days]
        top = float(max(vals + [1]))
        box.add_widget(self.header("EXP PER DAY  (last 14 days)"))
        for x, v in zip(days, vals):
            row = BoxLayout(size_hint_y=None, height=dp(24), spacing=dp(6))
            row.add_widget(Label(text=x.strftime("%b %d"), size_hint_x=None, width=dp(64), color=light))
            row.add_widget(Bar(value=v / top))
            row.add_widget(Label(text=str(v), size_hint_x=None, width=dp(48), color=light))
            box.add_widget(row)
        week = {k: 0 for k in CATS}
        for i in range(7):
            for k, v in hist.get((today - datetime.timedelta(days=i)).isoformat(), {}).get("attrs", {}).items():
                if k in week:
                    week[k] += v
        box.add_widget(self.header("ATTRIBUTE GROWTH  (last 7 days)"))
        box.add_widget(Label(text="Physical +%d     Mental +%d     Spiritual +%d" % (week["Physical"], week["Mental"], week["Spiritual"]),
                             size_hint_y=None, height=dp(32), color=light))
        box.add_widget(self.header("CALENDAR  (green = every quest done)"))
        first = today - datetime.timedelta(days=27)
        grid = GridLayout(cols=7, size_hint_y=None, height=dp(40) * 6, spacing=dp(2))
        for n in "MTWTFSS":
            grid.add_widget(Label(text=n, size_hint_y=None, height=dp(24), color=light))
        for _ in range(first.weekday()):
            grid.add_widget(Label(text=""))
        for i in range(28):
            day = first + datetime.timedelta(days=i)
            h = hist.get(day.isoformat())
            bg = (0.1, 0.1, 0.18, 1)
            if h and h.get("perfect"):
                bg = (0.1, 0.55, 0.3, 1)
            elif h and (h.get("habits") or h.get("quests")):
                bg = (0.15, 0.3, 0.65, 1)
            grid.add_widget(Cell(text=str(day.day), bg=bg))
        box.add_widget(grid)

    def export_backup(self):
        text = self.g.export_text()

        def copy(v):
            Clipboard.copy(text)
            self.popup("[ BACKUP ]", "Copied! Paste it into a notes app or send it to yourself.")
            return False

        def share(v):
            try:
                notifier.share_text(text)
            except Exception as e:
                self.popup("[ BACKUP ]", "Could not open the share menu: %s\nUse COPY instead." % e)
            return False
        self.dialog("[ BACKUP ]", "Your whole save as text (%d characters).\nKeep it somewhere safe." % len(text),
                    [("COPY", copy), ("SHARE / SAVE TO...", share), ("CLOSE", lambda v: None)],
                    hint="", text_in=text, readonly=True, multiline=True, height=dp(120), size=(0.95, 0.75))

    def restore_backup(self):
        def go(v):
            if not v.strip():
                return False
            self.dialog("[ RESTORE ]", "This replaces ALL current progress with the backup.\nContinue?",
                        [("YES, RESTORE", lambda _: self.do_restore(v)), ("BACK", lambda _: self.restore_backup())], size=(0.9, 0.45))
        self.dialog("[ RESTORE ]", "Paste your backup text below.", [("RESTORE", go), ("BACK", lambda v: None)],
                    hint="SYSTEMSAVE1:...", multiline=True, height=dp(200), size=(0.95, 0.8))

    def do_restore(self, text):
        try:
            self.g.import_text(text)
        except ValueError as e:
            self.popup("[ RESTORE ]", str(e))
            return
        self.refresh()
        self.popup("[ RESTORE ]", "Backup restored.")

    # ---------- automatic backups ----------
    BACKUP_KEEP = 10  # newest copies kept inside the app

    def backup_dir(self):
        d = os.path.join(self.user_data_dir, "backups")
        os.makedirs(d, exist_ok=True)
        return d

    def backup_files(self):
        """Newest first: [(path, 'YYYYMMDD-HHMM'), ...]"""
        try:
            names = sorted((n for n in os.listdir(self.backup_dir()) if n.startswith("system-") and n.endswith(".txt")), reverse=True)
        except Exception:
            return []
        return [(os.path.join(self.backup_dir(), n), n[7:-4]) for n in names]

    def auto_backup(self):
        """At most one copy per day, and only when something changed. Also one copy a week in the Downloads folder."""
        try:
            files = self.backup_files()
            stamp = time.strftime("%Y%m%d-%H%M")
            text = self.g.export_text()
            newest = files[0] if files else None
            if newest is None or newest[1][:8] != stamp[:8]:
                same = False
                if newest is not None:
                    with open(newest[0]) as f:
                        same = f.read() == text
                if not same:
                    path = os.path.join(self.backup_dir(), "system-%s.txt" % stamp)
                    with open(path + ".tmp", "w") as f:
                        f.write(text)
                    os.replace(path + ".tmp", path)
                    for old, _ in self.backup_files()[self.BACKUP_KEEP:]:
                        os.remove(old)
            week = week_id(__import__("datetime").date.today())
            marker = os.path.join(self.backup_dir(), "downloads_week.txt")
            done = ""
            if os.path.exists(marker):
                with open(marker) as f:
                    done = f.read().strip()
            if done != week and notifier is not None:
                if notifier.save_to_downloads("TheSystem-backup-%s.txt" % week, text):
                    with open(marker, "w") as f:
                        f.write(week)
        except Exception:
            pass

    def auto_backups_dialog(self):
        files = self.backup_files()
        if not files:
            self.popup("[ AUTO-BACKUPS ]", "No automatic backup yet.\nThe first one is made a few seconds after the app opens.")
            return
        def fmt(stamp):
            return "%s-%s-%s  %s:%s" % (stamp[:4], stamp[4:6], stamp[6:8], stamp[9:11], stamp[11:13])
        buttons = [("RESTORE  " + fmt(st), lambda v, p=path: self.confirm_auto_restore(p)) for path, st in files[:4]]
        buttons.append(("BACK", lambda v: None))
        self.dialog("[ AUTO-BACKUPS ]", "A copy is saved once a day inside the app,\nand once a week to your Downloads folder\n(that one survives uninstalling).\nPick a copy to restore:",
                    buttons, size=(0.92, 0.85))

    def confirm_auto_restore(self, path):
        def go(v):
            try:
                with open(path) as f:
                    self.do_restore(f.read())
            except Exception as e:
                self.popup("[ RESTORE ]", "Could not read that backup: %s" % e)
        self.dialog("[ RESTORE ]", "This replaces ALL current progress with that copy.\nContinue?",
                    [("YES, RESTORE", go), ("BACK", lambda v: self.auto_backups_dialog())], size=(0.9, 0.45))

    def toggle_scaling(self):
        self.g.d["scale_quests"] = not self.g.d.get("scale_quests", True)
        self.g.save()
        self.popup("[ ADMIN ]", "Quest growth with your attributes is now %s.\n(Applies to quests issued from the next day.)" %
                   ("ON" if self.g.d["scale_quests"] else "OFF"))

    def open_planner(self):
        self.g.clean_plans()
        self.refresh()
        self.go("planner")

    def add_plan_dialog(self, again=False):
        def save(v):
            if not v.strip():
                return False
            self.g.add_plan(tomorrow_str(), v)
            self.refresh()
            self.add_plan_dialog(again=True)  # stay in add mode so you can plan several things quickly
        intro = "Added! Add another, or press BACK when you are done." if again else "What will you do tomorrow?"
        self.dialog("[ PLANNER ]", intro + "\nStart with a time if you like:\n7:30 Gym    or    6pm Study",
                    [("ADD", save), ("BACK", lambda v: None)], hint="e.g. 7:30 Gym", size=(0.92, 0.6))

    def build_planner(self):
        box = self.screen("planner").ids.planner_box
        box.clear_widgets()
        for label, date in (("TOMORROW", tomorrow_str()), ("TODAY", today_str())):
            box.add_widget(self.header("%s  (%s)" % (label, time.strftime("%b %d", time.strptime(date, "%Y-%m-%d")))))
            items = self.g.plans_for(date)
            carried = self.g.carried_plans() if date == today_str() else []
            if not items and not carried:
                box.add_widget(Label(text="Nothing planned.", size_hint_y=None, height=dp(36), color=(0.5, 0.7, 0.8, 1)))
            for p in carried + items:
                text = ("[X]  " if p["done"] else "[  ]  ") + ("(carried)  " if p in carried else "") + (p["time"] + "   " if p["time"] else "") + p["text"]
                box.add_widget(self.task_row(text, lambda p=p: (self.g.toggle_plan(p["id"]), self.refresh()),
                                             lambda p=p: (self.g.remove_plan(p["id"]), self.refresh()),
                                             extra=("TO-DO", lambda p=p: self.new_todo_flow(p["text"], prefill=p["time"])),
                                             color=(0.05, 0.3, 0.2, 1) if p["done"] else T["btn"]))

    def open_journal(self):
        self.refresh()
        self.go("journal")

    def write_journal(self):
        def save(v):
            if not v.strip():
                return False
            first = self.g.add_journal(v)
            qmsgs = self.g.complete_by_keyword("journal")
            self.refresh()
            if qmsgs:
                self.popup("[ QUEST ]", "Journal quest complete!\n" + "\n".join(qmsgs))
            if first:
                self._after_log = None
                self.process_habit("Finished journal entry")  # also shows up in the LOG tab
            else:
                self.popup("[ JOURNAL ]", "Entry saved.\n(Journal EXP is given once per day.)")
        self.dialog("[ JOURNAL ]", "Write your entry.", [("SAVE", save), ("BACK", lambda v: None)],
                    hint="Today I...", multiline=True, height=dp(220), size=(0.95, 0.85))

    def build_journal(self):
        box = self.screen("journal").ids.journal_box
        box.clear_widgets()
        entries = sorted(self.g.d["journal"], key=lambda e: e["ts"], reverse=True)
        if not entries:
            box.add_widget(Label(text="No entries yet.", size_hint_y=None, height=dp(60), color=T["txt"]))
        for e in entries:
            lines = e["text"].strip().splitlines() or [""]
            label = "%s\n%s" % (time.strftime("%b %d, %Y  %H:%M", time.localtime(e["ts"])), lines[0][:60])
            box.add_widget(self.mkbtn(label, lambda w, e=e: self.read_journal(e)))

    def read_journal(self, e):
        self.dialog("[ JOURNAL ]", time.strftime("%b %d, %Y  %H:%M", time.localtime(e["ts"])),
                    [("CLOSE", lambda v: None), ("DELETE", lambda v: self.delete_journal(e))],
                    hint="", text_in=e["text"], readonly=True, multiline=True, height=dp(240), size=(0.95, 0.85))

    def delete_journal(self, e):
        self.dialog("[ JOURNAL ]", "Delete this entry for good?",
                    [("YES, DELETE", lambda v: (self.g.remove_journal(e["id"]), self.refresh())),
                     ("BACK", lambda v: self.read_journal(e))], size=(0.9, 0.4))

    def save_routine(self, v):
        if not v.strip():
            return False
        self.g.add_routine(v)
        self.refresh()

    def todo_next(self, v):
        if not v.strip():
            return False
        self.new_todo_flow(v.strip(), back=self.add_todo_dialog)

    def tap_routine(self, r):
        self.dialog("[ ROUTINE ]", "Log this routine as done?\n[b]%s[/b]" % r["text"],
                    [("YES, LOG IT", lambda v: self.do_routine(r)), ("BACK", lambda v: None)], size=(0.9, 0.4))

    def do_routine(self, r):
        self._after_log = lambda: self.g.mark_routine(r["id"])
        self.process_habit(r["text"], back=lambda: self.tap_routine(r))

    def tap_todo(self, t):
        self.dialog("[ TO-DO ]", "Mark as done and log it?\n[b]%s[/b]" % t["text"],
                    [("YES, LOG IT", lambda v: self.do_todo(t)), ("BACK", lambda v: None)], size=(0.9, 0.4))

    def do_todo(self, t):
        self._after_log = lambda: self.g.remove_todo(t["id"])
        self.process_habit(t["text"], back=lambda: self.tap_todo(t))

    # ---------- GPS run tracker (keeps going with the screen off) ----------
    def run_files(self):
        return os.path.join(self.user_data_dir, "run_cmd.json"), os.path.join(self.user_data_dir, "run_state.json")

    def check_active_run(self):
        """A run may still be tracked by the background service from before the app was closed."""
        try:
            st = runtrack.read_json(self.run_files()[1]) or {}
            if st.get("active") and time.time() - st.get("ts", 0) < 15:
                self.open_run(resume=st)
        except Exception:
            pass

    def open_run(self, resume=None):
        from engine import RunTracker
        self.tracker = RunTracker()
        self.running = False
        self.run_mode, self.run_id, self.run_meters = None, None, 0.0
        self.gps_fixes, self.gps_acc, self.gps_status = 0, None, ""
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
        self.run_label = Label(text="0.00 km\n00:00\nGo outside with open sky,\nthen press START", font_size="18sp",
                               halign="center", color=T["lt"])
        box.add_widget(self.run_label)
        row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
        self.run_pop = Popup(title="[ RUN TRACKER ]", content=box, size_hint=(0.92, 0.6), auto_dismiss=False,
                             title_color=T["acc"], separator_color=T["acc"],
                             background_color=T["pbg"])
        for text, cb in (("START", self.start_run), ("FINISH", self.finish_run), ("CANCEL", self.cancel_run)):
            b = Button(text=text, background_normal="", background_color=T["btn"], color=T["txt"])
            b.bind(on_release=cb)
            row.add_widget(b)
        box.add_widget(row)
        self.run_pop.open()
        if resume:  # attach to the run the service is still tracking
            self.run_mode, self.run_id, self.running = "service", resume["id"], True
            self.run_t0 = resume.get("started") or time.time()
            Clock.schedule_interval(self.run_tick, 1)

    def start_run(self, *a):
        if self.running:
            return
        try:
            from android.permissions import request_permissions
            request_permissions(["android.permission.ACCESS_FINE_LOCATION", "android.permission.ACCESS_COARSE_LOCATION"],
                                lambda perms, grants: Clock.schedule_once(
                                    lambda dt: self._begin_run() if all(grants) else self.popup(
                                        "[ GPS ]", "Location permission is needed to track your run."), 0))
        except ImportError:  # not on Android
            self._begin_run()

    def _open_settings(self):
        try:
            notifier.open_app_settings()
        except Exception as e:
            self.popup("[ RUN TRACKER ]", "Could not open Settings: %s" % e)

    def _begin_run(self):
        background = None
        try:
            background = notifier.has_permission("android.permission.ACCESS_BACKGROUND_LOCATION")
        except Exception:
            pass
        if runtrack is None:
            self._start_app_gps()
        elif background is False:
            self.dialog("[ RUN TRACKER ]",
                        "To keep tracking with the screen OFF, open Settings > Permissions > Location and choose\n"
                        "\"Allow all the time\", then press START again.\n\nOr track with the screen kept on.",
                        [("OPEN SETTINGS", lambda v: self._open_settings()),
                         ("TRACK WITH SCREEN ON", lambda v: self._start_app_gps()), ("BACK", lambda v: None)], size=(0.92, 0.7))
        else:
            self._start_service_run()

    def _start_service_run(self):
        self.run_mode = "service"
        self.run_id = int(time.time() * 1000)
        runtrack.write_json(self.run_files()[0], {"id": self.run_id, "active": True})
        try:
            from android import AndroidService
            AndroidService("The System", "Watching your quests").start(self.user_data_dir)
        except Exception:
            pass
        self.running, self.run_t0 = True, time.time()
        Clock.schedule_interval(self.run_tick, 1)

    def _start_app_gps(self):
        try:
            from plyer import gps
            gps.configure(on_location=self.on_gps, on_status=self.on_gps_status)
            gps.start(minTime=1000, minDistance=0)
        except Exception as e:
            self.popup("[ GPS ]", "GPS is not available here.\n%s" % e)
            return
        self.run_mode, self.running, self.run_t0 = "app", True, time.time()
        self.keep_awake(True)
        Clock.schedule_interval(self.run_tick, 1)

    def on_gps(self, **kw):  # called from the GPS thread: only update numbers here
        lat, lon = kw.get("lat"), kw.get("lon")
        if lat is not None and lon is not None:
            self.gps_fixes += 1
            self.gps_acc = kw.get("accuracy")
            self.tracker.update(float(lat), float(lon), kw.get("accuracy"))

    def on_gps_status(self, *args, **kw):
        if len(args) >= 2:
            self.gps_status = "%s: %s" % (args[0], args[1])

    def run_tick(self, dt):
        if not self.running:
            return False
        now = time.time()
        if self.run_mode == "service":
            st = runtrack.read_json(self.run_files()[1]) or {}
            mine = st.get("id") == self.run_id
            if not mine or now - st.get("ts", 0) > 10:
                if now - self.run_t0 > 10:  # the service does not answer: track inside the app instead
                    runtrack.write_json(self.run_files()[0], {"id": self.run_id, "active": False})
                    self.running = False
                    self.popup("[ RUN TRACKER ]", "Background tracking is not available right now.\nTracking inside the app instead:\nkeep the screen on.")
                    self._start_app_gps()
                    return False
                self.run_label.text = "0.00 km\nStarting the background tracker..."
                return
            self.run_meters = st.get("meters", 0.0)
            fixes, acc, note = st.get("fixes", 0), st.get("accuracy"), st.get("status", "")
            where = "background"
        else:
            self.run_meters = self.tracker.meters
            fixes, acc = self.gps_fixes, self.gps_acc
            note = ("Tracking" if self.tracker.last else "Signal too weak - move to open sky") if fixes else "Waiting for GPS (can take 1 minute)"
            where = "keep the screen on"
        s = int(now - self.run_t0)
        self.run_label.text = "%.2f km\n%02d:%02d\n%s\nFixes: %d   Accuracy: %s\n(%s)" % (
            self.run_meters / 1000.0, s // 60, s % 60, note, fixes, "-" if acc is None else "%d m" % acc, where)

    def stop_gps(self):
        if self.running and self.run_mode == "app":
            try:
                from plyer import gps
                gps.stop()
            except Exception:
                pass
        self.running = False
        Clock.unschedule(self.run_tick)
        self.keep_awake(False)

    def finish_run(self, *a):
        if self.running and self.run_mode == "service":
            runtrack.write_json(self.run_files()[0], {"id": self.run_id, "active": False})
            self._tries = 0
            Clock.schedule_interval(self._await_final, 0.8)  # wait for the service's last reading
            return
        km = self.tracker.meters / 1000.0
        self.stop_gps()
        self._save_run(km)

    def _await_final(self, dt):
        st = runtrack.read_json(self.run_files()[1]) or {}
        mine = st.get("id") == self.run_id
        self._tries += 1
        if (mine and not st.get("active", True)) or self._tries >= 6:
            meters = st.get("meters", self.run_meters) if mine else self.run_meters
            self.running = False
            Clock.unschedule(self.run_tick)
            self._save_run(meters / 1000.0)
            return False

    def _save_run(self, km):
        self.run_pop.dismiss()
        if km < 0.01:
            self.popup("[ RUN ]", "No distance was recorded.")
            return
        i, msgs = self.g.add_run_km(km)
        self.refresh()
        if i is None:
            self.popup("[ RUN ]", "Tracked %.2f km, but there is no open quest measured in km." % km)
        else:
            self.popup("[ RUN ]", "Added %.2f km to %s\n%s" % (km, self.g.d["quests"][i]["name"], "\n".join(msgs)))

    def cancel_run(self, *a):
        if self.running and self.run_mode == "service":
            runtrack.write_json(self.run_files()[0], {"id": self.run_id, "active": False})
        self.stop_gps()
        self.run_pop.dismiss()

    def keep_awake(self, on):
        try:
            from android.runnable import run_on_ui_thread
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            flag = autoclass("android.view.WindowManager$LayoutParams").FLAG_KEEP_SCREEN_ON

            @run_on_ui_thread
            def go():
                w = activity.getWindow()
                w.addFlags(flag) if on else w.clearFlags(flag)
            go()
        except Exception:
            pass

    # ---------- camera rep counter ----------
    def open_camera(self):
        self.dialog("[ CAMERA REP COUNTER ]",
                    "Prop your phone up so your whole body is in view\n(side-on works best), then pick an exercise.",
                    [("PUSH-UPS", lambda v: self.start_camera("pushup")), ("SIT-UPS", lambda v: self.start_camera("situp")),
                     ("SQUATS", lambda v: self.start_camera("squat")), ("BACK", lambda v: None)], size=(0.92, 0.7))

    def start_camera(self, kind):
        try:
            import camera_pose
        except ImportError:
            self.popup("[ CAMERA ]", "The camera files are not in this app yet.\nUpload the newest files to GitHub, run Build APK with the\n\"camera\" box ticked, and install that APK.")
            return
        if reps is None or not camera_pose.available():
            self.popup("[ CAMERA ]", "This APK has no camera library yet.\nRun Build APK with the \"camera\" box ticked and install it.\n(ADMIN > CAMERA CHECK shows what is missing.)")
            return
        try:
            from android.permissions import request_permissions
            request_permissions(["android.permission.CAMERA"], lambda perms, grants: Clock.schedule_once(
                lambda dt: self._go_camera(kind) if all(grants) else self.popup("[ CAMERA ]", "Camera permission is needed to count reps."), 0))
        except ImportError:
            self._go_camera(kind)

    def _go_camera(self, kind, front=True):
        import camera_pose
        self.reps_kind, self.reps = kind, reps.RepCounter(kind)
        self._fb_last = self.reps.last_rep
        self.cam = camera_pose.PoseCamera(self.on_landmarks, front=front)
        try:
            self.cam.start()
        except Exception as e:
            self.cam.stop()
            self.popup("[ CAMERA ]", "Could not start the camera:\n%s" % e)
            return
        self.keep_awake(True)
        box = BoxLayout(orientation="vertical", spacing=dp(6), padding=dp(8))
        self.cam_view = CamView()
        box.add_widget(self.cam_view)
        self.cam_label = Label(text="Starting...", markup=True, font_size="15sp", halign="center", color=T["lt"],
                               size_hint_y=None, height=dp(96))
        self.cam_label.bind(width=lambda w, v: setattr(w, "text_size", (v, None)))
        box.add_widget(self.cam_label)
        self.cam_pop = Popup(title="[ %s ]" % reps.NAMES[kind].upper(), content=box, size_hint=(0.96, 0.95), auto_dismiss=False,
                             title_color=T["acc"], separator_color=T["acc"], background_color=T["pbg"])
        for names in ((("-1", lambda w: self.reps.adjust(-1)), ("+1", lambda w: self.reps.adjust(1)),
                       ("FLIP CAMERA", lambda w: self.flip_camera())),
                      (("FINISH", lambda w: self.finish_camera()), ("CANCEL", lambda w: self.stop_camera(True)))):
            row = BoxLayout(size_hint_y=None, height=dp(48), spacing=dp(6))
            for text, cb in names:
                b = Button(text=text, background_normal="", background_color=T["btn"], color=T["txt"])
                b.bind(on_release=cb)
                row.add_widget(b)
            box.add_widget(row)
        self.cam_pop.open()
        Clock.schedule_interval(self.cam_tick, 0.1)

    def on_landmarks(self, lm):  # called from the camera thread
        r = self.reps
        r.update(lm, time.time())
        if r.last_rep != getattr(self, "_fb_last", r.last_rep):  # a real rep was just counted (the +1 button does not count)
            self._fb_last = r.last_rep
            n = r.count
            Clock.schedule_once(lambda dt: self.rep_feedback(n), 0)

    def rep_feedback(self, n):
        """A short buzz and a ding for every rep, and a chime on every 10th."""
        self.vibrate(60 if n % 10 else 250)
        self.play("chime" if n % 10 == 0 else "ding")

    def cam_tick(self, dt):
        if getattr(self, "cam", None) is None:
            return False
        r, c = self.reps, self.cam
        try:
            self.cam_view.update(c)
            body = self.cam_view.check(c)[0]
        except Exception as e:
            body = "Preview error: %s" % escape_markup(str(e)[:60])
        ang = "-" if r.angle is None else "%d deg" % r.angle
        self.cam_label.text = "[b][size=22sp]%s: %d[/size][/b]\n%s\n%s\nAngle: %s   Frames: %d   Seen: %d%s" % (
            reps.NAMES[self.reps_kind], r.count, escape_markup(r.status), body, ang, c.frames, c.poses,
            ("\n" + escape_markup(c.error[:60])) if c.error else "")

    def flip_camera(self):
        kind, front = self.reps_kind, not self.cam.front
        count = self.reps.count
        self.stop_camera(False)
        self._go_camera(kind, front)
        self.reps.count = count

    def stop_camera(self, close):
        Clock.unschedule(self.cam_tick)
        if getattr(self, "cam", None) is not None:
            self.cam.stop()
            self.cam = None
        self.keep_awake(False)
        if close:
            self.cam_pop.dismiss()

    def finish_camera(self):
        n, kind = self.reps.count, self.reps_kind
        self.stop_camera(True)
        if n == 0:
            self.popup("[ CAMERA ]", "No reps were counted.")
            return
        i, msgs = self.g.add_reps_by_name(reps.QUEST_WORD[kind], n)
        self.refresh()
        if i is None:
            self.popup("[ CAMERA ]", "Counted %d %s, but there is no open quest for them." % (n, reps.NAMES[kind].lower()))
        else:
            self.popup("[ CAMERA ]", "Added %d %s to %s\n%s" % (n, reps.NAMES[kind].lower(), self.g.d["quests"][i]["name"], "\n".join(msgs)))

    # ---------- admin ----------
    def open_admin(self):
        if self.admin_unlocked:
            self.load_admin()
            return
        box = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
        pin = TextInput(hint_text="Admin PIN", password=True, multiline=False, size_hint_y=None, height=dp(44),
                        background_color=T["pbg"], foreground_color=T["lt"],
                        cursor_color=(0.3, 0.9, 1, 1))
        ok = Button(text="UNLOCK", size_hint_y=None, height=dp(44), background_normal="",
                    background_color=T["btn"], color=T["txt"])
        box.add_widget(pin)
        box.add_widget(ok)
        pop = Popup(title="[ ADMIN ACCESS ]", content=box, size_hint=(0.85, 0.35),
                    title_color=T["acc"], separator_color=T["acc"],
                    background_color=T["pbg"])

        def check(*a):
            if pin.text == self.g.d["pin"]:
                self.admin_unlocked = True
                pop.dismiss()
                self.load_admin()
            else:
                pin.text = ""
                pin.hint_text = "Wrong PIN"
        ok.bind(on_release=check)
        pin.bind(on_text_validate=check)
        pop.open()

    def load_admin(self):
        ids = self.screen("admin").ids
        ids.habits_in.text = habits_to_text(self.g.d["habits"])
        ids.quests_in.text = quests_to_text(self.g.d["templates"])
        ids.name_in.text = self.g.d["name"]
        self.root_widget.ids.sm.current = "admin"

    def lock_admin(self):
        self.admin_unlocked = False
        self.root_widget.ids.sm.current = "status"

    def admin_exp(self, txt, sign):
        if not txt.strip().isdigit():
            return
        n = int(txt)
        msgs = self.g.add_exp(n) if sign > 0 else (self.g.lose_exp(n) or [])
        self.g.save()
        self.refresh()
        if msgs:
            self.popup("[ SYSTEM ]", "\n".join(msgs))

    def admin_level(self, txt):
        if txt.strip().isdigit():
            self.g.set_level(int(txt))
            self.g.check_titles()
            self.g.save()
            self.refresh()

    def admin_add_quest(self, name, target, unit, reward, penalty, punish, category=""):
        name = name.strip()
        if not name:
            self.popup("[ ADMIN ]", "Enter a quest name first.")
            return
        try:
            t, r, p = float(target or 1), int(reward or 30), int(penalty or 20)
        except ValueError:
            self.popup("[ ADMIN ]", "Target, reward and penalty must be numbers.")
            return
        self.g.add_template(name, t, unit.strip(), r, p, punish.strip() or "Penalty Zone: 30 push-ups", category)
        ids = self.screen("admin").ids
        for k in ("q_name", "q_target", "q_unit", "q_reward", "q_penalty", "q_punish", "q_cat"):
            ids[k].text = ""
        ids.quests_in.text = quests_to_text(self.g.d["templates"])
        self.refresh()
        self.popup("[ ADMIN ]", "Quest added: %s\nIt appears in today's quests now and in every new day." % name)

    def admin_gold(self, txt):
        if txt.strip().isdigit():
            self.g.d["gold"] += int(txt)
            self.g.save()
            self.refresh()

    def admin_heal(self):
        self.g.heal(10 ** 6)
        self.g.save()
        self.refresh()

    def admin_save(self, habits, quests):
        h, q = text_to_habits(habits), text_to_quests(quests)
        if h:
            self.g.d["habits"] = h
        if q:
            self.g.d["templates"] = q
        self.g.save()
        self.popup("[ ADMIN ]", "Rules and quest templates saved.\nNew quests apply next cycle (or re-issue now).")

    def admin_reissue(self):
        import time
        self.g.new_cycle(time.time())
        self.g.save()
        self.refresh()

    def admin_profile(self, name, pin):
        if name.strip():
            self.g.d["name"] = name.strip()
        if pin.strip():
            self.g.d["pin"] = pin.strip()
        self.g.save()
        self.refresh()
        self.popup("[ ADMIN ]", "Profile saved.")

    def admin_reset(self):
        pin, name = self.g.d["pin"], self.g.d["name"]
        self.g.d = self.g.default()
        self.g.d["pin"], self.g.d["name"] = pin, name
        self.g.new_cycle(self.g.d["cycle_start"])
        self.g.save()
        self.refresh()
        self.popup("[ ADMIN ]", "System reset. Level 1, Rank E.")


def run():
    SoloSystemApp().run()


if __name__ == "__main__":
    run()
