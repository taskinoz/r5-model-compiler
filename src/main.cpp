// r5studiomdl: early Apex (MDL v54) model compiler.
//
// Command line mirrors Valve's studiomdl so Crowbar can drive it:
//   r5studiomdl --target s0 [-game <dir>] [-o <out.rmdl>] model.qc
// Output goes to <game>/models/<$modelname>, or next to the QC when -game is absent.
#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>
#include <map>

#include "build/context.h"
#include "core/log.h"
#include "core/strings.h"
#include "qc/qc.h"
#include "write/writers.h"

using namespace r2c;

static void Usage() {
    std::printf(
        "r5studiomdl - Apex early-season model compiler (MDL v54)\n"
        "usage: r5studiomdl --target <s0|s1|s2|s3> [options] <file.qc>\n"
        "  --target       required season; s0/s1 use VTX/VVD, s2/s3 use VG rev1\n"
        "  --material-guid <name=hex> bind a material to an existing RPak asset\n"
        "  --packed-positions use native 64-bit positions for packed-position shaders (s2/s3)\n"
        "  --material-type <name=type> native shader family (rgdu/rgdp/rgdc/sknu/sknp/sknc/wldu/wldc/ptcu/ptcs)\n"
        "  --surface-properties <file> the game's surfaceproperties.rson: surface ids for header/bone lookups\n"
        "  --external-assets emit a native rig and standalone sequence assets alongside the model\n"
        "  --list-targets show supported compiler profiles\n"
        "  -game <dir>     game/mod directory; output is written to <dir>/models/<$modelname>\n"
        "  -o <file>       write the .mdl to this exact path\n"
        "  -outdir <dir>   write to <dir>/<$modelname>\n"
        "  -path <dir>     extra directory to search for SMD/DMX files (repeatable)\n"
        "  -verbose        more output\n"
        "  -quiet          errors and warnings only\n"
        "  -nop4, -nox360, -fullcollide and other studiomdl flags are accepted and ignored\n");
}

int main(int argc, char** argv) {
    std::string qc, game, outFile, outDir, target;
    std::map<std::string,uint64_t> materials;
    std::map<std::string,uint8_t> materialTypes;
    bool externalAssets = false, packedPositions = false, noBvh = false;
    std::string surfaceTable;  // the game's surfaceproperties.rson: name -> id
    QcOptions opt;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        auto next = [&]() -> std::string {
            if (i + 1 >= argc) {
                std::fprintf(stderr, "ERROR: %s needs a value\n", a.c_str());
                std::exit(1);
            }
            return argv[++i];
        };
        if (a.size() > 1 && a[0] == '-') {
            std::string l = ToLower(a);
            if (l == "--target") target = ToLower(next());
            else if (l == "--list-targets") {
                std::puts("s0  MDL54 / mdl_ v8 / VTX7 + VVD4\ns1  MDL54 / mdl_ v8 / VTX7 + VVD4\ns2  MDL54 / mdl_ v9 / VG rev1\ns3  MDL54 / mdl_ v10 / VG rev1\nretail: planned; unavailable");
                return 0;
            }
            else if (l == "--external-assets") externalAssets = true;
            else if (l == "--packed-positions") packedPositions = true;
            else if (l == "--no-bvh") noBvh = true;  // diagnostics only
            else if (l == "--surface-properties") surfaceTable = next();
            else if (l == "--material-type") {
                auto value=next(); auto eq=value.find('=');
                const std::vector<std::string> names={"rgdu","rgdp","rgdc","sknu","sknp","sknc","wldu","wldc","ptcu","ptcs"};
                bool found=false;
                for(size_t type=0;type<names.size();++type)
                    if(eq!=std::string::npos && eq>0 && value.substr(eq+1)==names[type]) {
                        materialTypes[value.substr(0,eq)]=static_cast<uint8_t>(type); found=true; break;
                    }
                if(!found) { std::fprintf(stderr,"ERROR: invalid material type; expected name=rgdp (or another native shader family)\n"); return 1; }
            }
            else if (l == "--material-guid") {
                auto value=next(); auto eq=value.find('=');
                if(eq==std::string::npos) { std::fprintf(stderr,"ERROR: material binding needs name=hex\n"); return 1; }
                try {
                    size_t used=0; auto hex=value.substr(eq+1);
                    auto guid=std::stoull(hex,&used,16);
                    if(used!=hex.size() || eq==0 || !guid) throw std::invalid_argument("GUID");
                    materials[value.substr(0,eq)]=guid;
                } catch(...) { std::fprintf(stderr,"ERROR: invalid material GUID\n"); return 1; }
            }
            else if (l == "-game") game = next();
            else if (l == "-o" || l == "-out") outFile = next();
            else if (l == "-outdir") outDir = next();
            else if (l == "-path") opt.searchPaths.push_back(next());
            else if (l == "-verbose" || l == "-v") SetLogLevel(LogLevel::Verbose);
            else if (l == "-quiet") SetLogLevel(LogLevel::Quiet);
            else if (l == "-h" || l == "-help" || l == "--help") {
                Usage();
                return 0;
            } else if (l == "-t" || l == "-a" || l == "-minlod") {
                next();
            } else {
                // -nop4, -nox360, -fullcollide, -allowdebug, ... : not applicable
            }
        } else {
            qc = a;
        }
    }
    if (qc.empty()) {
        Usage();
        return 1;
    }
    if(target!="s0" && target!="s1" && target!="s2" && target!="s3") {
        std::fprintf(stderr,"ERROR: choose --target s0, s1, s2 or s3; retail is not implemented\n");
        return 1;
    }
    if (GetExtension(qc).empty()) qc += ".qc";
    auto t0 = std::chrono::steady_clock::now();
    try {
        Info("qdir:    \"%s\"", DirName(std::filesystem::absolute(std::filesystem::u8path(qc)).u8string()).c_str());
        if (!game.empty()) Info("gamedir: \"%s\"", game.c_str());
        Info("Working on \"%s\"", qc.c_str());
        auto def = ParseQC(qc, opt);
        for (const auto& binding : def->materialGuids) materials.emplace(binding.first, binding.second);
        if (!surfaceTable.empty()) {
            // the game's surface-property ids ("name: { id: N ..."), for names the QC's
            // $surfacepropid does not give
            std::ifstream in(std::filesystem::u8path(surfaceTable));
            if (!in) Fatal("cannot read surface properties \"%s\"", surfaceTable.c_str());
            std::string text((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
            std::string clean;
            for (size_t i = 0; i < text.size(); i++) {  // drop // comments
                if (text[i] == '/' && i + 1 < text.size() && text[i + 1] == '/') {
                    while (i < text.size() && text[i] != '\n') i++;
                }
                if (i < text.size()) clean += text[i];
            }
            size_t found = 0;
            for (size_t i = 0; i < clean.size(); i++) {
                if (!(std::isalnum(static_cast<unsigned char>(clean[i])) || clean[i] == '_')) continue;
                if (i && (std::isalnum(static_cast<unsigned char>(clean[i - 1])) || clean[i - 1] == '_' || clean[i - 1] == '.')) continue;
                size_t j = i;
                while (j < clean.size() && (std::isalnum(static_cast<unsigned char>(clean[j])) || clean[j] == '_' || clean[j] == '.')) j++;
                std::string name = clean.substr(i, j - i);
                size_t k = j;
                auto skip = [&]() { while (k < clean.size() && std::isspace(static_cast<unsigned char>(clean[k]))) k++; };
                skip(); if (k >= clean.size() || clean[k] != ':') continue; k++;
                skip(); if (k >= clean.size() || clean[k] != '{') continue; k++;
                skip(); if (clean.compare(k, 2, "id") != 0) continue; k += 2;
                skip(); if (k >= clean.size() || clean[k] != ':') continue; k++;
                skip();
                size_t d = k;
                while (k < clean.size() && std::isdigit(static_cast<unsigned char>(clean[k]))) k++;
                if (k == d) continue;
                def->surfacePropIds.emplace(ToLower(name), std::stoi(clean.substr(d, k - d)));
                found++;
            }
            if (!found) Fatal("no surface property ids in \"%s\"", surfaceTable.c_str());
        }
        for (const auto& anim : def->animations) {
            bool imported = anim->hasFmTrack || !anim->fmStream.empty();
            bool motionCommands = false;
            for (const auto& cmd : anim->cmds)
                if (cmd.type == QcAnimCmd::MOTION || cmd.type == QcAnimCmd::REFMOTION) motionCommands = true;
            if (imported && (anim->extractFrameMovement || anim->motionType || motionCommands || !anim->movementRecords.empty()))
                Fatal("frame-movement import conflicts with motion extraction or movement records");
            if ((anim->flags & STUDIO_FRAMEMOVEMENT) && (def->legacyMovement || def->staticProp))
                Fatal("native frame movement conflicts with legacy movement or staticprop");
        }
        if(packedPositions && target!="s2" && target!="s3") Fatal("packed positions require --target s2 or s3");
        CompiledModel model = Build(*def);
        model.packedPositions = packedPositions;
        model.name = def->modelName;
        if(EndsWithI(model.name,".mdl")) model.name.resize(model.name.size()-4);
        if(!EndsWithI(model.name,".rmdl")) model.name += ".rmdl";
        model.flags &= ~0x4000;
        if(model.HasComplexWeights()) model.flags |= 0x4000;
        model.flags |= model.extraHeaderFlags;
        for(const auto& binding:materials) {
            bool found=false;
            for(const auto& name:model.textures) if(name==binding.first) found=true;
            if(!found) Fatal("material binding '%s' does not match a texture slot",binding.first.c_str());
        }
        if(!materialTypes.empty()) {
            // command-line bindings override the QC's $materialtype slots
            if(model.materialTypes.empty()) model.materialTypes.assign(model.textures.size(),model.bones.size()>1 ? 5 : 2);
            for(const auto& binding:materialTypes) {
                bool found=false;
                for(size_t i=0;i<model.textures.size();++i) if(model.textures[i]==binding.first) {
                    model.materialTypes[i]=binding.second; found=true;
                }
                if(!found) Fatal("material type binding '%s' does not match a texture slot",binding.first.c_str());
            }
        }
        // Titanfall 2's IVP PHY and map-collision block are not Apex data; the native
        // PHY is serialised from the solids for the target season.
        std::vector<uint8_t> phy;
        if (!model.physics.phy.empty() && model.physics.apexSolids.empty())
            Fatal("internal: physics solids were not prepared for Apex");
        model.physics.phy.clear();
        // Apex replaces the per-triangle tree with the BVH block
        model.perTri = CPerTri();
        if (!noBvh) model.bvh = BuildBvh54(model);
        // each bone's BVH entry (+0xB4), as all 581 S3 models store it: 0 without a BVH or
        // with only the trace mesh; -1 with a rigid hull; jointed models number the bones
        // that have a solid in bone order (their entries' order), the rest -1
        {
            int value = model.bvh.block.empty() || model.bvh.hullEntry < 0 ? 0 : -1;
            bool jointed = !model.bvh.block.empty() && model.physics.jointed && !model.physics.apexSolids.empty();
            for (auto& b : model.bones) b.bvhEntry = jointed ? -1 : value;
            if (jointed) {
                std::vector<int> withSolid;
                for (auto& s : model.physics.apexSolids) withSolid.push_back(s.bone);
                std::sort(withSolid.begin(), withSolid.end());
                for (size_t i = 0; i < withSolid.size(); i++)
                    if (withSolid[i] >= 0 && withSolid[i] < static_cast<int>(model.bones.size()))
                        model.bones[withSolid[i]].bvhEntry = static_cast<int>(i);
            }
        }
        model.physics.collisionBlock.clear();
        model.physics.staticCollisionCount = 0;
        if (!model.physics.apexSolids.empty()) {
            phy = WritePHY54(model.physics, target == "s3", 0);
            model.physics.apexPhySize = static_cast<int>(phy.size());
        }
        if(model.bones.size()>255 && !model.jiggles.empty())
            Fatal("Apex jiggle bones need at most 255 bones (the procedural tables index bones with bytes)");
        if(!model.includeModels.empty())
            Fatal("$includemodel is not supported for Apex: use a rig and sequence assets ($externalassets)");
        // a follower is a collision object that moves with its bone, so it needs its own
        // solid (every follower of the 10 readable R5Reloaded models has one)
        for(int follower:model.boneFollowers) {
            bool solid=false;
            if(model.physics.jointed) for(auto& s:model.physics.apexSolids) solid|=s.bone==follower;
            if(!solid) Fatal("$bonefollower \"%s\": the bone has no solid of its own; give it one with $collisionjoints",
                             model.bones[follower].name.c_str());
        }
        // the command line or the QC ($externalassets) asks for the rig/sequence assets
        const bool assets = externalAssets || model.externalAssetRig;
        // addlayer/blendlayer name a sequence of this QC; v54 layers name a sequence asset,
        // so they refer to the asset that sequence is written as
        for (auto& seq : model.sequences) {
            if (!seq.layers.empty() && !assets)
                Fatal("sequence %s: Apex layers name a sequence asset, so addlayer/blendlayer need $externalassets (or --external-assets)", seq.label.c_str());
            for (const auto& l : seq.layers) {
                CSequence::AssetLayer o;
                o.guid = AssetGuid(model.sequences.at(l.sequence).label);
                o.pose = l.pose; o.flags = l.flags;
                o.start = l.start; o.peak = l.peak; o.tail = l.tail; o.end = l.end;
                seq.assetLayers.push_back(o);
            }
            seq.layers.clear();
        }
        if(assets && (model.sequences.empty() || model.sequences.front().label!="ref")) {
            CSequence reference;
            reference.label="ref";
            reference.flags=0x80000;  // STUDIO_SINGLEFRAME, as retail's ref descriptors
            reference.weights.assign(model.bones.size(),1.f);
            // its inline clip: one bind-pose frame, which has no tracks (as retail's)
            CAnimation pose;
            pose.name="@ref";
            pose.fps=30.f;
            pose.numFrames=1;
            pose.assetOnly=true;
            if (model.modelAnimations < 0) model.modelAnimations = static_cast<int>(model.animations.size());
            reference.assetAnim=static_cast<int>(model.animations.size());
            model.animations.push_back(pose);
            model.sequences.insert(model.sequences.begin(),reference);
        }
        model.externalAssetRig = assets;
        // With a rig, retail render models keep only their reference-pose descriptors
        // ("ref", and "ragdoll" where there is one); the rig owns the pose parameters, IK
        // chains and transition nodes and the sequence assets the clips (all 1,155 S0-S3
        // models with rigs). R5R maps a sequence's pose parameters and IK rules through the
        // rig and leaves that mapping null when the model has its own: a model that also
        // carried them crashed at r5apex.exe+0x1D450F (pose remap, playing a blend) and
        // +0x1CD1AA (IK chain remap, playing a sequence with IK rules).
        CompiledModel render = model;
        if (assets && model.sequences.front().animIndices.empty()) {
            render.sequences.clear();
            for (const auto& s : model.sequences)
                if (s.animIndices.empty()) render.sequences.push_back(s);
            render.modelAnimations = 0;
            render.poseParams.clear();
            render.ikChains.clear();
            render.ikAutoplayLocks.clear();
            render.nodeNames.clear();
            render.localNodeUnk = 0;
        }
        std::vector<uint8_t> mdl = WriteMDL(render,target=="s2" || target=="s3");
        auto read32=[&](size_t p) { int32_t v; std::memcpy(&v,mdl.data()+p,4); return v; };
        int checksum=read32(8);
        int textures=read32(0xD4);
        for(size_t i=0;i<model.textures.size();++i) {
            auto it=materials.find(model.textures[i]);
            if(it!=materials.end()) std::memcpy(mdl.data()+textures+i*12+4,&it->second,8);
        }
        if (!phy.empty()) std::memcpy(phy.data() + 12, &checksum, 4);
        std::vector<uint8_t> vg;
        if(target=="s2" || target=="s3") {
            vg=WriteVG(model);
            // VG uses separate streaming bytes, but retains native pre-bake allocation sizes.
            // component offsets as retail stores them for VG models (all 581 S3): VTX -1,
            // VVD after VTX, VVC after both (0 without vertex colour)
            {
                int32_t sizes[3]; std::memcpy(sizes,mdl.data()+0x1D0,12);
                int32_t offsets[3]={-1,sizes[0],sizes[2] ? sizes[0]+sizes[1] : 0};
                std::memcpy(mdl.data()+0x1C0,offsets,12);
            }
            std::memset(mdl.data()+0x21C,0,8);
        }

        std::filesystem::path out;
        if (!outFile.empty())
            out = std::filesystem::u8path(outFile);
        else if (!outDir.empty())
            out = std::filesystem::u8path(outDir) / std::filesystem::u8path(FixSlashes(model.name));
        else if (!game.empty())
            out = std::filesystem::u8path(game) / "models" / std::filesystem::u8path(FixSlashes(model.name));
        else
            out = std::filesystem::u8path(def->qcDir) / std::filesystem::u8path(FileBase(FixSlashes(model.name)) + ".mdl");
        out.replace_extension(".rmdl");
        std::error_code ec;
        if (out.has_parent_path()) std::filesystem::create_directories(out.parent_path(), ec);
        Info("---------------------");
        Info("writing %s:", out.u8string().c_str());
        std::ofstream f(out, std::ios::binary);
        if (!f) Fatal("could not write %s", out.u8string().c_str());
        f.write(reinterpret_cast<const char*>(mdl.data()), static_cast<std::streamsize>(mdl.size()));
        f.close();
        auto write=[&](const char* extension,const std::vector<uint8_t>& data) {
            auto path=out; path.replace_extension(extension);
            std::ofstream stream(path,std::ios::binary);
            if(!stream) Fatal("could not write %s",path.u8string().c_str());
            stream.write(reinterpret_cast<const char*>(data.data()),std::streamsize(data.size()));
            if(!stream) Fatal("failed writing %s",path.u8string().c_str());
        };
        if (assets) {
            write(".rrig", WriteRig54(model));
            std::string assetSet = "R5AS1\n" + target + "\n" + std::to_string(model.sequences.size()) + "\n";
            write(".assetset", std::vector<uint8_t>(assetSet.begin(), assetSet.end()));
            for (size_t si=0; si<model.sequences.size(); ++si) {
                std::string extension = ".seq" + std::to_string(si) + ".rseq";
                write(extension.c_str(), WriteSequence54(model, si));
            }
        }
        if(!phy.empty()) write(".phy",phy);
        else {
            // a stale PHY beside a model without physics would mismatch its checksum
            auto stale=out; stale.replace_extension(".phy");
            std::error_code removeError;
            std::filesystem::remove(stale,removeError);
        }
        if(!vg.empty()) write(".vg",vg);
        else if(read32(0x1D0)>0) {
            write(".dx11.vtx",WriteVTX(model,checksum));
            write(".vvd",WriteVVD(model,checksum));
            if(model.hasVertexColor || model.hasUV2) write(".vvc",WriteVVC(model,checksum));
            if(model.HasComplexWeights()) write(".vvw",WriteVVW(model,checksum));
        }
        if(!f) Fatal("failed writing model");
        int verts = 0, tris = 0;
        for (auto& bp : model.bodyParts)
            for (auto& md : bp.models) {
                verts += md.NumVerts();
                for (auto& me : md.meshes)
                    if (!me.lods.empty()) tris += static_cast<int>(me.lods[0].indices.size() / 3);
            }
        Info("bones       %7d", static_cast<int>(model.bones.size()));
        Info("vertices    %7d", verts);
        Info("triangles   %7d", tris);
        Info("sequences   %7d", static_cast<int>(model.sequences.size()));
        Info("animations  %7d", static_cast<int>(model.animations.size()));
        Info("total       %7d", static_cast<int>(mdl.size()));
        double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        Info("Completed \"%s\" in %.2f seconds (%d warnings)", qc.c_str(), secs, WarningCount());
    } catch (const CompileError& e) {
        std::printf("ERROR: %s\n", e.what());
        return 1;
    } catch (const std::exception& e) {
        std::printf("ERROR: internal: %s\n", e.what());
        return 2;
    }
    return 0;
}
