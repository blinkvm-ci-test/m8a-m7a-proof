#!/usr/bin/env python3
"""Many-small-files test, the shape of a test suite's fixtures and snapshots.

smallfiles.py write DIR   -> 120,000 files of 1-8 KiB in 1,200 folders; every 20th file is fsynced, then one sync.
smallfiles.py read DIR    -> stat and read every file back, check each file's size.
smallfiles.py rewrite DIR -> rename every file, rewrite half of them in place with fsync, then delete the folder tree.
"""
import os, sys, random, shutil

N_DIRS, PER_DIR = 1200, 100

def path(root, d, f):
    return os.path.join(root, f"d{d:04d}", f"f{f:03d}.snap")

def size(d, f):
    return 1024 * (1 + (d * 7 + f * 13) % 8)

def write(root):
    payload = os.urandom(8192)
    for d in range(N_DIRS):
        os.makedirs(os.path.join(root, f"d{d:04d}"), exist_ok=True)
        for f in range(PER_DIR):
            fd = os.open(path(root, d, f), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
            os.write(fd, payload[: size(d, f)])
            if (d * PER_DIR + f) % 20 == 0:
                os.fsync(fd)
            os.close(fd)
    os.sync()

def read(root):
    total = 0
    for d in range(N_DIRS):
        for f in range(PER_DIR):
            p = path(root, d, f)
            st = os.stat(p)
            with open(p, "rb") as fh:
                b = fh.read()
            if len(b) != size(d, f) or st.st_size != len(b):
                sys.exit(f"bad size {p}")
            total += len(b)
    print(f"read {N_DIRS * PER_DIR} files, {total / 2**20:.1f} MiB")

def rewrite(root):
    rnd = random.Random(1)
    for d in range(N_DIRS):
        for f in range(PER_DIR):
            p = path(root, d, f)
            q = p + ".new"
            os.rename(p, q)
            if rnd.random() < 0.5:
                fd = os.open(q, os.O_WRONLY | os.O_TRUNC)
                os.write(fd, b"x" * size(d, f))
                os.fsync(fd)
                os.close(fd)
    shutil.rmtree(root)
    os.sync()

if __name__ == "__main__":
    {"write": write, "read": read, "rewrite": rewrite}[sys.argv[1]](sys.argv[2])
