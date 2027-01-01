"""Local-only publisher recovery with the owner's backup certificate. No plaintext on disk."""
from __future__ import annotations

import argparse
from base64 import b64decode, b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ops.v3_keys import key, pub, protect
from pro3.public import PUBLIC

ROOT = Path(os.environ["LOCALAPPDATA"])
PAIR = ROOT/"GSMXAR-Migration/pc-private"
PROTECTED = ROOT/"GSMXAR/Pro3-Signing"
OPENSSL = Path(os.environ["ProgramFiles"])/"Git/mingw64/bin/openssl.exe"
CRT = PAIR/"pc.crt"
PRIVATE = PAIR/"pc.key"
PIN = "267dc365f3d376d1e535ce6854d20b95fe5b4a69bf424f0ed4ec6356eaf7b7b6"
BACKUP = PROTECTED/"Pro3-publisher.cms"


def cms(payload, *args):
    proc = subprocess.run([OPENSSL,"cms",*args],input=payload,capture_output=True,timeout=20)
    if proc.returncode or not proc.stdout:
        raise RuntimeError("CMS failed. Check the local certificate, private key and OpenSSL.")
    return proc.stdout


def unpack(data):
    raw = cms(data,"-decrypt","-binary","-inform","DER","-recip",CRT,"-inkey",PRIVATE,"-passin","pass:")
    keys = {k:Ed25519PrivateKey.from_private_bytes(b64decode(v,validate=True)) for k,v in json.loads(raw).items()}
    if {k:pub(private) for k,private in keys.items()} != PUBLIC:
        raise ValueError("The recovered identities are not the ones trusted by this client.")
    return keys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("save","check","restore"))
    action = parser.parse_args().action
    cert = x509.load_pem_x509_certificate(CRT.read_bytes())
    from cryptography.hazmat.primitives.serialization import Encoding
    if sha256(cert.public_bytes(Encoding.DER)).hexdigest() != PIN:
        raise ValueError("Unexpected local backup certificate.")
    if action=="save":
        plain=json.dumps({role:b64encode(key(role).private_bytes_raw()).decode() for role in PUBLIC}).encode()
        encrypted=cms(plain,"-encrypt","-binary","-aes-256-gcm","-outform","DER",CRT)
        unpack(encrypted)
        with BACKUP.open("xb") as f:
            f.write(encrypted)
            f.flush()
            os.fsync(f.fileno())
    keys=unpack(BACKUP.read_bytes())
    if action=="restore":
        targets={role:PROTECTED/(role+".dpapi") for role in PUBLIC}
        if any(f.exists() or f.is_symlink() for f in targets.values()):
            raise FileExistsError("Refusing to overwrite any signing material.")
        for role, f in targets.items():
            secret=protect(keys[role].private_bytes_raw())
            with f.open("xb") as output:
                output.write(secret)
            if pub(key(role))!=PUBLIC[role]:
                raise RuntimeError("DPAPI readback failed.")
    print("Owner archive verified",len(keys),"publication identities")


if __name__=="__main__":
    main()
