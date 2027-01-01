"""Season 30 conversion and the R5Flowstate packager, checked against compiled S3 models."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent)); sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import test_compiler54 as base
from mdl54 import Model, SequenceAsset, asset_guid
from decompile54 import write_smd, decompile
from validate54 import validate
import studio30
import pack30
import ingame30

MATERIAL=0x123456789abcdef0
ASSETS=['--external-assets','--material-guid','test/material=%016x'%MATERIAL]


def fake_repak(command,**kwargs):
    build=json.loads(Path(command[1]).read_text())
    for suffix in ('.rpak','.starpak'): (Path(build['outputDir'])/(build['name']+suffix)).write_bytes(b'server')
    return subprocess.CompletedProcess(command,0,'','')


def read_pak(data):
    """({GUID: asset}, pointer reader) of an RPak v8, by the documented layout rather than pack30's tables."""
    u=struct.unpack_from
    path,_,slabs,pages,_,_,pointers,assets,guids,depends,_,_=u('<6H6I',data,72)
    at=128+path+16*slabs
    sizes=[u('<3I',data,at+12*k)[2] for k in range(pages)]; at+=12*pages
    places=[u('<2I',data,at+8*k) for k in range(pointers)]; rows=at+8*pointers
    refs=rows+80*assets; deps=refs+8*guids; start=deps+4*depends
    offsets=[start+sum(sizes[:k]) for k in range(pages)]
    assert start+sum(sizes)==len(data)==u('<Q',data,24)[0]
    absolute=lambda place: offsets[place[0]]+place[1]
    for place in places:
        page,inside=u('<2I',data,absolute(place)); assert page<pages and inside<sizes[page]
    out={}
    for k in range(assets):
        r=u('<2Q4I2Q2H3I2HI4B4s',data,rows+80*k)
        out[r[0]]=dict(kind=r[-1],version=r[16],head=absolute(r[2:4]),star=r[6],deps=r[9],split=r[14],
                       uses=[u('<Q',data,absolute(u('<2I',data,refs+8*(r[11]+j))))[0] for j in range(r[13])],
                       users=[u('<I',data,deps+4*(r[10]+j))[0] for j in range(r[12])],index=k)
    return out,lambda at: absolute(u('<2I',data,at))


class Studio30(unittest.TestCase):
    setUpClass=classmethod(base.Compiler54.setUpClass.__func__)
    setUp=base.Compiler54.setUp
    run_compiler=base.Compiler54.run_compiler
    box_tris=base.Compiler54.box_tris

    def convert(self,qc,name='s30',extra=()):
        out,_=self.run_compiler(qc,target='s3',name=name,extra=[*ASSETS,*extra])
        model=Model(out,'s3'); rig=Model(out.with_suffix('.rrig'),'s3')
        group=studio30.read_vg(out.with_suffix('.vg').read_bytes(),packed=True,complex_weights=bool(model.get('I',0x9C)&0x4000))
        data,_,_,vertices=studio30.model(model,'mdl/test/model.rmdl',group,True)
        return out,model,rig,studio30.Studio(data).read(),vertices

    def test_offsets(self):
        for value in (0,2,0xFFFE,0x10000,0x1FFE0): self.assertEqual(studio30.unpack_offset(studio30.pack_offset(value)),value)
        for value in (3,0x10002,0x200000):
            with self.assertRaises(ValueError): studio30.pack_offset(value)

    def test_model_and_rig(self):
        qc=self.qc+'$surfaceprop "metal"\n$attachment tip arm 1 2 3\n$hbox 0 root -1 -1 -1 1 1 1\n$poseparameter "charge" -2 2\n$node "stand"\n'
        _,model,rig,new,_=self.convert(qc)
        self.assertEqual([(b['name'],b['parent'],b['pos'],b['pose']) for b in new['bones']],
                         [(b['name'],b['parent'],b['pos'],b['pose_to_bone']) for b in model.bones])
        self.assertEqual([(a[0],a[1],a[3:]) for a in new['attachments']],[(a['name'],a['bone'],tuple(a['matrix'])) for a in model.attachments])
        self.assertEqual((new['materials'],new['surface'],new['name'],new['checksum']),([MATERIAL],'metal','mdl/test/model.rmdl',model.get('I',8)))
        self.assertEqual(new['surface_id'],studio30.surface_id('metal'))
        self.assertTrue(new['flags']&0x80000)
        self.assertEqual(new['hitboxes'][0][1][0][0][2:],(-1.,-1.,-1.,1.,1.,1.))
        skeleton=studio30.Studio(studio30.rig(rig,'animrig/test/model.rrig')).read()
        self.assertEqual(skeleton['poses'],[('charge',0,-2.,2.,0.)])
        self.assertEqual((skeleton['nodes'],skeleton['transitions']),(['stand'],[[]]))

    def test_sequence_frames_events_and_layers(self):
        frames=[[((f*.5,0,0),(0,0,0),(1,1,1)),((0,0,2),(0,0,f*.01),(1,1,1))] for f in range(65)]
        write_smd(self.work/'move.smd',self.bones,frames)
        label='animseq/test/layer.rseq'
        qc=self.qc+(f'$poseparameter charge 0 1\n$sequence "{label}" "mesh.smd"\n$sequence walk {{ "move.smd"\n eventcycle "AE_MARKER" .375 "mark"\n'
                    f' autolayer "{label}" pose "charge" flags 0xc000 range 0 .25 .75 1\n}}\n')
        out,_,rig,_,_=self.convert(qc)
        source=next(s for s in (SequenceAsset(out.with_suffix(f'.seq{k}.rseq'),rig) for k in range(4)) if s.name=='walk')
        data,stored,layers=studio30.sequence(source,'animseq/test/model/walk.rseq')
        new=studio30.read_sequence(data,0,len(rig.bones))
        self.assertEqual([(round(e[0][0],6),e[1],e[2]) for e in new['events']],[(.375,'mark','AE_MARKER')])
        # the flags lie at +10 as a 16-bit value (S3: 32 bits at +12)
        self.assertEqual(new['layers'],[(asset_guid(label),0,0xC000,0,0.,.25,.75,1.)])
        self.assertEqual([struct.unpack_from('<Q',data,at)[0] for at in layers],[asset_guid(label)])
        (clip,),((_,guid,body),)=new['clips'],stored
        self.assertEqual((clip['guid'],clip['frames']),(guid,65))
        self.assertEqual(studio30.decode_frames(clip,body,rig.bones),source.animation(source.sequences[0]['animations'][0]))

    def test_vertex_bones_follow_the_weight_flag(self):
        # with the complex-weight flag: 10-bit first and last bones
        bones=[dict(name=f'b{i}',parent=i-1) for i in range(16)]
        frame=[((0,0,i),(0,0,0),(1,1,1)) for i in range(16)]
        for count,wide in ((2,False),(8,True)):
            weights=[(i,1/count) for i in range(count)]
            write_smd(self.work/'mesh.smd',bones,[frame],[('test/material',[(p,n,uv,weights) for p,n,uv,_ in self.tris[0][1]])])
            _,_,_,new,vertices=self.convert(self.qc,name=f'bones{count}')
            self.assertEqual(bool(new['flags']&0x4000),wide)
            table=struct.unpack_from('<I',vertices,12)[0]+12
            flags,n,stride,used=struct.unpack_from('<QI2H',vertices,table)
            self.assertEqual((n,used),(3,count))
            at=table+24+struct.unpack_from('<I',vertices,table+24)[0]+(12 if flags&3==2 else 16)
            for k in range(n):
                word,=struct.unpack_from('<I',vertices,at+stride*k)
                if wide: self.assertEqual((word&1023,word>>10&1023,word>>24),(0,count-1,count-1))
                else: self.assertEqual(sorted((word&255,word>>8&255)),[0,1])

    def test_mesh_missing_from_a_lod(self):
        mesh=dict(flags=0x10000001,stride=12,count=3,vertices=bytes(36),used=1,indices=bytes(6),extra=b'')
        data=studio30.vertex_groups([(0.,[mesh]),(50.,[None])])
        table=20+struct.unpack_from('<I',data,20)[0]
        self.assertEqual(struct.unpack_from('<QI',data,table),(0,0))
        words=struct.unpack_from('<8I',data,table+16)
        self.assertEqual(len({at+words[k] for k,at in ((0,16),(2,24),(4,32),(6,40))}),1)
        self.assertEqual(words[1::2],(1<<28,0,0,0))

    def test_positions_outside_the_packed_range_stay_floats(self):
        self.assertTrue(studio30._fits(struct.pack('<3f',1023.9,-1024,2047),12))
        self.assertFalse(studio30._fits(struct.pack('<3f',1025,0,0),12))

    def test_aim_bones_take_forty_bytes(self):
        bones=[dict(name=n,parent=-1 if i==0 else 0) for i,n in enumerate(('root','driver','aimer'))]
        pose=[((10*i,0,20 if i else 0),(0,0,0),(1,1,1)) for i in range(3)]
        write_smd(self.work/'proc.smd',bones,[pose],[('test/material',[(p,(0,0,1),(0,0),[(i,1.)]) for p in ((10*i,0,20),(10*i+2,0,20),(10*i,3,20))]) for i in range(3)])
        (self.work/'h.vrd').write_text('<aimconstraint> aimer root driver\n<aimvector> 1 0 0\n<upvector> 0 0 1\n<basepos> 1 2 3\n')
        out,model,_,_,_=self.convert('$modelname "test/proc.rmdl"\n$body body "proc.smd"\n$sequence idle "proc.smd"\n$proceduralbones "h.vrd"\n')
        rule,=model.interpolated_bones()
        data=studio30.model(model,'mdl/test/proc.rmdl',studio30.read_vg(out.with_suffix('.vg').read_bytes(),packed=True),True)[0]
        field=studio30.unpack_offset(struct.unpack_from('<H',data,120)[0])+16*rule['bone']
        at=field+studio30.unpack_offset(struct.unpack_from('<H',data,field+10)[0])
        self.assertEqual(data[field+9],3)
        self.assertEqual(struct.unpack_from('<2H9f',data,at),(rule['control'],rule['aim'],*rule['aimvector'],*rule['upvector'],*rule['basepos']))

    def twist(self,hand=(0,0,0),twists=(0,0,0),order=(0,1,2,3)):
        bones=[dict(name=n,parent=p) for n,p in (('root',-1),('arm',0),('hand',1),('twist',1))]
        pose=[((0,0,0),(0,0,0),(1,1,1)),((0,0,30),(.2,.3,.7),(1,1,1)),((24,0,0),hand,(1,1,1)),((8,0,0),twists,(1,1,1))]
        tris=[('test/material',[(p,(0,0,1),(0,0),[(i,1.)]) for p in ((10*i,0,20),(10*i+2,0,20),(10*i,3,20))]) for i in range(4)]
        write_smd(self.work/'twist.smd',bones,[pose],tris)
        qc='$modelname "test/twist.rmdl"\n$body body "twist.smd"\n$sequence idle "twist.smd"\n$twistbone arm hand { twist .25 }\n'
        out,_=self.run_compiler(qc,target='s3',name='twist',extra=ASSETS)
        return out,Model(out,'s3')

    def test_twist_bones(self):
        out,model=self.twist()
        rule,=model.interpolated_bones()
        names=[b['name'] for b in model.bones]
        self.assertEqual((rule['bone'],rule['type'],names[rule['control']],names[rule['child']]),(names.index('twist'),6,'arm','hand'))
        self.assertEqual([(names[t['bone']],t['share']) for t in rule['targets']],[('twist',.25)])
        self.assertAlmostEqual(rule['upvector'][0],0)   # across the line from arm to hand
        group=studio30.read_vg(out.with_suffix('.vg').read_bytes(),packed=True)
        data=studio30.model(model,'mdl/test/twist.rmdl',group,True)[0]
        field=studio30.unpack_offset(struct.unpack_from('<H',data,120)[0])+16*rule['bone']
        at=field+studio30.unpack_offset(struct.unpack_from('<H',data,field+10)[0])
        self.assertEqual(data[field+9],6)
        axis=struct.unpack_from('<3f',data,at+4)        # Season 30 keeps the line itself
        for a,b in zip(axis,(1,0,0)): self.assertAlmostEqual(a,b,places=5)
        count,inside=struct.unpack_from('<2i',data,at+40)
        self.assertEqual((struct.unpack_from('<H',data,at+16)[0],struct.unpack_from('<H',data,at+36)[0],count),(rule['control'],rule['child'],1))
        self.assertEqual(struct.unpack_from('<2Hf',data,at+inside),(rule['bone'],0,.25))

    def test_turned_twist_bones_are_refused_for_season_30(self):
        for kw in (dict(twists=(0,0,.5)),dict(hand=(.5,0,0))):
            out,model=self.twist(**kw)
            group=studio30.read_vg(out.with_suffix('.vg').read_bytes(),packed=True)
            with self.assertRaises(studio30.Unsupported): studio30.model(model,'mdl/test/twist.rmdl',group,True)

    def test_twist_bones_round_trip_and_errors(self):
        out,_=self.twist(twists=(0,.2,.5))
        source=decompile(out,self.work/'twist-src','s3')
        again,_=self.run_compiler(source.read_text(),target='s3',name='twist2',extra=['-path',str(source.parent)])
        self.assertEqual(validate(again,'s3',out,animation_metadata=True)['differences'],[])
        for bad in ('arm hand { hand .5 }','arm root { twist .5 }','arm hand { }','arm hand { twist .5 twist .5 }','hand arm { twist 1 }'):
            qc=(self.work/'twist.qc').read_text().replace('arm hand { twist .25 }',bad)
            self.run_compiler(qc,target='s3',name='bad',ok=False)

    def test_piecewise_movement_becomes_frame_movement(self):
        frames=[[((f*1.5,0,0),(0,0,0),(1,1,1)),((0,0,2),(0,0,0),(1,1,1))] for f in range(71)]
        write_smd(self.work/'move.smd',self.bones,frames)
        for option in ('walkframe 40 LX LZR walkframe 70 LX LZR',):
            out,_,rig,_,_=self.convert('$legacymovement\n'+self.qc+'$sequence walk { "move.smd" %s }\n'%option)
            source=next(s for s in (SequenceAsset(out.with_suffix(f'.seq{k}.rseq'),rig) for k in range(3)) if s.name=='walk')
            clip=source.sequences[0]['animations'][0]
            pieces=source.movements(clip); self.assertEqual(len(pieces),2)
            data,_,_=studio30.sequence(source,'animseq/test/model/walk.rseq')
            new=studio30.read_sequence(data,0,len(rig.bones))
            self.assertTrue(new['flags']&0x40000 and new['clips'][0]['flags']&0x40000)
            scales,size,sections=new['clips'][0]['movement']
            self.assertEqual((size,len(sections)),(30,3))
            # the distances at the end of each piece, and halfway along the first
            path=studio30._piecewise(pieces,71)
            for f in (0,20,40,70): self.assertAlmostEqual(sum(v*v for v in path[f][:3])**.5,1.5*f,delta=.05)
            stream=studio30._movement_from_pieces(pieces,71)
            self.assertIn(stream[:200],data)
            last=struct.unpack_from('<H',stream,24)[0]; off=struct.unpack_from('<4H',stream,last)
            for c in range(3):
                value=struct.unpack_from('<h',stream,last+off[c]+2+2*10)[0]*scales[c] if off[c] else 0
                self.assertAlmostEqual(value,path[70][c],delta=.001)

    def test_autoplay_locks_move_to_the_autoplay_sequences(self):
        bones=[dict(name=n,parent=i-1) for i,n in enumerate(('root','hip','knee','foot'))]
        pose=[((0,0,0),(0,0,0),(1,1,1)),((0,0,40),(0,-.4,0),(1,1,1)),((0,0,-20),(0,.8,0),(1,1,1)),((0,0,-20),(0,-.4,0),(1,1,1))]
        write_smd(self.work/'leg.smd',bones,[pose]*2,[('test/material',[(p,(0,0,1),(0,0),[(3,1.)]) for p in ((0,0,0),(2,0,0),(0,3,0))])])
        out,_=self.run_compiler('$modelname "test/leg.rmdl"\n$body body "leg.smd"\n$ikchain leg foot links hip knee foot\n$ikautoplaylock leg 1 .5\n'
            '$sequence idle "leg.smd"\n$sequence layer { "leg.smd" autoplay keyvalues { a b } }\n',target='s3',name='leg',extra=ASSETS)
        rig=Model(out.with_suffix('.rrig'),'s3')
        found={}
        for k in range(3):
            asset=SequenceAsset(out.with_suffix(f'.seq{k}.rseq'),rig)
            with patch('sys.stderr'): data,_,_=studio30.sequence(asset,asset.name)
            found[asset.name]=studio30.read_sequence(data,0,len(rig.bones))['locks']
        self.assertEqual(found,dict(ref=[],idle=[],layer=[(0,0,1.,.5)]))
        studio30.rig(rig,'animrig/test/leg.rrig')

    def test_package(self):
        write_smd(self.work/'box.smd',self.bones,self.frames,self.box_tris((-1,2,0),(3,5,4)))
        out,_=self.run_compiler(self.qc+'$collisionmodel "box.smd" { $mass 5 }\n',target='s3',extra=ASSETS)
        with patch('pack54.subprocess.run',side_effect=fake_repak):
            report=pack30.package([out],self.work/'pak','Some.Mod','props',self.compiler)
        self.assertEqual(report['pak'],'some_mod__props')   # a mod may preload only its own paks
        folder=self.work/'pak/Some-Mod'
        self.assertEqual({p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()},set(report['files']))
        self.assertIn('LevelPaks:',(folder/'paks/Win64/preload.rson').read_text())
        data=(folder/'paks/Win64/some_mod__props.rpak').read_bytes(); star=(folder/'paks/Win64/some_mod__props.starpak').read_bytes()
        assets,pointer=read_pak(data)
        kinds=sorted((a['kind'],a['version']) for a in assets.values() if a['kind']!=b'asqd')
        self.assertEqual(kinds,[(b'arig',7),(b'aseq',14),(b'aseq',14),(b'mdl_',20)])
        for asset in assets.values():
            inside=[assets[g] for g in asset['uses'] if g in assets]
            self.assertEqual((asset['deps'],asset['split']),(len(inside)+1,0))
            for other in inside: self.assertIn(asset['index'],other['users'])
        model=assets[asset_guid('mdl/test/model.rmdl')]
        self.assertEqual([model['uses'][0],model['uses'][-1]],[MATERIAL,asset_guid('animrig/test/model.rrig')])
        size,*box=struct.unpack_from('<I6f',data,model['head']+44)
        # the lowest corner, then the size
        self.assertEqual((*box[:3],*(a+b for a,b in zip(box,box[3:]))),Model(out,'s3').get('6f',0x6C))
        at=pointer(model['head']+24)
        self.assertEqual(data[at:at+64],star[model['star']:model['star']+64])
        self.assertEqual((size%0x1000,struct.unpack_from('<Q',star,len(star)-8)[0]),(0,1))

    def test_package_rejects_bad_names(self):
        for mod,name in (('NoDot','x'),('A.B','Upper'),('A.B','../x'),('A.B-C','x')):
            with self.assertRaises(ValueError): pack30.package([],self.work/'bad',mod,name,self.compiler)

    def test_trace_expectations_follow_the_collision_roles(self):
        class Fake:
            def __init__(self,roles): self.roles=roles
            def get(self,fmt,at): return {0x6C:(-1.,-1.,0.),0x78:(1.,1.,10.),0x214:1,0x218:self.roles}[at]
        hits=lambda roles: [t[2] is not None for t in ingame30.box_traces(Fake(roles))][::2]
        self.assertEqual([hits(r) for r in ((-1,0),(0,-1),(1,0),(-1,-1))],[[False,True],[True,True],[True,True],[False,False]])


if __name__=='__main__': unittest.main()
