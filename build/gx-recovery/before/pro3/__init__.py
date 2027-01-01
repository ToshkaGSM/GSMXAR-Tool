"""GSMXAR Tool and the monotonic release counter shared with MTKClient Pro."""
PRODUCT = "GSMXAR Tool"
PRODUCT_VERSION = (1, 1, 1)
VERSION = ".".join(map(str, PRODUCT_VERSION[:2]))
if PRODUCT_VERSION[2]:
    VERSION += "." + str(PRODUCT_VERSION[2])
# Existing 3.0 clients reject software downgrades. The public product version
# is independent of the legacy channel epoch. Keep the signature namespace.
RELEASE = (3 + PRODUCT_VERSION[0], *PRODUCT_VERSION[1:])
SERVER = "https://gsmxar.online/mtkguard/v3"


def display_version(version):
    major, minor, patch = (int(x) for x in version.split("."))
    if major < 4:
        return version
    return f"{major-3}.{minor}" + (f".{patch}" if patch else "")
