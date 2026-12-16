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
log dmesg; sudo dmesg 2>/dev/null | grep -iE 'tsc|hypervisor|smpboot|mhz|cpu0' | grep -viE 'command line|vm_token' | head -40 >&3
log siblings; cat /sys/devices/system/cpu/cpu*/topology/thread_siblings_list 2>/dev/null | tr '\n' ' ' >&3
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
# Download speed: GitHub release (kotlinc) and Maven Central (a large jar), MB/s.
mbps() { awk -v b="$1" -v s="$2" 'BEGIN{printf "%.1f", b/1e6/s}'; }
KV=2.2.21
t0=$(date +%s.%N); curl -sfL -o kc.zip "https://github.com/JetBrains/kotlin/releases/download/v$KV/kotlin-compiler-$KV.zip"; t1=$(date +%s.%N)
dl_gh=$(mbps "$(stat -c%s kc.zip 2>/dev/null || echo 0)" "$(echo "$t1 - $t0" | bc)")
t0=$(date +%s.%N); curl -sfL -o kce.jar "https://repo1.maven.org/maven2/org/jetbrains/kotlin/kotlin-compiler-embeddable/$KV/kotlin-compiler-embeddable-$KV.jar"; t1=$(date +%s.%N)
dl_mvn=$(mbps "$(stat -c%s kce.jar 2>/dev/null || echo 0)" "$(echo "$t1 - $t0" | bc)"); rm -f kce.jar
# Kotlin compile of a fixed 250-file source set: one compile alone, then nproc/2 at once (seconds).
unzip -q kc.zip && rm -f kc.zip
export JAVA_HOME=${JAVA_HOME_17_X64:-$JAVA_HOME}
python3 gen_kt.py kt 250
kc() { /usr/bin/time -f %e kotlinc/bin/kotlinc kt -d "$1" -J-Xmx2g 2>&1 >/dev/null | tail -1; }
kt1=$(kc out1 2>&1); log kotlinc-single; echo "$kt1" >&3
par=$((n / 2)); s0=$(date +%s.%N)
for j in $(seq 1 $par); do kc "outp$j" > "ktp$j.txt" & done; wait
ktp=$(echo "$(date +%s.%N) - $s0" | bc); log kotlinc-parallel; cat ktp*.txt >&3
# Small files, like unpacking a Gradle cache: write 20k 4 KiB files, then read them back cold.
python3 -c "
import os
os.makedirs('sf', exist_ok=True)
b = os.urandom(4096)
for i in range(20000):
    d = f'sf/{i % 200}'
    os.makedirs(d, exist_ok=True)
    open(f'{d}/{i}', 'wb').write(b)
" ; t0=$(date +%s.%N); sync; t1=$(date +%s.%N)
sudo sh -c 'echo 3 > /proc/sys/vm/drop_caches' 2>/dev/null
t2=$(date +%s.%N); find sf -type f -exec cat {} + > /dev/null; t3=$(date +%s.%N); rm -rf sf
sf_sync=$(echo "$t1 - $t0" | bc); sf_read=$(echo "$t3 - $t2" | bc)
st=$(awk 'NR==2{for(i=1;i<=NF;i++)c[$i]=i;next} NR>3{n++;s+=$c["st"];if($c["st"]>m)m=$c["st"]} END{printf "%.1f %d",s/n,m}' vm.log)
log vmstat; cat vm.log >&3
jq -cn --arg label "${LABEL:-}" --arg runner "${RUNNER_NAME:-}" --arg started "$(date -u +%FT%TZ)" \
  --arg model "$(f 'Model name')" --arg nproc "$n" --arg tpc "$(f 'Thread(s) per core')" \
  --arg vendor "$(f 'Vendor ID')" --arg family "$(f 'CPU family')" --arg cpumodel "$(f 'Model')" \
  --arg stepping "$(f 'Stepping')" --arg l3 "$(f 'L3 cache')" --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" \
  --arg cpuinfo_mhz "$(awk -F': ' '/^cpu MHz/{print int($2); exit}' /proc/cpuinfo)" \
  --arg tsc "$tsc" \
  --arg pair_alone "$alone" --arg pair_with "$pairs" \
  --arg rounds "$rounds" --arg z1 "$z1" --arg z_all "$za" \
  --arg bw1_gbs "$bw1" --arg bwall_gbs "$bwall" --arg disk_write "$d" \
  --arg dl_github_mbs "$dl_gh" --arg dl_maven_mbs "$dl_mvn" \
  --arg kotlinc_single_s "$kt1" --arg kotlinc_parallel_s "$ktp" --arg kotlinc_parallel_n "$par" \
  --arg smallfiles_sync_s "$sf_sync" --arg smallfiles_read_s "$sf_read" \
  --arg steal_avg "${st% *}" --arg steal_max "${st#* }" \
  '$ARGS.named' | tee probe.json | sed 's/^/PROBE /'
