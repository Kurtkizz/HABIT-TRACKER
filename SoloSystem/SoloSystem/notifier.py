"""Android notifications through pyjnius. Works from the app and from the background service
(plyer needs an Activity, which the service does not have)."""
import time

CHANNEL_ID = "system_alerts"


def _context():
    from jnius import autoclass
    try:
        svc = autoclass("org.kivy.android.PythonService").mService
        if svc is not None:
            return svc
    except Exception:
        pass
    return autoclass("org.kivy.android.PythonActivity").mActivity


def _manager(ctx):
    from jnius import cast
    return cast("android.app.NotificationManager", ctx.getSystemService("notification"))


def enabled():
    """True / False, or None when it cannot be read."""
    try:
        return bool(_manager(_context()).areNotificationsEnabled())
    except Exception:
        return None


def send(title, text):
    from jnius import autoclass
    ctx = _context()
    nm = _manager(ctx)
    sdk = autoclass("android.os.Build$VERSION").SDK_INT
    String = autoclass("java.lang.String")
    Builder = autoclass("android.app.Notification$Builder")
    if sdk >= 26:
        importance = autoclass("android.app.NotificationManager").IMPORTANCE_HIGH
        channel = autoclass("android.app.NotificationChannel")(CHANNEL_ID, String("System alerts"), importance)
        nm.createNotificationChannel(channel)
        b = Builder(ctx, CHANNEL_ID)
    else:
        b = Builder(ctx)
    b.setSmallIcon(autoclass("android.R$drawable").ic_dialog_info)
    b.setContentTitle(String(title))
    b.setContentText(String(text))
    style = autoclass("android.app.Notification$BigTextStyle")()
    style.bigText(String(text))
    b.setStyle(style)
    intent = ctx.getPackageManager().getLaunchIntentForPackage(ctx.getPackageName())
    if intent is not None:  # tapping the notification opens the app
        pi = autoclass("android.app.PendingIntent")
        flags = pi.FLAG_UPDATE_CURRENT | (pi.FLAG_IMMUTABLE if sdk >= 23 else 0)
        b.setContentIntent(pi.getActivity(ctx, 0, intent, flags))
    b.setAutoCancel(True)
    b.setPriority(1)
    nm.notify(int(time.time() * 1000) % 2000000000, b.build())


def vibrate(ms=400):
    from jnius import autoclass, cast
    ctx = _context()
    vib = cast("android.os.Vibrator", ctx.getSystemService("vibrator"))
    if autoclass("android.os.Build$VERSION").SDK_INT >= 26:
        vib.vibrate(autoclass("android.os.VibrationEffect").createOneShot(ms, -1))
    else:
        vib.vibrate(ms)


def share_text(text):
    from jnius import autoclass
    ctx = _context()
    intent = autoclass("android.content.Intent")
    i = intent(intent.ACTION_SEND)
    i.setType("text/plain")
    i.putExtra(intent.EXTRA_TEXT, text)
    chooser = intent.createChooser(i, autoclass("java.lang.String")("Save your backup to..."))
    chooser.addFlags(intent.FLAG_ACTIVITY_NEW_TASK)
    ctx.startActivity(chooser)


def has_permission(name):
    """True / False (None when it cannot be read)."""
    try:
        return _context().checkSelfPermission(name) == 0
    except Exception:
        return None


def open_app_settings():
    from jnius import autoclass
    ctx = _context()
    intent = autoclass("android.content.Intent")
    uri = autoclass("android.net.Uri").parse("package:" + ctx.getPackageName())
    i = intent(autoclass("android.provider.Settings").ACTION_APPLICATION_DETAILS_SETTINGS, uri)
    i.addFlags(intent.FLAG_ACTIVITY_NEW_TASK)
    ctx.startActivity(i)


def push_widget(text):
    """Updates the home screen widget (only exists in builds made with the widget option)."""
    from jnius import autoclass
    ctx = _context()
    autoclass("org.hunter.solosystem.StatusWidget").push(ctx, autoclass("java.lang.String")(text))


TIMER_ID = 7001


def show_timer(title, text, end_ts):
    """An ongoing notification that counts down to end_ts by itself (the system updates it, even if the app is closed)."""
    from jnius import autoclass
    ctx = _context()
    nm = _manager(ctx)
    sdk = autoclass("android.os.Build$VERSION").SDK_INT
    String = autoclass("java.lang.String")
    Builder = autoclass("android.app.Notification$Builder")
    if sdk >= 26:
        low = autoclass("android.app.NotificationManager").IMPORTANCE_LOW
        nm.createNotificationChannel(autoclass("android.app.NotificationChannel")("focus_timer", String("Focus timer"), low))
        b = Builder(ctx, "focus_timer")
    else:
        b = Builder(ctx)
    b.setSmallIcon(autoclass("android.R$drawable").ic_dialog_info)
    b.setContentTitle(String(title))
    b.setContentText(String(text))
    b.setOngoing(True)
    b.setOnlyAlertOnce(True)
    b.setShowWhen(True)
    b.setWhen(int(end_ts * 1000))
    if sdk >= 24:
        b.setUsesChronometer(True)
        b.setChronometerCountDown(True)
    intent = ctx.getPackageManager().getLaunchIntentForPackage(ctx.getPackageName())
    if intent is not None:
        pi = autoclass("android.app.PendingIntent")
        b.setContentIntent(pi.getActivity(ctx, 0, intent, pi.FLAG_UPDATE_CURRENT | (pi.FLAG_IMMUTABLE if sdk >= 23 else 0)))
    nm.notify(TIMER_ID, b.build())


def clear_timer():
    _manager(_context()).cancel(TIMER_ID)


def open_settings():
    from jnius import autoclass
    ctx = _context()
    intent_cls = autoclass("android.content.Intent")
    settings = autoclass("android.provider.Settings")
    i = intent_cls(settings.ACTION_APP_NOTIFICATION_SETTINGS)
    i.putExtra(settings.EXTRA_APP_PACKAGE, ctx.getPackageName())
    i.addFlags(intent_cls.FLAG_ACTIVITY_NEW_TASK)
    ctx.startActivity(i)


def save_to_downloads(filename, text):
    """Writes a text file into the phone's public Downloads folder (Android 10+), so it survives uninstalling the app.
    Returns True when it was saved."""
    from jnius import autoclass
    ctx = _context()
    if autoclass("android.os.Build$VERSION").SDK_INT < 29:
        return False
    String = autoclass("java.lang.String")
    values = autoclass("android.content.ContentValues")()
    values.put("_display_name", String(filename))
    values.put("mime_type", String("text/plain"))
    values.put("relative_path", String("Download"))
    resolver = ctx.getContentResolver()
    uri = resolver.insert(autoclass("android.provider.MediaStore$Downloads").EXTERNAL_CONTENT_URI, values)
    if uri is None:
        return False
    out = resolver.openOutputStream(uri)
    try:
        out.write(String(text).getBytes("UTF-8"))
    finally:
        out.close()
    return True
