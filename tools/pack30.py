"""Package r5studiomdl --external-assets output as an R5Flowstate mod.

R5Flowstate's server loads Season 3 models and its client Season 30 ones, so a model is packed
twice: pack54.py builds the server's RPak with RePak, and this tool converts the same staged
files (studio30.py) into an RPak and starpak for the client. Both go into a mod folder whose
preload lists load them on every map. No game or third-party binaries are bundled.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pack54
import studio30
from mdl54 import Model, SequenceAsset, asset_guid

NONE = 0xFFFFFFFF
PAGE = 0x10000


class Pak:
    """An uncompressed RPak v8 with a slab of asset heads and a slab of data, and its starpak."""

    def __init__(self, stream):
        self.stream = stream
        self.pages = []      # [slab, bytearray]; slab 0: heads (aligned to 8), 1: data (aligned to 64)
        self.pointers = []   # places that hold a (page, offset)
        self.assets = []
        self.star = bytearray(b'SRPk' + struct.pack('<I', 1) + b'\xCB' * (0x1000 - 8))
        self.entries = []

    def add(self, data, align=8, slab=1):
        """Store data; returns its (page, offset). A page is at most 64 KB unless one piece is larger."""
        page = next((k for k in range(len(self.pages) - 1, -1, -1) if self.pages[k][0] == slab), None)
        if page is not None:
            body = self.pages[page][1]
            at = len(body) + -len(body) % align
            if at + len(data) > PAGE: page = None
        if page is None:
            self.pages.append([slab, bytearray()])
            page, at = len(self.pages) - 1, 0
        body = self.pages[page][1]
        body += bytes(at - len(body)) + data
        return page, at

    def point(self, holder, field, target):
        place = (holder[0], holder[1] + field)
        struct.pack_into('<2I', self.pages[place[0]][1], place[1], *target)
        self.pointers.append(place)

    def text(self, value): return self.add(value.encode('utf-8') + b'\0', 1)

    def streamed(self, data):
        """Store a starpak entry; returns the asset row's value (path index 0 in the low bits)."""
        at = len(self.star)
        self.star += data + b'\xCB' * (-len(data) % 0x1000)
        self.entries.append((at, len(self.star) - at))
        return at

    def asset(self, kind, version, guid, head, uses=(), cpu=(NONE, 0), star=None, size=0):
        if any(a['guid'] == guid for a in self.assets): raise ValueError(f'duplicate {kind} asset {guid:#x}')
        self.assets.append(dict(kind=kind, version=version, guid=guid, head=head, uses=list(uses), cpu=cpu, star=star, size=size,
                                end=len(self.pages)))

    def build(self):
        """(rpak, starpak)"""
        index = {a['guid']: k for k, a in enumerate(self.assets)}
        users = [[] for _ in self.assets]
        references, dependents, rows = [], [], b''
        for k, a in enumerate(self.assets):
            a['first'] = len(references)
            a['inside'] = 0
            for page, at in a['uses']:
                guid, = struct.unpack_from('<Q', self.pages[page][1], at)
                references.append((page, at))
                if guid in index:
                    a['inside'] += 1
                    if k not in users[index[guid]]: users[index[guid]].append(k)
        for k, a in enumerate(self.assets):
            streamed = 0xFFFFFFFFFFFFFFFF if a['star'] is None else a['star']
            rows += struct.pack('<2Q4I2Q2H3I2HI4B4s', a['guid'], 0, *a['head'], *a['cpu'], streamed, 0xFFFFFFFFFFFFFFFF,
                                a['end'], a['inside'] + 1, len(dependents), a['first'], len(users[k]), len(a['uses']), 0,
                                a['size'], a['version'], 0, 0, 0, a['kind'].encode())
            dependents += users[k]
        alignment, sizes = (8, 64), [0, 0]
        for slab, body in self.pages: sizes[slab] += -sizes[slab] % alignment[slab] + len(body)
        path = self.stream.encode() + b'\0' if self.entries else b''
        path += bytes(-len(path) % 8)
        out = bytearray(128)
        out += path
        for slab in (0, 1): out += struct.pack('<2IQ', slab, alignment[slab], sizes[slab])
        for slab, body in self.pages: out += struct.pack('<3I', slab, alignment[slab], len(body))
        for place in sorted(self.pointers): out += struct.pack('<2I', *place)
        out += rows
        for place in references: out += struct.pack('<2I', *place)
        out += struct.pack(f'<{len(dependents)}I', *dependents)
        for _, body in self.pages: out += body
        struct.pack_into('<4s2H', out, 0, b'RPak', 8, 0)
        struct.pack_into('<Q', out, 24, len(out))
        struct.pack_into('<Q', out, 48, len(out))
        struct.pack_into('<6H6I', out, 72, len(path), 0, 2, len(self.pages), 0, 0,
                         len(self.pointers), len(self.assets), len(references), len(dependents), 0, 0)
        tail = b''.join(struct.pack('<2Q', *entry) for entry in self.entries) + struct.pack('<Q', len(self.entries))
        return bytes(out), bytes(self.star) + tail if self.entries else b''


def add_frames(pak, frames):
    """Frame assets ('asqd') of a sequence or model."""
    for _, guid, body in frames:
        head = pak.add(bytes(8), slab=0)
        pak.point(head, 0, pak.add(body, 16))
        pak.asset('asqd', 1, guid, head, size=8)


def add_sequence(pak, source, rig, name):
    data, frames, layers = studio30.sequence(SequenceAsset(source, rig), name)
    add_frames(pak, frames)
    head = pak.add(bytes(64), slab=0)
    place = pak.add(data, 16)
    pak.point(head, 0, place)
    pak.point(head, 8, pak.text(name))
    pak.asset('aseq', 14, asset_guid(name), head, [(place[0], place[1] + at) for at in [f[0] for f in frames] + layers], size=64)


def add_rig(pak, rig, name, sequences):
    head = pak.add(bytes(40), slab=0)
    pak.point(head, 0, pak.add(studio30.rig(rig, name), 16))
    pak.point(head, 8, pak.text(name))
    studio30.short(len(sequences), 'sequence count')
    struct.pack_into('<2H', pak.pages[head[0]][1], head[1] + 16, 0, len(sequences))
    place = pak.add(struct.pack(f'<{len(sequences)}Q', *map(asset_guid, sequences)))
    pak.point(head, 24, place)
    pak.asset('arig', 7, asset_guid(name), head, [(place[0], place[1] + 8 * k) for k in range(len(sequences))], size=40)


def add_model(pak, source, name, rigs):
    source = Path(source)
    model = Model(source, 's3')
    group = studio30.read_vg(source.with_suffix('.vg').read_bytes(), packed=True, complex_weights=bool(model.get('I', 0x9C) & 0x4000))
    data, frames, textures, vertices = studio30.model(model, name, group, bool(rigs))
    add_frames(pak, frames)
    phy = studio30.physics(source.with_suffix('.phy').read_bytes()) if model.get('i', 0x1DC) else b''
    head = pak.add(bytes(96), slab=0)
    cpu = pak.add(struct.pack('<Q2I', 0, len(phy), len(data)), 16)
    if phy: pak.point(cpu, 0, pak.add(phy, 16))
    place = pak.add(data, 64)
    pak.point(head, 0, place)
    pak.point(head, 8, pak.text(name))
    stored = pak.streamed(vertices)
    page = pak.pages[head[0]][1]
    low, high = (model.get('3f', 0x60 + at) for at in (12, 24))
    struct.pack_into('<I6f', page, head[1] + 44, len(vertices) + -len(vertices) % 0x1000, *low, *(y - x for x, y in zip(low, high)))
    uses = [(place[0], place[1] + at) for at in textures + [f[0] for f in frames]]
    # the vertices are in the pak as well: the streamed copy alone draws after its first load
    pak.point(head, 24, pak.add(vertices, 16))
    if rigs:
        struct.pack_into('<I', page, head[1] + 40, len(rigs))
        listed = pak.add(struct.pack(f'<{len(rigs)}Q', *map(asset_guid, rigs)))
        pak.point(head, 32, listed)
        uses += [(listed[0], listed[1] + 8 * k) for k in range(len(rigs))]
    pak.asset('mdl_', 20, asset_guid(name), head, uses, cpu, stored, 96)


def preload(key, name): return f'{key}:\n[\n    "{name}.rpak"\n]\n'


def package(models, output, mod_id, name, repak, *, installed_animrigs=(), retail_paths=False, title=None):
    match = re.fullmatch(r'([A-Za-z][A-Za-z0-9]{0,30})\.([A-Za-z][A-Za-z0-9]{0,30})', mod_id)
    if not match: raise ValueError('the mod id has the form Author.Mod')
    if not re.fullmatch(r'[a-z0-9][a-z0-9_]{0,30}', name): raise ValueError('invalid pak name')
    author, mod = match.groups()
    name = f'{author}_{mod}__{name}'.lower()   # a mod may preload only paks that start with its id
    if len(name) > 63: raise ValueError('the pak name is too long')
    output = Path(output).resolve()
    server = pack54.package(models, output / 'server', name, repak, 's3', installed_animrigs=installed_animrigs, retail_paths=retail_paths)
    staged = output / 'server' / 'sources'
    pak = Pak(f'paks\\Win64\\{name}.starpak')
    built = json.loads((output / 'server' / f'{name}.json').read_text())['files']
    lists = {entry['_path']: entry for entry in built}
    for item in server['models']:
        rig = Model(staged / item['rig'], 's3')
        listed = lists[item['rig']]['$sequences']
        for path in listed: add_sequence(pak, staged / path, rig, path)
        add_rig(pak, rig, item['rig'], listed)
        add_model(pak, staged / item['path'], item['path'], lists[item['path']]['$animrigs'])
    client, star = pak.build()
    folder = output / f'{author}-{mod}'
    if folder.exists(): shutil.rmtree(folder)
    files = {
        f'paks/Win64/{name}.rpak': client, f'paks/Win64/{name}.starpak': star,
        'paks/Win64/preload.rson': preload('LevelPaks', name).encode(),
        f'paks/Win64_server/{name}.rpak': (output / 'server' / f'{name}.rpak').read_bytes(),
        'paks/Win64_server/preload.rson': preload('Paks', name).encode(),
        'mod.vdf': (f'"mod"\n{{\n\t"author"\t\t"{author}"\n\t"name"\t\t\t"{title or mod}"\n\t"id"\t\t\t"{mod_id}"\n'
                    f'\t"description"\t"Models compiled with r5studiomdl."\n\t"version"\t\t"1.0.0"\n\t"realm"\t\t\t"both"\n}}\n').encode()}
    for path, data in files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    report = dict(mod=mod_id, pak=name, models=server['models'], files={k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
                  tools={p.name: pack54.sha(p) for p in (Path(__file__), Path(studio30.__file__), Path(pack54.__file__))})
    (output / f'{name}.flowstate.json').write_text(json.dumps(report, indent=2) + '\n')
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('models', nargs='+', help='.rmdl files written by r5studiomdl --target s3 --external-assets')
    p.add_argument('--repak', required=True)
    p.add_argument('--mod-id', required=True, help='Author.Mod')
    p.add_argument('--name', default='models', help='last part of the pak name (default: models)')
    p.add_argument('--title', help='name shown for the mod (default: the Mod part of the id)')
    p.add_argument('--out', required=True)
    p.add_argument('--installed-animrig', action='append', default=[], help='as in pack54.py')
    p.add_argument('--retail-paths', action='store_true', help='as in pack54.py')
    a = p.parse_args()
    if a.title and not re.fullmatch(r'[^"\\\r\n]{1,64}', a.title): p.error('the title has characters that mod.vdf cannot hold')
    try:
        print(json.dumps(package(a.models, a.out, a.mod_id, a.name, a.repak, installed_animrigs=a.installed_animrig,
                                 retail_paths=a.retail_paths, title=a.title), indent=2))
    except (OSError, ValueError, pack54.subprocess.SubprocessError) as error: p.exit(1, str(error) + '\n')


if __name__ == '__main__': main()
