# R5 compiler guide

Read README.md, VALIDATION.md and docs/mdl-v54-format.md before changing writers.

- Maintain the R1/R2 sibling pattern: r5studiomdl and native *54.py tools.
- Require an explicit season. S0/S1 use components; S2/S3 use VG1. Later seasons
  and retail require real profiles, not just a v54 integer or renamed executable.
- Build with build.bat, run CTest and locked uv unittest discovery. Add a native
  regression for each feature. Native tests: tests/test_compiler54.py.
- tests/legacy_v53, tools/legacy_v53 and docs/reference are inherited TF2 material,
  not native evidence. Root v53 helpers provide shared utilities only.
- Never loosen a threshold to make a model pass. Render-only passes do not prove
  metadata, collision, animation-rig or runtime equivalence.
- Fail explicitly for unsupported native features instead of emitting TF2 data.
- Reports identify compiler/tool hashes. Do not edit tools during corpus runs.
  Use build-dev.bat for experiments while build is in use.
- Game assets and research tools stay ignored under test-output. Do not distribute
  raw assets, modified extractors or game-derived output.
- Early installs: F:/Games/Apex Detours/Apex s0 through Apex s3. Retail: C:/Games/Apex.
  Do not modify or launch current retail. Coordinate shared runtime use with other
  agents before any future self-hosted game tests.
- PHY: tools/phy54.py (reader), tools/compare_phy54.py; layout in the format notes.
  `roundtrip54.py --render-only --with-physics` compares PHY as well as render data.
  Corpora: complex-native-s0/s1 (corrected VVC exports) and s2-raw/s3-raw. Keep only
  active corpora, the runtime and final reports in test-output; delete regenerated work.
  Corpus runs: `roundtrip54.py --discard-work` keeps only results.json (a full run is
  otherwise gigabytes); shard lists need LF line endings. Give each run a new folder and
  check it does not exist first: another session's evidence may already use a name
  (full54-v6 did). To stop a sharded run, stop its shell scripts before the workers,
  or the script starts the next season.
- BVH: tools/bvh54.py (reader), tools/compare_bvh54.py (run by roundtrip54 for every
  model with a BVH). In-game collision: tools/build_r5r_collision_test.py, then
  `ingame54.py --collision`. Lessons: R5R traces a SOLID_VPHYSICS prop_dynamic against
  its physics-hull entry and ignores props without a PHY (retail too); prop_physics
  needs prop_data or the game deletes it; drop physics props on level ground found by a
  search (slopes and terrain holes make them slide or fall away); trace declarations go
  at the top of the Squirrel file; close the test runtime's crashmsg.exe after a crash.
  More: TraceLineHighDetail reads the trace-mesh entry; TRACE_MASK_SHOT also hits
  hitboxes (use TRACE_MASK_SOLID to isolate collision); Squirrel limits a function's
  locals ("Too many locals"), so generated probes call helper functions; ragdolls are
  client-side (the server only sees its entity replaced) and need an ACT_DIERAGDOLL
  sequence; traces report the model's $surfaceprop, not the BVH surface table.
  Every reference descriptor (ref, ragdoll) holds an inline clip that its blend count
  (0) does not count; without one R5R reads a descriptor from whatever follows (the
  r5apex.exe+0x1CA771/0x1CA80B crashes) or divides by zero in BecomeRagdoll. R5R has no server prop_ragdoll, and client ragdolls are not found by
  GetClientEntArrayBySignifier, so ragdoll motion is not script-measurable there.
  Retail keyvalues are always compact `mdlkeyvalue{prop_data{base "X"}}`.
- Retail field checks: `headerdiff54.py --target s3 <run>/full/s3` compares every
  header, bone, attachment and material-GUID field of a `--discard-sources` run with
  retail; `importcheck54.py` imports, rebuilds and compares every retail sequence asset
  (pairing rigs through their `.rson` GUID lists; `--only` selects rigs). Freeze the
  compiler and a copy of tools/ in the run folder (both runs import tools at start).
  Lessons: a field retail sets with no predictor is stored data — find the rule over the
  whole corpus, else keep it with a QC command; asset GUIDs are `mdl54.asset_guid` of
  the path; compare identical NaN/inf as equal, not by subtraction. Pass `--models
  <exported models>` too: 90 S3 sequences belong to a model, not a rig. A survey rule is
  only as good as its predicate: "every model with a rig has one sequence" was really
  "at least one" (150 also embed `ragdoll`), and the S0 corpus caught it.
- Retail rig layout matters at runtime: a model with a rig keeps only reference poses
  and no pose parameters/IK chains/nodes (R5R crashes on blends or IK rules otherwise),
  and the rig lists sequences in case-insensitive name order (R5R binary-searches it,
  e.g. for autolayer targets). In-game imports: `build_r5r_import_test.py --case
  mastiff` (`pose_sets` sets client pose parameters by name; the CLIENT VM has no
  LookupPoseParameterIndex). When a crash names an r5apex.exe offset, disassemble it
  (pefile + capstone, function bounds from .pdata) before guessing; both crashes and
  the autolayer bug were found that way.
- Jiggle bones in game: tools/build_r5r_jiggle_test.py, then `ingame54.py --jiggle`.
  Jiggle bones are simulated on the client only; the harness steps client props sideways
  and samples an attachment on a jiggle bone (the charm's MENU_CAMERA_FOCUS) relative to
  the prop. Retail rigs (.rrig, exported with the patched RSX in test-output/bin/rsx from
  the S3 install at F:\Games\Apex Detours\Apex s3) were the reference for the rig rules.
  Animation in game: `ingame54.py --pose` compares paused client poses with an
  installed reference (tools/build_r5r_import_test.py). Check a mismatch against
  forward kinematics of the decoded clip before blaming the model: the retail drone
  disagreed because our reader misread partial-axis tracks, which our own all-axis
  encoder never writes. R5R paks are ZSTD-compressed; decompress a copy with
  `repak -decompress` and give RSX the starpaks (hard links) to export from them.
  A crashed game's crashmsg.exe (the runtime's bin/crashmsg.exe) keeps its netconsole
  port bound; closing those dialogs frees the ports. Weapon views: `ingame54.py --weapon`
  (tools/build_r5r_rui_test.py); a rebuilt viewmodel is drawn only when its RePak entry
  also names the retail rig (its animations), which RePak accepts unpackaged.
  The corpus round trip passed models that R5R still mishandled (missing linear bones,
  rig-side jiggle data), so check new runtime-facing structures in game.
- IK rules and bone followers in game: tools/build_r5r_ik_follower_test.py, then
  `ingame54.py --pose --collision`. Footstep rules trace for the ground, so its models
  stand on a level or a sloping spot (`ground` in `pose_compare`). Always include a
  control that must differ (`must_differ`): the first version passed in mid-air, where
  the rules did nothing. Read the code that consumes a field before describing it: the
  error evaluator takes every rule type but only reads the stream for one.
- Season 30 (R5Flowstate): tools/studio30.py (converter and reader), pack30.py (mod
  packer), ingame30.py (test mod builder and log judge), tests/test_studio30.py,
  docs/studio-s30-format.md. `ingame30.py build` takes the `*.report.json` of the R5R test
  paks; `judge CLIENT_LOG SERVER_LOG --out DIR` decides. Lessons: work in a copy of the
  game folder; the client logs to platform/logs/client_s30, the server to
  platform/logs/server/<id>/script_warning.log and only `Warning()` reaches that file, so
  the client reports through a client command; a refused mod is removed from
  mods/mods.vdf; client-side props have no collision, so traces use server props; spawn
  stock models beside the test models (`--control`) before calling a result wrong
  (`drop_like` in a report does this for a drop height). Client-side props are not moved by
  their sequence; `Anim_GetAttachmentAtTime` includes the movement. `--weapon` gives the player
  a weapon whose script in the copy names the test viewmodel; look at the
  `r5c_weapon_N.tga` screenshots too, because the script check also passes when nothing is
  drawn (clear any menu camera first). The
  game ships many assets in both forms: compare a converted S3 asset with its S30 twin.
- RUI panels: v54 replaced TF2's ccw bitfield by face order (ccw faces last) and the
  mask count; per-face masks derive from the bounds. Both rules came from r5apex.exe
  (R5R): scan .pdata functions with capstone for the mesh-header field offsets
  (+4/+6 uint16, +0x10/+0x14/+0x18 int32) and read what the loop does with them.
- GPL/AGPL references may be consulted, not copied into this MIT implementation.
- Run Python on extracted data with -I, with scripts outside the extraction folder.
- Packaging follows R1: package.ps1, check_package.ps1, tag-driven release.yml.
  Verify a fresh ZIP extraction. Update README, format notes and VALIDATION with
  actual executable hash and measured evidence. Parsing is not runtime proof.
