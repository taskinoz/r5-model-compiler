"""In-game checks for R5Flowstate: build a test mod, and judge the log of a run.

The R5Reloaded test models (tools/build_r5r_*_test.py) are packed for Flowstate with the checks
that came with them. `build` writes the mod; its client script samples poses and jiggle bones
and traces against the props, and sends the numbers to the server, because Flowstate's client
writes no script log (it does log the command that carries them). Start the game with any harness that runs a dedicated server and a client
with the mod enabled, in a copy of the install. `judge` reads the server's log.

  python tools/ingame30.py build --repak RePak.exe --out test-output/flowstate REPORT.report.json [...]
  python tools/ingame30.py judge --out test-output/flowstate CLIENT_LOG SERVER_LOG [--r5r-log LOG]
"""
import argparse
import json
import math
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingame54
from mdl54 import Model
from pack30 import package

MOD = 'RFive.CompilerTest'
FOLDER = MOD.replace('.', '_').lower()     # a mod's scripts belong in a folder named after its id
# stock materials of the Season 30 client, for test models whose own material it does not have
SKINNED, STATIC = 0x734EC4B553E97EF3, 0xDE0319CD73ADB1BB
CHECKS = ('pose_compare', 'jiggle_probe')


def client_functions(models):
    """The pose and jiggle probes of ingame54.py, with their output sent to the server."""
    with tempfile.TemporaryDirectory() as scratch:
        ingame54.write_probe(scratch, models)
        text = next(Path(scratch).rglob('r5c_visual.nut')).read_text()
    out = []
    for name in ('R5C_PoseOne', 'R5C_PoseSamples', 'R5C_JiggleSamples'):
        start = re.search(rf'^void function {name}\(', text, re.M).start()
        end = text.index('\n}', start) + 2
        out.append(text[start:end].replace('print( ', 'R5C_Tell( '))
    return '\n'.join(out)


def scripts(models, traces, controls=(), weapon=None):
    """(server script, client script)"""
    literal = lambda value: json.dumps(value)
    callback = f'CodeCallback_{MOD.replace(".", "_")}_ModInit'
    server = [f'global function {callback}', '#if SERVER', f'void function {callback}()', '{']
    server += [f'  PrecacheModel( $"{path}" )' for path in [m['path'] for m in models] + [m['drop_like'] for m in models if m.get('drop_like')] + list(controls)]
    server += ['  AddClientCommandCallback( "r5c_tell", R5C_Told )', '  AddCallback_EntitiesDidLoad( R5C_Start )', '  Warning( "R5C_INIT" )', '}',
               'void function R5C_Start() { thread R5C_Spawn() }',
               'void function R5C_Spawn()', '{',
               '  while ( GetPlayerArray().len() == 0 || !IsAlive( GetPlayerArray()[0] ) )', '    wait 0.5',
               '  wait 2.0',
               '  vector base = GetPlayerArray()[0].GetOrigin() + <2600, 0, 1200>',
               '  entity prop']
    columns = 8
    solid = [path for path, _ in traces]
    for k, m in enumerate(models):
        place = f'base + <0, {(k % columns - (columns - 1) / 2) * 60:.1f}, {(k // columns) * -60:.1f}>'
        server += [f'  prop = CreatePropDynamic( $"{m["path"]}", {place}, <0, 0, 0> )', f'  Warning( "R5C_SPAWN {k} " + prop.GetOrigin() )']
        if m['path'] in solid:
            server += [f'  prop = CreatePropDynamic( $"{m["path"]}", base + <600, {solid.index(m["path"]) * 200 - 400}, 0>, <0, 0, 0>, SOLID_VPHYSICS )', '  prop.SetScriptName( "r5c_solid" )']
        label = ingame54.play_label(m, m['animated_sequences'][0]) if m.get('animated_sequences') else None
        if label: server.append(f'  Warning( "R5C_SEQUENCE {k} " + prop.LookupSequence( {literal(label)} ) ); if ( prop.LookupSequence( {literal(label)} ) >= 0 ) prop.Anim_PlayOnly( {literal(label)} )')
    for k, path in enumerate(controls):  # stock models: what the engine does with its own data
        server.append(f'  prop = CreatePropDynamic( $"{path}", base + <-60, {k * 60 - 30}, -180>, <0, 0, 0>, SOLID_VPHYSICS ); prop.SetScriptName( "r5c_control" )')
    server += ['  Warning( "R5C_SPAWNED" )', '  thread R5C_Physics()', *(['  thread R5C_Weapon()'] if weapon else []), '}']
    # physics props fall 160 units to the floor beside the player; ragdolls start there
    server += ['void function R5C_Physics()', '{', '  entity player = GetPlayerArray()[0]', '  vector spot = player.GetOrigin() + <150, 0, 40>',
               '  TraceResults g = TraceLine( spot, spot - <0, 0, 400>, [player], TRACE_MASK_SOLID, TRACE_COLLISION_GROUP_NONE )',
               '  vector floor = g.endPos', '  entity prop', '  float started']
    for k, m in enumerate(models):
        # drop_like: a stock model whose own resting height is the expected one
        for name, path in [(k, m['path'])] * len(m.get('physics_drops', [])) + [(f'{k}c', p) for p in [m.get('drop_like')] if p]:
            server += [f'  prop = CreatePropPhysics( $"{path}", floor + <0, 0, 160>, <0, 0, 0> )', '  prop.SetScriptName( "r5c_drop" )', '  wait 5.0',
                       f'  if ( IsValid( prop ) ) {{ Warning( format( "R5C_DROP {name} %.3f %.3f", prop.GetOrigin().z - floor.z, Length( prop.GetVelocity() ) ) ); prop.Destroy() }}',
                       '  wait 0.3']
        if m.get('ragdoll'):
            server += [f'  prop = CreatePropDynamic( $"{m["path"]}", floor + <0, 0, 60>, <0, 0, 0>, SOLID_VPHYSICS )', '  wait 1.0', '  prop.BecomeRagdoll( <0, 0, 0>, false )',
                       '  started = Time()', '  while ( IsValid( prop ) && Time() - started < 3.0 ) wait 0.1',
                       f'  Warning( "R5C_RAGDOLL {k} " + ( IsValid( prop ) ? 0 : 1 ) )', '  wait 5.0']
    server += ['  Warning( "R5C_PHYSICS_DONE" )', '}']
    if weapon:
        server += ['void function R5C_Weapon()', '{', '  wait 25.0', '  entity player = GetPlayerArray()[0]', '  TakeAllWeapons( player )',
                   f'  entity weapon = player.GiveWeapon( "{weapon}", WEAPON_INVENTORY_SLOT_PRIMARY_0, [] )',
                   '  player.SetActiveWeaponBySlot( eActiveInventorySlot.mainHand, WEAPON_INVENTORY_SLOT_PRIMARY_0 )',
                   '  if ( IsValid( weapon ) ) weapon.SetWeaponPrimaryClipCount( maxint( 1, weapon.GetWeaponPrimaryClipCountMax() - 1 ) )',
                   '  Warning( "R5C_WEAPON " + ( IsValid( weapon ) ? 1 : 0 ) )', '}']
    server += [
               'void function R5C_Told( entity player, array<string> args )', '{',
               '  string line = ""', '  foreach ( string a in args ) line += ( line == "" ? "" : " " ) + a',
               '  foreach ( string part in split( line, "|" ) ) printt( "R5C_LINE " + strip( part ) )', '}', '#endif']
    client = [f'global function {callback}', f'global function Client{callback}', '#if CLIENT',
              'struct { bool registered = false, bool started = false, array<string> lines, bool closed = false } file',
              f'void function {callback}() {{ R5C_Register() }}', f'void function Client{callback}() {{ R5C_Register() }}',
              'void function R5C_Register()', '{', '  if ( file.registered ) return', '  file.registered = true',
              '  AddCallback_LocalClientPlayerSpawned( R5C_Spawned )', '}',
              'void function R5C_Spawned( entity player )', '{', '  if ( file.started ) return', '  file.started = true',
              '  thread R5C_Send()', '  thread R5C_Run()', '}',
              'void function R5C_Tell( string line )', '{', '  file.lines.append( strip( line ) )', '}',
              # the server takes few client commands a second, so lines are sent together
              'void function R5C_Send()', '{', '  while ( true )', '  {', '    string text = ""',
              '    while ( file.lines.len() > 0 && text.len() + file.lines[0].len() < 380 )',
              '      text += file.lines.remove( 0 ) + " | "',
              '    if ( text != "" ) GetLocalClientPlayer().ClientCommand( "r5c_tell " + text )',
              '    wait 0.12', '  }', '}',
              client_functions(models),
              'void function R5C_Run()', '{', '  wait 5.0', '  R5C_Tell( "R5C_CLIENT" )']
    if any(m.get('pose_compare') for m in models): client += ['  waitthread R5C_PoseSamples()']
    if any(m.get('jiggle_probe') for m in models): client += ['  waitthread R5C_JiggleSamples()']
    client += ['  waitthread R5C_Traces()', '  waitthread R5C_Movement()', *(['  waitthread R5C_View()'] if weapon else []), '  R5C_Tell( "R5C_ALL_DONE" )', '}',
               'void function R5C_Movement()', '{', '  entity player = GetLocalClientPlayer()', '  vector start = player.GetOrigin() + <2600, 0, 900>', '  entity prop', '  Attachment place', '  float length']
    for k, m in enumerate(models):
        if not m.get('movement'): continue
        label = ingame54.play_label(m, next(j for j, s in enumerate(m['sequences']) if s.endswith('/' + m['movement']['sequence'] + '.rseq')))
        # a client-side prop is not carried along by its sequence; this function includes the movement
        client += [f'  prop = CreateClientSidePropDynamic( start, <0, 0, 0>, $"{m["path"]}" )',
                   f'  length = prop.GetSequenceDuration( {literal(label)} )',
                   '  for ( int n = 0; n <= 12; n++ )', '  {',
                   f'    place = prop.Anim_GetAttachmentAtTime( {literal(label)}, "at_root", length * n / 12.0 )',
                   f'    R5C_Tell( format( "R5C_MOVE {k} %.5f %.4f %.4f", n / 12.0, Distance( place.position, start ), length ) )', '  }', '  prop.Destroy()']
    client += ['}']
    if weapon:
        client += ['void function R5C_View()', '{', '  entity player = GetLocalClientPlayer()', '  wait 30.0',
                   '  player.ClearMenuCameraEntity()', '  wait 2.0',  # a harness camera would hide the viewmodel
                   '  for ( int n = 0; n < 4; n++ )', '  {', '    entity weapon = player.GetActiveWeapon( eActiveInventorySlot.mainHand )',
                   '    entity view = IsValid( weapon ) ? weapon.GetWeaponViewmodel() : null',
                   '    if ( IsValid( view ) ) R5C_Tell( "R5C_VIEW " + string( view.GetModelName() ) + " " + view.GetCurrentSequenceName() )',
                   '    else R5C_Tell( "R5C_VIEW none none" )',
                   '    player.ClientCommand( "screenshot r5c_weapon_" + n )', '    wait 1.5', '  }', '}']
    client += [
               'void function R5C_Traces()', '{', '  entity player = GetLocalClientPlayer()', '  TraceResults r']
    client += ['  array<entity> props = GetEntArrayByScriptName( "r5c_solid" )', '  R5C_Tell( "R5C_SOLIDS " + props.len() )', '  foreach ( entity prop in props )', '  {',
               '    vector o = prop.GetOrigin()', '    string name = string( prop.GetModelName() ).tolower()']
    for k, (path, tests) in enumerate(traces):
        client += [f'    if ( name.find( {literal(Path(path).stem.lower() + ".rmdl")} ) != -1 )', '    {']
        for n, (start, end, _, detail) in enumerate(tests):
            point = lambda v: '<' + ', '.join(f'{x:.4f}' for x in v) + '>'
            client += [f'      r = TraceLine{"HighDetail" if detail else ""}( o + {point(start)}, o + {point(end)}, [player], TRACE_MASK_SOLID, TRACE_COLLISION_GROUP_NONE )',
                       f'      R5C_Tell( format( "R5C_TRACE {k} {n} %.5f %d", r.fraction, r.hitEnt == prop ? 1 : 0 ) )']
        client += ['    }']
    client += ['  }', '  foreach ( entity prop in GetEntArrayByScriptName( "r5c_control" ) )', '  {', '    vector o = prop.GetOrigin()']
    for detail in ('', 'HighDetail'):
        client += [f'    r = TraceLine{detail}( o + <-60, 0, 0>, o + <60, 0, 0>, [player], TRACE_MASK_SOLID, TRACE_COLLISION_GROUP_NONE )',
                   f'    R5C_Tell( format( "R5C_CONTROL {detail or "Ordinary"} %.5f %d ", r.fraction, r.hitEnt == prop ? 1 : 0 ) + string( prop.GetModelName() ) )']
    client += ['  }']
    client += ['}', '#endif']
    return '\n'.join(server) + '\n', '\n'.join(client) + '\n'


def patch_materials(path, known):
    """Point materials that the client lacks at a stock one (test copies only)."""
    model = Model(path, 's3')
    data = bytearray(Path(path).read_bytes())
    for material in {m['guid']: m for m in model.materials if m['guid'] not in known}.values():
        stock = STATIC if material['name'].replace('\\', '/').lower().endswith('rgdp') else SKINNED
        old, new = struct.pack('<Q', material['guid']), struct.pack('<Q', stock)
        if data.count(old) != sum(m['guid'] == material['guid'] for m in model.materials): raise ValueError(f'{path}: a material GUID is elsewhere in the file')
        data = data.replace(old, new)
    Path(path).write_bytes(data)


def build(args):
    out = Path(args.out).resolve()
    inputs = out / 'inputs'
    if inputs.exists(): shutil.rmtree(inputs)
    known = {SKINNED, STATIC} | {int(x, 0) for x in args.known_material}
    models, files = [], []
    for report in map(Path, args.reports):
        data = json.loads(report.read_text())
        # the compiled file of a packaged model is in the report's inputs, in the models' order
        compiled = [Path(p) for p in data['inputs'] if p.endswith('.rmdl')]
        if len(compiled) != len(data['models']): raise ValueError(f'{report}: models and inputs differ')
        for entry, source in zip(data['models'], compiled):
            if args.only and not any(x in entry['path'] for x in args.only) or any(x in entry['path'] for x in args.skip): continue
            folder = inputs / f'{len(files)}'
            folder.mkdir(parents=True)
            for part in source.parent.glob(source.stem + '.*'): shutil.copyfile(part, folder / part.name)
            patch_materials(folder / source.name, known)
            files.append(folder / source.name)
            models.append(entry)
    report = package(files, out, MOD, 'test', args.repak, title='R5C compiler test', installed_animrigs=args.installed_animrig)
    fresh = {m['path']: m for m in report['models']}
    for entry in models: entry.update({k: v for k, v in fresh[entry['path']].items()})
    # client traces against the authored boxes
    traces = []
    for entry, file in zip(models, files):
        if not entry.get('collision_traces') or entry.get('collision_sequence'): continue
        model = Model(file, 's3')
        traces.append((entry['path'], list(box_traces(model))))
    server, client = scripts(models, traces, args.control, args.weapon)
    root = out / MOD.replace('.', '-') / 'scripts/vscripts'
    (root / FOLDER).mkdir(parents=True)
    (root / FOLDER / 'sv_r5c_test.nut').write_text(server)
    (root / FOLDER / 'cl_r5c_test.nut').write_text(client)
    (root / 'scripts.rson').write_text(f'When: "SERVER"\nScripts:\n[\n\t{FOLDER}/sv_r5c_test.nut\n]\nWhen: "CLIENT"\nScripts:\n[\n\t{FOLDER}/cl_r5c_test.nut\n]\n')
    (out / 'checks.json').write_text(json.dumps(dict(models=models, traces=traces, weapon=args.weapon), indent=1))
    print(json.dumps(dict(mod=str(out / MOD.replace('.', '-')), models=[m['path'] for m in models], traces=len(traces))))


def box_traces(model):
    """Vertical traces over the bounds: through the top at the centre, and beside the model. Ordinary
    traces follow the collision block's physics entry; high-detail ones follow its render entry and,
    where there is none, the physics entry (as on stock models: see the control traces)."""
    low, high = model.get('3f', 0x6C), model.get('3f', 0x78)
    x, y = (sum(pair) / 2 for pair in list(zip(low, high))[:2])
    top, bottom = high[2] + 50, low[2] - 50
    roles = model.get('2h', 0x218) if model.get('i', 0x214) > 0 else (-1, -1)
    for detail, role in enumerate((roles[0], max(roles))):
        yield (x, y, top), (x, y, bottom), 50 / (top - bottom) if role >= 0 else None, detail
        yield (high[0] + 5, y, top), (high[0] + 5, y, bottom), None, detail


def judge(args):
    checks = json.loads((Path(args.out) / 'checks.json').read_text())
    models, text = checks['models'], '\n'.join(Path(p).read_text(encoding='utf-8', errors='replace') for p in args.logs)
    lines = '\n'.join(x.strip() for sent in re.findall(r'r5c_tell ([^"\r\n]*)', text) for x in sent.split('|'))
    failures, result = [], {}
    spawned = {int(k) for k in re.findall(r'R5C_SPAWN (\d+)', text)}
    failures += [f'{m["path"]}: not spawned by the server' for k, m in enumerate(models) if k not in spawned]
    found = {int(k): int(v) for k, v in re.findall(r'R5C_SEQUENCE (\d+) (-?\d+)', text)}
    failures += [f'{m["path"]}: the server lacks its sequence' for k, m in enumerate(models) if m.get('animated_sequences') and found.get(k, -1) < 0]
    if 'R5C_ALL_DONE' not in lines: failures.append('the client probe did not finish')
    # installed models that served as references in R5Reloaded are not in this pak
    grouped = lambda m: m['pose_compare'].get('reference') or any(
        r.get('pose_compare', {}).get('reference') and r['pose_compare'].get('group') == m['pose_compare'].get('group') for r in models)
    poses = [dict(m) if m.get('pose_compare') and grouped(m) else {k: v for k, v in m.items() if k != 'pose_compare'} for m in models]
    if any(m.get('pose_compare') for m in models):
        result['pose'] = ingame54.summarize_pose(lines, poses)
        failures += result['pose'].pop('failures')
    if any(m.get('jiggle_probe') for m in models):
        result['jiggle'] = ingame54.summarize_jiggle(lines, models)
        failures += result['jiggle'].pop('failures')
        for value in result['jiggle']['models'].values(): value.pop('trace', None)
    hits = {(int(a), int(b)): (float(c), int(d)) for a, b, c, d in re.findall(r'R5C_TRACE (\d+) (\d+) (\S+) (\d)', lines)}
    for k, (path, tests) in enumerate(checks['traces']):
        for n, (_, _, expected, _) in enumerate(tests):
            got = hits.get((k, n))
            good = got is not None and (got[1] == 0 if expected is None else got[1] == 1 and abs(got[0] - expected) < 0.005)
            if not good: failures.append(f'{path}: client trace {n} gave {got}, expected {expected}')
    result['traces'] = len(hits)
    drops = {k: (float(z), float(v)) for k, z, v in re.findall(r'R5C_DROP (\d+c?) (\S+) ([\d.]+)', text)}
    ragdolls = {int(k): gone == '1' for k, gone in re.findall(r'R5C_RAGDOLL (\d+) (\d)', text)}
    moves = {}
    for k, cycle, distance in re.findall(r'R5C_MOVE (\d+) (\S+) ([\d.]+)', lines): moves.setdefault(int(k), []).append((float(cycle), float(distance)))
    for k, m in enumerate(models):
        for _, height in m.get('physics_drops', []):
            if m.get('drop_like'): height = drops.get(f'{k}c', (math.inf, 0))[0]
            got = drops.get(str(k))
            if got is None: failures.append(f'{m["path"]}: no physics result')
            elif not abs(got[0] - height) <= 2 or got[1] > 1: failures.append(f'{m["path"]}: rests at {got}, expected {height}')
        if m.get('ragdoll') and not ragdolls.get(k): failures.append(f'{m["path"]}: did not become a ragdoll')
        if m.get('movement'):
            worst = max((abs(d - cycle * m['movement']['distance']) for cycle, d in moves.get(k, [])), default=None)
            far = max((d for _, d in moves.get(k, [])), default=0)
            result.setdefault('movement', {})[m['path']] = dict(samples=len(moves.get(k, [])), farthest=far, worst=worst)
            if worst is None or worst > .5 or far < 20: failures.append(f'{m["path"]}: movement off by {worst}, farthest {far}')
    result.update(drops={models[int(k.rstrip('c'))]['drop_like' if k.endswith('c') else 'path']: v for k, v in drops.items()}, ragdolls={models[k]['path']: v for k, v in ragdolls.items()})
    if checks.get('weapon'):
        result['viewmodel'] = re.findall(r'R5C_VIEW (\S+) (\S+)', lines)
        if not any(path.lower() in {m['path'].lower() for m in models} for path, _ in result['viewmodel']): failures.append('the test viewmodel was not in use')
    result['control_traces'] = [dict(kind=a, fraction=float(b), hit=c == '1', model=d) for a, b, c, d in re.findall(r'R5C_CONTROL (\w+) (\S+) (\d) ([\w./]+)', lines)]
    if args.r5r_log: result['against_r5r'] = against(lines, Path(args.r5r_log).read_text(errors='replace'), models, json.loads(Path(args.r5r_checks).read_text())['models'], failures)
    result.update(passed=not failures, failures=failures)
    print(json.dumps(result, indent=2))
    (Path(args.out) / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    return 0 if not failures else 1


def samples(text, models):
    out = {}
    for i, label, c, name, *v in re.findall(r'R5C_POSE (\d+) (\S+) (\S+) (\S+) (\S+) (\S+) (\S+) (\S+) (\S+) (\S+)', text):
        if int(i) < len(models): out[(models[int(i)]['path'], label.rsplit('/', 1)[-1], round(float(c), 4), name)] = [float(x) for x in v]
    return out


def against(lines, log, models, r5r_models, failures):
    """The same samples in the R5Reloaded client, as absolute values."""
    a, b = samples(lines, models), samples(log, r5r_models)
    shared = sorted(set(a) & set(b))
    worst = [0., 0.]
    for key in shared:
        d, r = math.dist(a[key][:3], b[key][:3]), ingame54.rotation_difference(a[key][3:], b[key][3:])
        worst = [max(worst[0], d), max(worst[1], r)]
        if d > .02 or r > .1: failures.append(f'{" ".join(map(str, key))}: {d:.4f} in and {r:.4f} degrees from R5Reloaded')
    if not shared: failures.append('no sample is in both logs')
    return dict(shared=len(shared), max_origin_error=worst[0], max_angle_error=worst[1])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='action', required=True)
    b = sub.add_parser('build')
    b.add_argument('reports', nargs='+')
    b.add_argument('--repak', required=True)
    b.add_argument('--out', required=True)
    b.add_argument('--only', action='append', default=[], help='only models whose path contains this')
    b.add_argument('--skip', action='append', default=[], help='leave out models whose path contains this')
    b.add_argument('--known-material', action='append', default=[], help='GUID of another material that the client has')
    b.add_argument('--weapon', help='script name of a weapon whose viewmodel is the test model (edit its script in the isolated copy)')
    b.add_argument('--installed-animrig', action='append', default=[], help='as in pack54.py')
    b.add_argument('--control', action='append', default=[], help='stock model to spawn and trace beside the test models')
    j = sub.add_parser('judge')
    j.add_argument('logs', nargs='+')
    j.add_argument('--out', required=True)
    j.add_argument('--r5r-log')
    j.add_argument('--r5r-checks', help='report.json of the pak that the R5Reloaded log is from')
    a = p.parse_args()
    return build(a) if a.action == 'build' else judge(a)


if __name__ == '__main__': sys.exit(main())
