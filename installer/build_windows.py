#!/usr/bin/env python3
"""Build FrameSetup.exe with its embedded Frame kit: the binaries that CI built (payload/BUILD.json records how), the in-repo patches and the installer code."""
import argparse,base64,hashlib,io,json,os,re,subprocess,zipfile
from pathlib import Path
if __package__:
 from .release_bundle import files as release_files
 from .prebuilt_fex import inspect as inspect_fex
else:
 from release_bundle import files as release_files
 from prebuilt_fex import inspect as inspect_fex
ROOT=Path(__file__).resolve().parents[1]
# The only inputs that are not built here: Microsoft's Win32-OpenSSH and Valve's openvr.h. scripts/release/pins.txt pins the same bytes by URL and SHA-256.
OPENSSH_SHA256='b67ff8becd203502190ec42ac7787c24c2cd3325ed7700485fe7a1c83d2a7957'
OPENVR_SHA256='1e6ed57199896cc1f7c5484e50fa18955e97be15be690beb28d998c877ead7fd'
OPENSSH_RESOURCES=((201,'ssh.exe'),(202,'ssh-keygen.exe'),(203,'libcrypto.dll'),(204,'LICENSE.txt'),(205,'NOTICE.txt'))
MANIFEST_FORMAT='frame-easy-dfr-h264-v2'
# What CI builds (scripts/release/build-*.sh), laid out like this under --assets and below payload/ in the kit.
BINARIES=('dfr/d3d11.dll','dfr/dxgi.dll','wine/mf.dll','video/libgstvideo4linux2.so','fex/runtime.tar.xz')

def hash_bytes(data):return hashlib.sha256(data).hexdigest()
def put(path,data):path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
def zip_bytes(files):
 out=io.BytesIO()
 with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
  for name,data in sorted(files.items()):
   info=zipfile.ZipInfo(name,(1980,1,1,0,0,0));info.create_system=3;info.external_attr=0o100600<<16;z.writestr(info,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
 return out.getvalue()

def admin_bootstrap(source):
 # Privileged code comes from this package, never from an editable remote helper.
 encoded=base64.b64encode(source).decode()
 code='''import os,pwd,base64
from pathlib import Path
path=str(Path(pwd.getpwuid(int(os.environ["SUDO_UID"])).pw_dir)/".local/share/frame-pcvr-easy/swap_admin.py")
exec(compile(base64.b64decode(PAYLOAD),path,"exec"),{"__name__":"__main__","__file__":path})
'''.replace('PAYLOAD',repr(encoded))
 expression='exec(__import__("base64").b64decode("'+base64.b64encode(code.encode()).decode()+'"))'
 if len(expression)>24000:raise ValueError('Admin command exceeds the bounded Windows command line')
 return expression

def bootstrap(digest):
 code='''import sys,os,io,json,hashlib,tempfile,zipfile,subprocess,stat
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8");os.umask(0o077)
data=sys.stdin.buffer.read(128*1024*1024+1)
assert len(data)<=128*1024*1024 and hashlib.sha256(data).hexdigest()==DIGEST,"Package transfer checksum mismatch"
action=sys.argv[1];assert action in ["install","uninstall","install-replace-android"]
replace_android=action=="install-replace-android"
if replace_android:action="install"
root=Path.home()/".local/share/frame-pcvr-easy"
assert not root.is_symlink()
root.mkdir(parents=True,mode=0o700,exist_ok=True)
assert root.stat().st_uid==os.getuid() and root.stat().st_mode&0o022==0
stage=root/"staging";stage.mkdir(mode=0o700,exist_ok=True);assert not stage.is_symlink()
folder=Path(tempfile.mkdtemp(prefix="kit-",dir=stage))
with zipfile.ZipFile(io.BytesIO(data)) as z:
 entries=z.infolist();assert len(entries)<10000 and sum(i.file_size for i in entries)<256*1024*1024
 assert len({i.filename for i in entries})==len(entries)
 for i in entries:
  p=Path(i.filename)
  assert not p.is_absolute() and ".." not in p.parts and "\\\\" not in i.filename and ":" not in i.filename and not stat.S_ISLNK(i.external_attr>>16)
  target=folder/p;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(i));target.chmod(0o600)
command=[sys.executable,"-B",str(folder/"frame_setup.py"),action]
if action=="install":command.append("--accept-alpha-license")
if replace_android:command.append("--uninstall-android-first")
raise SystemExit(subprocess.call(command))
'''.replace('DIGEST',repr(digest))
 return 'exec(__import__("base64").b64decode("'+base64.b64encode(code.encode()).decode()+'"))'

def source_date_epoch(environ=os.environ):
 # lld stamps SOURCE_DATE_EPOCH into the PE header of FrameSetup.exe; without it two builds of the same inputs differ.
 value=environ.get('SOURCE_DATE_EPOCH','')
 if not re.fullmatch('[0-9]+',value):raise ValueError('SOURCE_DATE_EPOCH must be set (seconds since 1970): it is the PE timestamp of FrameSetup.exe')
 return int(value)

def check_third_party(openssh,header):
 if hash_bytes(openssh)!=OPENSSH_SHA256:raise ValueError('OpenSSH archive does not match the pinned official release')
 if hash_bytes(header)!=OPENVR_SHA256:raise ValueError('OpenVR header changed')

def check_build_record(record,hashes):
 """The CI record must name exactly the binaries of the kit, with the SHA-256 of the bytes that are embedded (hashes: kit name -> SHA-256)."""
 expected=['payload/'+n for n in BINARIES]
 if sorted(record['files'])!=sorted(expected):raise ValueError('Build record must list exactly '+', '.join(expected))
 for name,digest in record['files'].items():
  if hashes[name]!=digest:raise ValueError(name+' is not the binary of the build record')

def patch_files(record,root=ROOT):
 """The in-repo patches the binaries were built with (kit name -> bytes); each must be exactly the recorded one."""
 kit={}
 for build in record['builds'].values():
  for path,digest in build['patches'].items():
   data=(root/path).read_bytes()
   if hash_bytes(data)!=digest:raise ValueError(path+' differs from the patch the binaries were built with')
   kit['payload/sources/'+path]=data
 return kit

def make_manifest(kit):
 """MANIFEST.json of the kit (kit: name -> bytes, without MANIFEST.json): the SHA-256 of every file, which frame_setup.verify_kit checks on the Frame."""
 return {'format':MANIFEST_FORMAT,'version':'alpha-dfr-h264-swap-20261111-0.3.7','files':{n:hash_bytes(data) for n,data in sorted(kit.items())},
         'optional_swap':{'bytes':8*1024**3,'priority':10,'requires_recipient_admin_authentication':True,'persistent':False},
         'contains_game_or_prefix':False,'experimental_upscale_included':False,'third_party_original_licenses_preserved':True}

def check_private_markers(kit):
 """Own scripts and configuration must contain no development machine paths, addresses or credentials (OpenVR, licenses and the binaries are third-party bytes)."""
 for n,data in kit.items():
  if n.startswith(('support/gaze/openvr','licenses/','payload/')):continue
  for marker in (b'/Users/',b'/home/steamos/',b'192.168.1.',b'PRIVATE KEY-----',b'github_pat_'):
   if marker in data:raise ValueError('Private development marker in '+n)

def assemble_kit(assets,openvr,toolchain,build_record,root=ROOT):
 """All files of the kit except MANIFEST.json. Refuses unless the build record describes exactly the embedded binaries."""
 kit={}
 for n in ['frame_setup.py','launch.py','session.py','dependencies.py','platform_setup.py','swap_setup.py','steam_install.js','prebuilt_fex.py']:kit[n]=(root/'installer'/n).read_bytes()
 for n in ['LICENSE','LICENSE.md','LICENSE.en.md']:kit[n]=(root/n).read_bytes()
 kit['compatibility.json']=(root/'installer/compatibility.json').read_bytes()
 for n in BINARIES:kit['payload/'+n]=(assets/n).read_bytes()
 record_bytes=build_record.read_bytes();record=json.loads(record_bytes)
 check_build_record(record,{n:hash_bytes(data) for n,data in kit.items()})
 kit['payload/BUILD.json']=record_bytes
 kit.update(patch_files(record,root))
 _,fex_files=inspect_fex(kit['payload/fex/runtime.tar.xz'])
 for n,data in fex_files.items():
  if n.startswith('licenses/'):kit['licenses/FEX/'+n[len('licenses/'):]]=data
 helpers=['framectl.py','steam_cdp.py','vulkan_lookup_adapter.c','vulkan_route_probe.c','vulkan_image_probe.c','openvr_stats.cpp']
 for n in helpers:kit['support/'+n]=(root/'tools'/n).read_bytes()
 kit['support/tools/framectl.py']=(root/'tools/framectl.py').read_bytes()
 bridge=(root/'tools/frame_gaze_bridge.cpp').read_text().replace('/.local/share/frame-pcvr/gaze','/.local/share/frame-pcvr-easy/gaze')
 kit['support/gaze/frame_gaze_bridge.cpp']=bridge.encode()
 kit['support/gaze/frame_gaze_projection.h']=(root/'tools/frame_gaze_projection.h').read_bytes()
 kit['support/gaze/frame_gaze_poll.h']=(root/'tools/frame_gaze_poll.h').read_bytes()
 kit['support/gaze/gaze_shm.h']=(root/'third_party/vrchat-dfr-gaze/gaze_shm.h').read_bytes()
 kit['support/gaze/openvr.h']=(openvr/'openvr.h').read_bytes()
 for n in ['LICENSE','LICENSE-DXVK']:kit['licenses/DFR-'+n]=(root/'third_party/vrchat-dfr-gaze'/n).read_bytes()
 kit['licenses/OpenVR-LICENSE']=(openvr/'LICENSE').read_bytes()
 kit['licenses/LLVM-runtime-LICENSE.TXT']=(toolchain.parent/'LICENSE.TXT').read_bytes()
 for f in (toolchain.parent/'x86_64-w64-mingw32/share/mingw32').glob('COPYING*'):kit['licenses/MinGW/'+f.name]=f.read_bytes()
 kit['licenses/GStreamer-COPYING']=(root/'patches/gstreamer-iris-drain-restart/COPYING').read_bytes()
 kit['licenses/Wine-COPYING.LIB']=(root/'patches/wine-mf-audio-rate-resume/COPYING').read_bytes()
 kit['payload/sources/REBUILD.md']=(root/'installer/REBUILD.md').read_bytes()
 for n in ['README.ja.md','THIRD_PARTY.md']:kit[n]=(root/'installer'/n).read_bytes()
 check_private_markers(kit)
 return kit

def main():
 p=argparse.ArgumentParser(description=__doc__)
 for name in ['assets','toolchain','openvr','openssh','build-record','output']:p.add_argument('--'+name,type=Path,required=True)
 a=p.parse_args();epoch=source_date_epoch()
 archive_bytes=a.openssh.read_bytes();check_third_party(archive_bytes,(a.openvr/'openvr.h').read_bytes())
 kit=assemble_kit(a.assets,a.openvr,a.toolchain,a.build_record)
 a.output.mkdir(parents=True,exist_ok=False)
 kit['MANIFEST.json']=(json.dumps(make_manifest(kit),indent=2)+'\n').encode()
 data=zip_bytes(kit);put(a.output/'frame-payload.zip',data)
 header='#pragma once\n#define FRAME_BOOTSTRAP '+json.dumps(bootstrap(hash_bytes(data)))+'\n#define FRAME_PACKAGE_ID '+json.dumps(hash_bytes(data)[:16])+'\n#define FRAME_SWAP_BOOTSTRAP '+json.dumps(admin_bootstrap(kit['swap_setup.py']))+'\n'
 put(a.output/'generated_package.h',header.encode())
 rc='101 RCDATA "'+str((a.output/'frame-payload.zip').resolve()).replace('\\','\\\\')+'"\n1 24 "'+str((ROOT/'installer/windows/app.manifest').resolve())+'"\n'
 for resource,name in [(102,'LICENSE.md'),(103,'installer/THIRD_PARTY.md')]:rc+=str(resource)+' RCDATA "'+str((ROOT/name).resolve())+'"\n'
 with zipfile.ZipFile(io.BytesIO(archive_bytes)) as z:
  for resource,name in OPENSSH_RESOURCES:
   path=a.output/'openssh'/name;put(path,z.read('OpenSSH-Win64/'+name));rc+=str(resource)+' RCDATA "'+str(path.resolve())+'"\n'
  ssh_license,ssh_notice=z.read('OpenSSH-Win64/LICENSE.txt'),z.read('OpenSSH-Win64/NOTICE.txt')
 rc+='''1 VERSIONINFO
FILEVERSION 0,3,7,0
PRODUCTVERSION 0,3,7,0
FILEFLAGSMASK 0x3fL
FILEFLAGS 0
FILEOS 0x40004L
FILETYPE 1
BEGIN
 BLOCK "StringFileInfo"
 BEGIN
  BLOCK "040904b0"
  BEGIN
   VALUE "CompanyName", "JITOME"
   VALUE "FileDescription", "Steam Frame PCVR for VRChat alpha setup"
   VALUE "ProductName", "Steam Frame PCVR for VRChat"
   VALUE "ProductVersion", "0.3.7-alpha"
  END
 END
 BLOCK "VarFileInfo"
 BEGIN
  VALUE "Translation", 0x409, 1200
 END
END
'''
 put(a.output/'package.rc',rc.encode())
 def tool(name):return a.toolchain/name
 env=dict(os.environ,SOURCE_DATE_EPOCH=str(epoch))
 subprocess.run([str(tool('llvm-rc')),'/fo',str(a.output/'package.res'),str(a.output/'package.rc')],check=True,env=env)
 subprocess.run([str(tool('x86_64-w64-mingw32-clang++')),'-std=c++17','-O2','-Wall','-Wextra','-Werror','-municode','-mwindows','-static',
  '-I'+str(a.output),str(ROOT/'installer/windows/setup.cpp'),str(a.output/'package.res'),'-lwinhttp','-lshell32','-lole32','-lcomctl32','-luuid','-o',str(a.output/'FrameSetup.exe')],check=True,env=env)
 distribution=release_files((a.output/'FrameSetup.exe').read_bytes(),kit,ssh_license,ssh_notice)
 for name,data in distribution.items():put(a.output/name,data)
 # Build-only checksums are kept outside the end-user ZIP; publish its hash in the release notes.
 put(a.output/'SHA256SUMS.json',(json.dumps({n:hash_bytes(v) for n,v in distribution.items()},indent=2)+'\n').encode())
 archive=a.output/'SteamFrame-PCVR-VRChat-Setup-Windows-alpha.zip';archive.write_bytes(zip_bytes(distribution))
 archive.with_suffix(archive.suffix+'.sha256').write_text(hash_bytes(archive.read_bytes())+'  '+archive.name+'\n')
 print(json.dumps({'archive':str(archive),'bytes':archive.stat().st_size,'sha256':hash_bytes(archive.read_bytes()),'embedded_files':len(kit),'native_windows_gui':True,'python_on_pc_required':False},indent=2))
if __name__=='__main__':main()
