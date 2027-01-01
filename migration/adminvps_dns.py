"""One interactive DNS-01 order. Display all TXT values before asking for validation."""
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time


DOMAINS = ("gsmxar.online", "www.gsmxar.online")
NS = ("ns1.reg.ru", "ns2.reg.ru")


def signal(folder, name, data):
    tmp = folder / (name + ".tmp")
    tmp.write_text(data, encoding="ascii")
    tmp.replace(folder / name)


def hook():
    folder = Path(os.environ["GSMXAR_DNS_DIR"])
    domain = os.environ["CERTBOT_DOMAIN"]
    value = os.environ["CERTBOT_VALIDATION"]
    if domain not in DOMAINS or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", value):
        raise ValueError("Unexpected challenge")
    signal(folder, domain, value)
    if os.environ["CERTBOT_REMAINING_CHALLENGES"] == "0":
        signal(folder, "pending", "1")
        # Enter cannot unblock this process. Only the parent checks and releases it.
        while not (folder / "confirmed").is_file():
            time.sleep(1)


def lookup(name, server, recursive=False):
    import dns.flags
    import dns.message
    import dns.query
    import dns.rcode
    import dns.rdatatype
    flags = dns.flags.RD if recursive else 0
    q = dns.message.make_query(name + ".", "TXT", flags=flags)
    r = dns.query.udp(q, server, timeout=4)
    if r.flags & dns.flags.TC:
        r = dns.query.tcp(q, server, timeout=4)
    if r.rcode() != dns.rcode.NOERROR or (not recursive and not (r.flags & dns.flags.AA)):
        return []
    return [b"".join(row.strings).decode("ascii", "replace")
            for rr in r.answer if rr.rdtype == dns.rdatatype.TXT and rr.name == q.question[0].name
            for row in rr]


def ready(values, servers):
    missing = []
    for domain, expected in values.items():
        name = "_acme-challenge." + domain
        for label, ip in servers.items():
            try:
                if expected not in lookup(name, ip):
                    missing.append(label + "/" + domain)
            except Exception:
                missing.append(label + " timeout")
    if missing:
        return ", ".join(missing)
    # Never prime the public resolver with a missing record.
    for domain, expected in values.items():
        for ip in ("8.8.8.8", "1.1.1.1"):
            try:
                if expected in lookup("_acme-challenge." + domain, ip, True):
                    break
            except Exception:
                pass
        else:
            return "public DNS/" + domain
    return ""


def monitor(child, folder, servers):
    while not (folder / "pending").exists():
        if child.poll() is not None:
            return child.returncode
        time.sleep(0.5)
    values = {d: (folder / d).read_text() for d in DOMAINS if (folder / d).exists()}
    if not values:
        raise RuntimeError("No TXT records")
    print("\nREG.RU  /  gsmxar.online  /  TXT", flush=True)
    for domain, value in values.items():
        label = "_acme-challenge" + (".www" if domain.startswith("www.") else "")
        print("\nSubdomain:", label, "\nText:", value, flush=True)
    print("\nWaiting for DNS. No keypress needed. Ctrl+C cancels.", flush=True)
    previous, matches = None, 0
    while child.poll() is None:
        status = ready(values, servers)
        if status != previous:
            print("Waiting:", status or "second check", flush=True)
            previous = status
        matches = 0 if status else matches + 1
        if matches >= 2:
            print("DNS OK. Continuing Certbot.", flush=True)
            signal(folder, "confirmed", "yes")
            return child.wait()
        time.sleep(15)
    return child.returncode


def main():
    import dns.flags
    import dns.message
    import dns.query
    if os.geteuid() != 0:
        raise SystemExit("Run as root")
    os.umask(0o077)
    servers = {}
    for host in NS:
        for ip in socket.gethostbyname_ex(host)[-1][:3]:
            q = dns.message.make_query(DOMAINS[0] + ".", "SOA", flags=0)
            try:
                if dns.query.udp(q, ip, timeout=4).flags & dns.flags.AA:
                    servers[host] = ip
                    break
            except Exception:
                continue
        if host not in servers:
            raise SystemExit("REG.RU DNS not reachable. No order started.")
    script = Path(__file__).resolve()
    if script != Path("/root/gsmstage/dns.py"):
        raise SystemExit("Expected /root/gsmstage/dns.py")
    with tempfile.TemporaryDirectory(dir=script.parent) as tmp:
        cmd = ["certbot", "certonly", "-n", "--manual", "--preferred-challenges", "dns",
               "--manual-auth-hook", "/usr/bin/python3 -I /root/gsmstage/dns.py hook",
               "--cert-name", DOMAINS[0], "-d", DOMAINS[0], "-d", DOMAINS[1]]
        child = subprocess.Popen(cmd, env=dict(os.environ, GSMXAR_DNS_DIR=tmp))
        try:
            return monitor(child, Path(tmp), servers)
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait()


if __name__ == "__main__":
    if sys.argv[1:] == ["hook"]:
        hook()
    else:
        raise SystemExit(main())
