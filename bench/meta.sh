#!/usr/bin/env bash
# meta.sh: write machine.json (instance type, market, CPU, memory, swap, workspace and Docker disks) and start a disk
# and memory sampler (every 5 s, df + free) that runs until the job ends. Nothing here is timed.
set -uo pipefail
OUT=$RUNNER_TEMP/proof; mkdir -p "$OUT"
imds() { local tok; tok=$(curl -sf -m 1 -X PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' 2>/dev/null) || return 0
  curl -sf -m 1 -H "X-aws-ec2-metadata-token: $tok" "http://169.254.169.254/latest/meta-data/$1" 2>/dev/null || true; }
itype=$(imds instance-type); market=$(imds instance-life-cycle); az=$(imds placement/availability-zone)
ws_src=$(findmnt -n -o SOURCE --target "$GITHUB_WORKSPACE" 2>/dev/null); ws_fs=$(findmnt -n -o FSTYPE --target "$GITHUB_WORKSPACE" 2>/dev/null)
droot=$(docker info -f '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)
d_fs=$(findmnt -n -o FSTYPE --target "$droot" 2>/dev/null)
root_dev=$(findmnt -n -o SOURCE /)
cat > "$OUT/machine.json" <<EOF
{"arm":"${PROOF_ARM:-}","job":"$GITHUB_JOB","run_id":"$GITHUB_RUN_ID","runner":"$RUNNER_NAME","instance_type":"$itype","market":"$market","az":"$az",
 "cpu":"$(lscpu | sed -n 's/^Model name:[[:space:]]*//p' | head -1)","nproc":$(nproc),
 "mem_mib":$(free -m | awk '/Mem:/{print $2}'),"swap_mib":$(free -m | awk '/Swap:/{print $2}'),
 "workspace":"$GITHUB_WORKSPACE","workspace_src":"$ws_src","workspace_fs":"$ws_fs","docker_root":"$droot","docker_root_fs":"$d_fs",
 "root_dev":"$root_dev","workspace_free_gib":$(df -BG --output=avail "$GITHUB_WORKSPACE" | tail -1 | tr -dc 0-9),
 "kernel":"$(uname -r)","os":"$(. /etc/os-release; echo "$ID-$VERSION_ID")"}
EOF
cat "$OUT/machine.json"
df -h; free -m; lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT 2>/dev/null || true
nohup bash -c "while :; do echo \"\$(date -u +%FT%TZ) \$(df -BM --output=avail \"$GITHUB_WORKSPACE\" | tail -1 | tr -dc 0-9) \$(df -BM --output=avail \"$droot\" 2>/dev/null | tail -1 | tr -dc 0-9) \$(free -m | awk '/Mem:/{print \$7}') \$(free -m | awk '/Swap:/{print \$3}')\" >> \"$OUT/samples.txt\"; sleep 5; done" >/dev/null 2>&1 &
echo "sampler: time ws_avail_mib dockerroot_avail_mib mem_avail_mib swap_used_mib" > "$OUT/samples.hdr"
