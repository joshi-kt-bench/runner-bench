#!/usr/bin/env bash
# Prints one PROBE {json} line: CPU model and 7-Zip 26.00 MIPS (1 thread and all threads,
# 4 MB dictionary), the same test the GitHub runner probe used, plus disk and steal.
set -u
f() { lscpu | sed -n "s/^$1: *//p" | head -1; }
curl -sL https://www.7-zip.org/a/7z2600-linux-x64.tar.xz | tar -xJ 7zz
z() { ./7zz b 1 -md22 "$@" 2>/dev/null | awk '/^Tot:/{v=$NF} END{print v}'; }
vmstat -n 2 > vm.log & vp=$!
t0=$(date +%s%N); z1=$(z -mmt1); t1=$(date +%s%N); za=$(z); t2=$(date +%s%N)
kill $vp
d=$(dd if=/dev/zero of=./.dd bs=1M count=512 oflag=direct 2>&1 | awk '/copied/{print $(NF-1) $NF}'); rm -f ./.dd
st=$(awk 'NR==2{for(i=1;i<=NF;i++)c[$i]=i;next} NR>3{n++;s+=$c["st"];if($c["st"]>m)m=$c["st"]} END{printf "%.1f %d",s/n,m}' vm.log)
jq -cn --arg model "$(f 'Model name')" --arg nproc "$(nproc)" --arg tpc "$(f 'Thread(s) per core')" \
  --arg max_mhz "$(f 'CPU max MHz')" --arg l3 "$(f 'L3 cache')" \
  --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" --arg kernel "$(uname -r)" \
  --arg z7ver "$(./7zz | sed -n 's/^7-Zip (z) \([0-9.]*\).*/\1/p')" \
  --arg vendor "$(f 'Vendor ID')" --arg family "$(f 'CPU family')" --arg cpumodel "$(f 'Model')" \
  --arg stepping "$(f 'Stepping')" --arg hypervisor "$(f 'Hypervisor vendor')" \
  --arg microcode "$(awk -F': ' '/^microcode/{print $2; exit}' /proc/cpuinfo)" \
  --arg flags "$(grep -m1 '^flags' /proc/cpuinfo | tr ' ' '\n' | grep -xE 'avx512f|avx512_bf16|avx512_fp16|avx512_vp2intersect|amx_tile|avx_vnni|movdir64b|avx512vl|sha_ni|vaes' | tr '\n' ' ')" \
  --arg dmi "$(cat /sys/class/dmi/id/product_name /sys/class/dmi/id/sys_vendor 2>/dev/null | tr '\n' ' ')" \
  --arg runner "${RUNNER_NAME:-}" --arg label "${LABEL:-}" \
  --arg z7_1thread_mips "$z1" --arg z7_all_mips "$za" \
  --arg z7_1thread_ms "$(( (t1-t0)/1000000 ))" --arg z7_all_ms "$(( (t2-t1)/1000000 ))" \
  --arg disk_write "$d" --arg steal_avg "${st% *}" --arg steal_max "${st#* }" \
  '$ARGS.named' | tee probe.json | sed 's/^/PROBE /'
