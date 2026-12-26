#!/usr/bin/env bash
# t.sh <row-name> [--cwd DIR] -- command...
# Runs the command, prints its wall time, and appends one JSON row to $ROWS. A failed command records ok=false and
# keeps its exit code, so a failure is never silent.
set -uo pipefail
name=$1; shift
cwd=.
if [ "${1:-}" = "--cwd" ]; then cwd=$2; shift 2; fi
[ "${1:-}" = "--" ] && shift
ROWS=${ROWS:-$RUNNER_TEMP/proof/rows.jsonl}
mkdir -p "$(dirname "$ROWS")"
t0=$(date +%s.%N)
( cd "$cwd" && "$@" )
rc=$?
t1=$(date +%s.%N)
s=$(awk -v a="$t0" -v b="$t1" 'BEGIN{printf "%.3f", b-a}')
ok=true; [ $rc -eq 0 ] || ok=false
printf '{"row":"%s","s":%s,"ok":%s,"rc":%d,"arm":"%s","job":"%s","run_id":"%s","attempt":"%s","at":"%s"}\n' \
  "$name" "$s" "$ok" "$rc" "${PROOF_ARM:-}" "${GITHUB_JOB:-}" "${GITHUB_RUN_ID:-}" "${GITHUB_RUN_ATTEMPT:-}" "$(date -u +%FT%TZ)" >> "$ROWS"
echo "ROW $name ${s}s rc=$rc"
exit $rc
