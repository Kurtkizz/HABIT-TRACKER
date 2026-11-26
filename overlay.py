"""System-style pop-up windows drawn over other apps (Android 'Display over other apps').
Used by the background service for alerts that should appear without opening the app.
Everything is done through pyjnius; nothing here runs unless the permission was granted."""

_live = []  # keeps the Python listeners alive while their windows are on screen


def _ctx():
    import notifier
    return notifier._context()


def argb(a, r, g, b):
    """Java ints are signed, so colours like 0xFF40D9FF must be converted."""
    v = (a << 24) | (r << 16) | (g << 8) | b
    return v - (1 << 32) if v & 0x80000000 else v


def can_draw():
    """True / False, or None when it cannot be read (not on Android)."""
    try:
        from jnius import autoclass
        return bool(autoclass("android.provider.Settings").canDrawOverlays(_ctx()))
    except Exception:
        return None


def open_settings():
    from jnius import autoclass
    ctx = _ctx()
    intent = autoclass("android.content.Intent")
    settings = autoclass("android.provider.Settings")
    uri = autoclass("android.net.Uri").parse("package:" + ctx.getPackageName())
    i = intent(settings.ACTION_MANAGE_OVERLAY_PERMISSION, uri)
    i.addFlags(intent.FLAG_ACTIVITY_NEW_TASK)
    ctx.startActivity(i)


def show(title, text, buttons=(("OK", None),), seconds=120):
    """Shows a window over everything. buttons = (("LABEL", callback or None), ...). Every button also closes the window."""
    from jnius import autoclass, cast, PythonJavaClass, java_method
    ctx = _ctx()

    class Run(PythonJavaClass):
        __javainterfaces__ = ["java/lang/Runnable"]
        __javacontext__ = "app"

        def __init__(self, fn):
            super().__init__()
            self.fn = fn

        @java_method("()V")
        def run(self):
            self.fn()

    class Click(PythonJavaClass):
        __javainterfaces__ = ["android/view/View$OnClickListener"]
        __javacontext__ = "app"

        def __init__(self, fn):
            super().__init__()
            self.fn = fn

        @java_method("(Landroid/view/View;)V")
        def onClick(self, view):
            self.fn()

    handler = autoclass("android.os.Handler")(autoclass("android.os.Looper").getMainLooper())

    def build():  # runs on the main (UI) thread: Android views cannot be made anywhere else
        String = autoclass("java.lang.String")
        density = ctx.getResources().getDisplayMetrics().density
        width = ctx.getResources().getDisplayMetrics().widthPixels
        px = lambda dp: int(dp * density)
        Linear = autoclass("android.widget.LinearLayout")
        layout = Linear(ctx)
        layout.setOrientation(1)
        layout.setPadding(px(16), px(14), px(16), px(14))
        bg = autoclass("android.graphics.drawable.GradientDrawable")()
        bg.setColor(argb(245, 5, 10, 30))
        bg.setStroke(px(2), argb(255, 64, 217, 255))
        bg.setCornerRadius(float(px(10)))
        layout.setBackground(bg)
        head = autoclass("android.widget.TextView")(ctx)
        head.setText(String(title))
        head.setTextColor(argb(255, 255, 215, 90))
        head.setTextSize(16.0)
        layout.addView(head)
        body = autoclass("android.widget.TextView")(ctx)
        body.setText(String(text))
        body.setTextColor(argb(255, 154, 240, 255))
        body.setTextSize(14.0)
        body.setPadding(0, px(8), 0, px(12))
        layout.addView(body)
        row = Linear(ctx)
        row.setOrientation(0)
        window = cast("android.view.WindowManager", ctx.getSystemService("window"))
        done = []

        def close():
            if not done:
                done.append(1)
                try:
                    window.removeView(layout)
                except Exception:
                    pass

        for label, cb in buttons:
            def pressed(cb=cb):
                try:
                    if cb:
                        cb()
                finally:
                    close()
            btn = autoclass("android.widget.Button")(ctx)
            btn.setText(String(label))
            listener = Click(pressed)
            _live.append(listener)
            btn.setOnClickListener(listener)
            row.addView(btn, autoclass("android.widget.LinearLayout$LayoutParams")(0, -2, 1.0))
        layout.addView(row)
        lp_cls = autoclass("android.view.WindowManager$LayoutParams")
        sdk = autoclass("android.os.Build$VERSION").SDK_INT
        params = lp_cls(int(width * 0.92), -2, lp_cls.TYPE_APPLICATION_OVERLAY if sdk >= 26 else 2002,
                        lp_cls.FLAG_NOT_FOCUSABLE | lp_cls.FLAG_LAYOUT_IN_SCREEN, -3)
        params.gravity = 49  # top, centred
        params.y = px(70)
        window.addView(layout, params)
        closer = Run(close)
        _live.append(closer)
        handler.postDelayed(closer, int(seconds * 1000))

    runner = Run(build)
    _live.append(runner)
    handler.post(runner)
    del _live[:-40]
