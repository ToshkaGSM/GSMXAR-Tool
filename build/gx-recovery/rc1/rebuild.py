from pathlib import Path
import tempfile,hashlib,zipfile,subprocess,os,sys,shutil
root=Path.cwd()
staged=root/'build/gx-r12-src'
py=root/'build/gx-r1-env/Scripts/python.exe'
assert py.is_file()
outdir=root/'build/gx-recovery'
staged.mkdir(exist_ok=False)
with zipfile.ZipFile(root/'dist/GSMXAR-1.2/GSMXARTool-1.2-source.zip') as ar:
    files={f: h for h,f in (s.split('  ',1) for s in ar.read('SHA256SUMS.txt').decode().splitlines())}
    assert set(files)|{'SHA256SUMS.txt'}==set(ar.namelist())
    for name,dig in files.items():
        assert (staged/name).resolve().is_relative_to(staged)
        assert hashlib.sha256(ar.read(name)).hexdigest()==dig
    ar.extractall(staged)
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
run('src-12-tests',py,'-B','-m','unittest','discover','-s','tests','-v')
native=staged/'build/v3-engine'
native.mkdir(exist_ok=True)
original=root/'build/v3-engine'
run('src-12-cache','git','clone','--local','--no-hardlinks','--no-checkout',original/'src',native/'src')
run('src-12-pin','git','-C',native/'src','checkout','--detach','1c2f23ef263eaeba1aefd7cced2fc767defb9985')
if (original/'dev/cmake/data/bin/cmake.exe').is_file():
    shutil.copytree(original/'dev/cmake/data',native/'dev/cmake/data')
run('src-12-native','pwsh.exe','-NoProfile','-NonInteractive','-File',staged/'native/sprd/build.ps1')
run('src-12-qa',py,'-B','mtk_pro_tool.py','--verify-installation')
run('src-12-exe',py,'-B','-m','PyInstaller','--distpath','dist/GSMXAR-1.2','GSMXARTool.spec')
run('src-12-exe-qa',staged/'dist/GSMXAR-1.2/GSMXARTool.exe','--verify-installation')
print("Rebuilt in isolation",flush=True)
