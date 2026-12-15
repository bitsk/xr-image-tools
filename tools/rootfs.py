#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Extensible system adapter, model overlay and exact-component composition."""
import argparse,hashlib,io,json,shutil,subprocess,sys,tarfile
from pathlib import Path,PurePosixPath
from lumen_profiles import distribution_inputs, locked_components, resolve as resolve_profile
from vendor import verify_cache
from package_bundle import export as export_packages
from storage import Guard
r=Path(__file__).resolve().parents[1]
def load(p):return json.loads(p.read_text())
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for chunk in iter(lambda:f.read(4*1024*1024),b''):h.update(chunk)
 return h.hexdigest()
def key(s):
 if not s or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-_' for c in s):raise ValueError('Invalid adapter/model/profile identifier')
 return s
integration_default=r.parent/'openkylin-xr-integration'
if not integration_default.is_dir():integration_default=Path('/usr/lib/xr/openkylin-xr-integration')
p=argparse.ArgumentParser();p.add_argument('--integration-root',type=Path,default=integration_default);p.add_argument('command',choices=['plan','prepare','assemble']);p.add_argument('--system',required=True,type=key);p.add_argument('--device',type=key);p.add_argument('--architecture',choices=['amd64','arm64','riscv64']);p.add_argument('--profile',type=key);p.add_argument('--source',help='prepare: mirror URL or existing source archive');p.add_argument('--base-archive',type=Path);p.add_argument('--artifacts',type=Path,help='JSON list of {source, destination, sha256} local artifacts');p.add_argument('--package-manifest',type=Path,help='Exact Git/deb manifest produced by xr-build-components');p.add_argument('--vendor-cache',type=Path,help='Verified cache downloaded with tools/vendor.py');p.add_argument('--output',type=Path)
p.add_argument('--apt-archives', type=Path, help='MIX: verified keys, release digests and layers of signed local APT sources')
p.add_argument('--base-sha256', help='MIX: expected digest of the prepared ARM64 system base')
p.add_argument('--series', choices=('alpha', 'lumen'), help='Select the release for shared profiles')
a=p.parse_args()
adapter_path=r/'systems'/a.system
adapter=load(adapter_path/'adapter.json')
profile = resolve_profile(distribution_inputs(r,a.profile,a.series)/'profiles', a.profile)[0] if a.profile else None
profile_device = profile.get('device') if profile else None
if profile_device and a.device and profile_device != a.device:
 p.error('Profile and device disagree')
a.device = a.device or profile_device or 'a081'
board = a.integration_root/'devices'/a.device
virtual = a.device in ('generic', 'qemu')
model = {'id':a.device,'systems':['openkylin']} if virtual else load(board/'model.json')
if a.system not in model['systems']:p.error('Model does not list this system adapter')
is_openkylin=a.system=='openkylin'
profile_id=key(a.profile or (model.get('openkylin_profile','vr') if is_openkylin else 'vr'))
inputs=distribution_inputs(r,profile_id,a.series)
profile, profile_hash = resolve_profile(inputs/'profiles', profile_id)
if virtual and profile.get('device') != a.device:p.error('Select the matching generic or QEMU profile')
arch=a.architecture or ('amd64' if virtual else adapter.get('architecture','arm64'))
if arch not in profile.get('architectures',[adapter.get('architecture','arm64')]):p.error('Unsupported architecture for this profile')
if is_openkylin:adapter={**adapter,'architecture':arch}
locks=load(inputs/'components.lock.json')
locks['components']=locked_components(locks,profile_id)
recipes=load(inputs/'build-recipes.json')
selected={n:locks['components'][n] for n in profile['components']}
board_packages=model.get('openkylin_packages',[]) if is_openkylin else []
board_bundles=model.get('openkylin_vendor_bundles',[]) if is_openkylin else []
vendor_bundles=list(dict.fromkeys([*profile.get('vendor_bundles',[]),*board_bundles]))
vendor_lock=board/'vendor.lock.json'
manifest={'schema':1,'system':adapter,'device':model,'profile':profile,'components':selected,'hardware_validated':False,'device_write_performed':False,'vendor_requirements':{'lock':str(Path('devices')/a.device/'vendor.lock.json'),'bundles':vendor_bundles},'vendor_included':False}
manifest['architecture']=arch
manifest['profile_sha256']=profile_hash
if virtual:manifest['vendor_requirements']={'bundles':[]}
if a.command=='plan':print(json.dumps(manifest,indent=2,ensure_ascii=False));sys.exit(0)
if a.output is None or a.output.exists() or a.output.is_symlink():p.error('Choose a new output directory')
space_guard=Guard(a.output)
space_guard.check(initial=True)
if a.apt_archives:
 if a.command != 'assemble' or profile_id != 'lumen-board-mix' or not a.base_archive or not a.base_sha256:
  p.error('Use signed APT assembly with the MIX profile, prepared base and base SHA-256')
 space_guard.run([sys.executable, r/'tools/lumen_mix_image.py', '--base', a.base_archive,
                 '--base-sha256', a.base_sha256, '--archives', a.apt_archives,
                 '--stage', a.output], check=True)
 sys.exit(0)
if a.command=='prepare':
 if not a.source:p.error('prepare requires --source')
 substitutions={'output':str(a.output.resolve()),'source':a.source}
 spec=adapter['prepare'];cmd=[sys.executable,str(adapter_path/spec['program'])]+[x.format(**substitutions) for x in spec['arguments']]+(['--architecture',arch] if is_openkylin else []);space_guard.run(cmd,check=True);(a.output/'composition-plan.json').write_text(json.dumps(manifest,indent=2)+'\n');sys.exit(0)
if a.base_archive is None or not a.base_archive.is_file():p.error('assemble requires an existing base archive')
for name,lock in selected.items():
 if len(lock.get('commit',''))!=40:p.error('Need exact component commits: '+name)
if board_packages:
 kernel_recipe=recipes.get('profile_recipes',{}).get(profile_id,{}).get('xr-kernel',recipes['components']['xr-kernel'])
 if 'xr-kernel' not in selected or kernel_recipe.get('device')!=a.device:p.error('Select a kernel profile for '+a.device)
 if not a.package_manifest:p.error('Provide the locked board kernel and integration package manifest')
if board_bundles and not a.vendor_cache:p.error('Provide a verified vendor cache for the board audio firmware')
if a.package_manifest and board_packages:
 package_build=load(a.package_manifest)
 if package_build['profile']!=profile_id:p.error('Package manifest uses a different board build profile')
if a.package_manifest and profile.get('architectures'):
 package_build=load(a.package_manifest)
 if package_build.get('architecture')!=arch or package_build.get('profile_sha256')!=profile_hash:p.error('Package build architecture or resolved profile differs')
if profile.get('architectures') and is_openkylin:
 import importlib.util
 spec=importlib.util.spec_from_file_location('openkylin_adapter',adapter_path/'adapter.py')
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);module.identity(a.base_archive,arch)
items=load(a.artifacts) if a.artifacts else []
if a.vendor_cache:
 items+=verify_cache(a.vendor_cache,vendor_lock,vendor_bundles);manifest['vendor_included']=True;manifest['vendor_receipt']=load(a.vendor_cache/'receipt.json')
validated=[]
for item in items:
 src=Path(item['source']);dest=PurePosixPath(item['destination'])
 if dest.is_absolute() or '..' in dest.parts or not dest.parts or dest.parts[0] not in ['opt','usr','etc','lib']:p.error('Invalid root-relative artifact destination')
 if not src.is_file() or src.is_symlink() or digest(src)!=item['sha256']:p.error('Artifact missing, symlink, or checksum mismatch')
 validated.append((src,str(dest),item['sha256']))
space_guard.check(extra=a.base_archive.stat().st_size,initial=True)
space_guard.acquire();base=a.output/('base'+''.join(a.base_archive.suffixes));space_guard.copyfile(a.base_archive,base);members={}
overlay_roots=[] if virtual else [board/model['overlay']]
if model.get('shared_overlay'):
 overlay_roots.insert(0,board.parent/model['shared_overlay'])
for overlay_root in overlay_roots:
 for q in overlay_root.rglob('*'):
  if q.is_file() and not q.is_symlink():
   dest=str(q.relative_to(overlay_root))
   if dest in members:p.error('Duplicate overlay destination '+dest)
   members[dest]=q
for q,dest,_ in validated:
 if dest in members:p.error('Duplicate overlay destination '+dest)
 members[dest]=q
with tarfile.open(a.output/'overlay.tar','w',format=tarfile.PAX_FORMAT) as tf:
 for dest,q in sorted(members.items()):
  space_guard.check()
  data=q.read_bytes();ti=tarfile.TarInfo(dest);ti.mode=q.stat().st_mode&0o777;ti.size=len(data);ti.uid=ti.gid=0;ti.mtime=0;tf.addfile(ti,io.BytesIO(data))
if a.package_manifest:
 manifest['package_repository']=export_packages(a.package_manifest,a.output,selected,digest(inputs/'components.lock.json'),list(dict.fromkeys([*profile.get('packages',[]),*board_packages])),[n for n in recipes['order'] if n in selected or n=='xr-image-tools'], recipes_path=inputs/'build-recipes.json')
manifest.update(base_archive={'name':base.name,'sha256':digest(base),'metadata_preservation':'input archive copied byte-for-byte'},overlay={'name':'overlay.tar','sha256':digest(a.output/'overlay.tar')},artifacts=[{'destination':d,'sha256':h} for _,d,h in validated],status='composition bundle; system-specific preparation, native board packages, kernel image and device acceptance are separate gates')
(a.output/'manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n');print(json.dumps({'bundle':str(a.output),'hardware_validated':False}))
space_guard.finish()
