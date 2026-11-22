"""Background watcher (Android foreground service). While the app is closed it keeps the
24-hour quest cycle running and sends [SYSTEM] notifications."""
import datetime
import os
import threading
import time

from engine import Game, hours_text, week_id

POLL = 15  # seconds between checks


def app_is_open(folder, now):
    try:
        with open(os.path.join(folder, "alive.txt")) as f:
            return now - float(f.read()) < 120
    except Exception:
        return False


def screen_unlocked():
    """True/False, or None if the phone state cannot be read."""
    try:
        from jnius import autoclass, cast
        ctx = autoclass("org.kivy.android.PythonService").mService.getApplicationContext()
        power = cast("android.os.PowerManager", ctx.getSystemService("power"))
        keyguard = cast("android.app.KeyguardManager", ctx.getSystemService("keyguard"))
        return bool(power.isInteractive()) and not bool(keyguard.isKeyguardLocked())
    except Exception:
        return None


def pending_lines(g, now):
    lines = []
    if g.d.get("unseen_arrival"):
        lines.append("A new Daily Quest has arrived.")
    left, todo = g.remaining(), g.unfinished_text()
    if todo and left < 3 * 3600:
        lines.append("%s left. Unfinished: %s" % (hours_text(left), todo))
    e = g.d.get("emergency")
    if e:
        lines.append("EMERGENCY QUEST: %s" % e["name"].replace("EMERGENCY: ", ""))
    late = [t["text"] for t in g.d["todos"] if t.get("due") and t["due"] <= now]
    if late:
        lines.append("Overdue: " + ", ".join(late))
    return lines


def step(g, folder, state, notify, now, unlocked, alert=None):
    alert = alert or (lambda title, text, buttons=None: notify(title, text))  # alert = notification + pop-up window
    if app_is_open(folder, now):
        state["was_unlocked"] = unlocked if unlocked is not None else True
        return
    g.reload()
    for m in g.tick():
        title = ("[SYSTEM] Level Up" if "LEVEL UP" in m else
                 "[SYSTEM] Streak Bonus" if m.startswith("STREAK") else "[SYSTEM] Quest Failed")
        notify(title, m)
    if g.arrived:
        g.arrived = False
        g.d["unseen_arrival"] = True
        g.save()
        alert("[SYSTEM] Quest Arrived", "Daily Quest: %s.\nComplete it within 24 hours or face the Penalty Zone."
              % g.quest_names())
    left = g.warning_due(now)
    if left is not None:
        alert("[SYSTEM] Warning: %s left" % hours_text(left), "Unfinished: %s" % g.unfinished_text())
    for t in g.due_todos(now):
        notify("[SYSTEM] Reminder", t["text"])
    for m in g.emergency_tick(now):
        if m.startswith("EMERGENCY QUEST:"):
            def done():  # the "I DID IT" button of the pop-up window
                g.reload()
                msgs = g.finish_emergency()
                if msgs:
                    notify("[SYSTEM] Emergency cleared", msgs[0])
            alert("[SYSTEM] EMERGENCY QUEST", m, (("I DID IT", done), ("LATER", None)))
        else:
            notify("[SYSTEM] Emergency Failed", m)
    f = g.d.get("focus")
    if f and now >= f["end"] and state.get("focus_sent") != f["start"]:
        state["focus_sent"] = f["start"]
        try:
            import notifier
            notifier.clear_timer()  # the ongoing countdown notification
        except Exception:
            pass
        alert("[SYSTEM] Focus complete", "%d minutes done. Open the app to claim your time." % f["minutes"])
    today = datetime.date.today()
    if g.report_due(today) and time.localtime(now).tm_hour >= 18 and state.get("report_sent") != week_id(today):
        state["report_sent"] = week_id(today)
        notify("[SYSTEM] Weekly report", "Your Weekly System Report is ready. Open the app to read it.")
    if unlocked and state.get("was_unlocked") is False:  # the phone was just unlocked
        lines = pending_lines(g, now)
        if lines:
            notify("[SYSTEM] Waiting for you", "\n".join(lines))
    if unlocked is not None:
        state["was_unlocked"] = unlocked
    text = g.widget_text()  # home screen widget (does nothing when the build has no widget)
    if text != state.get("widget"):
        state["widget"] = text
        try:
            import notifier
            notifier.push_widget(text)
        except Exception:
            pass


def main():
    folder = os.environ.get("PYTHON_SERVICE_ARGUMENT", "")
    def notify(title, text):
        try:
            import notifier
            notifier.send(title, text)
        except Exception:
            try:
                from plyer import notification
                notification.notify(title=title, message=text, app_name="The System", timeout=10)
            except Exception:
                pass
    g = Game(os.path.join(folder, "system.json"), write=False)
    lock = threading.Lock()

    def alert(title, text, buttons=None):
        """A notification, plus a system-style window over other apps when that is allowed."""
        notify(title, text)
        try:
            if g.d.get("popup_alerts", True):
                import overlay
                if overlay.can_draw():
                    wrapped = []
                    for label, cb in (buttons or (("OK", None),)):
                        def run(cb=cb):
                            with lock:  # the button runs on the phone's UI thread
                                cb()
                        wrapped.append((label, run if cb else None))
                    overlay.show(title, text, tuple(wrapped))
        except Exception:
            pass
    state = {}
    runs = None
    try:  # GPS run tracking lives here so it keeps going with the screen off
        import runtrack
        runs = runtrack.RunService(folder, runtrack.AndroidGps())
    except Exception:
        pass
    last_step = 0.0
    while True:
        now = time.time()
        if runs is not None:
            try:
                runs.tick(now)
            except Exception:
                pass
        if now - last_step >= POLL:
            last_step = now
            try:
                with lock:
                    step(g, folder, state, notify, now, screen_unlocked(), alert)
            except Exception:
                pass
        time.sleep(1)


if __name__ == "__main__":
    main()
