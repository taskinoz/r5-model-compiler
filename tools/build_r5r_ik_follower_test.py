"""Build and package the S3 IK-rule and bone-follower test for R5R.

Writes test-output/r5r-ik: a leg (hip, knee, foot) and a target bone, playing the same
clip with different IK rules.
- plain: no rules (the reference).
- footstep, part, wrap: footstep rules over the whole clip, over part of it and across
  its loop point. On level ground the compiler's errors must leave the pose as plain.
  (Retail studiomdl's wrapped rules are one frame behind after the loop point, and so is
  this compiler, so wrap is allowed one frame of this foot's motion.)
- slope, slope_shifted: the footstep rule on sloping ground, where the client tilts the
  foot to the ground and offsets it along the ground's normal by the stored height. The
  second has 6 inches added to each stored height and must differ, which shows that the
  client reads the stream (on level ground the two would look the same).
- touch: the S3 client reads the errors of footstep rules only, so a touch rule puts the
  foot exactly on its target bone.
It also holds two collision props, `follow` and `nofollow`: a box on a bone that the idle
sequence holds 40 inches above its bind pose, with and without $bonefollower. Their
traces are recorded.

usage: python tools/build_r5r_ik_follower_test.py --repak <repak.exe>
       python tools/ingame54.py --game ... --runtime ... --pak test-output/r5r-ik/pak/r5c_ik.rpak --pose --collision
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
from mdl54 import Model, SequenceAsset  # noqa: E402
from pack54 import package  # noqa: E402

out = root / 'test-output/r5r-ik'
src = out / 'sources'
src.mkdir(parents=True, exist_ok=True)
compiled = out / 'compiled'
compiled.mkdir(exist_ok=True)

FRAMES = 200  # three error sections
one = (1, 1, 1)
bones = [dict(name='root', parent=-1), dict(name='hip', parent=0), dict(name='knee', parent=1), dict(name='foot', parent=2),
         dict(name='target', parent=0)]


def pose(f):
    s = math.sin(2 * math.pi * f / (FRAMES - 1))
    return [((0, 0, 0), (0, 0, 0), one), ((0, 0, 36), (0, -.5 + .2 * s, .1 * s), one), ((0, 0, -20), (0, .9 + .2 * s, 0), one),
            ((0, 0, -18), (0, -.3 * s, .2 * s), one), ((8 + 3 * s, 2 * s, 3), (0, 0, .5 * s), one)]


def box(bone, center, half):
    v = [tuple(center[a] + (half if i >> a & 1 else -half) for a in range(3)) for i in range(8)]
    faces = ((0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4), (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5))
    return [('test/material', [(v[i], (0, 0, 1), (0, 0), [(bone, 1.0)]) for i in f]) for f in faces]


write_smd(src / 'mesh.smd', bones, [pose(0)], box(0, (0, 0, 36), 2) + box(3, (0, 0, 2), 2) + box(4, (8, 0, 3), 1))
write_smd(src / 'move.smd', bones, [pose(f) for f in range(FRAMES)])
head = ('$origin 0 0 0 -90\n$body body "mesh.smd"\n$ikchain leg foot links hip knee foot\n'
        '$attachment "toe" "foot" 6 0 0 rotate 0 0 0\n$attachment "shin" "knee" 0 0 -5 rotate 0 0 0\n'
        '$attachment "mark" "target" 6 0 0 rotate 0 0 0\n')
skin = Model(next((root / 'test-output/s3-raw').rglob('pilot_light_wraith.rmdl')), 's3').materials[0]
skin_name = skin['name'].replace(chr(92), '/')


def build(name, qc):
    path = src / (name + '.qc')
    path.write_text('$modelname "r5c_ik/%s.rmdl"\n' % name + qc + '$renamematerial "test/material" "%s"\n' % skin_name)
    model = compiled / (name + '.rmdl')
    cmd = [args.compiler, '--target', 's3', '--external-assets', '-quiet', '-o', str(model), '--packed-positions',
           '--material-guid', '%s=%016x' % (skin_name, skin['guid']), '--material-type', skin_name + '=sknp', str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert not r.returncode, r.stdout + r.stderr
    return model


last = FRAMES - 1
SEQUENCE = head + '$sequence "animseq/r5c_ik/%s/move.rseq" "move.smd" noautoik '
FOOTSTEP = 'ikrule leg footstep range 0 0 %d %d contact 50' % (last, last)
models = []
for name, rule in (('plain', ''), ('touch', 'ikrule leg touch target'), ('footstep', FOOTSTEP),
                   ('part', 'ikrule leg footstep range 30 50 130 150 contact 60'),
                   ('wrap', 'loop ikrule leg footstep range 150 170 220 240 contact 180'), ('slope', FOOTSTEP)):
    models.append(build(name, SEQUENCE % name + rule + '\n'))
# the slope rule's own stream, 6 inches higher
rig = Model(models[-1].with_suffix('.rrig'), 's3')
asset = next(a for a in (SequenceAsset(p, rig) for p in sorted(compiled.glob('slope.seq*.rseq'))) if 'move' in a.name)
stream = asset.ik_errors(asset.sequences[0]['animations'][0], 0)
rows = [' '.join(map(repr, stream['scales']))]
rows += [' '.join('%.6f' % v for v in (s[0], s[1], s[2] + 6, *s[3:])) for s in stream['samples']]
(src / 'shifted.txt').write_text('\n'.join(rows) + '\n')
models.append(build('slope_shifted', SEQUENCE % 'slope_shifted' + FOOTSTEP + ' errors "shifted.txt"\n'))

# followers
fbones = [dict(name='base', parent=-1), dict(name='lift', parent=0)]
write_smd(src / 'fmesh.smd', fbones, [[((0, 0, 0), (0, 0, 0), one), ((0, 0, 20), (0, 0, 0), one)]], box(0, (0, 0, 2), 2) + box(1, (0, 0, 20), 10))
write_smd(src / 'fphys.smd', fbones, [[((0, 0, 0), (0, 0, 0), one), ((0, 0, 20), (0, 0, 0), one)]], box(1, (0, 0, 20), 10))
write_smd(src / 'fidle.smd', fbones, [[((0, 0, 0), (0, 0, 0), one), ((0, 0, 60), (0, 0, 0), one)]] * 2)
fqc = '$origin 0 0 0 -90\n$body body "fmesh.smd"\n$sequence "animseq/r5c_ik/%s/idle.rseq" "fidle.smd" loop\n$collisionjoints "fphys.smd" { $mass 50 }\n'
models.append(build('follow', fqc % 'follow' + '$bonefollower "lift"\n'))
models.append(build('nofollow', fqc % 'nofollow'))
names = [m.stem for m in models]

report = package([str(m) for m in models], out / 'pak', 'r5c_ik', args.repak, 's3')
report['runtime_exclusions'] = []
spec = dict(sequences=['move'], attachments=['toe', 'shin', 'mark'], cycles=[0, .15, .33, .34, .5, .75, .9])
for m, name in zip(report['models'], names):
    assert m['path'] == 'mdl/r5c_ik/%s.rmdl' % name, m['path']
    if 'follow' in name:
        m['collision_sequence'] = 'idle'
        m['collision_traces'] = [[0, 0, 70 if name == 'follow' else None], [40, 0, None]]
    else:
        group = 'slope' if 'slope' in name else 'level'
        expect = {'touch': {'coincide': [['toe', 'mark']]}, 'slope_shifted': {'must_differ': 2},
                  'wrap': {'tolerance': .05, 'angle_tolerance': .15}}.get(name, {})
        m['pose_compare'] = dict(spec, ground=group, group=group, reference=name in ('plain', 'slope'), **expect)
(out / 'pak/r5c_ik.report.json').write_text(json.dumps(report, indent=2))
print(json.dumps([m['path'] for m in report['models']]), report['outputs'])
