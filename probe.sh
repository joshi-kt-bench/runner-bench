#!/usr/bin/env bash
# Prints one PROBE {json} line: CPU identity, effective clock (dependent-add loop and 7-Zip's
# own CPU Freq), and 7-Zip 26.00 MIPS at a 4 MB dictionary: 1 thread x3 and all threads.
set -u
f() { lscpu | sed -n "s/^$1: *//p" | head -1; }
curl -sL https://www.7-zip.org/a/7z2600-linux-x64.tar.xz | tar -xJ 7zz
gcc -O1 -o clock clock.c 2>/dev/null
clk() { [ -x ./clock ] && ./clock | sort -n | tr '\n' ' '; }
# 7z run -> "MIPS FREQ_MAX" (FREQ = highest sample on the "CPU Freq (MHz)" line)
z() { ./7zz b 1 -md22 "$@" 2>/dev/null | awk '/CPU Freq \(MHz\)/{for(i=1;i<=NF;i++) if($i~/^[0-9]+$/ && $i+0>m) m=$i+0} /^Tot:/{v=$NF} END{print v, m}'; }
vmstat -n 2 > vm.log & vp=$!
c0=$(clk)
r1=$(z -mmt1); r2=$(z -mmt1); r3=$(z -mmt1)
c1=$(clk)
ra=$(z)
kill $vp
d=$(dd if=/dev/zero of=./.dd bs=1M count=512 oflag=direct 2>&1 | awk '/copied/{print $(NF-1) $NF}'); rm -f ./.dd
st=$(awk 'NR==2{for(i=1;i<=NF;i++)c[$i]=i;next} NR>3{n++;s+=$c["st"];if($c["st"]>m)m=$c["st"]} END{printf "%.1f %d",s/n,m}' vm.log)
jq -cn --arg model "$(f 'Model name')" --arg nproc "$(nproc)" --arg tpc "$(f 'Thread(s) per core')" \
  --arg vendor "$(f 'Vendor ID')" --arg family "$(f 'CPU family')" --arg cpumodel "$(f 'Model')" \
  --arg stepping "$(f 'Stepping')" --arg l3 "$(f 'L3 cache')" \
  --arg cpuinfo_mhz "$(awk -F': ' '/^cpu MHz/{print int($2); exit}' /proc/cpuinfo)" \
  --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" \
  --arg runner "${RUNNER_NAME:-}" --arg label "${LABEL:-}" \
  --arg clock_before "$c0" --arg clock_after "$c1" \
  --arg z1_runs "$r1 | $r2 | $r3" --arg z_all "$ra" \
  --arg disk_write "$d" --arg steal_avg "${st% *}" --arg steal_max "${st#* }" \
  '$ARGS.named' | tee probe.json | sed 's/^/PROBE /'
