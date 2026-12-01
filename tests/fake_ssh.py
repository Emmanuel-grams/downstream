"""Stands in for ssh.exe, with an SFTP server behind it: checks the server's "identity" against known_hosts as ssh does,
asks for the password through SSH_ASKPASS, and then speaks SFTP (version 3) over its own input and output.

FAKE_SSH (JSON, in the environment):
    root      the folder the server's files are in
    key       the server's identity (as in known_hosts: "ssh-ed25519 AAAA…")
    password  what it wants ("" for none)
    short     give at most this many bytes to a read
    shuffle   answer reads out of order
    cut       hang up after this many bytes
    says      say this and stop, before signing in
    server    the path of a real sftp-server to run instead
    log       a file to append what it was started with to
"""

import json
import os
import random
import stat
import struct
import subprocess
import sys
import threading
import time

conf = json.loads(os.environ["FAKE_SSH"])
args = sys.argv[1:]
options = {a[2:].split("=", 1)[0]: a[2:].split("=", 1)[1].strip('"') for a in args if a.startswith("-o")}
host = args[args.index("--") + 1]
port = args[args.index("-p") + 1]
site = host if port == "22" else f"[{host}]:{port}"


def note(**what):
    if conf.get("log"):
        with open(conf["log"], "a", encoding="utf-8") as f:
            f.write(json.dumps(what) + "\n")


def stop(text, code=255):
    sys.stderr.write(text + "\r\n")
    sys.stderr.flush()
    sys.exit(code)


note(args=args, askpass="SSH_ASKPASS" in os.environ)
if conf.get("says"):
    stop(conf["says"])
hosts = options["UserKnownHostsFile"]
line = f"{site} {conf['key']}"
known = []
if os.path.exists(hosts):
    with open(hosts, encoding="ascii") as f:
        known = [x for x in f.read().splitlines() if x.split(" ")[0] == site]
if options["StrictHostKeyChecking"] == "accept-new":
    if not known:
        with open(hosts, "a", encoding="ascii") as f:
            f.write(line + "\n")
elif not known:
    stop(f"No ED25519 host key is known for {site} and you have requested strict checking.\r\nHost key verification failed.")
elif line not in known:
    stop("@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\r\nHost key verification failed.")
if options.get("PreferredAuthentications") == "none":
    stop(f"{host}: Permission denied (publickey,password).")
if conf.get("password"):
    if "SSH_ASKPASS" not in os.environ:
        stop("me@host: Permission denied (publickey,password).")
    got = subprocess.run([os.environ["SSH_ASKPASS"], f"me@{host}'s password: "], stdout=subprocess.PIPE, shell=False)
    offered = got.stdout.decode("utf-8").rstrip("\r\n")
    nosy = subprocess.run([os.environ["SSH_ASKPASS"], "Are you sure you want to continue connecting (yes/no)?"],
                          stdout=subprocess.PIPE)
    note(offered=offered == conf["password"], nosy=nosy.stdout.decode())
    if offered != conf["password"]:
        stop("me@host: Permission denied, please try again.\r\nme@host: Permission denied (publickey,password).")
if conf.get("server"):
    path = os.path.join(os.path.dirname(conf["server"]), "..", "..", "bin") + os.pathsep + os.environ["PATH"]
    sys.exit(subprocess.run([conf["server"]], env={**os.environ, "PATH": path}).returncode)

inp, out = sys.stdin.buffer, sys.stdout.buffer
sent = 0
handles = {}
later = []
lock = threading.Lock()


def send(kind, body):
    out.write(struct.pack(">IB", len(body) + 1, kind) + body)
    out.flush()


def flush():
    with lock:
        random.shuffle(later)
        for a in later:
            send(*a)
        later.clear()


def text(b):
    return struct.pack(">I", len(b)) + b


def status(i, code, words=b"no"):
    send(101, struct.pack(">II", i, code) + text(words) + text(b""))


def read_packet():
    head = inp.read(4)
    if len(head) < 4:
        sys.exit(0)
    body = inp.read(struct.unpack(">I", head)[0])
    return body[0], body[1:]


while True:
    kind, body = read_packet()
    if kind == 1:
        send(2, struct.pack(">I", 3))
        continue
    i, = struct.unpack_from(">I", body)
    body = body[4:]
    n = struct.unpack_from(">I", body)[0]
    name, rest = body[4:4 + n], body[4 + n:]
    if kind == 3:
        path = os.path.join(conf["root"], *name.decode("utf-8").strip("/").split("/"))
        if os.path.isdir(path):
            handles[b"d"] = path
            send(102, struct.pack(">I", i) + text(b"d"))
        elif not os.path.exists(path):
            status(i, 2)
        elif path.endswith("secret.bin"):
            status(i, 3)
        else:
            handles[b"h"] = open(path, "rb")
            send(102, struct.pack(">I", i) + text(b"h"))
    elif kind == 8:
        s = os.stat(handles[b"d"] if name == b"d" else handles[b"h"].fileno())
        send(105, struct.pack(">IIQIIIII", i, 1 | 2 | 4 | 8, s.st_size, 1000, 1000,
                              stat.S_IFDIR | 0o755 if name == b"d" else stat.S_IFREG | 0o644, 5, 1_445_412_480))
    elif kind == 5:
        at, want = struct.unpack(">QI", rest)
        if conf.get("short"):
            want = min(want, conf["short"])
        f = handles[b"h"]
        f.seek(at)
        data = f.read(want)
        if conf.get("rate"):
            time.sleep(len(data) / conf["rate"])
        answer = (103, struct.pack(">I", i) + text(data)) if data else (101, struct.pack(">II", i, 1) + text(b"") + text(b""))
        sent += len(data)
        if conf.get("cut") and sent > conf["cut"]:
            sys.exit(255)
        if conf.get("shuffle"):
            with lock:
                later.append(answer)
            if len(later) >= 4:
                flush()
            else:
                threading.Timer(0.05, flush).start()
        else:
            send(*answer)
    elif kind == 4:
        status(i, 0)
    else:
        status(i, 8)
