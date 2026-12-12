#!/usr/bin/env bash
# Prints one PROBE {json} line: CPU model, cores/threads, sha256 1-core and all-core speed,
# disk write speed, and CPU steal/iowait during a 30 s all-core load.
set -u
f() { lscpu | sed -n "s/^$1: *//p" | head -1; }
sha() { openssl speed -seconds "$1" -bytes 16384 ${2:+-multi "$2"} sha256 2>/dev/null | awk '/^sha256/{v=$NF} END{print v}'; }
n=$(nproc)
s1=$(sha 3); sN=$(sha 3 "$n")
d=$(dd if=/dev/zero of=./.dd bs=1M count=512 oflag=direct 2>&1 | awk '/copied/{print $(NF-1) $NF}'); rm -f ./.dd
vmstat -n 5 > vm.log & vp=$!
s30=$(sha 30 "$n")
kill $vp
st=$(awk 'NR==2{for(i=1;i<=NF;i++)c[$i]=i;next} NR>3{n++;s+=$c["st"];w+=$c["wa"];if($c["st"]>m)m=$c["st"]} END{printf "%.1f %d %.1f",s/n,m,w/n}' vm.log)
jq -cn --arg model "$(f 'Model name')" --arg nproc "$n" --arg tpc "$(f 'Thread(s) per core')" \
  --arg cores "$(f 'Core(s) per socket')" --arg max_mhz "$(f 'CPU max MHz')" --arg l3 "$(f 'L3 cache')" \
  --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" --arg kernel "$(uname -r)" \
  --arg runner "${RUNNER_NAME:-}" --arg label "${LABEL:-}" \
  --arg sha256_1core "$s1" --arg sha256_all "$sN" --arg sha256_all_30s "$s30" --arg disk_write "$d" \
  --arg steal_avg "${st%% *}" --arg steal_max "$(echo $st | cut -d' ' -f2)" --arg iowait "${st##* }" \
  '$ARGS.named' | tee probe.json | sed 's/^/PROBE /'
