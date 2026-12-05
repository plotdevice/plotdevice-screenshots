"""Answer three questions about the speck workaround for CoreGraphics' pattern tear.

usage: speck-questions.py <tile.png> <out dir>
  1. cost: time pattern fills of a pentagon with & without a context-level speck (placed in device space)
  2. order: speck added before vs after the shape, under nonzero and even-odd fills, over random shapes
  3. vector: does a pattern-filled pentagon in a PDF tear when CoreGraphics rasterizes the PDF, and does the speck help there?
"""
import sys, os, math, time, random
import numpy as np
import Quartz as Q
from Foundation import NSURL
from scipy.ndimage import binary_erosion

T0 = time.time()
src = Q.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(sys.argv[1]), None)
tile = Q.CGImageSourceCreateImageAtIndex(src, 0, None)
out = sys.argv[2]
os.makedirs(out, exist_ok=True)
W, H, CELL = 200, 140, 16

def log(*a):
    print('[%5.1fs]' % (time.time() - T0), *a, flush=True)

def polygon(cx, cy, r, sides=5, turn=-90):
    path = Q.CGPathCreateMutable()
    for k in range(sides):
        a = math.radians(turn + 360 / sides * k)
        (Q.CGPathMoveToPoint if k == 0 else Q.CGPathAddLineToPoint)(path, None, cx + r * math.cos(a), cy + r * math.sin(a))
    Q.CGPathCloseSubpath(path)
    return path

def set_pattern(ctx):
    def cell(info, port):
        Q.CGContextSetInterpolationQuality(port, Q.kCGInterpolationNone)
        Q.CGContextDrawImage(port, ((0, 0), (CELL, CELL)), tile)
    matrix = Q.CGAffineTransformConcat(Q.CGAffineTransformMake(1, 0, 0, -1, 0, CELL), Q.CGContextGetCTM(ctx))
    pat = Q.CGPatternCreate(None, ((0, 0), (CELL, CELL)), matrix, CELL, CELL, Q.kCGPatternTilingConstantSpacing, True, cell)
    color = Q.CGColorCreateWithPattern(Q.CGColorSpaceCreatePattern(None), pat, [1.0])
    Q.CGContextSetFillColorWithColor(ctx, color)
    return matrix

def add_speck(ctx, path, matrix):
    """Add a speck one (device-space) cell left of the path's device-space bounding box, as a context path element"""
    ctm = Q.CGContextGetCTM(ctx)
    dev = Q.CGRectApplyAffineTransform(Q.CGPathGetBoundingBox(path), ctm)
    cell_w = abs(matrix.a) * CELL + abs(matrix.c) * CELL # the cell's device-space width
    pt = Q.CGPointApplyAffineTransform((dev.origin.x - cell_w, dev.origin.y), Q.CGAffineTransformInvert(ctm))
    Q.CGContextAddRect(ctx, ((pt.x, pt.y), (0.01, 0.01)))

def bitmap(S):
    space = Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceSRGB)
    ctx = Q.CGBitmapContextCreate(None, W * S, H * S, 8, W * S * 4, space, Q.kCGImageAlphaPremultipliedLast)
    Q.CGContextScaleCTM(ctx, S, S)
    Q.CGContextTranslateCTM(ctx, 0, H)
    Q.CGContextScaleCTM(ctx, 1, -1)
    Q.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
    Q.CGContextFillRect(ctx, ((0, 0), (W, H)))
    return ctx

def pixels(ctx):
    img = Q.CGBitmapContextCreateImage(ctx)
    w, h = Q.CGImageGetWidth(img), Q.CGImageGetHeight(img)
    data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(img))
    a = np.frombuffer(bytes(data), np.uint8).reshape(h, Q.CGImageGetBytesPerRow(img))[:, :w * 4].reshape(h, w, 4)
    return a[..., :3].mean(axis=2).round().astype(int)

def draw(ctx, path, speck=None, eo=False, mask=False):
    if mask:
        Q.CGContextSetRGBFillColor(ctx, 0, 0, 0, 1)
        matrix = None
    else:
        matrix = set_pattern(ctx)
    Q.CGContextBeginPath(ctx)
    if speck == 'before':
        add_speck(ctx, path, matrix)
    Q.CGContextAddPath(ctx, path)
    if speck == 'after':
        add_speck(ctx, path, matrix)
    (Q.CGContextEOFillPath if eo else Q.CGContextFillPath)(ctx)

def torn(a, path, S, ideal):
    m = bitmap(S); draw(m, path, mask=True)
    inner = binary_erosion(pixels(m) < 128, iterations=2)
    return int((inner & (a != ideal)).sum())

ideal = {}
for S in (1, 2):
    c = bitmap(S); set_pattern(c); Q.CGContextFillRect(c, ((0, 0), (W, H)))
    ideal[S] = pixels(c)

# 1. cost: fills of the manual's pentagon at 2x, timed with and without the speck
penta = polygon(45, 45, 25)
ctx = bitmap(2)
for speck in (None, 'after', None, 'after'): # twice each, the first pass warming up
    t = time.perf_counter()
    for _ in range(2000):
        draw(ctx, penta, speck)
    per = (time.perf_counter() - t) / 2000 * 1e6
log('1. cost: %s' % 'measured below')
for speck in (None, 'after'):
    t = time.perf_counter()
    for _ in range(2000):
        draw(ctx, penta, speck)
    log('   %-12s %6.1f µs per pattern fill' % (speck or 'no speck', (time.perf_counter() - t) / 2000 * 1e6))
t = time.perf_counter()
for _ in range(20000):
    add_speck(ctx, penta, Q.CGAffineTransformMake(2, 0, 0, -2, 0, 0))
log('   placing the speck alone: %.2f µs' % ((time.perf_counter() - t) / 20000 * 1e6))

# 2. order & fill rule over random shapes
rng = random.Random(2)
counts = {}
shapes = 150
for i in range(shapes):
    cx, cy = rng.uniform(40, W - 40), rng.uniform(35, H - 35)
    r = rng.uniform(8, min(cx - CELL - 2, cy, W - cx, H - cy) - 2) # keep a cell clear of the canvas's left edge
    path = polygon(cx, cy, r, rng.randint(3, 24), rng.uniform(0, 360))
    for S in (1, 2):
        for eo in (False, True):
            for speck in (None, 'before', 'after'):
                c = bitmap(S); draw(c, path, speck, eo)
                n = torn(pixels(c), path, S, ideal[S])
                k = (S, 'even-odd' if eo else 'nonzero', speck or 'none')
                counts.setdefault(k, [0, 0])
                counts[k][0] += n > 0
                counts[k][1] += n
log('2. order & fill rule over %d random shapes (each a cell clear of the canvas edge):' % shapes)
for k in sorted(counts):
    log('   %dx %-8s speck %-6s torn in %3d shapes (%d px)' % (k + tuple(counts[k])))

# 3. vector: a pdf with the pentagon, rasterized by coregraphics at 2x
for speck in (None, 'after'):
    pdf = os.path.join(out, 'pentagon-%s.pdf' % (speck or 'plain'))
    ctx = Q.CGPDFContextCreateWithURL(NSURL.fileURLWithPath_(pdf), ((0, 0), (W, H)), None)
    Q.CGContextBeginPage(ctx, ((0, 0), (W, H)))
    Q.CGContextTranslateCTM(ctx, 0, H)
    Q.CGContextScaleCTM(ctx, 1, -1)
    draw(ctx, penta, speck)
    Q.CGContextEndPage(ctx)
    Q.CGPDFContextClose(ctx)
    del ctx
    doc = Q.CGPDFDocumentCreateWithURL(NSURL.fileURLWithPath_(pdf))
    page = Q.CGPDFDocumentGetPage(doc, 1)
    for S in (1, 2):
        space = Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceSRGB)
        b = Q.CGBitmapContextCreate(None, W * S, H * S, 8, W * S * 4, space, Q.kCGImageAlphaPremultipliedLast)
        Q.CGContextSetRGBFillColor(b, 1, 1, 1, 1)
        Q.CGContextFillRect(b, ((0, 0), (W * S, H * S)))
        Q.CGContextScaleCTM(b, S, S)
        Q.CGContextDrawPDFPage(b, page)
        log('3. pdf %-6s rasterized at %dx: %d torn px' % (speck or 'plain', S, torn(pixels(b), penta, S, ideal[S])))
