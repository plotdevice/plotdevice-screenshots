"""Print a markdown table of the var-panel probe's reports (report-app.json, report-viewer.json) in a directory"""
import sys, json, glob, os

out = sys.argv[1]
print('### %s' % os.path.basename(out.rstrip('/')))
print()
print('| mode | round | panel | on screen | trial | slider | reruns (during drag) | renders | canvas changed | ok |')
print('|---|---|---|---|---|---|---|---|---|---|')
for path in sorted(glob.glob(os.path.join(out, '*', 'report-*.json'))):
    rep = json.load(open(path))
    if rep.get('timeout') or rep.get('error'):
        print('| %s | | | | %s | | | | | ❌ |' % (rep['mode'], 'timed out' if rep.get('timeout') else rep['error']))
    if not rep['rounds']:
        print('| %s | | no rounds | | | | | | | ❌ |' % rep['mode'])
    for rnd in rep['rounds']:
        if 'error' in rnd or 'panel' not in rnd:
            print('| %s | %s | | | %s | | | | | ❌ |' % (rep['mode'], rnd['round'], rnd.get('error', 'no panel check')))
            continue
        panel = rnd['panel']
        appeared = '%s (%ss)' % ('yes' if panel['appeared'] else '**no**', panel['secs'])
        shown = 'yes' if panel['on_screen'] else '**no**'
        if not rnd['trials']:
            print('| %s | %s | %s | %s | | | | | | ❌ |' % (rep['mode'], rnd['round'], appeared, shown))
        for t in rnd['trials']:
            b, a = t['before'], t['after']
            print('| %s | %s | %s | %s | %s | %.1f → %.1f | %d (%d) | %d | %s | %s |' % (
                rep['mode'], rnd['round'], appeared, shown, t['label'].split('-', 1)[1],
                b.get('slider', -1), a.get('slider', -1), t['reruns'], t['reruns_during_drag'], t['renders'],
                t['canvas_changed'], '✅' if t['ok'] else '❌'))
        if 'rerun' in rnd:
            print('| %s | %s | after re-run: %s | | | | | | | |' % (rep['mode'], rnd['round'],
                'visible' if rnd['rerun']['panel_visible'] else '**gone**'))
print()
