"""Verify the production channel code with only private staged files and loopback fixtures.
Run as python3 -I -B - in the private upload folder with v3_server_check.py.
"""
from pathlib import Path
import tempfile
import sys
import os
import shutil

sys.path.insert(0,str(Path.cwd()))
import v3_promote as promote
import pro3_channel as server
import v3_server_check as checks
from pro3.trust import validate_file, require

os.umask(0o077)
stage = Path.cwd().resolve()
initial = server.ROOT
require(stage.parent == Path("/root") and stage.name.startswith("gsmxar-1.0-"))
initial_manifest, old_bytes = server.metadata(initial,"release")
next_manifest, new_bytes = server.metadata(stage,"release")
require(initial_manifest["version"] == "3.0.0" and next_manifest["version"] == "4.0.0")
validate_file(stage/"files"/next_manifest["file"]["sha256"],next_manifest["file"],exe=True)
def qa():
    with tempfile.TemporaryDirectory(dir=stage) as sandbox:
        root = Path(sandbox)
        (root/"files").mkdir()
        for role in ("release","catalog"):
            shutil.copyfile(initial/(role+".json"),root/(role+".json"))
        for digest in {d["sha256"] for d in server.advertised(initial)}:
            shutil.copyfile(initial/"files"/digest,root/"files"/digest)
        promote.ROOT = server.ROOT = root
        promote.activate("release", stage)
        require(root.joinpath("release.json").read_bytes()==new_bytes)
        require(root.joinpath("history", "release-before-"+str(next_manifest["serial"])+".json").read_bytes()==old_bytes)
        require(initial.joinpath("release.json").read_bytes()==old_bytes)
        require(root.joinpath("catalog.json").read_bytes()==initial.joinpath("catalog.json").read_bytes())
        validate_file(root/"files"/initial_manifest["file"]["sha256"], initial_manifest["file"], exe=True)
        checks.ROOT = root
        checks.test()
        print("PASSED staged OTA activation, original release history, private API and signed downloads")

if __name__ == "__main__":
    qa()
