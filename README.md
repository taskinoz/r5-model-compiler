# r5-model-compiler

`r5studiomdl` compiles QC with SMD or DMX sources into early **Apex Legends MDL v54**
assets. This is the experimental R5 sibling of
[r1-model-compiler](https://github.com/taskinoz/r1-model-compiler) and
[r2-model-compiler](https://github.com/taskinoz/r2-model-compiler).

**This is not a complete replacement for Respawn's asset bakery.** Native render
data and animation are implemented for Seasons 0-3.
Native PHY physics, BVH collision, RUI panels and jiggle bones are implemented. External rig/sequence
output and an S3 RePak wrapper are available; limited R5R playback/render tests are
documented in [VALIDATION.md](VALIDATION.md).
No game assets, game binaries or extraction tools are distributed.

## Targets

Every invocation requires a target. The v54 number alone does not identify an Apex
format. Profiles describe the surveyed installed builds, not every hotfix in a season.

| Target | Asset generation | Output |
| --- | --- | --- |
| `s0` | early v54 / `mdl_` v8 | `.rmdl`, `.dx11.vtx`, `.vvd`, optional `.vvc` / `.vvw` |
| `s1` | early v54 / `mdl_` v8 | same component formats |
| `s2` | early v54 / `mdl_` v9 | `.rmdl`, `.vg` revision 1 |
| `s3` | early v54 / `mdl_` v10 | `.rmdl`, `.vg` revision 1 |

Season 30 output for R5Flowstate comes from converting `s3` output ([R5Flowstate](#r5flowstate)).
Other seasons are future profiles. `--target retail` fails.
Studio layout, animation encoding and vertex generation remain separate so later
profiles can implement their real formats.

## Compile

```powershell
.\build.bat
.\build\r5studiomdl.exe --target s0 -o out\box.rmdl examples\static_prop\box.qc
.\build\r5studiomdl.exe --target s3 -o out\animated.rmdl examples\animated_prop\animated_prop.qc
.\build\r5studiomdl.exe --list-targets
```

The siblings' `-game`, `-outdir`, `-path`, `-quiet`, `-verbose`, `-nop4` and Crowbar-style
arguments remain available. Output uses `.rmdl`. Keep each target in its own output
directory so companion sets do not mix.

Implemented: static/skinned meshes (up to sixteen influences per vertex), LODs, body
groups, attachments, hitboxes, skins, SMD and binary/keyvalues2 DMX input, basic
sequences/blends/events, piecewise root-motion records, native frame movement, and native position/rotation/scale tracks. VG supports float32 positions
or explicit packed positions; normals/tangents and weights use native packing.
IK chains, IK rules with their error streams and bone followers can be compiled,
exported and compared, and have been checked in R5R (see "IK rules" and "Bone
followers" below).

`$collisionmodel` and `$collisionjoints` write the native `.phy` beside the model (see
"Physics" below). `$uipanel` and `$jigglebone` write the native v54 RUI and jiggle-bone
data (see "RUI panels and jiggle bones" below). `$proceduralbones` writes axis and quaternion
interpolation and aim constraints, `$twistbone` writes twist bones, `iklock` / `$ikautoplaylock` write IK locks (see "IK
locks" below), and `addlayer`/`blendlayer` work with `--external-assets`, where a layer
refers to another sequence asset. The compiler rejects QC include-model rig imports and
more than sixteen influences, which the format cannot hold. Some
inherited QC commands remain unimplemented. No TF2 collision or animation structures
are presented as native Apex output.

SMD and DMX retain positive influences through bone remapping and LOD processing.
Models needing more than three influences automatically use native VVD/VVW for
S0/S1 or the VG extra-weight buffer for S2/S3. Packed weights sum to one; a ratio
that cannot fit the native quantization budget fails explicitly. See the
`complex_skinning/weighted_quad.qc` example for an animated four-influence mesh.

Sequence blocks accept `event <name/id> <integer frame> "options"`. For an event
between frames, use `eventcycle <name/id> <cycle> "options"`, where cycle is finite
and between 0 and 1 inclusive. This stores the native float cycle directly.
Numeric IDs use legacy event type 0; names use native event type 1024. The animated
prop example includes a two-way blend and a fractional-cycle event.

## Physics

`$collisionmodel` (one rigid solid, optionally `$concave`) and `$collisionjoints`
(one solid per bone, with `$jointconstrain`, `$jointmerge`, `$jointmass` and the other
joint options) compile to the early-Apex `.phy`: convex hulls with polygon faces,
per-hull centroid and inscribed radius, per-solid centre, inertia and bounds, and the
keyvalue text. S3 edges also record their two faces. The header records the PHY size
and the model checksum ties them together, so keep the `.phy` with its `.rmdl`.

Each convex piece may have at most 255 vertices, 255 faces and 32 corners per face; the
compiler fails rather than writing an unrepresentable hull. Retail measures volume and
inertia from the stored faces, and so does the compiler. `tools/phy54.py`
reads and checks a PHY; `tools/compare_phy54.py` compares two.

The model also carries a BVH collision block, which traces (bullets, line-of-sight)
use. Like retail, the compiler writes:

- for `$staticprop` (or `prop_data` with `"allowstatic" "1"`): a trace mesh of the LOD 0
  render triangles of each body part's default model;
- for `$collisionmodel`: the physics hull, as triangles;
- for `$collisionjoints`: one entry per solid, in bone order.

BVH hull polygons split recursively along their shortest internal diagonal. This
matters for bent faces: their collision surface can differ from the first-vertex
fan used to measure native PHY mass properties. The PHY's stored polygons and mass
calculation remain separate from BVH triangulation.

Coordinates are packed into int16 on a power-of-two grid around a whole-inch origin; a
model too large for packing uses float vertices. As in retail, flat parallelograms are
stored as quads and mixed leaves as leaf lists. `tools/bvh54.py` reads every retail
leaf type and checks a BVH; `tools/compare_bvh54.py` compares two. `--no-bvh` omits
the block, for diagnostics only.

Runtime use in R5R (see VALIDATION.md for what was measured):

- Spawn a static model as a `prop_dynamic` with `SOLID_VPHYSICS`, as R5R's map editor
  does. Ordinary traces (`TraceLine`) hit its physics hull, so give it a
  `$collisionmodel` if bullets should stop on it; `TraceLineHighDetail` hits the exact
  trace mesh, with or without a PHY.
- A physics model spawns as a `prop_physics`, which needs a `prop_data` keyvalue or
  the game deletes it. The compiler always writes one, as retail does in every model:
  `base` comes from `$keyvalues { prop_data { "base" "Metal.Medium" } }`, else it is
  empty. Keyvalues are stored in retail's compact form.
- A jointed model becomes a ragdoll (`BecomeRagdoll`) only if a sequence has the
  `ACT_DIERAGDOLL` activity, as retail's `ragdoll` sequence does. Retail stores it as a
  reference-pose descriptor; write that as
  `$sequence "ragdoll" { referencepose activity ACT_DIERAGDOLL 1 }` (it needs a `$body`
  before it). A reference-pose descriptor has no counted blends but holds one clip,
  `@<label>`, inline as retail's do: `referencepose "pose.smd"` gives it (any number of
  frames), otherwise it is one bind-pose frame. A clip equal to the bind pose is written
  without tracks, as retail writes it. Collision and delta bases treat it as the bind
  pose.
- Traces report the model's `$surfaceprop`.

```powershell
.\build\r5studiomdl.exe --target s3 -o out\physics_box.rmdl examples\physics_prop\physics_box.qc
python tools\phy54.py out\physics_box.phy --target s3
python tools\bvh54.py out\physics_box.rmdl
```


Two collision-block options keep retail values the stored geometry cannot give (the
decompiler writes them only where needed): `$hullradius solid hull radius` stores a
hull's inscribed radius (derived otherwise from the nearest face plane: 1,240 of 1,246
S3 hulls; the rest have bent faces), and `$hullpoint solid hull x y z` keeps a stored
vertex no face uses, in solid space (w_bloodhound_axe has three).
## Piecewise root motion and IK chains

Use `$legacymovement` with animation controls `LX`, `LY`, `LZ`, `LZR` or
`walkframe <end frame> <controls...>` to extract piecewise motion into native
44-byte movement records. Root bone samples retain the remaining local pose.
The `root_motion/walking_triangle.qc` example has two movement blocks and an IK chain.
For exact record import, animation options also accept:

```text
movementrecord endFrame flags v0 v1 yaw directionX directionY directionZ positionX positionY positionZ
```

Records use animation-local frame numbers, normalized-block speed coefficients,
yaw in degrees and cumulative position in inches. End frames must increase and
remain within the clip; values must be finite. Export preserves records without
extracting motion a second time. This is a legacy piecewise path: the surveyed
S0 sequence assets instead use frame-movement streams.

For native frame movement, use `rm` (aliases `rootmotion` and `framemovement`)
on an animation to extract translation and yaw relative to its first frame.
Without `$legacymovement`, `LX`/`LY`/`LZ`/`LZR` and `walkframe` also produce native
frame streams. `root_motion/native_triangle.qc` demonstrates this path. Native
movement cannot be combined with `$legacymovement` or `$staticprop`.

`fmtrack "track.txt"` imports editable movement: four float scales on the first
line, then X/Y/Z in inches and yaw in degrees for every animation frame. Roots
must already be in place. Authored streams use native raw scalar packets and
30-frame sections, including a boundary sample. Quantization must stay within
0.001 inches and 0.005 degrees, or half the finest step that 16-bit samples allow for a long
movement (0.003 inches at 200 inches). `fmtrack` scales that are coarser than needed fail.

`fmstream "clip.fm54"` imports a validated native stream exported by
`decompile54.py`. The sidecar contains `FM54`, a little-endian uint32 frame count,
and the native payload. It preserves compressed polynomial packets without
re-quantizing them. Imported tracks must match the animation frame count and
cannot be combined with motion extraction or movement records. Raw stream
preservation does not imply a polynomial encoder.

`sectionframes N` on an `$animation` sets its frames per native section (0 for one
section). The default is retail's rule: (frames + 32) // 64 equal sections, and a clip
of up to 96 frames stays whole; frame movement follows the clip's sections when they
are given, else the same rule without the 96-frame exception. The decompiler writes
each clip's stored value.

The header's illumination attachment (0x190) is the `__illumPosition` attachment's
index + 1, else 0. `$illumpositionattachment N` stores another value verbatim; the
decompiler writes it only for retail's stale values (ten R-301 models).

`$ikchain leg foot links hip knee foot knee 1 0 0 angle_unknown 0.8660254` names
three explicit links, permitting intervening twist bones to be skipped. Omit
`links` to use the end bone's parent and grandparent. `knee` stores the first link's
direction; `angle_unknown` is the stored scalar, not an angle in degrees. Its
early-Apex default is cos(30 degrees), verified over 326 native chains. Each chain an
animation moves without a rule gets a whole-range release, as in studiomdl; `noautoik`
turns that off.

### IK rules

`ikrule <chain> <type> [options]` on an animation works as in studiomdl. The compiler
measures the foot's error on every frame and stores it with the rule. What each type does
in R5R, measured in game:

- `footstep [range start peak tail end] [contact frame] [height h]`: the client traces
  for the ground within `height` (default 18) inches above and below the foot's floor. On
  level ground at the model's origin the pose is the animation's own. On a slope the foot
  tilts with the ground and keeps its animated height along the slope's normal. With no
  ground in reach (a model in the air) the rule does little or nothing.
- `touch <bone>`: puts the end of the chain exactly on the bone, for as far as the limb
  reaches. R5R reads the stored errors of `footstep` rules only, so unlike in Source the
  animated offset from the bone is lost. Animate the target bone where the foot should be.
- `release`: gives the chain back to the animation.
- `attachment "<name>"`: the S3 client looks for the attachment only on the weapon or
  viewmodel tied to the animating character, and only within 128 inches. A prop never
  finds a target, and without one the foot stays where the rule began. (Target search read
  from the client's code; placement on a weapon is not tested in game.)
- `unlatch`: the animation's own pose.

The decompiler exports every rule type. Retail files contain only releases and touches. A
touch rule's stored errors go into an `.ik54` file beside the SMD
(`errorstream "file.ik54"`) and are reused byte for byte until the SMD or the rule
changes; then they are computed again, with a warning.

### IK locks

`iklock <chain> <position weight> <rotation weight>` on a sequence holds the end of the
chain where it was before that sequence was blended in. Put it on the sequence that is
layered over another (the one named by `addlayer`), not on the base: on a base sequence it
holds the foot at the bind pose. `$ikautoplaylock` takes the same arguments and holds the
chain against `autoplay` sequences. The client skips autoplay sequences while an entity's
animation is paused (`Anim_SetPaused`).

### Bone followers

`$bonefollower "<bone>"` gives a bone its own collision entity, so a large animated model
(a door, a ship's ramp) is solid where its animation has moved that bone. Without it the
model's moving parts have no collision of their own. Each follower bone needs its own
solid from `$collisionjoints`; the compiler stops if it has none.

## RUI panels and jiggle bones

`$uipanel "name" [hash] { ... }` takes TF2's syntax (`parent`, `vertex`, `face a b c
[ccw]`, `bounds`) with one to two parents. v54 has no winding bitfield: the compiler
writes the `ccw` faces (drawn with reversed winding) after the others and stores the
number of others as the mask count, so there is no 32-face limit. Each face's 4x4 mask
is derived from its bounds. Two options override the derived values verbatim:
`facemask 0xNNNN` (one per face, in face order) and `maskcount N` (not with `ccw`
faces).

`$jigglebone` takes studiomdl's syntax. The records are written in `$jigglebone` order,
which is the order the tables use. v54 additions:

- `tip_friction X` in the `is_flexible`/`is_rigid` section (the float after tip mass);
- an empty `is_rigid { }` before `is_flexible { ... }` sets both bits, as retail does;
- `stored_angle_limit A`, `stored_yaw_limits MIN MAX`, `stored_pitch_limits MIN MAX`
  store limit values without enabling the constraint;
- `base_values { ... }` sets the base-spring fields without enabling the spring;
- `bone_byte N` overrides the record's bone byte (default: the bone's own index).

Jiggle angles are converted in double precision, so exported angles (written with 17
significant digits) rebuild to the same floats. A model with jiggle bones may have at
most 255 bones. With `--external-assets` the jiggle bones stay in the model and the
`.rrig` keeps none, as retail rigs do; R5R simulates them on the client (see
VALIDATION.md, `ingame54.py --jiggle`).

### Twist bones

```text
$twistbone "forearm" "hand" { "forearm_twist1" 0.33 "forearm_twist2" 0.67 }
```

The listed bones take a share of the twist of the child (`hand`) about the line from the
parent (`forearm`) to it. A share of 1 follows the child fully. The listed bones and the
child must all be direct children of the parent, and the child must come before the last
listed bone in the skeleton (`$definebone` sets the order). For R5Flowstate the listed bones
must also have the parent's orientation in the reference pose, and the child must not be
twisted there, because the Season 30 client ignores those rotations.

## Materials and loading

Default output contains model components. `--external-assets` additionally writes a
`.rrig` skeleton, numbered `.seqN.rseq` sequence assets and a `.assetset` manifest.
The files follow retail's layout: the render model keeps only its reference poses
(`ref` at index zero, and `ragdoll` if declared) and no clips, pose parameters, IK
chains or nodes; the rig carries those, with the node transitions; the sequence assets
carry the clips. R5R plays the sequences from the rig (see VALIDATION.md); a model that
also kept pose parameters or IK chains crashed R5R playing blends or IK sequences. The
native external-rig sentinel enables the runtime virtual-rig mapping.
The manifest records the target and sequence count so
stale sequence files cannot enter the package. This output is available for all
four profiles. Importing arbitrary existing rig dependencies through QC is still
unsupported.

`-game` chooses an output directory. The explicit packaging and runtime tools below
perform the additional steps. Existing material assets are required.

Bind a material to an existing asset with a repeatable option:

```powershell
.\build\r5studiomdl.exe --target s3 --material-guid models/my_material=0123456789abcdef -o out\box.rmdl box.qc
```

Unbound slots contain zero GUIDs for a downstream packager to resolve. Binding does
not create a material or validate RPak dependencies.

The stored slot name must match the bound material; use `$renamematerial` when
binding an existing material with a different name. `--material-type slot=rgdp`
sets its shader family. Supported families are `rgdu`, `rgdp`, `rgdc`, `sknu`,
`sknp`, `sknc`, `wldu`, `wldc`, `ptcu`, `ptcs`. The surveyed RGDP/SKNP shaders require
`--packed-positions` (S2/S3 only). This uses the native 1/1024-inch position grid
and rejects coordinates outside its range or exceeding 0.0001-inch error.

`$renamematerial "source.bmp" "models/example.vmt"` matches the imported source
without its image extension and stores the destination exactly, including `.vmt`.
Subsequent rename rules match the restored name, so `example` and `example.vmt`
remain distinct. GUID and shader-family bindings use that final exact slot name.

The complete vertex layout must also match the shader. For example, the installed
S3 `opaque_normalz_front_sknc` debug material accepts float positions and requires
vertex colors. A runtime copy of the animated-prop QC can use:

```text
$usevertexcolor
$renamematerial "models/electricalboxes/pipesmulti" "opaque_normalz_front_sknc"
```

Bind that slot with `--material-type opaque_normalz_front_sknc=sknc` and
`--material-guid opaque_normalz_front_sknc=1421bd566ca23287`, without packed
positions. `$usevertexcolor` supplies white colors for SMD vertices. This tested
debug binding preserves the original geometry; it does not create a textured material.

For S3 / R5R, use a compatible, separately installed RePak:

```powershell
.\build\r5studiomdl.exe --target s3 --external-assets --material-guid models/electricalboxes/pipesmulti=0123456789abcdef -o out\box.rmdl examples\static_prop\box.qc
python -I tools\pack54.py --target s3 --repak "C:\Tools\RePak\repak.exe" --out out\pak --name r5c_models out\box.rmdl
```

Replace the example GUID with an asset available in the target game. Every
material slot must have a nonzero binding. The wrapper validates the component set,
stages model/rig/sequence asset paths, invokes RePak and writes a hashed report.
A model with physics needs its `.phy` beside it; the wrapper checks its size and
checksum against the model and stages it for RePak.
It produces an RPak v8 with model v10, rig v4 and sequence v7 assets plus the
mandatory streaming file. RePak and game data are not included in this repository.
For a weapon viewmodel that needs animations already installed in R5R, add
`--installed-animrig animrig/weapons/vinson/ptpov_vinson.rrig` to `pack54.py`.
This appends an installed rig reference to every packaged model; it does not copy
the rig. The model must use compatible bones and the dependency must exist in the
target game. The Flatline RUI fixture uses this reference for weapon playback.
A successful bake alone does not establish runtime compatibility. S0/S1/S2 RPak
packaging is not implemented by this wrapper.
The rig lists the sequences in the engine's name order (its sequence search needs it)
and the model lists none, as retail packages them; the rig's node transitions are
remapped to that order. Autolayers between a model's own imported sequences follow
them to their packaged paths. A rig with IK chains requires the native external-rig
sentinel written by `--external-assets`; recompile older outputs.

The experimental Windows harness prepares a separate R5R directory and records
spawns, every sequence lookup, playback/movement samples, optional `probe`
attachments and a screenshot:

```powershell
python -I tools\ingame54.py --game "F:\Games\R5R" --runtime "F:\Games\R5C-Test" --pak out\pak\r5c_models.rpak
```

Use a new directory on the same volume as R5R. Large assets use hard links or
directory junctions; configs, platform scripts and mods are copied. The harness
requires the package report, checks package hashes, uses offline settings and a
loopback SDK netconsole, and refuses to start alongside another game process.
It exits nonzero for startup failures, missing spawns/sequences or incomplete
samples. The report and netconsole log are written in the isolated directory.
`--keep-open` leaves that test game open for inspection. Windows security prompts
must be handled manually. R5R v2.6.52 has loaded the authored package and played
its sequences; see VALIDATION.md for the scope and remaining limits.
Movement samples and screenshots need
review before claiming geometry or root-motion equivalence.

## R5Flowstate

R5Flowstate's server loads Season 3 assets and its client loads Season 30 ones.
`tools/pack30.py` converts the compiler's S3 output for the client, packs both forms and
writes a mod folder that loads them on every map:

```powershell
.\build\r5studiomdl.exe --target s3 --external-assets --material-guid models/my_material=0123456789abcdef -o out\prop.rmdl prop.qc
python tools\pack30.py --repak "C:\Tools\RePak\repak.exe" --mod-id Author.MyProps --name props --out out\flowstate out\prop.rmdl
```

Copy `out\flowstate\Author-MyProps` into the game's `mods` folder and enable
`Author.MyProps` in `mods\mods.vdf`. Scripts then use the model by its path, as with a
stock model. Notes:

- The material GUIDs must exist in the Season 30 client. Season 3 materials often do not.
- The mod's own scripts belong in `scripts/vscripts/<author>_<mod>/` (lower case).
  R5Flowstate refuses the mod otherwise.
- Models, rigs, sequences, LODs, skins, body groups, physics, collision, jiggle and other
  procedural bones, RUI panels, IK rules and sequence IK locks are converted.
- Season 30 has no piecewise movement or autoplay IK locks. Piecewise movement becomes frame
  movement, and every autoplay sequence gets the locks of `$ikautoplaylock` as its own.
- Season 30 has no sequence keyvalues either. Only the server's copy keeps them, and the tool
  says so.

The format is described in [docs/studio-s30-format.md](docs/studio-s30-format.md) and the
in-game results in [VALIDATION.md](VALIDATION.md).

## Retail fields

The decompiler writes these r5 commands so a retail model rebuilds with the same
stored fields; authored models can use them too. Measured over all 581 S3 models.

- `$skinfamilies { { "a" "b" ... } "name" { ... } ... }`: the skin table as stored.
  The first family lists every texture slot once, in order (so it also sets the
  texture order); each later family is named and gives the material in every slot.
- `$headerflags 0xN`: studio flag bits ORed in after derivation. Retail's material
  bits (0x2, 0x4, 0x8, 0x80, 0x800) come from its binary materials, so the decompiler
  keeps them here. `$complexweights` stores the complex-weight vertex layout (flag
  0x4000) even when no vertex needs more than three influences.
- `$materialtype "material" sknp` and `$materialguid "material" 0xGUID`: a slot's
  shader family and existing material asset (as `--material-type` and
  `--material-guid`, which override them).
- `$surfacepropid "name" N`: the game's id for a surface property, stored as the
  header's and every bone's lookup (0 for unknown names). `--surface-properties
  <surfaceproperties.rson>` reads the ids from your installed game instead.
- `$boneflags "bone" 0xN`: a bone's stored flags verbatim. Retail sets usage bits and
  0x20/0x100000 by rules the stored data does not give; otherwise the compiler derives
  usage flags, and a static prop's bone gets every usage bit (0xFFFF00) as retail's do.
- `$externalassets`: `--external-assets` for this model (the external-rig sentinel, a
  `.rrig` and `.rseq` assets). Retail stores the sentinel in 386 of 581 S3 models,
  never for single-bone models or static props; elsewhere it is a build choice, so the
  decompiler writes the command whenever the sentinel is present.
- The lighting origin (`$illumposition`), `$fadedistance`, the header `$mass` of a model
  without physics and `$surfaceprop` are written when retail's differ from the defaults.

Derived without commands: each bone's BVH entry (+0xB4: 0 without a BVH or with only a
trace mesh, -1 with a rigid hull, else the solid's entry in bone order), empty tables at
offset 0, flex descriptors at the body parts, the follower table at the end of the file,
and VG component offsets (VTX -1, VVD after VTX, VVC after both).

## Import retail animations

`import_anim54.py` turns a standalone rig and its sequence assets (exported from your
own installation) into an editable QC include: the skeleton, pose parameters, IK
chains, each sequence's metadata, SMD clips, reference clips and native frame movement.

```powershell
python -I tools\import_anim54.py --target s3 --out work\anims --namespace drone rig.rrig a.rseq b.rseq
```

The skeleton source is the `.rrig` whose `.rson` lists the sequences, or the `.rmdl`
that lists them when a model plays sequence assets on its own skeleton (90 S3
sequences, e.g. `w_defender.rmdl`'s `charge_seq`).

Put `$include "work/anims/animations.qci"` after your `$body` lines and pass
`-path work\anims` to the compiler. Your mesh's bones must match the rig's (or keep
your model's own `$definebone` lines, drop the include's, and remove weight-list
entries for bones the model lacks; the clips are then re-encoded, as
`build_r5r_import_test.py --case mastiff` does), and the host
QC needs retail's orientation, `$origin 0 0 0 -90` (decompiled QCs have it): without it
the root bone's clips are turned 90 degrees. Imported
labels keep retail's form, the asset path (`animseq/props/.../drone_EMP.rseq`).
`pack54.py` names each packaged sequence `animseq/<model path>/<label base name>.rseq`,
as retail does, so scripts can also play it by its short name (`drone_EMP`). A
standalone sequence gets flag 0x40000 when its clips have frame movement, as all retail
assets do. The import writes `import54.report.json` with input and output hashes; it
leaves existing output untouched when an input is unsupported.

Imports reproduce the retail assets field for field (`importcheck54.py`, below). These
r5 commands carry what retail stores:

- `animstream "clip.an54"` on an `$animation`: the clip's native sections as retail
  stored them. Retail tracks use curve modes that re-encoding can't reproduce exactly
  (up to 0.0016 inches off on long root motion), so the compiler uses these bytes while
  the SMD, the skeleton and the frame count still match the import (hashes in the
  stream). Edit the SMD and the clip is re-encoded, with a warning.
- `ikrule "<chain>" release`: every IK rule in the retail S3 files is a whole-range
  release (studiomdl's automatic ones). R5Reloaded's leviathans also have `touch` rules,
  imported with their error streams (see "IK rules"). Other types are not exported.
- `autolayer "<asset path>" [pose "<param>"] [flags 0xN] [range s p t e]`: a layer that
  names a sequence asset; the compiler stores the path's asset GUID (or give `0xGUID`).
  The importer names layers by path when the target is among the imported sequences.
  `pack54.py` moves imported sequences under the model's own path and re-points layers
  between them to the moved assets; layers naming other assets keep the installed GUID.
  `--retail-paths` instead keeps each imported label as its asset path (replacing the
  installed assets).
- `$node "<name>"` declares the rig's transition nodes in order; `node`, `transition`,
  `rtransition`, `entrynode` and `exitnode` set a sequence's. The rig's transition table
  (which sequence leads from one node to another) is built from them.
- `blendaxis <0|1> "<param>" start end` blends on a given axis (some retail sequences
  blend only on axis 1); `noposekeys` stores a blend without pose keys; `axisrange
  <axis> start end` keeps the stored range of an axis without a parameter.
- `animflags 0x40` and `seqflags` keep flag bits the compiler does not derive (0x40,
  and the sequence's 0x20000, which retail sets independently of its clips).
- `weightramp "<bone>" weight start peak tail end` (formerly `unk_cc`, still accepted)
  keeps a weight ramp, a record of the sequence table at 0xC8/0xCC. R5R's sequence
  blend routine scales the sequence's weight (bone `""`) or one bone's weight by
  `lerp(1, weight, t)` while the cycle is between start and end, t rising from 0 at
  start to 1 at peak, holding to tail and falling to 0 at end. Retail uses them only in
  menu and banner sequences (e.g. a fade-in `weightramp "" 0 0 0 0 0.1`); they do not
  change a prop's played sequence or its autolayers (VALIDATION.md).
- `animflags 0x40`: R5R never reads it (no test of the bit in r5apex.exe, and an
  imported execution clip poses, times and moves identically with and without it);
  it is kept because retail stores it.

Derived without commands: a delta clip that is zero throughout is stored as all-zeros
(flag 0x20, no data); delta scale is additive (0 for an unchanged bone); positions on
retail's 128/32767-inch grid keep that grid exactly; unused blend axes of a sequence
asset store 0..1.

`tools/importcheck54.py` checks imports against retail offline: for every exported rig
it imports each supported sequence, compiles them on a stub body with
`--external-assets` and compares each rebuilt `.rseq` with the original (validate54's
metadata and full-frame comparison). It pairs sequences with rigs through the rigs'
`.rson` sequence lists, and with `--models <exported models>` pairs the rest with the
model whose `.rson` lists them. It also compares each rebuilt rig with retail's:
header counts, node names and transitions.

`tools/build_r5r_import_test.py` builds the in-game import tests: `--case drone`
imports four retail crypto-drone sequences onto the decompiled drone, and `--case
mastiff` imports all 57 sequences of the Mastiff viewmodel's rig (autolayers,
transition nodes, additive clips) onto the decompiled viewmodel. `ingame54.py --pose`
then poses each rebuild and the installed retail model at fixed cycles (and pose
parameter settings, `pose_sets`) and compares attachments (see VALIDATION.md).
`ingame54.py --weapon mp_weapon_mastiff --weapon-actions ACT_VM_ONEHANDED_DRAW:3,...`
gives the player the weapon (loaded), starts each weapon activity (or sends player
input such as `+zoom`) and logs the viewmodel's sequence every frame, so a rebuilt
viewmodel (`--viewmodel`) can be compared with retail, node transitions included.
`tools/build_r5r_delta_test.py` checks authored `subtract` clips: a base pose with
the additive clip as an autolayer must pose like the full clip.

## Inspect, export and validate

Python 3.10+, standard library only. Scripts support `-I` isolation. Export raw data
from your own installation with a compatible extractor; keep companions together.

```powershell
python -I tools\mdl54.py --target s0 out\box.rmdl
python -I tools\decompile54.py --target s3 out\animated.rmdl out\sources
python -I tools\validate54.py --target s3 out\animated.rmdl
python -I tools\roundtrip54.py --target s3 --compiler build\r5studiomdl.exe --out test-output\examples out\animated.rmdl
python -I tools\survey54.py --target s0 extracted\models --geometry --out test-output\survey.json
```

`decompile54.py` exports QC, keyvalues2 DMX meshes with preserved corner identities,
and SMD animations. Body-part names, ordered choices and blank choices are retained
as `$body`/`$bodygroup`, with all meshes of each choice in one DMX and matching LOD
replacements. The round-trip metadata check compares these choices. Mesh materials
use unique source aliases and `$renamematerial` rules to preserve their exact asset
names, including `.vmt` suffixes, case and literal backslashes. Rename destinations
are stored exactly as written; source image extensions are still stripped on import.
Supported animation export includes rectangular blend grids,
pose parameters/keys, per-blend FPS and flags, numeric/named events, fades, activity
names/modifiers, bounds and sequence bone weights. Named `$animation` definitions
keep animation settings separate from sequence playback flags. Exported `seqflags`
is a compiler extension for those sequence flags; scale/single-frame bits are derived
(a reference descriptor keeps its single-frame bit as stored). Reference descriptors
(retail `ref` and `ragdoll`) export as `referencepose` sequences, with their clip as an
SMD when it has tracks. Model keyvalues
and hitbox sets (unless generated) are exported in every mode, and an include-model
count of -1 (the external-rig linkage most retail models use) is accepted.
Default mode rejects known unsupported metadata, such as weight fixups (none in retail).
IK locks, every IK rule type, sequence keyvalues, procedural bones, RUI panels and jiggle
bones are exported. `--render-only`
explicitly discards physics, rigs and sequence metadata; add `--with-physics` to
keep the PHY. The BVH is not exported: the compiler rebuilds it from the render mesh
(`$staticprop` trace mesh) and the PHY solids, and `roundtrip54.py` compares it with
`compare_bvh54.py`. A render-only pass does
not establish full-model equivalence or runtime compatibility.

Default `roundtrip54.py` runs compare supported animation metadata, piecewise
movement records, native frame streams, IK-chain fields and every frame
of every blend as well as render geometry. To request the same checks directly,
use `validate54.py --animation-metadata --against original.rmdl`. Event cycles and
numeric metadata use an absolute tolerance of 0.000001; full-frame position,
rotation and scale limits are 0.001 inches, 0.0002 radians and 0.0016 respectively.
Frame-movement limits are 0.001 inches and 0.005 degrees; validation reports their
maximum errors separately. Render-only runs keep their narrower scope. External asset bytes are covered by authored regressions; runtime rig loading and
event dispatch remain unverified.

The v53 helpers at tools/mdl53.py, decompile53.py and phy.py supply shared binary,
math and source-export utilities. Their TF2 commands and historical tests/docs are
not Apex validation.

## Build and package

```powershell
.\build.bat
Push-Location build; ctest --output-on-failure; Pop-Location
python -m unittest discover -s tests -p "test_*.py"
uv run --locked python -m unittest discover -s tests -p "test_*.py"
.\tools\package.ps1
.\tools\check_package.ps1
```

CI follows R1: build, CTest, locked uv tests, packaging and clean-extraction checks.
The ZIP includes the compiler, native tools, docs and seven authored examples. The
package check compiles and round-trips all seven for all four targets, including
supported animation metadata and full-frame blend comparisons. Tags vX.Y.Z
require release-notes/vX.Y.Z.md and a matching pyproject.toml version; the release
workflow publishes the ZIP and SHA256SUMS.

Derived from the MIT R2 compiler. GPL/AGPL references were consulted for format facts,
not copied into the compiler. See [format notes](docs/mdl-v54-format.md) and the
[Apex tool reference review](docs/apex-tool-references.md).
Not affiliated with Respawn Entertainment, Electronic Arts or Valve.
