"""Materialize the pinned Linux publisher from the reviewed 1.0.1 rollout template."""
from pathlib import Path
import re
from pro3 import VERSION, RELEASE, display_version, trust

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "ops/gx_revision.py"
TEMPLATE_SHA = "32f1560474566854271b32620e16a345178c44a53269ec8481dc9e9c55c19df4"


def stage(previous):
    trust.require(trust.sha(TEMPLATE) == TEMPLATE_SHA, "Review the publisher before staging")
    template = TEMPLATE.read_text("utf8")
    before = ROOT / "build" / ("gx-channel-" + previous)
    after = ROOT / "build" / ("gx-channel-" + VERSION)
    existing, target = before / "release.json", after / "release.json"
    old = trust.verify(existing.read_bytes(), "release", current=(4,0,0))
    new = trust.verify(target.read_bytes(), "release")
    trust.require(display_version(old["version"]) == previous and trust.version(new["version"]) == RELEASE)
    trust.require(trust.version(old["version"]) < RELEASE and old["serial"] < new["serial"])
    trust.require(trust.sha(before/"catalog.json") == trust.sha(after/"catalog.json"))
    for manifest, directory, version in ((old,before,previous), (new,after,VERSION)):
        desc = manifest["file"]
        trust.validate_file(ROOT/"dist"/("GSMXAR-"+version)/"GSMXARTool.exe",desc,exe=True)
        trust.validate_file(directory/"files"/desc["sha256"],desc,exe=True)
    names = {
        "OLD":old["file"]["sha256"], "NEW":new["file"]["sha256"],
        "OLD_BLOB":trust.sha(existing), "NEW_BLOB":trust.sha(target), "CATALOG":trust.sha(after/"catalog.json"),
    }
    for key, value in names.items():
        template, n = re.subn(rf'^{key} = "[0-9a-f]{{64}}"$', f'{key} = "{value}"', template, flags=re.M)
        trust.require(n == 1)
    for src, dst in (
        ("1.0 and 1.0.1 artifacts", f"{previous} and {VERSION} artifacts"),
        ("gsmxar-1.0.1-", f"gsmxar-{VERSION}-"),
        ("1798816118520", str(new["serial"])),
        ('"1.0.1" if updated else "1.0"', f'"{VERSION}" if updated else "{previous}"'),
        ('"4.0.1"', f'"{new["version"]}"'), ('"4.0.0"', f'"{old["version"]}"'),
        ("1.0 server announcement restored", f"{previous} server announcement restored"),
        ("1.0.1 LIVE", f"{VERSION} LIVE"),
    ):
        trust.require(src in template)
        template = template.replace(src, dst)
    compile(template, "gx_revision.py", "exec")
    folder = ROOT/"build"/("gx-deploy-"+VERSION)
    folder.mkdir(exist_ok=True)
    dest = folder/"gx_revision.py"
    if not dest.exists():
        with dest.open("x", encoding="utf-8", newline="\n") as f:
            f.write(template)
    trust.require(dest.read_text("utf8") == template, "Staging file already differs")
    print(dest, trust.sha(dest))
    print("Private stage",f"/root/gsmxar-{VERSION}-{new['serial']}")


if __name__ == "__main__":
    stage("1.0.1")
