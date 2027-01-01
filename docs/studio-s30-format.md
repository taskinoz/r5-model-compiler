# Apex Season 30 model data, as R5Flowstate loads it

R5Flowstate's server loads Season 3 assets and its client loads Season 30 ones. The
project ships many assets in both forms, and these notes were measured on those pairs
(773 rigs, several thousand sequences, about 600 models). What the pairs did not show was
read from the client's code. `tools/studio30.py` writes and reads this form from the
compiler's S3 output and `tools/pack30.py` packs it.

"As in S3" refers to [the v54 notes](mdl-v54-format.md). All offsets are in bytes.

## Offsets

Most offsets are 16 bits wide. An even value is the offset itself. An odd value stands for
a multiple of 32: `offset = (stored & ~1) << 4`. Offsets count from the record that holds
them, unless stated otherwise. The header counts as one record, at 0. Strings have no fixed
place.

## Header (0xF4 bytes, no magic or version)

| At | Type | Field |
|---|---|---|
| 0 | u32 | flags: S3's, plus 0x10000 when 0x2 is set and 0x80000 when the model has a rig |
| 4 | u32 | checksum |
| 8 | offset | name |
| 10 | char[33] | last 32 characters of the name without its extension |
| 43 | u8 | surface id of the surface property |
| 44, 48 | f32, i32 | mass, contents |
| 52, 54 | offset, u8 | hitbox sets, count |
| 55 | u8 | illumination attachment |
| 56 | 15 f32 | eye position, illumination position, hull, view box |
| 116, 118, 120 | u16, 2 offsets | bone count, bone headers, bone data |
| 122, 124 | u16, offset | sequences |
| 131, 132 | u8, offset | attachments (with none, 132 repeats 52) |
| 134, 136, 138 | u16, 2 offsets | node count, node names, node transitions |
| 140, 142 | u16, offset | IK chains |
| 144, 146 | u16, offset | material GUIDs (u64) |
| 148, 150, 152 | 2 u16, offset | skin slots, skin families, table; the family names follow it |
| 154, 156 | u16, offset | body parts |
| 158, 160 | u16, offset | RUI panels |
| 162, 164 | u16, offset | pose parameters |
| 166, 168 | 2 offsets | surface property, keyvalues |
| 172 | u16 | mesh count |
| 174 | offset | bone indices in name order (u16) |
| 176, 178 | offset from 176, u16 | bone states (u16), count; 180: the count per LOD |
| 196, 198 | offset from 196, u16 | vertex groups |
| 200, 202 | offset from 200, u16 | LOD switch distances (f32) |
| 204 | 2 f32 | fade distance, and the value of S3's 0x170 (-1 and 0 in a rig) |
| 214 | offset | end of the linear bone and procedural data |
| 216 | offset | source file names (an empty string) |
| 218 | offset | linear bones |
| 220, 222, 224 | u16, 2 offsets | jiggle bones: count, bone of each, and slot of every bone (255: none), as bytes |
| 226, 228 | u16, offset | bone followers (i32) |
| 230, 232 | offset, 2 i8 | collision block; its physics-hull and trace-mesh entries |

There is no place for autoplay IK locks. The converter gives them to each autoplay sequence:
a sequence's locks are captured before it is blended in and solved after it, which is the same
thing for one layer.

## Bones, hitboxes and attachments

- Bone header, 12 bytes: u32 contents, u8 0, u8 surface id, offset of the surface
  property, u16 physics bone, offset of the name.
- Bone data, 16 bytes: i16 parent, u16, i32 flags, u8 collision entry, u8 procedure type,
  offset of the procedure, i32.
- Linear bones: ten u16, which are the count and the offsets of parents (slot 2), flags (1),
  positions (3), quaternions (4), rotations (5), pose matrices (6), alignments (7) and
  scales (8). Positions, rotations and scales exist only here.
- Hitbox set, 6 bytes: name, u16 count, offset. Hitbox, 32 bytes: u16 bone, u16 group, six
  f32, name, keyvalues.
- Attachment, 56 bytes: name, u16 bone, i32 flags, 3x4 matrix.
- A surface id is the property's position in the game's table (`tools/surfaces30.json`).

### Procedural bones

Jiggle, axis and quaternion records are as in S3. Aim records (types 3 and 4) are 40 bytes:
u16 control bone, u16 aimed-at bone (or a signed byte with the attachment), then the aim
vector, up vector and base position. S3 uses 32-bit indices here.

Twist record (type 6), 48 bytes: u8 inverse (not read), f32 axis[3], u16 parent at 16, f32
quaternion at 20 (not read), u16 child at 36, i32 target count, i32 offset. Target, 36 bytes:
u16 bone, u16, f32 share, f32 position[3], f32 quaternion[4] (not read). The client takes the
twist of the child's rotation relative to the parent about `axis`, which is the line to the
child here and a vector across it in S3, and sets each target to the parent's orientation
turned by its share. The other targets have type 7. No shipped model has twist bones; this is
from the client's code (r5apex_dx12.exe+0x6043D0).

## Rig tables

- Pose parameter, 16 bytes: name, u16 flags, f32 start, end, loop.
- IK chain, 12 bytes: name, u16 type, u16 link count, offset, f32. Link, 16 bytes: u16
  bone, u16, f32 knee direction[3].
- Node names are offsets from the **name table**. The transition table holds, per node, an
  offset from the table to a u16 count and that many (u16 node, u16 sequence).

## Sequences (0x74 bytes)

| At | Type | Field |
|---|---|---|
| 0, 2 | 2 offsets | name, activity |
| 4 | u32 | flags |
| 8, 10 | 2 u16 | activity number, weight |
| 12, 14 | u16, offset | events |
| 16 | 6 f32 | bounds |
| 40, 42 | u16, offset | blend count; a table of clip offsets, from the sequence |
| 44, 48, 56 | 2 i16, 2 f32, 2 f32 | blend pose parameters, starts, ends |
| 64, 72 | 2 f32, 2 u16 | fades; entry and exit node |
| 76 | u16 | IK rule count |
| 78, 80 | u16, offset | layers |
| 82 | offset | bone weights; 1: all zero, 3: all one |
| 84, 86 | 2 u8, offset | blend width and height; pose keys |
| 88, 90 | u16, offset | IK locks |
| 94 | u16 | cycle pose parameter |
| 96, 98 | offset, u16 | activity modifiers |
| 100 | 2 i32 | IK reset mask, and S3's 0xC4 |
| 108, 110 | offset, u16 | bone weight ramps |
| 112 | offset | end of the data |

- Event, 20 bytes: f32 cycle, i32 event, i32 type, options, name.
- **Layer, 32 bytes: u64 GUID, i16 pose parameter, u16 flags, i32 0, four f32. S3 keeps the
  flags at 12 as 32 bits.**
- IK lock, 12 bytes: u16 chain, u16 flags, f32 position, f32 rotation.
- Activity modifier, 4 bytes: name, u8 negate. Ramp, 24 bytes: f32, i16 bone, u16, four f32.
- There is no place for sequence keyvalues or piecewise movement. The converter turns the
  latter into frame movement.

### Clips (48 bytes)

f32 rate, i32 flags, i32 frames, name (12), frame movement (14), u16 IK rule count (16), IK
rules (22), u64 GUID of the frame data (24), section table (42), u16 frames in the opening
(44), u16 frames per section (46).

- The frame data is an asset of its own (`asqd`). It differs from S3's only in the mask at
  the start of each section: 6 bits per bone instead of 4, padded to 2 bytes.
- The opening lies at the start of the frame data. The table names every later section as an
  i32 and has `(frames - opening - 1) // section + 2` entries: like S3's, it **ends with a
  section for the last frame**.
- Frame movement is S3's with u16 section offsets from its start.
- IK rule, 0x70 bytes: i16 chain, i16 bone, i8 type, i8 slot; error stream at 6 (u16 frames
  per section, six f32 scales) with its table at 0x20; i16 start frame at 0x22; attachment at
  0x26; eleven f32 at 0x28 (start, peak, tail, end, contact, drop, top, height, end height,
  radius, floor); position and quaternion at 0x54. The client has the two most common arrays
  built in: an offset of 3 means one plain release rule and 5 means two.

## Render data

Body part 16 bytes, model 12, mesh 20 (u16 material, u16 mesh id, i32, f32 centre[3]). A
vertex group record is i32 offset in the streamed data, i32 stored size, i32 size, and four
bytes: compression, 0, LOD count, LOD mask. One uncompressed group with every LOD is a form
that the game ships (about a third of the sampled models).

The group starts with a u8 0, u8 LOD count, u8 0, u8 LOD mask and u32 4 (the revision), then
8 bytes per LOD: u8 mesh count, u8, u8 LOD, u8, u32 offset of its meshes from that field.
Mesh, 48 bytes:

| At | Type | Field |
|---|---|---|
| 0 | u64 | vertex flags as in S3; bit 33: a second UV set |
| 8 | u32 | vertex count |
| 12, 14 | 2 u16 | stride; number of different bones used |
| 16, 20 | 2 u32 | indices: offset from 16; count, with bit 28 set |
| 24, 28 | 2 u32 | vertices: offset from 24, bytes |
| 32, 36 | 2 u32 | extra weights: offset from 32, bytes |
| 40, 44 | 2 u32 | a fourth block, empty in what the converter writes: offset from 40, bytes |

- **Studio flag 0x4000 (complex weights) selects the bone word of a vertex.** When set:
  `first | last << 10 | (influences - 1) << 24`. When clear: three byte indices, as in S3.
- **A mesh that a LOD leaves out has flags 0 and count 0**, all four offsets naming one place,
  and index word 1 << 28. With S3's flags and a zero count the client crashes in Direct3D.
- Positions are packed as in S3 where they fit (21, 21 and 22 bits of 1/1024 inch, from -1024,
  -1024 and -2048). Other meshes keep three floats.

## Physics and collision

- Physics: u16 solid count, offset of the keyvalues, then S3's `.phy` from byte 20.
- Collision block: i32 offsets of the contents masks, surface table and names, i32 entry
  count, then 40-byte entries: i32 type, nodes, vertices, leaves, surface ids, u8 number of
  id lists, u8 surface count, u16, f32 origin[3] and scale. Nodes (64-byte aligned), leaves
  and vertices are as in S3.

## Packages (RPak v8)

| Asset | Version | Head | Contents |
|---|---|---|---|
| `mdl_` | 20 | 96 | data 0, name 8, vertex groups 24, rig GUIDs 32 and count 40, vertex size 44, bounds 48 |
| `arig` | 7 | 40 | data 0, name 8, u16 sequence count 18, sequence GUIDs 24 |
| `aseq` | 14 | 64 | data 0, name 8 |
| `asqd` | 1 | 8 | frame data |

- The bounds in a model's head are the lowest corner and the **size**, not two corners.
- A model's second block holds: physics pointer, u32 physics size, u32 studio data size.
- In the asset row, the u16 after the head's "used by" and "uses" counts must be 0 for these
  types. With 1 the client refuses the pak ("asset use split out of range"). The dependency
  count is the number of assets used from the same pak, plus 1.
- The vertex data is both in the pak and in its `.starpak`.

## Mods

R5Flowstate refuses a mod, and removes it from `mods/mods.vdf`, unless:

- its scripts are in `scripts/vscripts/<author>_<mod>/`;
- its paks are named `<author>_<mod>__<name>`, in lower case.

`paks/Win64/preload.rson` lists client paks (`LevelPaks:` loads after the level's common
pak) and `paks/Win64_server/preload.rson` lists server paks (`Paks:`).

## Not covered

The fourth vertex block, compressed or split vertex groups (not written), and
frame data streamed from a starpak (not read).
