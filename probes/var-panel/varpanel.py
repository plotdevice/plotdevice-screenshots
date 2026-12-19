"""Check that var() opens the variables panel and that dragging its slider re-renders the canvas.

Runs on a background thread inside the app (PD_VARPANEL_MODE=app, opening PD_VARPANEL_SCRIPT as a
document) or the command line tool's viewer (PD_VARPANEL_MODE=viewer), drags the first NUMBER
variable's slider with real mouse events, and writes report-<mode>.json and screen grabs to
PD_VARPANEL_DIR. PD_VARPANEL_ROUNDS sets how many times the app opens, runs & closes the script;
PD_VARPANEL_NODRAG skips the posted mouse events (for running on a machine someone is using).
"""
import os, sys, json, time, hashlib, threading, traceback, subprocess

T0 = time.time()
OUT = os.environ.get('PD_VARPANEL_DIR')
MODE = os.environ.get('PD_VARPANEL_MODE', 'app')
SCRIPT = os.environ.get('PD_VARPANEL_SCRIPT')
ROUNDS = int(os.environ.get('PD_VARPANEL_ROUNDS', 3)) if MODE == 'app' else 1
NODRAG = bool(os.environ.get('PD_VARPANEL_NODRAG'))
DRAGS = [0.85, 0.15, 0.6] # where along the track each drag ends
report = dict(mode=MODE, script=SCRIPT, rounds=[])
runs = [] # one entry per run of the script's global scope

def log(*args):
    print('[varpanel %6.1fs]' % (time.time() - T0), *args, flush=True)

def on_main(fn, *args, timeout=30):
    """Run fn on the main thread and return its result"""
    from PyObjCTools import AppHelper
    done, box = threading.Event(), {}
    def call():
        try:
            box['val'] = fn(*args)
        except Exception as e:
            box['err'] = e
            traceback.print_exc()
        finally:
            done.set()
    AppHelper.callAfter(call)
    if not done.wait(timeout):
        raise RuntimeError('main thread did not respond in %is (calling %r)' % (timeout, fn))
    if 'err' in box:
        raise box['err']
    return box.get('val')

def wait_for(test, secs, step=0.25):
    """Poll test() until it returns something truthy, returning it and the seconds it took"""
    start = time.time()
    while True:
        val = test()
        if val or time.time() - start > secs:
            return val, round(time.time() - start, 2)
        time.sleep(step)

#
# looking at the window, the panel & the canvas
#

def to_global(view, rect):
    """A view's rect in screencapture's top-left global coordinates"""
    from AppKit import NSScreen
    r = view.window().convertRectToScreen_(view.convertRect_toView_(rect, None))
    top = NSScreen.screens()[0].frame().size.height
    return [r.origin.x, top - r.origin.y - r.size.height, r.size.width, r.size.height]

def onscreen(win):
    """The window server's view of a window: whether it's on screen, and where"""
    import Quartz as Q
    listing = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, Q.kCGNullWindowID) or []
    for info in listing:
        if info.get('kCGWindowNumber') == win.windowNumber():
            b = info.get('kCGWindowBounds', {})
            return dict(onscreen=bool(info.get('kCGWindowIsOnscreen')), alpha=info.get('kCGWindowAlpha'),
                        layer=info.get('kCGWindowLayer'), bounds=[b.get('X'), b.get('Y'), b.get('Width'), b.get('Height')])
    return None

def first_slider(dash):
    from plotdevice.context import NUMBER
    for name, row in dash.rows.items():
        if row.type is NUMBER:
            return name, row
    return None, None

def snapshot(ctrl):
    """Everything about the panel, slider & render pipeline worth comparing before and after a drag"""
    from AppKit import NSApp, NSScreen
    def looking():
        dash, gv = ctrl.dashboardController, ctrl.graphicsView
        panel = dash.panel
        name, row = first_slider(dash)
        f = panel.frame()
        snap = dict(
            t=round(time.time() - T0, 2),
            panel_visible=bool(panel.isVisible()),
            panel_title=str(panel.title()),
            panel_frame=[f.origin.x, f.origin.y, f.size.width, f.size.height],
            panel_server=onscreen(panel),
            panel_key=bool(panel.isKeyWindow()),
            panel_occluded=not panel.occlusionState() & 2, # NSWindowOcclusionStateVisible
            panel_hides_inactive=bool(panel.hidesOnDeactivate()),
            screen=list(map(float, NSScreen.screens()[0].frame().size)),
            rows=list(dash.rows),
            var=name,
            value=ctrl.vm.params[name].value if name in (ctrl.vm.params or {}) else None,
            window_key=bool(ctrl.window().isKeyWindow()),
            app_active=bool(NSApp().isActive()),
            rendering=ctrl._rendering,
            rerun=ctrl._rerun,
            editing=dash.editing,
            settling=dash._settle is not None,
            animating=ctrl.animationTimer is not None,
            seq=gv._seq,
            runs=len(runs),
            canvas_rect=to_global(gv, gv.visibleRect()),
        )
        if row is not None:
            slider = row.control
            knob = slider.cell().knobRectFlipped_(slider.isFlipped())
            snap.update(slider=float(slider.floatValue()), slider_min=float(slider.minValue()), slider_max=float(slider.maxValue()),
                        slider_rect=to_global(slider, slider.bounds()), knob_rect=to_global(slider, knob),
                        readout=str(row.num.stringValue()))
        return snap
    return on_main(looking)

def grab(name, rect=None):
    """Grab the screen (or a rect of it) and return a hash of its pixels"""
    from AppKit import NSBitmapImageRep
    path = os.path.join(OUT, name + '.png')
    cmd = ['screencapture', '-x'] + (['-R', ','.join('%g' % round(v) for v in rect)] if rect else []) + [path]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0 or not os.path.exists(path):
        log('grab failed', name, res.stderr.strip())
        return None
    rep = NSBitmapImageRep.imageRepWithContentsOfFile_(path)
    return hashlib.sha1(bytes(rep.TIFFRepresentation())).hexdigest()[:12] if rep is not None else None

def wait_idle(ctrl, secs=10):
    """Wait for the render pipeline to drain: no frame in flight, no re-run waiting, no burst settling"""
    def idle():
        s = on_main(lambda: (ctrl._rendering, ctrl._rerun, ctrl.dashboardController._settle is not None))
        return not any(s)
    return wait_for(idle, secs)

#
# counting runs
#

def hook(ctrl):
    """Record each run of the script's global scope, with the value its first slider's variable had"""
    vm = ctrl.vm
    if getattr(vm, '_varpanel_hooked', False):
        return
    orig = vm.run
    def run(method=None):
        res = orig(method=method)
        if method is None:
            name, _ = first_slider(ctrl.dashboardController)
            name = name or 'textsize'
            val = vm.namespace.get(name)
            runs.append(dict(t=round(time.time() - T0, 3), ok=bool(res.ok), value=val if isinstance(val, (int, float)) else repr(val)))
        return res
    vm.run = run
    vm._varpanel_hooked = True

#
# moving the slider
#

def post(kind, pt):
    import Quartz as Q
    evt = Q.CGEventCreateMouseEvent(None, kind, pt, Q.kCGMouseButtonLeft)
    if kind in (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp):
        Q.CGEventSetIntegerValueField(evt, Q.kCGMouseEventClickState, 1)
    Q.CGEventPost(Q.kCGHIDEventTap, evt)

def drag(start, end, steps=20):
    """Press on the knob, drag it to `end` in steps, then let go (all in global top-left coordinates)"""
    import Quartz as Q
    Q.CGWarpMouseCursorPosition(start)
    post(Q.kCGEventMouseMoved, start)
    time.sleep(0.3)
    post(Q.kCGEventLeftMouseDown, start)
    time.sleep(0.15)
    for i in range(1, steps + 1):
        f = i / steps
        post(Q.kCGEventLeftMouseDragged, (start[0] + (end[0] - start[0]) * f, start[1] + (end[1] - start[1]) * f))
        time.sleep(0.04)
    time.sleep(0.3)
    post(Q.kCGEventLeftMouseUp, end)

def park():
    import Quartz as Q
    Q.CGWarpMouseCursorPosition((5, 400))
    post(Q.kCGEventMouseMoved, (5, 400))

def judge(before, after, start_t, end_t, pix0, pix1):
    """Whether the slider's change reached the variable, a re-run, and the screen"""
    new = runs[before['runs']:]
    last = new[-1]['value'] if new else None
    res = dict(
        slider_moved=abs(after.get('slider', 0) - before.get('slider', 0)) > 1,
        var_updated=after['value'] is not None and abs(after['value'] - after.get('slider', 0)) < 0.01,
        reruns=len(new),
        reruns_during_drag=len([r for r in new if start_t <= r['t'] <= end_t]),
        last_run_value=last,
        last_run_matches=isinstance(last, (int, float)) and abs(last - after.get('slider', 0)) < 0.01,
        renders=after['seq'] - before['seq'],
        idle=not after['rendering'] and not after['rerun'],
        canvas_changed=None if None in (pix0, pix1) else pix0 != pix1,
    )
    res['ok'] = all([res['slider_moved'], res['var_updated'], res['reruns'] > 0, res['last_run_matches'], res['renders'] > 0, res['idle']])
    return res

def trial(ctrl, label, move):
    """Change the slider with `move`, then compare the state before and after"""
    wait_idle(ctrl)
    before = snapshot(ctrl)
    pix0 = grab('%s-before' % label, before['canvas_rect'])
    start_t = time.time() - T0
    how = move(before)
    end_t = time.time() - T0
    time.sleep(1.0) # past the dashboard's burst window
    _, drained = wait_idle(ctrl)
    after = snapshot(ctrl)
    pix1 = grab('%s-after' % label, after['canvas_rect'])
    grab('%s-screen' % label)
    res = judge(before, after, start_t, end_t, pix0, pix1)
    res.update(label=label, how=how, drained_secs=drained, before=before, after=after,
               runs=runs[before['runs']:])
    log(label, 'ok' if res['ok'] else 'FAILED', json.dumps({k: res[k] for k in ('slider_moved', 'var_updated', 'reruns',
        'reruns_during_drag', 'last_run_matches', 'renders', 'idle', 'canvas_changed')}),
        'slider %.2f -> %.2f' % (before.get('slider', -1), after.get('slider', -1)))
    return res

def drag_to(frac):
    def move(before):
        kx, ky, kw, kh = before['knob_rect']
        sx, sy, sw, sh = before['slider_rect']
        start = (kx + kw / 2, ky + kh / 2)
        end = (sx + kw / 2 + (sw - kw) * frac, start[1])
        drag(start, end)
        time.sleep(0.2)
        park()
        return dict(drag=[list(start), list(end)])
    return move

def send_action(frac):
    def move(before):
        def sending():
            _, row = first_slider(ctrl_box['ctrl'].dashboardController)
            slider = row.control
            slider.setFloatValue_(slider.minValue() + (slider.maxValue() - slider.minValue()) * frac)
            slider.sendAction_to_(slider.action(), slider.target())
        on_main(sending)
        return dict(send_action=frac)
    return move

ctrl_box = {}

#
# opening & running the script
#

def open_in_app():
    """Open the script as a document, wait for its editor, and run it the way the Run button does"""
    from AppKit import NSApp, NSDocumentController
    from Foundation import NSURL
    def opening():
        dc = NSDocumentController.sharedDocumentController()
        # the synchronous form, since pyobjc has no block signature for the completion handler
        doc, err = dc.openDocumentWithContentsOfURL_display_error_(NSURL.fileURLWithPath_(SCRIPT), True, None)
        log('opened', doc is not None, err)
    on_main(opening)
    def opened():
        def finding():
            for doc in NSDocumentController.sharedDocumentController().documents():
                url = doc.fileURL()
                if url is not None and os.path.realpath(url.path()) == os.path.realpath(SCRIPT) and doc.windowControllers():
                    return doc
        return on_main(finding)
    doc, secs = wait_for(opened, 30)
    if doc is None:
        raise RuntimeError('the document never opened')
    ctrl = on_main(lambda: doc.windowControllers()[0])

    # wait for the editor's webview to load the script
    loaded = threading.Event()
    def loading():
        def got(val, err):
            if err is None and val not in (None, 0):
                loaded.set()
        ctrl.editorView.webview.evaluateJavaScript_completionHandler_(
            "(typeof ace === 'undefined') ? 0 : ace.edit('editor').getValue().length", got)
    wait_for(lambda: on_main(loading) or loaded.wait(1), 30)
    time.sleep(1)
    on_main(lambda: (NSApp().activateIgnoringOtherApps_(True), ctrl.window().makeKeyAndOrderFront_(None)))
    hook(ctrl)
    on_main(ctrl.runScript_, None)
    return doc, ctrl, dict(open_secs=secs, editor_loaded=loaded.is_set())

def find_viewer():
    """The command line tool runs the script itself once its window is up"""
    from AppKit import NSApp
    def up():
        def finding():
            d = NSApp().delegate() if NSApp() is not None else None
            return d.script if d is not None and getattr(d, 'window', None) is not None and getattr(d, 'script', None) is not None else None
        return on_main(finding)
    ctrl, secs = wait_for(up, 60)
    if ctrl is None:
        raise RuntimeError('the viewer window never appeared')
    hook(ctrl) # late for the first run, but catches every one the slider causes
    return None, ctrl, dict(open_secs=secs)

def close(doc, ctrl):
    def closing():
        ctrl.stopScript()
        doc.close()
    on_main(closing)
    time.sleep(1)

def one_round(n):
    rnd = dict(round=n)
    report['rounds'].append(rnd)
    doc, ctrl, info = open_in_app() if MODE == 'app' else find_viewer()
    ctrl_box['ctrl'] = ctrl
    rnd.update(info)

    # A: does the panel appear once the script has run?
    shown, secs = wait_for(lambda: on_main(lambda: bool(ctrl.dashboardController.panel.isVisible())), 15)
    time.sleep(1)
    wait_idle(ctrl)
    snap = snapshot(ctrl)
    srv = snap['panel_server'] or {}
    rnd['panel'] = dict(appeared=bool(shown), secs=secs, on_screen=bool(srv.get('onscreen')), state=snap)
    grab('r%d-panel-screen' % n)
    log('round', n, 'panel', 'appeared' if shown else 'MISSING', 'after %ss' % secs, 'server:', json.dumps(srv),
        'rows:', snap['rows'], 'title:', snap['panel_title'])
    if not shown or snap.get('slider') is None:
        rnd['trials'] = []
        if doc is not None:
            close(doc, ctrl)
        return

    # B: does moving the slider re-run the script and redraw the canvas?
    moves = [] if NODRAG else [('r%d-drag%d' % (n, i + 1), drag_to(f)) for i, f in enumerate(DRAGS)]
    moves.append(('r%d-action' % n, send_action(0.3)))
    rnd['trials'] = [trial(ctrl, label, move) for label, move in moves]

    # and is the panel still there after running again?
    on_main(ctrl.runScript_, None) if MODE == 'app' else on_main(ctrl.runScript)
    time.sleep(1.5)
    wait_idle(ctrl)
    again = snapshot(ctrl)
    rnd['rerun'] = dict(panel_visible=again['panel_visible'], rows=again['rows'], slider=again.get('slider'), value=again['value'])
    log('round', n, 'after re-running, panel', 'visible' if again['panel_visible'] else 'GONE', 'slider', again.get('slider'))

    if doc is not None:
        close(doc, ctrl)
        gone = on_main(lambda: bool(ctrl.dashboardController is None or not ctrl.dashboardController.panel.isVisible()))
        rnd['panel_closed_with_doc'] = gone

def main():
    from AppKit import NSApp
    try:
        def up():
            app = NSApp()
            return app is not None and app.isRunning() and app.delegate() is not None
        wait_for(up, 60, 1)
        time.sleep(3)
        log('app is up', MODE, sys.version.split()[0])
        report['python'] = sys.version
        report['os'] = subprocess.run(['sw_vers', '-productVersion'], capture_output=True, text=True).stdout.strip()
        report['accessibility'] = bool(__import__('Quartz').CGPreflightPostEventAccess()) if hasattr(__import__('Quartz'), 'CGPreflightPostEventAccess') else None
        report['screen_capture'] = bool(__import__('Quartz').CGPreflightScreenCaptureAccess()) if hasattr(__import__('Quartz'), 'CGPreflightScreenCaptureAccess') else None
        log('post-event access', report['accessibility'], 'screen capture access', report['screen_capture'])
        if MODE == 'app':
            def closing():
                from AppKit import NSDocumentController
                for doc in list(NSDocumentController.sharedDocumentController().documents()):
                    doc.close()
            on_main(closing)
        for n in range(1, ROUNDS + 1):
            try:
                one_round(n)
            except Exception as e:
                traceback.print_exc()
                report['rounds'][-1]['error'] = repr(e) # one_round adds its entry first
        log('done')
    except Exception as e:
        traceback.print_exc()
        report['error'] = repr(e)
    finally:
        finish()

def finish(timeout=False):
    report['timeout'] = timeout
    with open(os.path.join(OUT, 'report-%s.json' % MODE), 'w') as f:
        json.dump(report, f, indent=2, default=str)
    sys.stdout.flush()
    os._exit(2 if timeout else 0)

def start():
    os.makedirs(OUT, exist_ok=True)
    threading.Thread(target=main, daemon=True).start()
    def watchdog():
        log('timed out, bailing')
        finish(timeout=True)
    timer = threading.Timer(float(os.environ.get('PD_VARPANEL_TIMEOUT', 420)), watchdog)
    timer.daemon = True
    timer.start()
