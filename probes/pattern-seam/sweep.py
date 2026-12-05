"""Sweep random shapes: does a speck one cell left of the path's bounding box remove the pattern tear, every time?

usage: sweep.py <tile.png> [count]
For each random polygon/circle at 2x and 1x: render a plain pattern fill and the same fill with a speck
subpath added a cell left of the bounding box. Count torn pixels (inside the shape, vs the ideal tiling) and
any pixel the speck changes outside the shape.
"""
import sys, math, time, random
import numpy as np
import Quartz as Q
from Foundation import NSURL
from scipy.ndimage import binary_erosion, binary_dilation

T0 = time.time()
src = Q.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(sys.argv[1]), None)
tile = Q.CGImageSourceCreateImageAtIndex(src, 0, None)
COUNT = int(sys.argv[2]) if len(sys.argv) > 2 else 300
W, H, CELL = 200, 140, 16

def shape(rng):
    cx, cy = rng.uniform(40, W - 40), rng.uniform(35, H - 35)
    r = rng.uniform(8, min(cx, cy, W - cx, H - cy) - 2)
    path = Q.CGPathCreateMutable()
    if rng.random() < 0.3:
        Q.CGPathAddEllipseInRect(path, None, ((cx - r, cy - r), (2 * r, 2 * r)))
        return path, 'circle r=%.1f at (%.2f, %.2f)' % (r, cx, cy)
    sides, turn = rng.randint(3, 24), rng.uniform(0, 360)
    for k in range(sides):
        a = math.radians(turn + 360 / sides * k)
        (Q.CGPathMoveToPoint if k == 0 else Q.CGPathAddLineToPoint)(path, None, cx + r * math.cos(a), cy + r * math.sin(a))
    Q.CGPathCloseSubpath(path)
    return path, '%d-gon r=%.1f at (%.2f, %.2f)' % (sides, r, cx, cy)

def render(path, S, how):
    space = Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceSRGB)
    ctx = Q.CGBitmapContextCreate(None, W * S, H * S, 8, W * S * 4, space, Q.kCGImageAlphaPremultipliedLast)
    Q.CGContextScaleCTM(ctx, S, S)
    Q.CGContextTranslateCTM(ctx, 0, H)
    Q.CGContextScaleCTM(ctx, 1, -1)
    Q.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
    Q.CGContextFillRect(ctx, ((0, 0), (W, H)))
    if how == 'mask':
        Q.CGContextSetRGBFillColor(ctx, 0, 0, 0, 1)
    else:
        def cell(info, port):
            Q.CGContextSetInterpolationQuality(port, Q.kCGInterpolationNone)
            Q.CGContextDrawImage(port, ((0, 0), (CELL, CELL)), tile)
        matrix = Q.CGAffineTransformConcat(Q.CGAffineTransformMake(1, 0, 0, -1, 0, CELL), Q.CGContextGetCTM(ctx))
        pat = Q.CGPatternCreate(None, ((0, 0), (CELL, CELL)), matrix, CELL, CELL, Q.kCGPatternTilingConstantSpacing, True, cell)
        Q.CGContextSetFillColorWithColor(ctx, Q.CGColorCreateWithPattern(Q.CGColorSpaceCreatePattern(None), pat, [1.0]))
    if how == 'speck':
        (bx, by), _ = Q.CGPathGetBoundingBox(path)
        padded = Q.CGPathCreateMutableCopy(path)
        Q.CGPathAddRect(padded, None, ((bx - CELL, by), (0.01, 0.01)))
        path = padded
    Q.CGContextAddPath(ctx, path)
    Q.CGContextFillPath(ctx)
    img = Q.CGBitmapContextCreateImage(ctx)
    w, h = Q.CGImageGetWidth(img), Q.CGImageGetHeight(img)
    data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(img))
    a = np.frombuffer(bytes(data), np.uint8).reshape(h, Q.CGImageGetBytesPerRow(img))[:, :w * 4].reshape(h, w, 4)
    return a[..., :3].mean(axis=2).round().astype(int)

ideals = {}
for S in (1, 2):
    full = render(Q.CGPathCreateWithRect(((0, 0), (W, H)), None), S, 'fill') # a whole-canvas rect tiles cleanly
    ideals[S] = full

rng = random.Random(1)
stats = {(S, how): [0, 0] for S in (1, 2) for how in ('fill', 'speck')} # [shapes torn, torn px]
outside_changes, worst = 0, []
for i in range(COUNT):
    path, desc = shape(rng)
    for S in (1, 2):
        m = render(path, S, 'mask') < 128
        inner = binary_erosion(m, iterations=2)
        plain = render(path, S, 'fill')
        speck = render(path, S, 'speck')
        for how, a in (('fill', plain), ('speck', speck)):
            n = int((inner & (a != ideals[S])).sum())
            if n:
                stats[(S, how)][0] += 1
                stats[(S, how)][1] += n
                if how == 'speck':
                    worst.append('%dx %s: %d px' % (S, desc, n))
        outside = ~binary_dilation(m, iterations=2)
        if (outside & (plain != speck)).any():
            outside_changes += 1
    if (i + 1) % 50 == 0:
        print('  %d shapes  [%.1fs]' % (i + 1, time.time() - T0), flush=True)

for (S, how), (shapes, px) in sorted(stats.items()):
    print('%dx %-6s torn in %3d of %d shapes (%d px)' % (S, how, shapes, COUNT, px))
print('speck changed a pixel outside the shape in', outside_changes, 'renders')
for w in worst[:10]:
    print('  still torn with speck:', w)
