"""Why does test_bitmap_pattern_tilings_stay_within_budget fail on CI's macos-26 runners?

Replays the test's scene (60 rects filled with 6 offset copies of a 16px tile, exported at 2x) with the tiling
cache's normal budget (so each pattern gets promoted to one render of the whole port) and with a budget too
small for that (so every rect's box renders on its own), each twice, on Core Image's default context and on
its software renderer. Reports which pixels differ between runs and writes the renders and a diff map.

usage: probe.py <out-dir>   (run with an interpreter that can import plotdevice; the app's embedded one on CI)
"""
import sys, os, json, time, platform
from os.path import join

T0 = time.time()
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)

def log(*args):
    print('[tile-budget %5.1fs]' % (time.time() - T0), *args, flush=True)

from plotdevice import *
from plotdevice import _ctx
from plotdevice.gfx import colors
import Quartz as Q
from Foundation import NSURL

def pixels(path):
    """The RGBA8 bytes of a png, drawn into a known format"""
    src = Q.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(path), None)
    img = Q.CGImageSourceCreateImageAtIndex(src, 0, None)
    w, h = Q.CGImageGetWidth(img), Q.CGImageGetHeight(img)
    space = Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceDisplayP3)
    ctx = Q.CGBitmapContextCreate(None, w, h, 8, w * 4, space, Q.kCGImageAlphaPremultipliedLast)
    Q.CGContextDrawImage(ctx, ((0, 0), (w, h)), img)
    data = Q.CGBitmapContextGetData(ctx)
    return w, h, bytes(data.as_buffer(w * h * 4))

# the test's tile and patterns
tile = join(OUT, 'tile.png')
clear(all)
size(16, 16)
rect(0, 0, 8, 8, fill='teal')
export(tile)
paints = [Pattern(tile, x=3 * i) for i in range(6)]
RECTS = [((i * 37) % 100, (i * 23) % 100, 20, 20) for i in range(60)]

def render(name, turn=0):
    clear(all)
    size(120, 120)
    with rotate(turn):
        for i, (x, y, w, h) in enumerate(RECTS):
            rect(x, y, w, h, fill=paints[i % 6])
    path = join(OUT, name + '.png')
    export(path, zoom=2)
    return pixels(path)

# core image's default context, or its software renderer
real_contexts = colors.CIContext
software_contexts = [] # the contexts made for the software runs, so the report shows they were used
class SoftwareContexts:
    @staticmethod
    def contextWithOptions_(options):
        context = real_contexts.contextWithOptions_({**options, Q.kCIContextUseSoftwareRenderer: True})
        software_contexts.append(context)
        return context

def run(renderer, budget, name, turn=0):
    colors.CIContext = SoftwareContexts if renderer == 'software' else real_contexts
    saved = colors.Tilings.BUDGET
    colors.Tilings.BUDGET = budget
    try:
        _ctx._tilecache.clear()
        _ctx._tilecache._contexts.clear() # make new contexts with this renderer
        result = render(name, turn)
        kept = _ctx._tilecache._bytes
    finally:
        colors.Tilings.BUDGET = saved
        _ctx._tilecache.clear()
        _ctx._tilecache._contexts.clear()
        colors.CIContext = real_contexts
    log('%-28s %d bytes kept' % (name, kept))
    return result

def compare(a, b, label, diffmap=None):
    """Where two renders differ: pixel count, largest channel step, their bounding box, and the rects they fall in"""
    w, h, pa = a
    _, _, pb = b
    diffs = []
    for i in range(0, len(pa), 4):
        if pa[i:i+4] != pb[i:i+4]:
            step = max(abs(pa[i+k] - pb[i+k]) for k in range(4))
            diffs.append((i // 4 % w, i // 4 // w, step))
    found = dict(label=label, pixels=len(diffs), of=w * h)
    if diffs:
        xs, ys, steps = zip(*diffs)
        found.update(max_step=max(steps), bbox=[min(xs), min(ys), max(xs), max(ys)],
                     samples=[dict(x=x, y=y, a=list(pa[(y*w+x)*4:(y*w+x)*4+4]), b=list(pb[(y*w+x)*4:(y*w+x)*4+4])) for x, y, _ in diffs[:5]])
        # which rects (in canvas units, at zoom 2 with a top-left origin) contain the differing pixels
        hit = set()
        for x, y, _ in diffs:
            cx, cy = x / 2, y / 2
            for n, (rx, ry, rw, rh) in enumerate(RECTS):
                if rx <= cx < rx + rw and ry <= cy < ry + rh:
                    hit.add(n)
        found['rects'] = sorted(hit)
        if diffmap:
            # differing pixels in red over a faded copy of the first render
            space = Q.CGColorSpaceCreateDeviceRGB()
            ctx = Q.CGBitmapContextCreate(None, w, h, 8, w * 4, space, Q.kCGImageAlphaPremultipliedLast)
            buf = bytearray(len(pa))
            for i in range(0, len(pa), 4):
                buf[i:i+4] = bytes((255 - (255 - pa[i]) // 4, 255 - (255 - pa[i+1]) // 4, 255 - (255 - pa[i+2]) // 4, 255))
            for x, y, _ in diffs:
                j = (y * w + x) * 4
                buf[j:j+4] = b'\xff\x00\x00\xff'
            provider = Q.CGDataProviderCreateWithData(None, bytes(buf), len(buf), None)
            img = Q.CGImageCreate(w, h, 8, 32, w * 4, space, Q.kCGImageAlphaPremultipliedLast, provider, None, False, Q.kCGRenderingIntentDefault)
            dest = Q.CGImageDestinationCreateWithURL(NSURL.fileURLWithPath_(join(OUT, diffmap)), 'public.png', 1, None)
            Q.CGImageDestinationAddImage(dest, img, None)
            Q.CGImageDestinationFinalize(dest)
    log('%-40s %s' % (label, ('%d px differ, max step %d, in rects %s' % (len(diffs), found['max_step'], found['rects'])) if diffs else 'identical'))
    return found

TIGHT = 3 * 40 * 40 * 4 # the test's budget: three box renders
report = dict(platform=platform.mac_ver()[0], python=sys.version.split()[0], plotdevice=__import__('plotdevice').__version__, comparisons=[])
renders = {}
for renderer in ('default', 'software'):
    for budget, kind in ((colors.Tilings.BUDGET, 'roomy'), (TIGHT, 'tight')):
        for n in (1, 2):
            name = '%s-%s-%d' % (renderer, kind, n)
            renders[name] = run(renderer, budget, name)
        # the scene rotated, where tilings sample linearly on every macOS version
        name = '%s-%s-rotated' % (renderer, kind)
        renders[name] = run(renderer, budget, name, turn=30)

for renderer in ('default', 'software'):
    r = renderer
    report['comparisons'] += [
        compare(renders[r + '-roomy-1'], renders[r + '-tight-1'], r + ': roomy vs tight (the test)', diffmap=r + '-diff.png'),
        compare(renders[r + '-roomy-1'], renders[r + '-roomy-2'], r + ': roomy, run twice'),
        compare(renders[r + '-tight-1'], renders[r + '-tight-2'], r + ': tight, run twice'),
    ]
for r in ('default', 'software'):
    report['comparisons'].append(compare(renders[r + '-roomy-rotated'], renders[r + '-tight-rotated'], r + ': roomy vs tight, rotated 30°', diffmap=r + '-rotated-diff.png'))
report['comparisons'].append(compare(renders['default-roomy-1'], renders['software-roomy-1'], 'default vs software (roomy)'))
report['comparisons'].append(compare(renders['default-tight-1'], renders['software-tight-1'], 'default vs software (tight)'))

report['software_contexts'] = len(software_contexts)
log('software contexts made:', len(software_contexts))
with open(join(OUT, 'report.json'), 'w') as f:
    json.dump(report, f, indent=2)
log('wrote', join(OUT, 'report.json'))
