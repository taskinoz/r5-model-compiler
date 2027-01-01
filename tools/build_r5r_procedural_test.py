"""Build and package the S3 IK-lock and procedural-bone test for R5R.

No retail S0-S3 file has IK locks or procedural bones other than jiggle bones, so these
models show whether the client evaluates what the compiler writes.

Locks: a leg plays `move` while a full-weight delta layer shifts the hip. A lock belongs to
the layer's own sequence: the client reads the locked place before it blends that sequence.
It skips autoplay sequences on a paused prop, so the auto models run the motionless `still`.
- lock_base / auto_base: no layer (the reference for the ankle's place).
- lock_none / auto_none: the layer without a lock must move the ankle.
- lock_seq: the same layer (named with addlayer) with `iklock leg 1 0`.
- lock_auto: the same delta as an autoplay sequence under `$ikautoplaylock leg 1 0`.
Rules: `unlatch` must pose the leg as the animation does (reference rule_plain).

Procedural bones: a clip holds its control bone at one pose, moves it, and holds it at
another. At both holds the result is exact: one axis, one trigger, or a known direction.
- proc_expected: the results animated by hand (the reference).
- proc_bones: axis interpolation, quaternion interpolation, aim at a bone and at an
  attachment.
- proc_none: the same model without them; it must differ.
Movement: move_pieces and move_stream walk 120 units (`movement` is read by ingame30.py).
Twist bones: a hand rolls 90 degrees at the end of a turned arm; two bones between take a
quarter and three quarters of it.
- twist_expected / twist_bones / twist_none: as above.
- turned_expected / turned_bones / turned_none: the hand and the twist bones have orientations of their own. Season 3 only: the Season 30 client ignores those orientations.

usage: python tools/build_r5r_procedural_test.py --repak <repak.exe>
       python tools/ingame54.py --game ... --runtime ... --pak test-output/r5r-procedural/pak/r5c_proc.rpak --pose
"""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument('--repak', required=True)
parser.add_argument('--compiler', default=str(root / 'build/r5studiomdl.exe'))
args = parser.parse_args()
args.compiler = str(Path(args.compiler).resolve())
sys.path.insert(0, str(root / 'tools'))
from decompile54 import write_smd  # noqa: E402
from mdl54 import Model  # noqa: E402
from pack54 import package  # noqa: E402

out = root / 'test-output/r5r-procedural'
src = out / 'sources'
src.mkdir(parents=True, exist_ok=True)
compiled = out / 'compiled'
compiled.mkdir(exist_ok=True)
one = (1, 1, 1)


def box(bone, center, half):
    v = [tuple(center[a] + (half if i >> a & 1 else -half) for a in range(3)) for i in range(8)]
    faces = ((0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4), (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5))
    return [('test/material', [(v[i], (0, 0, 1), (0, 0), [(bone, 1.0)]) for i in f]) for f in faces]


skin = Model(next((root / 'test-output/s3-raw').rglob('pilot_light_wraith.rmdl')), 's3').materials[0]
skin_name = skin['name'].replace(chr(92), '/')
models = []


def build(name, qc):
    path = src / (name + '.qc')
    path.write_text('$modelname "r5c_proc/%s.rmdl"\n$origin 0 0 0 -90\n' % name + qc.replace('%NAME%', name) +
                    '$renamematerial "test/material" "%s"\n' % skin_name)
    model = compiled / (name + '.rmdl')
    cmd = [args.compiler, '--target', 's3', '--external-assets', '-quiet', '-o', str(model), '--packed-positions',
           '--material-guid', '%s=%016x' % (skin_name, skin['guid']), '--material-type', skin_name + '=sknp', str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert not r.returncode, r.stdout + r.stderr
    models.append(model)


# the leg
bones = [dict(name='root', parent=-1), dict(name='hip', parent=0), dict(name='knee', parent=1), dict(name='foot', parent=2)]
FRAMES = 61


def leg(f, shift=(0, 0, 0)):
    s = math.sin(2 * math.pi * f / (FRAMES - 1))
    return [((0, 0, 0), (0, 0, 0), one), ((shift[0], shift[1], 36 + shift[2]), (0, -.5 + .2 * s, .1 * s), one),
            ((0, 0, -20), (0, .9 + .2 * s, 0), one), ((0, 0, -18), (0, -.3 * s, .2 * s), one)]


write_smd(src / 'leg.smd', bones, [leg(0)], box(0, (0, 0, 36), 2) + box(3, (0, 0, 2), 2))
write_smd(src / 'move.smd', bones, [leg(f) for f in range(FRAMES)])
write_smd(src / 'still.smd', bones, [leg(10)] * 31)
write_smd(src / 'shift.smd', bones, [leg(0, (3, 4, -5))] * 2)
head = ('$body body "leg.smd"\n$ikchain leg foot links hip knee foot\n$attachment "ankle" "foot" 0 0 0\n$attachment "thigh" "hip" 0 0 0\n'
        '$animation rest "leg.smd" noautoik\n')
SHIFT = '$sequence "animseq/r5c_proc/%NAME%/shift.rseq" { "shift.smd" subtract rest 0 delta noautoik %s }\n'
MOVE = '$sequence "animseq/r5c_proc/%NAME%/move.rseq" { "move.smd" noautoik %s }\n'
STILL = '$sequence "animseq/r5c_proc/%NAME%/still.rseq" { "still.smd" loop noautoik }\n'
LAYER = 'addlayer "animseq/r5c_proc/%NAME%/shift.rseq"'
put = lambda text, value: text.replace('%s', value)
build('lock_base', head + put(MOVE, ''))
build('lock_none', head + put(SHIFT, '') + put(MOVE, LAYER))
build('lock_seq', head + put(SHIFT, 'iklock leg 1 0') + put(MOVE, LAYER))
build('auto_base', head + STILL)
build('auto_none', head + put(SHIFT, 'autoplay') + STILL)
build('lock_auto', head + '$ikautoplaylock leg 1 0\n' + put(SHIFT, 'autoplay') + STILL)
build('rule_plain', head + put(MOVE, ''))
build('rule_unlatch', head + put(MOVE, 'ikrule leg unlatch'))

# procedural bones: the driver yaws 0 -> 90 degrees, the target rises 20 -> 60
names = ['root', 'driver', 'target', 'axisbone', 'follower', 'aimbone', 'aimattach']
pbones = [dict(name=n, parent=-1 if i == 0 else 0) for i, n in enumerate(names)]
START = [((0, 0, 0), (0, 0, 0)), ((0, 0, 20), (0, 0, 0)), ((0, 60, 20), (0, 0, 0)), ((0, -30, 20), (0, 0, 0)),
         ((30, 0, 20), (0, 0, 0)), ((20, 0, 20), (0, 0, 0)), ((-20, 0, 20), (0, 0, 0))]


def procedural(u, baked):
    p = [(*b, one) for b in START]
    p[1] = ((0, 0, 20), (0, 0, math.pi / 2 * u), one)
    p[2] = ((0, 60, 20 + 40 * u), (0, 0, 0), one)
    if baked:
        p[3] = ((0, -30, 20 + 30 * u), (math.radians(45) * u, 0, 0), one)
        p[4] = ((30, 0, 20 + 15 * u), (0, math.radians(30) * u, 0), one)
        # +Y points at the target with +Z up: a yaw, then a roll about the yawed X axis
        for k, x, up in ((5, 20, 0), (6, -20, 10)):
            z = 40 * u + up
            p[k] = ((x, 0, 20), (math.atan2(z, math.hypot(x, 60)), 0, math.atan2(x, 60)), one)
    return p


clip = [0] * 15 + [i / 29 for i in range(30)] + [1] * 16
geometry = box(0, (0, 0, 0), 4) + sum((box(k, START[k][0], 3) for k in range(1, 7)), [])
write_smd(src / 'proc.smd', pbones, [[(*b, one) for b in START]], geometry)
write_smd(src / 'pmove.smd', pbones, [procedural(u, False) for u in clip])
write_smd(src / 'pbaked.smd', pbones, [procedural(u, True) for u in clip])
# axis 1 is the driver's X column: +X (index 0) is the rest pose and +Y (index 2) the other
axis = ['version 1', 'proceduralbones', 'bone "axisbone" "root" "driver" "root" 1', 'basepos 0 0 0']
axis += ['axis %d 0 -30 50 45 0 0' % k if k == 2 else 'axis %d 0 -30 20 0 0 0' % k for k in range(6)]
(src / 'axis.txt').write_text('\n'.join(axis + ['end']) + '\n')
# aimattach aims at an attachment 10 units above the target bone
(src / 'helpers.vrd').write_text(
    '<helper> follower root root driver\n<display> 1 1 1 0\n<basepos> 0 0 0\n'
    '<trigger> 90 0 0 0 0 0 0 30 0 20\n<trigger> 90 0 0 90 0 30 0 30 0 35\n'
    '<aimconstraint> aimbone root target\n<aimvector> 0 1 0\n<upvector> 0 0 1\n<basepos> 20 0 20\n'
    '<aimconstraint> aimattach root above\n<aimvector> 0 1 0\n<upvector> 0 0 1\n<basepos> -20 0 20\n')
phead = ('$body body "proc.smd"\n$attachment "above" "target" 0 0 10\n' +
         ''.join('$attachment "at_%s" "%s" 0 8 0\n' % (n, n) for n in names[3:]))
PMOVE = '$sequence "animseq/r5c_proc/%NAME%/pmove.rseq" "{}.smd"\n'
build('proc_expected', phead + PMOVE.replace('{}', 'pbaked'))
build('proc_bones', phead + '$proceduralbones "axis.txt"\n$proceduralbones "helpers.vrd"\n' + PMOVE.replace('{}', 'pmove'))
build('proc_none', phead + PMOVE.replace('{}', 'pmove'))

# twist bones
tnames = ['root', 'arm', 'hand', 'twista', 'twistb']
tbones = [dict(name=n, parent=p) for n, p in zip(tnames, (-1, 0, 1, 1, 1))]
SHARES = dict(twista=.25, twistb=.75)


def rolled(base, angle):
    """Euler angles of a rotation about the arm's X axis on top of a yaw and pitch of base."""
    from decompile53 import angle_matrix, matrix_angles
    a, b = angle_matrix((angle, 0, 0)), angle_matrix(base)
    return matrix_angles([[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] + [0] for i in range(3)])


def arm(u, baked, turned):
    own = [(0, 0, .6), (.5, 0, 0), (0, -.4, .3)] if turned else [(0, 0, 0)] * 3
    roll = [math.pi / 2 * u] + [math.pi / 2 * u * (v if baked else 0) for v in SHARES.values()]
    return [((0, 0, 0), (0, 0, 0), one), ((0, 0, 30), (.2, .3, .7), one)] + [
        ((x, 0, 0), rolled(o, a), one) for x, o, a in zip((24, 8, 16), own, roll)]


for name, turned in (('twist', False), ('turned', True)):
    rest = arm(0, False, turned)
    write_smd(src / (name + '.smd'), tbones, [rest], box(0, (0, 0, 0), 4) + sum((box(k, (6 * k, 20, 30), 3) for k in range(1, 5)), []))
    write_smd(src / (name + 'move.smd'), tbones, [arm(u, False, turned) for u in clip])
    write_smd(src / (name + 'baked.smd'), tbones, [arm(u, True, turned) for u in clip])
    thead = '$body body "%s.smd"\n' % name + ''.join('$attachment "at_%s" "%s" 0 8 0\n' % (n, n) for n in tnames[2:])
    TMOVE = '$sequence "animseq/r5c_proc/%NAME%/pmove.rseq" "{}.smd"\n'
    TWIST = '$twistbone arm hand { ' + ' '.join('%s %g' % v for v in SHARES.items()) + ' }\n'
    build(name + '_expected', thead + TMOVE.replace('{}', name + 'baked'))
    build(name + '_bones', thead + TWIST + TMOVE.replace('{}', name + 'move'))
    build(name + '_none', thead + TMOVE.replace('{}', name + 'move'))

# movement: the same walk as piecewise records and as a frame-movement stream
WALK = 120
write_smd(src / 'travel.smd', bones, [[((WALK * f / (FRAMES - 1), 0, 0), (0, 0, 0), one)] + leg(f)[1:] for f in range(FRAMES)])
for name, top, option in (('move_pieces', '$legacymovement\n', 'walkframe 30 LX LY walkframe 60 LX LY'), ('move_stream', '', 'rm')):
    build(name, top + head + '$attachment "at_root" "%s" 0 0 0\n' % bones[0]['name'] + '$sequence "animseq/r5c_proc/%NAME%/walk.rseq" { "travel.smd" ' + option + ' noautoik }\n')

report = package([str(m) for m in models], out / 'pak', 'r5c_proc', args.repak, 's3')
report['runtime_exclusions'] = []
LOCK = dict(sequences=['move'], attachments=['ankle'], cycles=[0, .1, .25, .4, .6, .75, .9])
AUTO = dict(sequences=['still'], attachments=['ankle'], cycles=[0, .5], running=True, group='auto')
PROC = dict(sequences=['pmove'], attachments=['at_' + n for n in names[3:]], cycles=[0, .1, .9, .95])
RULE = dict(LOCK, attachments=['ankle', 'thigh'])
# `iklock leg 1 0` holds the ankle's place, not its rotation
specs = dict(lock_base=dict(LOCK, group='lock', reference=True), lock_none=dict(LOCK, group='lock', must_differ=3),
             lock_seq=dict(LOCK, group='lock', tolerance=.05, angle_tolerance=180), auto_base=dict(AUTO, reference=True),
             auto_none=dict(AUTO, must_differ=3),
             lock_auto=dict(AUTO, tolerance=.05, angle_tolerance=180),
             rule_plain=dict(RULE, group='rule', reference=True), rule_unlatch=dict(RULE, group='rule', tolerance=.02),
             proc_expected=dict(PROC, group='proc', reference=True), proc_bones=dict(PROC, group='proc', tolerance=.05, angle_tolerance=.1),
             proc_none=dict(PROC, group='proc', must_differ=5))
TWISTED = dict(PROC, attachments=['at_' + n for n in tnames[2:]])
for name in ('twist', 'turned'):
    specs[name + '_expected'] = dict(TWISTED, group=name, reference=True)
    specs[name + '_bones'] = dict(TWISTED, group=name, tolerance=.05, angle_tolerance=.1)
    specs[name + '_none'] = dict(TWISTED, group=name, must_differ=5)
for m, path in zip(report['models'], models):
    if path.stem.startswith('move_'):
        m['movement'] = dict(sequence='walk', distance=WALK)
        continue
    assert m['path'] == 'mdl/r5c_proc/%s.rmdl' % path.stem, m['path']
    m['pose_compare'] = specs[path.stem]
(out / 'pak/r5c_proc.report.json').write_text(json.dumps(report, indent=2))
print(json.dumps([m['path'] for m in report['models']]), report['outputs'])
