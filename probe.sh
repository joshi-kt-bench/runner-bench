#!/usr/bin/env bash
# One PROBE {json} line per job, plus raw.txt with every tool's full output.
# Separates clock, a neighbour on our physical core, and cache/memory contention.
set -u
exec 3>raw.txt
log() { printf '\n### %s\n' "$1" >&3; }
f() { lscpu | sed -n "s/^$1: *//p" | head -1; }
n=$(nproc)
curl -sL https://www.7-zip.org/a/7z2600-linux-x64.tar.xz | tar -xJ 7zz
gcc -O2 -o hw hw.c >&3 2>&1
log lscpu; lscpu >&3; log lscpu-e; lscpu -e >&3
log dmidecode; sudo dmidecode -t processor -t system >&3 2>&1
log dmesg; sudo dmesg 2>/dev/null | grep -iE 'tsc|hypervisor|smpboot|mhz|cpu0' | head -40 >&3
log siblings; cat /sys/devices/system/cpu/cpu*/topology/thread_siblings_list 2>/dev/null | tr '\n' ' ' >&3
dmi_cpu=$(sudo dmidecode -s processor-version 2>/dev/null | head -1)
dmi_speed=$(sudo dmidecode -t processor 2>/dev/null | awk -F': ' '/Max Speed|Current Speed/{printf "%s=%s ", $1, $2}' | sed 's/\t//g')
tsc=$(sudo dmesg 2>/dev/null | grep -oE 'tsc: (Detected|Refined TSC clocksource calibration:) [0-9.]+ MHz' | tail -1)
vmstat -n 2 > vm.log & vp=$!
# 7-Zip run -> "MIPS MAXFREQ"; pinned to cpu0 for 1 thread so the snapshots measure the same CPU.
z() { ./7zz b 1 -md22 "$@" 2>&1 | tee -a /dev/fd/3 | awk '/CPU Freq \(MHz\)/{for(i=1;i<=NF;i++) if($i~/^[0-9]+$/ && $i+0>m) m=$i+0} /^Tot:/{v=$NF} END{print v, m}'; }
# Our own vCPUs: register test on cpu0 alone, then beside each other vCPU.
alone=$(taskset -c 0 ./hw pair)
pairs=""
for j in $(seq 1 $((n - 1))); do
    taskset -c "$j" ./hw pair > /dev/null & p=$!
    pairs="$pairs$(taskset -c 0 ./hw pair) "
    wait $p
done
log pairs; echo "alone=$alone pairs=$pairs" >&3
# Repeated snapshots on cpu0: clock, register throughput, L3 and memory latency.
rounds=$(taskset -c 0 ./hw rounds 6 | tr '\n' '|')
# Three 1-thread 7-Zip runs on cpu0, each bracketed by a quick snapshot.
z1=""
for i in 1 2 3; do
    a=$(taskset -c 0 ./hw quick)
    r=$(taskset -c 0 ./7zz b 1 -md22 -mmt1 2>&1 | tee -a /dev/fd/3 | awk '/CPU Freq \(MHz\)/{for(i=1;i<=NF;i++) if($i~/^[0-9]+$/ && $i+0>m) m=$i+0} /^Tot:/{v=$NF} END{print v, m}')
    b=$(taskset -c 0 ./hw quick)
    z1="$z1$a / $r / $b|"
done
za="$(z) | $(z)"
# Memory bandwidth: one thread, then every vCPU at once (sum).
bw1=$(taskset -c 0 ./hw bw 256)
bwall=$(for j in $(seq 0 $((n - 1))); do taskset -c "$j" ./hw bw 256 & done | awk '{s+=$1} END{printf "%.1f", s}')
kill $vp
d=$(dd if=/dev/zero of=./.dd bs=1M count=512 oflag=direct 2>&1 | awk '/copied/{print $(NF-1) $NF}'); rm -f ./.dd
st=$(awk 'NR==2{for(i=1;i<=NF;i++)c[$i]=i;next} NR>3{n++;s+=$c["st"];if($c["st"]>m)m=$c["st"]} END{printf "%.1f %d",s/n,m}' vm.log)
log vmstat; cat vm.log >&3
jq -cn --arg label "${LABEL:-}" --arg runner "${RUNNER_NAME:-}" --arg started "$(date -u +%FT%TZ)" \
  --arg model "$(f 'Model name')" --arg nproc "$n" --arg tpc "$(f 'Thread(s) per core')" \
  --arg vendor "$(f 'Vendor ID')" --arg family "$(f 'CPU family')" --arg cpumodel "$(f 'Model')" \
  --arg stepping "$(f 'Stepping')" --arg l3 "$(f 'L3 cache')" --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" \
  --arg cpuinfo_mhz "$(awk -F': ' '/^cpu MHz/{print int($2); exit}' /proc/cpuinfo)" \
  --arg dmi_cpu "$dmi_cpu" --arg dmi_speed "$dmi_speed" --arg tsc "$tsc" \
  --arg pair_alone "$alone" --arg pair_with "$pairs" \
  --arg rounds "$rounds" --arg z1 "$z1" --arg z_all "$za" \
  --arg bw1_gbs "$bw1" --arg bwall_gbs "$bwall" --arg disk_write "$d" \
  --arg steal_avg "${st% *}" --arg steal_max "${st#* }" \
  '$ARGS.named' | tee probe.json | sed 's/^/PROBE /'
