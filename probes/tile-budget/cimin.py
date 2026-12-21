"""Which way of rendering a box of a pattern tiling matches the whole-port render on macOS 26+? (Core Image only, no PlotDevice)

Replays the renders capture.py recorded (capture/calls.json, its stamp, and macOS 15's whole-port references) the way
Tilings.render draws them, and with variations on rendering a single box. For each variant it counts the pixels where a
box differs from the same variant's whole-port render, and from macOS 15's reference.

usage: cimin.py <capture-dir> <out-dir>
"""
import sys, os, json, time, math
from os.path import join
import Quartz as Q
from Foundation import NSURL, NSAffineTransform

T0 = time.time()
CAP, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)

def log(*args):
    print('[cimin %5.1fs]' % (time.time() - T0), *args, flush=True)

def load(path):
    src = Q.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(path), None)
    return Q.CGImageSourceCreateImageAtIndex(src, 0, None)

SPACE = Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceDisplayP3)
def pixels(image, crop=None):
    """RGBA8 bytes of an image (or of `crop`, an (x, y, w, h) rect with a top-left origin)"""
    if crop:
        x, y, w, h = crop
        image = Q.CGImageCreateWithImageInRect(image, ((x, y), (w, h)))
    w, h = Q.CGImageGetWidth(image), Q.CGImageGetHeight(image)
    ctx = Q.CGBitmapContextCreate(None, w, h, 8, w * 4, SPACE, Q.kCGImageAlphaPremultipliedLast)
    Q.CGContextDrawImage(ctx, ((0, 0), (w, h)), image)
    return bytes(Q.CGBitmapContextGetData(ctx).as_buffer(w * h * 4))

def differing(a, b):
    return sum(a[i:i+4] != b[i:i+4] for i in range(0, len(a), 4))

capture = json.load(open(join(CAP, 'calls.json')))
stamps = {}
contexts = dict(
    default=Q.CIContext.contextWithOptions_({Q.kCIContextWorkingColorSpace: SPACE, Q.kCIContextOutputColorSpace: SPACE}),
    software=Q.CIContext.contextWithOptions_({Q.kCIContextWorkingColorSpace: SPACE, Q.kCIContextOutputColorSpace: SPACE, Q.kCIContextUseSoftwareRenderer: True}))

def block(stamp, matrix, area, intermediate=True, sampler=None, margin=2, materialize=None):
    # Tilings.render's image: the stamp repeated, cropped to the area's reach, flattened, then transformed
    tiled = Q.CIImage.imageWithCGImage_(stamp).imageByApplyingFilter_withInputParameters_('CIAffineTile', {'inputTransform': NSAffineTransform.transform()})
    reach = Q.CGRectInset(Q.CGRectApplyAffineTransform(area, Q.CGAffineTransformInvert(matrix)), -margin, -margin)
    image = tiled.imageByCroppingToRect_(reach)
    if materialize:
        # flatten the block ourselves, on a pixel grid tied to the tile's (with whole-pixel bounds)
        reach = Q.CGRectIntegral(reach)
        flat = materialize.createCGImage_fromRect_(tiled.imageByCroppingToRect_(reach), reach)
        image = Q.CIImage.imageWithCGImage_(flat).imageByApplyingTransform_(Q.CGAffineTransformMakeTranslation(reach.origin.x, reach.origin.y))
    elif intermediate:
        image = image.imageByInsertingIntermediate()
    if sampler == 'nearest':
        image = image.imageBySamplingNearest()
    elif sampler == 'linear':
        image = image.imageBySamplingLinear()
    return image

def rect(x, y, w, h):
    return Q.CGRectMake(x, y, w, h)

# each variant renders `area` of a tiling and returns a CGImage covering exactly `area`
def current(ctx, stamp, matrix, area, **opts):
    return ctx.createCGImage_fromRect_(block(stamp, matrix, area, **opts).imageByApplyingTransform_(matrix), area)

def translated(ctx, stamp, matrix, area, **opts):
    (x, y), (w, h) = area.origin, area.size
    image = block(stamp, matrix, area, **opts).imageByApplyingTransform_(matrix).imageByApplyingTransform_(Q.CGAffineTransformMakeTranslation(-x, -y))
    return ctx.createCGImage_fromRect_(image, rect(0, 0, w, h))

def folded(ctx, stamp, matrix, area, **opts):
    (x, y), (w, h) = area.origin, area.size
    shifted = Q.CGAffineTransformConcat(matrix, Q.CGAffineTransformMakeTranslation(-x, -y))
    return ctx.createCGImage_fromRect_(block(stamp, matrix, area, **opts).imageByApplyingTransform_(shifted), rect(0, 0, w, h))

def snapped(ctx, stamp, matrix, area, port, grid=64, **opts):
    # render the area widened to a grid anchored at the port's corner, then crop out the area
    (x, y), (w, h) = area.origin, area.size
    x0, y0 = math.floor(x / grid) * grid, math.floor(y / grid) * grid
    x1, y1 = min(port[0], math.ceil((x + w) / grid) * grid), min(port[1], math.ceil((y + h) / grid) * grid)
    big = current(ctx, stamp, matrix, rect(x0, y0, x1 - x0, y1 - y0), **opts)
    return Q.CGImageCreateWithImageInRect(big, ((x - x0, (y1 - y0) - (y - y0) - h), (w, h)))

def padded(ctx, stamp, matrix, area, pad=2, **opts):
    # render the area grown by `pad` device pixels on every side, then crop out the area
    (x, y), (w, h) = area.origin, area.size
    big = current(ctx, stamp, matrix, rect(x - pad, y - pad, w + 2 * pad, h + 2 * pad), **opts)
    return Q.CGImageCreateWithImageInRect(big, ((pad, pad), (w, h)))

VARIANTS = [
    ('current', current, {}),
    ('translated', translated, {}),
    ('folded', folded, {}),
    ('no-intermediate', current, dict(intermediate=False)),
    ('translated, no-intermediate', translated, dict(intermediate=False)),
    ('snapped to 64', snapped, {}),
    ('linear sampler', current, dict(sampler='linear')),
    ('nearest sampler', current, dict(sampler='nearest')),
    ('linear sampler, margin 8', current, dict(sampler='linear', margin=8)),
    ('linear, padded 1', padded, dict(sampler='linear', pad=1)),
    ('linear, padded 2', padded, dict(sampler='linear', pad=2)),
    ('linear, padded 4', padded, dict(sampler='linear', pad=4)),
    ('linear, padded 8', padded, dict(sampler='linear', pad=8)),
    ('padded 2', padded, dict(pad=2)),
    ('linear, snapped to 64', snapped, dict(sampler='linear', grid=64)),
    ('linear, snapped to 128', snapped, dict(sampler='linear', grid=128)),
    ('linear, snapped to 256', snapped, dict(sampler='linear', grid=256)),
    ('linear, snapped to 32', snapped, dict(sampler='linear', grid=32)),
    ('linear, snapped to 16', snapped, dict(sampler='linear', grid=16)),
    ('materialized', current, dict(materialize=True)),
    ('materialized, linear', current, dict(materialize=True, sampler='linear')),
    ('materialized, nearest', current, dict(materialize=True, sampler='nearest')),
]

report = dict(platform=__import__('platform').mac_ver()[0], captured_on=capture['platform'], results=[])
for ctx_name in ('default', 'software'):
    ctx = contexts[ctx_name]
    for name, fn, opts in VARIANTS:
        own_whole, vs_own, vs_ref, whole_vs_ref = {}, 0, 0, 0
        if opts.get('materialize'):
            opts = dict(opts, materialize=ctx)
        for t in capture['tilings']:
            stamp = stamps.setdefault(t['stamp'], load(join(CAP, 'stamp-%d.png' % t['stamp'])))
            port = t['port']
            kw = dict(opts, port=port) if fn is snapped else opts
            whole = fn(ctx, stamp, tuple(t['matrix']), rect(0, 0, *port), **kw)
            own_whole[tuple(t['matrix'])] = whole
            whole_vs_ref += differing(pixels(whole), pixels(load(join(CAP, t['reference']))))
        for call in capture['calls']:
            stamp = stamps[call['stamp']]
            port, (bx, by, bw, bh) = call['port'], call['box']
            kw = dict(opts, port=port) if fn is snapped else opts
            box = pixels(fn(ctx, stamp, tuple(call['matrix']), rect(bx, by, bw, bh), **kw))
            crop = (bx, port[1] - by - bh, bw, bh) # top-left origin
            vs_own += differing(box, pixels(own_whole[tuple(call['matrix'])], crop))
            ref = next(t['reference'] for t in capture['tilings'] if t['matrix'] == call['matrix'])
            vs_ref += differing(box, pixels(load(join(CAP, ref)), crop))
        result = dict(context=ctx_name, variant=name, box_vs_own_whole=vs_own, box_vs_macos15=vs_ref, whole_vs_macos15=whole_vs_ref)
        report['results'].append(result)
        log('%-8s %-30s boxes vs own whole: %5d px   boxes vs macOS 15: %5d px   wholes vs macOS 15: %5d px' % (ctx_name, name, vs_own, vs_ref, whole_vs_ref))

with open(join(OUT, 'cimin.json'), 'w') as f:
    json.dump(report, f, indent=2)
log('wrote', join(OUT, 'cimin.json'))
