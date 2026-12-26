#!/usr/bin/env python3
"""Replay .github/workflows/proof.yml from a pinned commit directly on this machine, one job after another.

runwf.py --sha SHA --arm ARM --tag TAG [--jobs disk,builds,docker]

- Every `run:` step runs as the `runner` user with `bash --noprofile --norc -eo pipefail`, as GitHub runs it, with the
  workflow, job and step `env`, GITHUB_ENV and GITHUB_PATH carried between steps, and GitHub's paths
  (GITHUB_WORKSPACE=/home/runner/work/m8a-m7a-proof/m8a-m7a-proof, RUNNER_TEMP=/home/runner/work/_temp).
- `uses:` steps are replaced by what the action does on a runner:
  checkout -> a copy of the repository at SHA; setup-node -> Node NODE_VERSION's newest 24.x found on GitHub's runner
  (24.24.0) in /opt/hostedtoolcache, downloaded from nodejs.org when absent, as setup-node does on a cache miss;
  setup-buildx -> the same `docker buildx create --driver docker-container ... --use` + `inspect --bootstrap`
  (removed at job end, as the action's post step does); upload-artifact -> rows printed to the serial console.
- A failed step skips the rest of the job except `if: ${{ always() }}` steps, as on GitHub.
- Between jobs the machine is reset: workspace and temp removed, containers, images, volumes and builders removed,
  page cache dropped. Each job is timed from its first step's start to its last step's end (job.<name> row).
- Output: one `PROOF {json}` line per row/fact on /dev/console (read with ec2 get-console-output), full logs in
  /var/log/proof/.
"""
import argparse, json, os, re, shutil, subprocess, sys, time, uuid

import yaml

p = argparse.ArgumentParser()
p.add_argument("--sha", required=True)
p.add_argument("--arm", required=True)
p.add_argument("--tag", required=True)
p.add_argument("--jobs", default="disk,builds,docker")
p.add_argument("--repo", default="https://github.com/blinkvm-ci-test/m8a-m7a-proof.git")
p.add_argument("--work", default="/home/runner/work", help="GitHub's work folder (tests elsewhere use another)")
p.add_argument("--dry", action="store_true", help="print each step's replacement or script; run nothing")
a = p.parse_args()

NODE = "24.24.0"  # what actions/setup-node resolved "24" to on GitHub's runner image 20261214.36.1 (Dec 26 runs)
WORK = a.work
WS = f"{WORK}/m8a-m7a-proof/m8a-m7a-proof"
TEMP = f"{WORK}/_temp"
LOG = "/var/log/proof"
SRC = "/var/tmp/proof-src"
os.makedirs(LOG, exist_ok=True)


def emit(kind, **kw):
    line = "PROOF " + json.dumps({"k": kind, "tag": a.tag, "arm": a.arm, **kw}, separators=(",", ":"))
    with open(f"{LOG}/proof.jsonl", "a") as f:
        f.write(line[6:] + "\n")
    try:
        with open("/dev/console", "w") as c:
            c.write(line + "\n")
    except OSError:
        pass


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=True, **kw)


# The pinned workflow and its files.
if not os.path.isdir(SRC):
    sh(f"git init -q {SRC} && git -C {SRC} fetch -q --depth 1 {a.repo} {a.sha} && git -C {SRC} checkout -q FETCH_HEAD",
       check=True)
wf = yaml.safe_load(open(f"{SRC}/.github/workflows/proof.yml"))
run_id = f"direct-{a.tag}-{uuid.uuid4().hex[:6]}"
ctx = {"github.run_id": run_id, "github.workspace": WS, "runner.temp": TEMP, "inputs.arm": a.arm,
       "inputs.jobs": "all", "inputs.tag": a.tag, "github.run_attempt": "1"}


def expand(s):
    if not isinstance(s, str):
        return s

    def rep(m):
        e = m.group(1).strip()
        if e in ctx:
            return ctx[e]
        if e == "always()":
            return "true"
        raise SystemExit(f"unhandled expression: {e}")
    return re.sub(r"\$\{\{\s*(.*?)\s*\}\}", rep, s)


def reset():
    sh("pkill -f 'df -BM --output=avail' ; pkill -f samples.txt", stderr=subprocess.DEVNULL)
    sh("docker ps -aq | xargs -r docker rm -f; docker buildx ls --format '{{.Name}}' 2>/dev/null | grep '^builder-' | "
       "xargs -r -n1 docker buildx rm -f; docker system prune -af --volumes", stdout=subprocess.DEVNULL,
       stderr=subprocess.DEVNULL)
    for d in (f"{WORK}/m8a-m7a-proof", TEMP, "/mnt/proof-cache"):
        sh(f"rm -rf {d}")
    os.makedirs(WS, exist_ok=True)
    os.makedirs(TEMP, exist_ok=True)
    sh(f"chown -R runner:runner {WORK}")
    sh("sync; echo 3 > /proc/sys/vm/drop_caches")


def ensure_node():
    # setup-node with "24" takes the newest 24.x already in the tool cache (as on a BlinkVM job), else downloads.
    have = sorted((v for v in os.listdir("/opt/hostedtoolcache/node") if re.fullmatch(r"24\.\d+\.\d+", v)
                   and os.path.exists(f"/opt/hostedtoolcache/node/{v}/x64/bin/node")),
                  key=lambda v: tuple(map(int, v.split(".")))) if os.path.isdir("/opt/hostedtoolcache/node") else []
    if have:
        emit("node", version=have[-1], source="toolcache")
        return f"/opt/hostedtoolcache/node/{have[-1]}/x64/bin"
    emit("node", version=NODE, source="download")
    d = f"/opt/hostedtoolcache/node/{NODE}/x64"
    if not os.path.exists(f"{d}/bin/node"):
        os.makedirs(d, exist_ok=True)
        sh(f"curl -fsSL https://nodejs.org/dist/v{NODE}/node-v{NODE}-linux-x64.tar.xz | tar -xJ -C {d} --strip-components 1",
           check=True)
        open(f"{d}.complete", "w").close()
    return f"{d}/bin"


def dry_job(name, job):
    for i, step in enumerate(job["steps"]):
        print(f"--- {name} {i} {step.get('name') or step.get('uses')} if={step.get('if','')}")
        print(step.get("uses") or expand(step["run"])[:400])
    print("env:", {k: expand(v) for k, v in {**(wf.get('env') or {}), **(job.get('env') or {})}.items()})


def run_job(name, job):
    if a.dry:
        return dry_job(name, job)
    reset()
    env = {k: str(expand(v)) for k, v in (wf.get("env") or {}).items()}
    env.update({k: str(expand(v)) for k, v in (job.get("env") or {}).items()})
    base = {"HOME": "/home/runner", "USER": "runner", "CI": "true", "GITHUB_ACTIONS": "true",
            "GITHUB_WORKSPACE": WS, "RUNNER_TEMP": TEMP, "GITHUB_JOB": name, "GITHUB_RUN_ID": run_id,
            "GITHUB_RUN_ATTEMPT": "1", "RUNNER_NAME": f"direct-{a.tag}", "RUNNER_OS": "Linux", "RUNNER_ARCH": "X64",
            "GITHUB_REPOSITORY": "blinkvm-ci-test/m8a-m7a-proof", "GITHUB_SHA": a.sha,
            "LANG": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"}
    path_add = []
    extra_env = {}
    builders = []
    failed = None
    t_job = time.time()
    for i, step in enumerate(job["steps"]):
        cond = str(step.get("if", ""))
        always = "always()" in cond
        if failed and not always:
            emit("step", job=name, step=step.get("name", step.get("uses")), status="skipped")
            continue
        sname = step.get("name") or step.get("uses") or f"step{i}"
        senv = {**base, **env, **extra_env, **{k: str(expand(v)) for k, v in (step.get("env") or {}).items()}}
        genv, gpath = f"{TEMP}/_env_{i}", f"{TEMP}/_path_{i}"
        for f in (genv, gpath):
            open(f, "w").close()
            shutil.chown(f, "runner", "runner")
        senv["GITHUB_ENV"], senv["GITHUB_PATH"] = genv, gpath
        senv["PATH"] = ":".join(path_add[::-1] + ["/home/runner/.local/bin", "/usr/local/sbin", "/usr/local/bin",
                                                  "/usr/sbin", "/usr/bin", "/sbin", "/bin", "/snap/bin"])
        t0 = time.time()
        logf = open(f"{LOG}/{name}-{i:02d}.log", "w")
        rc = 0
        uses = step.get("uses", "")
        if uses.startswith("actions/checkout@"):
            rc = sh(f"rm -rf {WS} && cp -a {SRC} {WS} && chown -R runner:runner {WORK}/m8a-m7a-proof",
                    stdout=logf, stderr=logf).returncode
        elif uses.startswith("actions/setup-node@"):
            try:
                path_add.append(ensure_node())
            except subprocess.CalledProcessError:
                rc = 1
        elif uses.startswith("docker/setup-buildx-action@"):
            b = f"builder-{uuid.uuid4()}"
            builders.append(b)
            rc = sh(f"sudo -u runner -H docker buildx create --name {b} --driver docker-container --buildkitd-flags "
                    f"'--allow-insecure-entitlement security.insecure --allow-insecure-entitlement network.host' --use "
                    f"&& sudo -u runner -H docker buildx inspect --bootstrap --builder {b}",
                    stdout=logf, stderr=logf).returncode
        elif uses.startswith("actions/upload-artifact@"):
            d = f"{TEMP}/proof"
            for fn in ("rows.jsonl",):
                if os.path.exists(f"{d}/{fn}"):
                    for line in open(f"{d}/{fn}"):
                        emit("row", **{**json.loads(line), "job": name})
            if os.path.exists(f"{d}/machine.json"):
                try:
                    emit("machine", **{**json.load(open(f"{d}/machine.json")), "job": name})
                except ValueError:
                    emit("machine_raw", job=name, raw=open(f"{d}/machine.json").read()[:600])
            if os.path.exists(f"{d}/samples.txt"):
                v = [l.split() for l in open(f"{d}/samples.txt") if len(l.split()) >= 5]
                if v:
                    emit("least", job=name, ws_avail_mib=min(int(x[1] or 0) for x in v),
                         dockerroot_avail_mib=min(int(x[2] or 0) for x in v),
                         mem_avail_mib_min=min(int(x[3] or 0) for x in v),
                         swap_used_mib_max=max(int(x[4] or 0) for x in v))
            sh(f"mkdir -p /var/tmp/proof-out/{name} && cp -a {d}/. /var/tmp/proof-out/{name}/")
        elif uses:
            emit("error", job=name, step=sname, msg=f"no replacement for {uses}")
            rc = 1
        else:
            script = f"{TEMP}/_step_{i}.sh"
            open(script, "w").write(expand(step["run"]))
            shutil.chown(script, "runner", "runner")
            envargs = [f"{k}={v}" for k, v in senv.items()]
            cwd = WS
            rc = subprocess.run(["sudo", "-u", "runner", "env", "-i", *envargs, "bash", "--noprofile", "--norc",
                                 "-eo", "pipefail", script], cwd=cwd, stdout=logf, stderr=logf).returncode
        logf.close()
        for line in open(genv):
            if "=" in line and "<<" not in line:
                k, v = line.rstrip("\n").split("=", 1)
                extra_env[k] = v
        for line in open(gpath):
            if line.strip():
                path_add.append(line.strip())
        dt = time.time() - t0
        emit("step", job=name, step=sname, s=round(dt, 3), rc=rc)
        if rc != 0 and not failed:
            failed = sname
            tail = open(f"{LOG}/{name}-{i:02d}.log", errors="replace").read()[-1500:]
            emit("fail", job=name, step=sname, rc=rc, nospace=("No space left" in tail), tail=tail)
    for b in builders:
        sh(f"sudo -u runner -H docker buildx rm -f {b}", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    emit("row", job=name, row=f"job.{name}", s=round(time.time() - t_job, 3), ok=failed is None, failed_step=failed)


emit("start", sha=a.sha, run_id=run_id, ws_fs=subprocess.run(f"findmnt -n -o FSTYPE --target {WORK}", shell=True,
     capture_output=True, text=True).stdout.strip())
for name in a.jobs.split(","):
    run_job(name, wf["jobs"][name])
emit("end")
