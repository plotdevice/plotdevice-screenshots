"""Print a probe.py report as a markdown table (for a workflow's step summary)

usage: summary.py <out-dir> <runner name>
"""
import sys, json
from os.path import join

report = json.load(open(join(sys.argv[1], 'report.json')))
print('### %s (macOS %s, plotdevice %s)\n' % (sys.argv[2], report['platform'], report['plotdevice']))
print('| comparison | differing pixels | max step | rects |')
print('|---|---|---|---|')
for c in report['comparisons']:
    if c['pixels']:
        print('| %s | %d of %d | %d | %s |' % (c['label'], c['pixels'], c['of'], c['max_step'], ', '.join(map(str, c['rects']))))
    else:
        print('| %s | identical | | |' % c['label'])
print('\nsoftware contexts made: %d\n' % report['software_contexts'])

# cimin.py's variants, if it ran
try:
    cimin = json.load(open(join(sys.argv[1], 'cimin', 'cimin.json')))
except FileNotFoundError:
    cimin = None
if cimin:
    print('core image alone (cimin.py, inputs captured on macOS %s):\n' % cimin['captured_on'])
    print('| context | variant | boxes vs own whole | boxes vs macOS 15 | wholes vs macOS 15 |')
    print('|---|---|---|---|---|')
    for r in cimin['results']:
        print('| %s | %s | %d | %d | %d |' % (r['context'], r['variant'], r['box_vs_own_whole'], r['box_vs_macos15'], r['whole_vs_macos15']))
    print()
