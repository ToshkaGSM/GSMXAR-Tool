from pathlib import Path
import tempfile,hashlib,zipfile,subprocess,os,sys,shutil
root=Path.cwd()
staged=root/'build/gx-r111-src'
py=root/'build/gx-r1-env/Scripts/python.exe'
assert py.is_file()
outdir=root/'build/gx-type111'
assert staged.is_dir()
with zipfile.ZipFile(root/'dist/GSMXAR-1.1.1/GSMXARTool-1.1.1-source.zip') as ar:
    files={f: h for h,f in (s.split('  ',1) for s in ar.read('SHA256SUMS.txt').decode().splitlines())}
    assert set(files)|{'SHA256SUMS.txt'}==set(ar.namelist())
    for name,dig in files.items():
        assert (staged/name).resolve().is_relative_to(staged)
        assert hashlib.sha256(ar.read(name)).hexdigest()==dig
    assert all(hashlib.sha256((staged/name).read_bytes()).hexdigest()==digest for name,digest in files.items())
    print("Validated file hashes",len(files),flush=True)
env={**os.environ,'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','QT_QPA_PLATFORM':'offscreen','LOCALAPPDATA':str(outdir/'src-test-profile')}
env.pop('PYTHONPATH',None)
def run(logname,*cmd,t=300):
    log=outdir/(logname+'.log')
    with log.open('wb') as stream:
        r=subprocess.run(cmd,cwd=staged,env=env,stdout=stream,stderr=subprocess.STDOUT,timeout=t)
    if r.returncode:
        print(log.read_text('utf8','replace')[-700:],flush=True)
        raise RuntimeError((logname,r.returncode))
    print("Passed",logname,flush=True)
run('src-111-tests',py,'-B','-m','unittest','discover','-s','tests','-v')
native=staged/'build/v3-engine'
native.mkdir(exist_ok=True)
original=root/'build/v3-engine'
assert subprocess.check_output(['git','-C',native/'src','rev-parse','HEAD']).decode().strip()=='1c2f23ef263eaeba1aefd7cced2fc767defb9985'
assert not subprocess.check_output(['git','-C',native/'src','status','--porcelain']).strip()
cmake=native/'dev/cmake/data/bin/cmake.exe'
run('src-111-config',cmake,'-S',staged/'native/sprd','-B',native/'out','-G','Visual Studio 17 2022','-A','x64','-DUNIFLASH_SOURCE='+(native/'src').as_posix())
run('src-111-native',cmake,'--build',native/'out','--config','Release','--target','pac-check','sprd-stock','--parallel','4')
run('src-111-engine',native/'out/Release/sprd-stock.exe','--version')
run('src-111-qa',py,'-B','mtk_pro_tool.py','--verify-installation')
run('src-111-exe',py,'-B','-m','PyInstaller','--distpath','dist/GSMXAR-1.1.1','GSMXARTool.spec')
run('src-111-exe-qa',staged/'dist/GSMXAR-1.1.1/GSMXARTool.exe','--verify-installation')
print("Rebuilt in isolation",flush=True)
