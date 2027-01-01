"""Season 30 studio data (R5Flowstate's client): writer from this compiler's S3 output, and reader.

The compiler writes the S3 form. R5Flowstate's server loads that form as it is, and its client
loads the form of Apex Season 30, whose records are smaller and whose offsets are 16 bits. This
module turns S3 studio data, rigs, sequences, physics, collision and vertex groups into that
form, and reads it back. `pack30.py` packs the result. Layouts were measured on the assets that
R5Flowstate ships in both forms; docs/studio-s30-format.md lists them.
"""
import json
import struct
import sys
from pathlib import Path

from mdl54 import Model, Reader, SequenceAsset, asset_guid

HEADER = 0xF4
SEQUENCE = 0x74
CLIP = 48
NO_WEIGHTS, ALL_WEIGHTS = 1, 3      # bone weight lists the client has built in
ONE_RELEASE, TWO_RELEASES = 3, 5    # IK rule arrays the client has built in
HAS_CLIP, FRAME_MOVEMENT = 0x20000, 0x40000
AUTOPLAY = 0x8
SURFACES = json.loads((Path(__file__).with_name('surfaces30.json')).read_text())


class Unsupported(ValueError):
    pass


def pack_offset(value):
    """A stored offset: even as it is, odd for a multiple of 32 divided by 16."""
    if not 0 <= value < 0x100000: raise Unsupported(f'offset {value:#x} does not fit the Season 30 form')
    if value < 0x10000 and not value & 1: return value
    if value & 31: raise ValueError(f'offset {value:#x} needs a 32-byte boundary')
    return value >> 4 | 1


def unpack_offset(stored):
    return (stored & 0xFFFE) << (4 * (stored & 1))


def surface_id(name):
    """A surface property's index in the Season 30 table (0 when unknown, as retail stores it)."""
    return SURFACES.get(name.lower(), 0)


class Writer:
    def __init__(self, header):
        self.data = bytearray(header)
        self.strings = []

    def here(self): return len(self.data)

    def align(self, size):
        self.data += bytes(-len(self.data) % size)
        return len(self.data)

    def put(self, fmt, at, *values): struct.pack_into('<' + fmt, self.data, at, *values)

    def add(self, fmt, *values):
        at = len(self.data)
        self.data += struct.pack('<' + fmt, *values)
        return at

    def offset(self, field, base, target): self.put('H', field, pack_offset(target - base))

    def place(self, base, size=2):
        """The next position that an offset from base can name."""
        self.align(size)
        while self.here() - base >= 0x10000 and (self.here() - base) & 31: self.data += b'\0'
        return self.here()

    def text(self, field, base, value): self.strings.append((field, base, value.encode('utf-8') + b'\0'))

    def flush(self):
        """Write the pending strings once each (again where an offset could not name the first copy)."""
        known = {}
        for field, base, value in self.strings:
            at = known.get(value)
            if at is not None and at - base >= 0x10000 and (at - base) & 31: at = None
            if at is None:
                at = known[value] = self.place(base)
                self.data += value
            self.offset(field, base, at)
        self.strings = []


def short(value, what, low=0, high=0xFFFF):
    if not low <= value <= high: raise Unsupported(f'{what} {value} does not fit the Season 30 form')
    return value


# ---------------------------------------------------------------- sequences

def _clip_frames(model, clip):
    """(frames per section, [section]) with the 6-bit bone masks of Season 30; the record bytes are unchanged."""
    count, out = len(model.bones), []
    section, parts = model.native_sections(clip)
    old = ((count + 1) // 2 + 1) & ~1
    new = ((6 * count + 7) // 8 + 1) & ~1
    for part in parts:
        mask = 0
        for k in range(count): mask |= (part[k // 2] >> 4 * (k & 1) & 15) << 6 * k
        body = mask.to_bytes(new, 'little') + part[old:]
        out.append(body + bytes(-len(body) % 4))
    return section, out


def _piecewise(pieces, frames):
    """Position and yaw at each frame of piecewise movement, as the S3 client evaluates it."""
    out = []
    for frame in range(frames):
        before, place, yaw = 0, (0., 0., 0.), 0.
        for piece in pieces:
            if piece['end_frame'] >= frame:
                f = (frame - before) / (piece['end_frame'] - before) if piece['end_frame'] > before else 1.
                travelled = piece['v0'] * f + .5 * (piece['v1'] - piece['v0']) * f * f
                place = tuple(p + travelled * v for p, v in zip(place, piece['vector']))
                yaw = yaw * (1 - f) + piece['angle'] * f
                break
            before, place, yaw = piece['end_frame'], piece['position'], piece['angle']
        out.append((*place, yaw))
    return out


def _movement_from_pieces(pieces, frames):
    """Frame movement (Season 30 has no piecewise form) in sections of 30 frames and the next one's first."""
    samples = _piecewise(pieces, frames)
    scales = [max(abs(s[c]) for s in samples) / 32767 * (1 + 2 ** -20) or 1 / 32768 for c in range(4)]
    sections = (frames - 1) // 30 + 1
    out = bytearray(struct.pack('<4fi', *scales, 30) + bytes(2 * sections))
    out += bytes(-len(out) % 4)
    for k in range(sections):
        at = len(out)
        struct.pack_into('<H', out, 20 + 2 * k, short(at, 'frame movement of'))
        out += bytes(8)
        part = [samples[min(f, frames - 1)] for f in range(30 * k, min(30 * k + 30, frames) + 1)]
        for c, scale in enumerate(scales):
            values = [round(s[c] / scale) for s in part]
            if not any(values): continue
            struct.pack_into('<H', out, at + 2 * c, len(out) - at)
            out += struct.pack(f'<2B{len(values)}h', 0, len(values), *values)
        out += bytes(-len(out) % 4)
    return bytes(out)


def _frame_movement(model, clip):
    """The movement stream with 16-bit section offsets."""
    move = model.frame_movement(clip)
    if move is None:
        pieces = model.movements(clip)
        return _movement_from_pieces(pieces, model.get('i', clip + 16)) if pieces else None
    raw = move['payload']
    sections = (model.get('i', clip + 16) - 1) // move['section_frames'] + 1
    starts = struct.unpack_from(f'<{sections}i', raw, 20)
    ends = sorted(set(starts) | {len(raw)})
    header = 20 + 2 * sections
    header += -header % 4
    out = bytearray(raw[:20] + bytes(header - 20))
    for k, at in enumerate(starts):
        struct.pack_into('<H', out, 20 + 2 * k, short(len(out), 'frame movement of'))
        out += raw[at:ends[ends.index(at) + 1]]
        out += bytes(-len(out) % 4)
    return bytes(out)


def _ik_rules(w, model, clip, clip_at):
    rules = model.ik_rules(clip)
    w.put('H', clip_at + 16, short(len(rules), 'IK rule count'))
    if not rules: return
    plain = lambda r, k: (r['type'] == 4 and r['chain'] == r['slot'] == k and r['bone'] == 0 and not r['attachment'] and r['errors'] is None
                          and (r['start'], r['peak'], r['tail'], r['end']) == (0, 0, 1, 1)
                          and not any((r['contact'], r['drop'], r['top'], r['height'], r['end_height'], r['radius'], r['floor'], r['i_start'])))
    if len(rules) <= 2 and all(plain(r, k) for k, r in enumerate(rules)):
        w.put('H', clip_at + 22, ONE_RELEASE if len(rules) == 1 else TWO_RELEASES)
        return
    at = w.place(clip_at, 4)
    w.offset(clip_at + 22, clip_at, at)
    w.data += bytes(0x70 * len(rules))
    end = w.here()
    for k, r in enumerate(rules):
        p = at + 0x70 * k
        kind = r['type']
        w.put('2h2b', p, r['chain'], r['bone'], kind, r['slot'])
        w.put('hH', p + 0x22, short(r['i_start'], 'IK rule start', -0x8000, 0x7FFF), 0)
        w.put('11f', p + 0x28, r['start'], r['peak'], r['tail'], r['end'], r['contact'], r['drop'], r['top'], r['height'], r['end_height'],
              r['radius'], r['floor'])
        w.put('3f4f', p + 0x54, *r['pos'], *r['q'])
        if r['attachment']: w.text(p + 0x26, p, r['attachment'])
        stream = model.ik_errors(clip, k)
        if stream is None:
            w.offset(p + 0x20, p, end)
            continue
        w.put('H6f', p + 6, stream['section_frames'], *stream['scales'])
        table = w.align(4)
        w.offset(p + 0x20, p, table)
        w.data += bytes(2 * len(stream['sections']))
        for s, section in enumerate(stream['sections']):
            w.put('H', table + 2 * s, short(w.align(4) - p, 'IK error offset'))
            w.data += section


def _sequence(w, base, model, seq, name, clip_name):
    """Fill the descriptor at base; returns [(offset of a frame asset's GUID, GUID, frames)]."""
    p = seq['offset']
    get = model.get
    label = name or model.string(p + get('i', p + 4))
    if model.sequence_keyvalues(seq): print(f'{label}: the client form has no sequence keyvalues; only the server keeps them', file=sys.stderr)
    meta = model.sequence_metadata(seq)
    source = seq['animations'] or ([seq['reference_clip']] if seq['reference_clip'] is not None else [])
    width, height = meta['grid']
    short(width, 'blend width', 1, 255), short(height, 'blend height', 1, 255)
    w.text(base, base, label)
    w.text(base + 2, base, meta['activity'])
    moving = FRAME_MOVEMENT if source and all(get('i', clip + 12) & FRAME_MOVEMENT or model.movements(clip) for clip in source) and any(model.movements(clip) for clip in source) else 0
    w.put('I4H6fH', base + 4, (seq['flags'] | moving) & 0xFFFFFFFF, get('i', p + 16) & 0xFFFF, get('i', p + 20) & 0xFFFF, len(meta['events']), 0,
          *meta['bounds'], short(get('i', p + 0x38), 'blend count'))
    w.put('2h4f2f2H', base + 44, *meta['params'], *meta['start'], *meta['end'], *meta['fade'], get('i', p + 0x70), get('i', p + 0x74))
    w.put('2B', base + 84, width, height)
    w.put('H', base + 94, max(meta['cycle_pose'], 0))
    w.put('2i', base + 100, meta['ik_reset'], meta['unknown_c4'])
    table = w.place(base)
    w.offset(base + 42, base, table)
    w.data += bytes(2 * width * height)
    frames, done, rules = [], {}, 0
    if not source: raise Unsupported(f'{label}: a sequence without a clip')
    for n, clip in enumerate(source):
        if clip not in done:
            at = done[clip] = w.place(base, 4)
            fps, flags, count = get('f2i', clip + 8)
            if model.movements(clip): flags |= FRAME_MOVEMENT
            w.data += struct.pack('<f2i', fps, flags, count) + bytes(CLIP - 12)
            w.text(at + 12, at, model.string(clip + get('i', clip + 4)))
            if flags & HAS_CLIP:
                section, parts = _clip_frames(model, clip)
                body, places = b'', []
                for part in parts:
                    places.append(len(body))
                    body += part
                guid = asset_guid(f'{clip_name}/{len(frames)}.asqd')
                frames.append((at + 24, guid, body))
                w.put('Q', at + 24, guid)
                if section:
                    # the first section is the clip's opening, which is always present; the table lists the others
                    w.put('3H', at + 42, CLIP, *(short(section, 'frames per section'),) * 2)
                    w.add(f'{len(places) - 1}i', *places[1:])
            rules = max(rules, get('i', clip + 0x24))
            _ik_rules(w, model, clip, at)
            move = _frame_movement(model, clip)
            if move is not None:
                w.offset(at + 14, at, w.place(at, 4))
                w.data += move
        w.offset(table + 2 * n, base, done[clip])
    w.put('H', base + 76, short(rules, 'IK rule count'))
    end = w.place(base, 4)
    weights = meta['weights']
    if all(x == 1 for x in weights): w.put('H', base + 82, ALL_WEIGHTS)
    elif not any(weights): w.put('H', base + 82, NO_WEIGHTS)
    else:
        w.offset(base + 82, base, end)
        w.add(f'{len(weights)}f', *weights)
    if meta['posekeys']:
        w.offset(base + 86, base, w.place(base, 4))
        w.add(f'{len(meta["posekeys"])}f', *meta['posekeys'])
    layers = model.autolayers(seq)
    at = w.place(base, 8)
    w.put('H', base + 78, short(len(layers), 'layer count'))
    w.offset(base + 80, base, at)
    uses = []
    for layer in layers:
        uses.append(w.add('QhHi4f', layer['guid'], layer['pose'], short(layer['flags'], 'layer flags', -0x8000) & 0xFFFF, 0, *layer['ramp']))
    at = w.place(base, 4)
    locks = model.sequence_ik_locks(seq)
    # the form has no locks for all autoplay sequences, so each autoplay sequence gets them
    if seq['flags'] & AUTOPLAY: locks = locks + model.autoplay_ik_locks()
    w.put('H', base + 88, short(len(locks), 'IK lock count'))
    w.offset(base + 90, base, at)
    for lock in locks: w.add('2H2f', lock['chain'], lock['flags'] & 0xFFFF, lock['position'], lock['rotation'])
    at = w.place(base, 4)
    w.offset(base + 96, base, at)
    w.put('H', base + 98, short(len(meta['modifiers']), 'activity modifier count'))
    w.data += bytes(4 * len(meta['modifiers']))
    for n, modifier in enumerate(meta['modifiers']):
        w.put('B', at + 4 * n + 2, modifier['negate'])
        w.text(at + 4 * n, at + 4 * n, modifier['name'])
    if meta['events']:
        at = w.place(base, 4)
        w.offset(base + 14, base, at)
        w.data += bytes(20 * len(meta['events']))
        for n, event in enumerate(meta['events']):
            q, source_at = at + 20 * n, p + get('i', p + 0x1C) + 0x110 * n
            w.put('f2i', q, *get('f2i', source_at))
            w.text(q + 16, q, event['options'])
            w.text(q + 18, q, model.string(source_at + get('i', source_at + 0x10C)))
    else: w.put('H', base + 14, SEQUENCE)
    ramps = model.unk_cc(seq)
    at = w.place(base, 4)
    w.offset(base + 108, base, at)
    w.put('H', base + 110, short(len(ramps), 'weight ramp count'))
    for ramp in ramps: w.add('fhH4f', ramp['value'], ramp['bone'], 0, *ramp['ramp'])
    w.offset(base + 112, base, w.place(base, 4))
    return frames, uses


def sequence(model, name):
    """(Season 30 sequence, [(offset of a frame asset's GUID, GUID, frames)], [offsets of layer GUIDs])."""
    w = Writer(SEQUENCE)
    frames, uses = _sequence(w, 0, model, model.sequences[0], name, name)
    w.flush()
    w.align(8)
    return bytes(w.data), frames, uses


# ---------------------------------------------------------------- models and rigs

def _raw_bones(model):
    for p in model.array(model.get('i', 0xA0), model.get('i', 0xA4), 0xB8):
        yield dict(name=model.string(p + model.get('i', p)), align=model.get('4f', p + 0x84), physics=model.get('i', p + 0xA0),
                   surface=model.string(p + model.get('i', p + 0xA4)), contents=model.get('i', p + 0xA8), collision=model.get('i', p + 0xB4),
                   proctype=model.get('i', p + 0x98))


def _bones(w, model, raw):
    w.put('H', 116, short(len(raw), 'bone count', 1, 0xFFFF))
    at = w.align(4)
    w.offset(118, 0, at)
    w.data += bytes(12 * len(raw))
    for k, bone in enumerate(raw):
        q = at + 12 * k
        w.put('I2BHH', q, bone['contents'] & 0xFFFFFFFF, 0, surface_id(bone['surface']), 0, short(max(bone['physics'], 0), 'physics bone'))
        w.text(q + 6, q, bone['surface'])
        w.text(q + 10, q, bone['name'])


def _hitboxes(w, model):
    get = model.get
    sets = list(model.array(get('i', 0xB0), get('i', 0xB4), 12))
    at = w.align(4)
    w.offset(52, 0, at)
    w.put('B', 54, short(len(sets), 'hitbox set count', 0, 255))
    w.data += bytes(6 * len(sets))
    for n, p in enumerate(sets):
        here, count = at + 6 * n, get('i', p + 4)
        w.align(4)
        w.text(here, here, model.string(p + get('i', p)))
        w.put('H', here + 2, short(count, 'hitbox count'))
        w.offset(here + 4, here, w.here())
        for q in model.array(count, p + get('i', p + 8), 44):
            bone, group, *box = get('2i6f', q)
            name = get('i', q + 32)
            here_box = w.add('2H6f2H', bone, group, *box, 0, 0)
            if name and model.string(q + name): w.text(here_box + 28, here_box, model.string(q + name))
            keys = get('i', q + 40) if get('i', q + 40) > 0 else 0
            if keys and model.string(q + keys): w.text(here_box + 30, here_box, model.string(q + keys))


def _names(w, raw):
    at = w.align(4)
    w.offset(174, 0, at)
    w.add(f'{len(raw)}H', *sorted(range(len(raw)), key=lambda k: raw[k]['name'].lower()))
    w.align(4)


def _linear(w, model, raw):
    """Bone data, then every field of all bones in an array of its own."""
    at = w.align(8)
    w.offset(120, 0, at)
    for bone, extra in zip(model.bones, raw):
        w.add('hHi2BHi', bone['parent'], 0, bone['flags'], extra['collision'] & 255, extra['proctype'], 0, 0)
    linear = w.add('10H', len(raw), *[0] * 9)
    w.offset(218, 0, linear)
    for slot, fmt, values in ((1, 'i', [(b['flags'],) for b in model.bones]), (2, 'h', [(b['parent'],) for b in model.bones]),
                              (3, '3f', [b['pos'] for b in model.bones]), (4, '4f', [b['quat'] for b in model.bones]),
                              (7, '4f', [b['align'] for b in raw]), (8, '3f', [b['scale'] for b in model.bones]),
                              (5, '3f', [b['rot'] for b in model.bones]), (6, '12f', [b['pose_to_bone'] for b in model.bones])):
        w.offset(linear + 2 * slot, linear, w.place(linear, 4))
        for value in values: w.add(fmt, *value)
    return at


def _turn(quat):
    """How far a rotation is from none (the sine of half its angle)."""
    return sum(v * v for v in quat[:3]) ** .5


def _procedures(w, model, bones_at):
    """Interpolated and aim bones, then jiggle bones with their two lookup tables."""
    for rule in model.interpolated_bones():
        field = bones_at + 16 * rule['bone']
        at = w.place(field, 4)
        w.offset(field + 10, field, at)
        kind = rule['type']
        if kind == 1:
            w.add('2i', rule['control'], rule['axis'])
            for value in rule['pos']: w.add('3f', *value)
            for value in rule['quat']: w.add('4f', *value)
        elif kind == 2:
            w.add('3i', rule['control'], len(rule['triggers']), 12)
            for t in rule['triggers']: w.add('f4f3f4f', t['inv_tolerance'], *t['trigger'], *t['pos'], *t['quat'])
        elif kind == 6:
            # the client turns the listed bones about the line itself and ignores their own rotations
            child, straight = model.bones[rule['child']], (0, 0, 0, 1)
            length = sum(v * v for v in child['pos']) ** .5
            line = [v / length for v in child['pos']]
            names = [model.bones[t['bone']]['name'] for t in rule['targets'] if _turn(t['quat']) > 1e-3]
            if names: raise Unsupported(f'twist bones need their parent\'s orientation in Season 30: {", ".join(names)}')
            if abs(sum(a * b for a, b in zip(line, child['quat']))) > 5e-4:
                raise Unsupported(f'{child["name"]}: the child of a twist must not be twisted in the reference pose in Season 30')
            w.add('I3f2H4f2H2i', 0, *line, rule['control'], 0, *straight, rule['child'], 0, len(rule['targets']), 48)
            for t in rule['targets']: w.add('2Hf3f4f', t['bone'], 0, t['share'], *t['pos'], *straight)
        else:   # the client reads an attachment's index as a signed byte
            aim = short(rule['aim'], 'aim target', 0, 127 if kind == 4 else 0x7FFF)
            w.add('2H9f', rule['control'], aim, *rule['aimvector'], *rule['upvector'], *rule['basepos'])
    jiggles = model.jiggle_bones()
    if not jiggles: return
    w.align(4)
    for jiggle in jiggles:
        field = bones_at + 16 * jiggle['bone']
        w.offset(field + 10, field, w.place(field, 4))
        w.data += jiggle['raw']
    slots = {jiggle['bone']: n for n, jiggle in enumerate(jiggles)}
    w.put('H', 220, len(jiggles))
    w.offset(222, 0, w.place(0))
    w.data += bytes(jiggle['bone'] for jiggle in jiggles)
    w.offset(224, 0, w.place(0))
    w.data += bytes(slots.get(k, 255) for k in range(len(model.bones)))


def _chains(w, model):
    chains = model.ik_chains()
    at = w.align(4)
    w.put('H', 140, len(chains))
    w.offset(142, 0, at)
    w.data += bytes(12 * len(chains))
    for n, chain in enumerate(chains):
        here = at + 12 * n
        w.text(here, here, chain['name'])
        w.put('2H', here + 2, chain['type'], len(chain['links']))
        w.offset(here + 6, here, w.here())
        w.put('f', here + 8, chain['unknown'])
        for link in chain['links']: w.add('2H3f', link['bone'], 0, *link['knee'])


def _pose_parameters(w, model):
    poses = model.pose_parameters()
    at = w.align(4)
    w.put('H', 162, len(poses))
    w.offset(164, 0, at)
    w.data += bytes(16 * len(poses))
    for n, pose in enumerate(poses):
        w.text(at + 16 * n, at + 16 * n, pose['name'])
        w.put('H3f', at + 16 * n + 2, pose['flags'], pose['start'], pose['end'], pose['loop'])


def _nodes(w, model):
    names, lists = model.node_names(), model.node_transitions()
    at = w.align(4)
    w.put('H', 134, len(names))
    w.offset(136, 0, at)
    w.data += bytes(2 * len(names))
    for n, name in enumerate(names): w.text(at + 2 * n, at, name)
    data = w.place(0)
    w.offset(138, 0, data)
    if not names: return
    lists = lists or [[] for _ in names]
    w.data += bytes(2 * len(names))
    for n, edges in enumerate(lists):
        w.put('H', data + 2 * n, short(w.here() - data, 'transition table of'))
        w.add('H', len(edges))
        for node, index in edges: w.add('2H', node, index)


def _clean(name):
    name = name.replace('\\', '/')
    return name


def rig(model, name):
    """A rig's Season 30 studio data. Its autoplay IK locks are in the autoplay sequences (_sequence)."""
    w = Writer(HEADER)
    raw = list(_raw_bones(model))
    w.put('33s', 10, name.rsplit('.', 1)[0][-32:].encode())
    w.put('fi', 44, *model.get('fi', 0x150))
    _bones(w, model, raw)
    _hitboxes(w, model)
    w.put('H', 132, *struct.unpack_from('<H', w.data, 52))
    _names(w, raw)
    _nodes(w, model)
    _pose_parameters(w, model)
    _chains(w, model)
    w.put('f', 204, -1.)
    w.text(8, 0, name)
    w.text(166, 0, model.string(model.get('i', 0x13C)))
    w.flush()
    _linear(w, model, raw)
    w.align(16)
    return bytes(w.data)


def collision(model):
    """The collision block: nodes, leaves and vertices as in S3, with 40-byte entries and a table of surface ids."""
    base = model.get('i', 0x214)
    end = len(model.data)
    followers = model.get('i', 0x1EC)
    if model.get('i', 0x1E8) and followers > base: end = followers
    data = model.data[base:end]
    contents, surfaces, names, count = struct.unpack_from('<4i', data)
    if not 0 < count <= 512 or not 16 + 32 * count <= surfaces <= contents <= names <= len(data): raise ValueError('bad collision header')
    entries = [struct.unpack_from('<4i4f', data, 16 + 32 * k) for k in range(count)]
    surface_count = (contents - surfaces) // 8
    trace = model.get('2h', 0x218)[1]
    out = bytearray(16 + 40 * count)
    ids = []
    default = surface_id(model.string(model.get('i', 0x13C)))
    table = len(out)
    for k in range(surface_count):
        first, = struct.unpack_from('<I', data, surfaces + 8 * k)
        out += struct.pack('<H2BI', 0, k & 255, first & 255, 0)
        ids.append(default)
    masks = len(out)
    out += data[contents:names]
    strings = len(out)
    out += bytes(4)
    ids_at = len(out)
    for value in ids: out += struct.pack('<2BH', value, value, 0)
    struct.pack_into('<4i', out, 0, masks, table, strings, count)
    marks = sorted({v for entry in entries for v in entry[1:4]} | {len(data)})
    for k, (kind, nodes, vertices, leaves, *place) in enumerate(entries):
        at = []
        for start, alignment in ((vertices, 4), (leaves, 4), (nodes, 64)):
            out += bytes(-len(out) % alignment)
            at.append(len(out))
            out += data[start:marks[marks.index(start) + 1]]
        used = (1, short(surface_count, 'collision surface count', 1, 255)) if k == trace else (0, 0)
        struct.pack_into('<5i2BH4f', out, 16 + 40 * k, kind, at[2], at[0], at[1], ids_at, *used, 0, *place)
    return bytes(out)


def _panels(w, model):
    count, table = model.get('i', 0x12C), model.get('i', 0x130)
    at = w.align(4)
    w.put('H', 158, count)
    w.offset(160, 0, at)
    w.data += bytes(8 * count)
    for k, panel in enumerate(model.ui_panels()):
        entry = table + 8 * k
        mesh = entry + model.get('i', entry + 4)
        size = model.get('5i', mesh + 8)[4] + 32 * len(panel['faces'])
        here = w.align(16)
        w.data += model.data[mesh:mesh + size]
        w.put('Ii', at + 8 * k, panel['hash'], here - (at + 8 * k))


class Group:
    """A vertex group file split per LOD (see vertex_groups)."""

    def __init__(self, lods, states): self.lods, self.states = lods, states


def read_vg(data, packed=False, complex_weights=False):
    """LODs of an S3 vertex group file: Group([(switch distance, [mesh or None])], bone states)."""
    r = Reader(data)
    if r.get('Ii', 0) != (0x47567430, 1): raise ValueError('expected VG revision 1')
    (states, state_count), (mo, mc), (io, _), (vo, _), (eo, es) = (r.get('2Q', at) for at in (0x10, 0x20, 0x30, 0x40, 0x50))
    lo, lc = r.get('2Q', 0x70)
    out = []
    for p in r.array(lc, lo, 8):
        first, count, switch = r.get('2Hf', p)
        meshes = []
        for q in range(mo + 72 * first, mo + 72 * (first + count), 72):
            flags, offset, stride, n, _, extra, extra_size, start, indices = r.get('Q3I5i', q)
            if not flags or not n or not indices: meshes.append(None); continue     # not in this LOD
            r.span(vo + offset, stride * n), r.span(io + 2 * start, 2 * indices)
            body = data[vo + offset:vo + offset + stride * n]
            if packed and flags & 3 == 1 and _fits(body, stride):
                body = b''.join(_pack_position(body, k) + body[k + 12:k + stride] for k in range(0, len(body), stride))
                flags, stride = flags + 1, stride - 4
            extras = data[eo + extra:eo + extra + extra_size]
            used = 1
            if flags & 0x5000: body, used = _vertex_bones(body, stride, 12 if flags & 3 == 2 else 16, extras, complex_weights)
            meshes.append(dict(flags=flags, stride=stride, count=n, vertices=body, used=used,
                               indices=data[io + 2 * start:io + 2 * (start + indices)], extra=data[eo + extra:eo + extra + extra_size]))
        out.append((switch, meshes))
    return Group(out, list(data[states:states + state_count]))


def _vertex_bones(body, stride, at, extras, complex_weights):
    """(vertices, number of bones used). A model with complex weights (studio flag 0x4000) keeps
    the first and the last bone of a vertex in 10 bits each; others three bones in bytes, as in S3."""
    refs = {bone for _, bone in struct.iter_unpack('<2H', extras)}
    if not complex_weights:
        for k in range(at, len(body), stride): refs.update(body[k:k + min(body[k + 3], 2) + 1])
        return body, len(refs)
    out = bytearray(body)
    for k in range(at, len(body), stride):
        first, last, _, more = body[k:k + 4]
        refs |= {first, last}
        struct.pack_into('<I', out, k, first | last << 10 | more << 24)
    return bytes(out), len(refs)


LIMITS = (1024, 21), (1024, 21), (2048, 22)     # packed positions: bias in inches and bits, in 1/1024 inch


def _fits(body, stride):
    """Whether packed positions can hold the mesh (retail keeps floats where they cannot)."""
    return all(0 <= round((value + bias) * 1024) < 1 << bits for k in range(0, len(body), stride)
               for value, (bias, bits) in zip(struct.unpack_from('<3f', body, k), LIMITS))


def _pack_position(data, at):
    out = shift = 0
    for value, (bias, bits) in zip(struct.unpack_from('<3f', data, at), LIMITS):
        out |= round((value + bias) * 1024) << shift
        shift += bits
    return struct.pack('<Q', out)


def vertex_groups(lods):
    """VG revision 4 as one uncompressed group that holds every LOD."""
    out = bytearray(struct.pack('<4BI', 0, len(lods), 0, (1 << len(lods)) - 1, 4) + bytes(8 * len(lods)))
    for level, (_, meshes) in enumerate(lods):
        table = len(out)
        struct.pack_into('<4BI', out, 8 + 8 * level, short(len(meshes), 'mesh count', 0, 255), 0, level, 0, table - (12 + 8 * level))
        out += bytes(48 * len(meshes))
        for k, mesh in enumerate(meshes):
            if mesh is None:    # a mesh this LOD leaves out: no vertices, every offset at one place
                out += bytes(-len(out) % 16)
                q = table + 48 * k
                struct.pack_into('<8I', out, q + 16, *(v for at, n in ((16, 1 << 28), (24, 0), (32, 0), (40, 0)) for v in (len(out) - (q + at), n)))
                continue
            places = []
            for part in (mesh['indices'], mesh['vertices'], mesh['extra']):
                out += bytes(-len(out) % 16)
                places.append(len(out))
                out += part
            out += bytes(-len(out) % 16)
            q = table + 48 * k
            struct.pack_into('<QI2H8I', out, q, mesh['flags'], mesh['count'], mesh['stride'], mesh['used'],
                             places[0] - (q + 16), len(mesh['indices']) // 2 | 1 << 28, places[1] - (q + 24), len(mesh['vertices']),
                             places[2] - (q + 32), len(mesh['extra']), len(out) - (q + 40), 0)
    return bytes(out) + bytes(-len(out) % 16)


def physics(phy):
    """The .phy's Season 30 form: a 4-byte header before the same solids and keyvalues."""
    size, kind, solids, _, _, text = struct.unpack_from('<2i2h2i', phy)
    if (size, kind) != (20, 1) or not 20 <= text <= len(phy): raise ValueError('expected a native S3 .phy')
    body = phy[20:text]
    at = 4 + len(body)
    if at > 0xFFFF or at & 1: at += -at % 32
    return struct.pack('<2H', solids, pack_offset(at)) + body + bytes(at - 4 - len(body)) + phy[text:]


def model(source, name, group, has_rig):
    """A render model's studio data: (data, [(offset, GUID, frames)], [offsets of material GUIDs]).

    source: S3 Model; group: read_vg's result; has_rig: whether a rig asset comes with it."""
    get = source.get
    w = Writer(HEADER)
    raw = list(_raw_bones(source))
    flags = get('I', 0x9C)
    if flags & 2: flags |= 0x10000
    if has_rig: flags |= 0x80000
    w.put('2I', 0, flags, get('I', 8))
    w.put('33s', 10, name.rsplit('.', 1)[0][-32:].encode())
    surface = source.string(get('i', 0x13C))
    w.put('Bfi', 43, surface_id(surface), *get('fi', 0x150))
    w.put('B', 55, short(get('i', 0x190), 'illumination attachment', 0, 255))
    w.put('15f', 56, *get('15f', 0x60))
    if source.ik_chains() or source.pose_parameters() or source.node_names() or source.autoplay_ik_locks():
        raise Unsupported(f'{name}: poses, IK chains and nodes belong to a rig; compile with --external-assets')
    w.offset(216, 0, w.here())
    w.data += bytes(1)  # source file names
    _bones(w, source, raw)
    at = w.align(4)
    for attachment in source.attachments: w.add('2Hi12f', 0, attachment['bone'], attachment['flags'], *attachment['matrix'])
    for n, attachment in enumerate(source.attachments): w.text(at + 56 * n, at + 56 * n, attachment['name'])
    w.put('B', 131, short(len(source.attachments), 'attachment count', 0, 255))
    _hitboxes(w, source)
    if source.attachments: w.offset(132, 0, at)
    else: w.put('H', 132, *struct.unpack_from('<H', w.data, 52))
    _names(w, raw)
    at = w.align(4)
    w.put('H', 122, len(source.sequences))
    w.offset(124, 0, at)
    w.data += bytes(SEQUENCE * len(source.sequences))
    frames = []
    for n, seq in enumerate(source.sequences):
        stem = f'{name.rsplit(".", 1)[0]}/{n}'
        clips, layers = _sequence(w, at + SEQUENCE * n, source, seq, None, stem)
        if layers: raise Unsupported(f'{name}: layers in a model\'s own sequence')
        frames += clips
    at = w.align(4)
    for field in (136, 138, 156): w.offset(field, 0, at)
    w.put('H', 154, len(source.bodyparts))
    parts = at
    w.data += bytes(16 * len(source.bodyparts))
    models_at = w.here()
    total = sum(len(part['models']) for part in source.bodyparts)
    w.data += bytes(12 * total)
    k = meshes = 0
    for n, (part, p) in enumerate(zip(source.bodyparts, source.array(len(source.bodyparts), get('i', 0xF0), 16))):
        here = parts + 16 * n
        w.text(here, here, part['name'])
        w.offset(here + 2, here, models_at + 12 * k)
        w.put('3i', here + 4, get('i', p + 8), len(part['models']), w.here() - here)
        for choice, q in zip(part['models'], source.array(len(part['models']), p + get('i', p + 12), 0x88)):
            at = models_at + 12 * k
            count = len(choice['meshes'])
            w.text(at, at, source.string(q + get('i', q + 0x40)) if get('i', q + 0x40) else '')
            w.put('3H', at + 2, count, count, 0)
            w.offset(at + 8, at, w.here())
            for r in source.array(count, q + get('i', q + 0x50), 0x5C): w.add('2Hi3f', get('i', r), get('i', r + 32), 0, *get('3f', r + 36))
            meshes += count
            k += 1
    w.put('H', 172, meshes)
    if any(len(level) != meshes for _, level in group.lods): raise ValueError('mesh count differs between the model and its vertex group')
    at = w.here()
    for field in (142, 164): w.offset(field, 0, at)
    at = w.align(8)
    w.put('H', 144, len(source.materials))
    w.offset(146, 0, at)
    textures = [w.add('Q', material['guid']) for material in source.materials]
    skins = source.skins()
    families = skins['families']
    w.put('2H', 148, len(families[0]) if families else 0, len(families))
    w.offset(152, 0, w.here())
    for family in families: w.add(f'{len(family)}H', *family)
    for skin in skins['names']: w.text(w.add('H', 0), 0, skin)
    at = w.align(4)
    w.offset(168, 0, at)
    size = get('i', 0x144)
    w.data += source.data[get('i', 0x140):get('i', 0x140) + size].split(b'\0')[0] + b'\0'
    w.text(8, 0, name)
    w.text(166, 0, surface)
    w.flush()
    _procedures(w, source, _linear(w, source, raw))
    w.offset(214, 0, w.align(2))
    _panels(w, source)
    followers = source.bone_followers()
    at = w.align(16)
    w.put('H', 226, len(followers))
    w.offset(228, 0, at)
    for bone in followers: w.add('i', bone)
    if followers: w.align(16)
    at = w.here()
    w.put('2H', 200, pack_offset(at - 200), len(group.lods))
    w.add(f'{len(group.lods)}f', *(switch for switch, _ in group.lods))
    body = vertex_groups(group.lods)
    w.put('2H', 196, pack_offset(w.here() - 196), 1)
    w.add('3i4B', 0, len(body), len(body), 0, 0, len(group.lods), (1 << len(group.lods)) - 1)
    w.put('2f', 204, *get('2f', 0x16C))
    if len(raw) > 1:
        states = group.states or list(range(len(raw)))
        if max(states) >= len(raw): raise ValueError('bone state outside the skeleton')
        at = w.here()
        w.put('2H', 176, pack_offset(at - 176), len(states))
        w.put(f'{len(group.lods)}H', 180, *[len(states)] * len(group.lods))
        w.add(f'{len(states)}H', *states)
    else: w.offset(176, 176, w.here() + w.here() % 2)
    if get('i', 0x214) > 0:
        at = w.align(64)
        w.offset(230, 0, at)
        w.put('2b', 232, *get('2h', 0x218))
        w.data += collision(source)
    w.align(64 if get('i', 0x214) > 0 else 16)
    return bytes(w.data), frames, textures, body


# ---------------------------------------------------------------- reader

class Studio(Reader):
    """Season 30 studio data read back into plain values (models, rigs)."""

    def __init__(self, data):
        super().__init__(bytes(data))

    def rel(self, field, base=0): return base + unpack_offset(self.get('H', field))

    def name_at(self, field, base=0): return self.string(self.rel(field, base))

    def read(self):
        get, rel, name = self.get, self.rel, self.name_at
        out = dict(flags=get('I', 0), checksum=get('I', 4), name=name(8), surface_id=get('B', 43), mass=get('f', 44), contents=get('i', 48),
                   illumination=get('B', 55), boxes=get('15f', 56), surface=name(166), fade=get('2f', 204))
        count = get('H', 116)
        out['bones'] = []
        linear = rel(218)
        fields = dict(flags=(1, 'i'), parent=(2, 'h'), pos=(3, '3f'), quat=(4, '4f'), rot=(5, '3f'), pose=(6, '12f'), align=(7, '4f'), scale=(8, '3f'))
        if get('H', linear) != count: raise ValueError('linear bone count differs')
        for k in range(count):
            q, d = rel(118) + 12 * k, rel(120) + 16 * k
            contents, unused, surface, _, physics_bone, _ = get('I2B3H', q)
            parent, _, flags, hull, kind, procedure, _ = get('hHi2BHi', d)
            bone = {key: get(fmt, rel(linear + 2 * slot, linear) + struct.calcsize('<' + fmt) * k) for key, (slot, fmt) in fields.items()}
            if (bone['parent'], bone['flags']) != (parent, flags): raise ValueError('linear bone data differs from the bone')
            bone.update(name=name(q + 10, q), surface=name(q + 6, q), surface_id=surface, contents=contents, physics=physics_bone, hull=hull, kind=kind)
            if kind == 5: bone['jiggle'] = self.data[d + unpack_offset(procedure):d + unpack_offset(procedure) + 0x7C]
            out['bones'].append(bone)
        out['by_name'] = self._many(f'{count}H', rel(174), count)
        out['hitboxes'] = []
        for n in range(get('B', 54)):
            p = rel(52) + 6 * n
            boxes = []
            for q in self.array(get('H', p + 2), rel(p + 4, p), 32):
                label, keys = get('2H', q + 28)
                boxes.append((get('2H6f', q), name(q + 28, q) if label else '', name(q + 30, q) if keys else ''))
            out['hitboxes'].append((name(p, p), boxes))
        out['attachments'] = [(name(q, q), *get('Hi12f', q + 2)) for q in self.array(get('B', 131), rel(132), 56)]
        out['sequences'] = [read_sequence(self.data, q, count) for q in self.array(get('H', 122), rel(124), SEQUENCE)]
        nodes = get('H', 134)
        out['nodes'] = [name(rel(136) + 2 * n, rel(136)) for n in range(nodes)]
        out['transitions'] = []
        for n in range(nodes):
            p = rel(138) + get('H', rel(138) + 2 * n)
            out['transitions'].append([get('2H', p + 2 + 4 * k) for k in range(get('H', p))])
        out['chains'] = []
        for p in self.array(get('H', 140), rel(142), 12):
            kind, links = get('2H', p + 2)
            out['chains'].append((name(p, p), kind, get('f', p + 8), [get('2H3f', q) for q in self.array(links, rel(p + 6, p), 16)]))
        out['materials'] = self._many(f'{get("H", 144)}Q', rel(146), get('H', 144))
        slots, families = get('2H', 148)
        out['skins'] = [self._many(f'{slots}H', rel(152) + 2 * slots * k, slots) for k in range(families)]
        out['skin_names'] = [name(rel(152) + 2 * slots * families + 2 * k) for k in range(families - 1)]
        out['parts'] = []
        for p in self.array(get('H', 154), rel(156), 16):
            base, models, _ = get('3i', p + 4)
            choices = []
            for q in self.array(models, rel(p + 2, p), 12):
                counts = get('3H', q + 2)
                choices.append((name(q, q), counts, [get('2Hi3f', r) for r in self.array(counts[0], rel(q + 8, q), 20)]))
            out['parts'].append((name(p, p), base, choices))
        out['meshes'] = get('H', 172)
        out['poses'] = [(name(q, q), *get('H3f', q + 2)) for q in self.array(get('H', 162), rel(164), 16)]
        out['keyvalues'] = name(168) if get('H', 168) else ''
        states = get('H', 178)
        out['states'] = self._many(f'{states}H', rel(176, 176), states)
        out['lods'] = self._many(f'{get("H", 202)}f', rel(200, 200), get('H', 202))
        out['groups'] = [get('3i4B', q) for q in self.array(get('H', 198), rel(196, 196), 16)]
        jiggles = get('H', 220)
        out['jiggle_order'] = list(self.data[rel(222):rel(222) + jiggles]) if jiggles else []
        out['jiggle_slots'] = list(self.data[rel(224):rel(224) + count]) if jiggles else []
        out['followers'] = self._many(f'{get("H", 226)}i', rel(228), get('H', 226))
        out['panels'] = []
        for q in self.array(get('H', 158), rel(160), 8):
            value, offset = get('Ii', q)
            mesh = q + offset
            counts, places = get('4H', mesh), get('5i', mesh + 8)
            out['panels'].append((value, counts, self.data[mesh + places[0]:mesh + places[0] + 2 * counts[0]],
                                  self.data[mesh + places[1]:mesh + places[1] + 16 * counts[1]], self.data[mesh + places[2]:mesh + places[2] + 2 * counts[2]],
                                  self.data[mesh + places[3]:mesh + places[3] + 6 * counts[2]], self.data[mesh + places[4]:mesh + places[4] + 32 * counts[2]],
                                  self.string(mesh + 28)))
        out['collision'] = None
        if get('H', 230):
            at = rel(230)
            masks, surfaces, strings, entries = get('4i', at)
            bodies = []
            for q in self.array(entries, at + 16, 40):
                kind, nodes_at, vertices, leaves, ids, arrays, used, _, *place = get('5i2BH4f', q)
                bodies.append((kind, place, arrays, used, self.data[at + vertices:at + vertices + 64], self.data[at + leaves:at + leaves + 16],
                               self.data[at + nodes_at:at + nodes_at + 64], (at + nodes_at) % 64))
            out['collision'] = dict(roles=get('2b', 232), surfaces=(masks - surfaces) // 8, entries=bodies,
                                    contents=self._many(f'{(strings - masks) // 4}I', at + masks, (strings - masks) // 4))
        return out

    _many = Model._many


def read_sequence(data, p, bones):
    """A Season 30 sequence descriptor at p."""
    r = Studio(data)
    get, rel, name = r.get, r.rel, r.name_at
    width, height = get('2B', p + 84)
    out = dict(name=name(p, p), activity=name(p + 2, p), flags=get('I', p + 4), weight=get('H', p + 10), bounds=get('6f', p + 16), blends=get('H', p + 40),
               grid=(width, height), params=get('2h', p + 44), start=get('2f', p + 48), end=get('2f', p + 56), fade=get('2f', p + 64),
               nodes=get('2H', p + 72), rule_count=get('H', p + 76), cycle_pose=get('H', p + 94), reset=get('2i', p + 100))
    out['events'] = [(get('f2i', q), name(q + 16, q), name(q + 18, q)) for q in r.array(get('H', p + 12), rel(p + 14, p), 20)]
    out['layers'] = [get('QhHi4f', q) for q in r.array(get('H', p + 78), rel(p + 80, p), 32)]
    stored = get('H', p + 82)
    out['weights'] = [float(stored == ALL_WEIGHTS)] * bones if stored in (NO_WEIGHTS, ALL_WEIGHTS) else r._many(f'{bones}f', rel(p + 82, p), bones)
    out['keys'] = r._many(f'{width + height}f', rel(p + 86, p), width + height) if get('H', p + 86) else []
    out['locks'] = [get('2H2f', q) for q in r.array(get('H', p + 88), rel(p + 90, p), 12)]
    out['modifiers'] = [(name(q, q), get('B', q + 2)) for q in r.array(get('H', p + 98), rel(p + 96, p), 4)]
    out['ramps'] = [get('fhH4f', q) for q in r.array(get('H', p + 110), rel(p + 108, p), 24)]
    out['clips'] = []
    for k in range(width * height):
        q = rel(rel(p + 42, p) + 2 * k, p)
        fps, flags, frames = get('f2i', q)
        section_at, opening, section = get('3H', q + 42)
        count = (frames - opening - 1) // section + 2 if section else 0
        clip = dict(name=name(q + 12, q), fps=fps, flags=flags, frames=frames, guid=get('Q', q + 24), opening=opening, section=section,
                    places=r._many(f'{count}i', q + unpack_offset(section_at), count), rules=[], movement=None)
        number, stored = get('H', q + 16), get('H', q + 22)
        whole = (0., 0., 1., 1.) + (0.,) * 7
        if stored in (ONE_RELEASE, TWO_RELEASES): clip['rules'] = [(j, 0, 4, j, whole, '') for j in range(number)]
        else:
            for t in r.array(number, rel(q + 22, q), 0x70):
                chain, bone, kind, slot = get('2h2b', t)
                clip['rules'].append((chain, bone, kind, slot, get('11f', t + 0x28), name(t + 0x26, t) if get('H', t + 0x26) else ''))
        if get('H', q + 14):
            at = rel(q + 14, q)
            scales, size = get('4f', at), get('i', at + 16)
            sections = (frames - 1) // size + 1
            clip['movement'] = (scales, size, [r.data[at + o:at + o + 8] for o in r._many(f'{sections}H', at + 20, sections)])
        out['clips'].append(clip)
    return out


def decode_frames(clip, frames, bones):
    """Poses of a clip from its frame data, through the S3 track decoder. bones: dicts with pos, rot and scale."""
    count = len(bones)
    new, old = ((6 * count + 7) // 8 + 1) & ~1, ((count + 1) // 2 + 1) & ~1
    starts = [0] + list(clip['places']) if clip['opening'] else list(clip['places']) or [0]
    body, places = bytearray(), []
    for k, at in enumerate(starts):
        if at < 0: raise ValueError('the clip has a streamed section')
        end = starts[k + 1] if k + 1 < len(starts) else len(frames)
        mask = int.from_bytes(frames[at:at + new], 'little')
        nibbles = bytearray(old)
        for j in range(count):
            bits = mask >> 6 * j & 63
            if bits & 48: raise ValueError(f'bone mask {bits:#x}')
            nibbles[j // 2] |= bits << 4 * (j & 1)
        places.append(len(body))
        body += nibbles + frames[at + new:end]
        body += bytes(-len(body) % 4)
    opening, section = clip['opening'], clip['section']
    if opening not in (0, section): raise ValueError('uneven sections')
    table = bytes(52) + struct.pack(f'<{len(places)}i', *(52 + 4 * len(places) + at for at in places))
    descriptor = bytearray(table + body)
    struct.pack_into('<f2i', descriptor, 8, clip['fps'], clip['flags'], clip['frames'])
    struct.pack_into('<i', descriptor, 32, len(table))
    struct.pack_into('<2i', descriptor, 44, 52 if section else 0, section)
    reader = Model.__new__(Model)
    Reader.__init__(reader, bytes(descriptor))
    reader.bones = bones
    return reader.animation(0)
