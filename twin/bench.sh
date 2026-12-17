#!/usr/bin/env bash
# Cold build of the generated twin project with the source app's CI command and JVM args.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${TWIN_OUT:-$PWD/twin-out}
logs=$PWD/twin-logs; mkdir -p "$logs"
workers=${MAX_WORKERS:-$(nproc)}
export JAVA_HOME=${JAVA_HOME_17_X64:-${JAVA_HOME:-}}
export ANDROID_HOME=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
[ -n "$ANDROID_HOME" ] || { echo "no Android SDK"; exit 1; }
now() { date +%s.%N; }
secs() { echo "$2 - $1" | bc; }
gradle_secs() { awk '/BUILD (SUCCESSFUL|FAILED) in/{t=0; for(i=1;i<=NF;i++){ if($i~/^[0-9]+h$/)t+=$i*3600; if($i~/^[0-9]+m$/)t+=$i*60; if($i~/^[0-9]+s$/)t+=$i } print t}' "$1" | tail -1; }
# CI's 8-core args (Gradle 8g + Kotlin 6g); above 8 workers, CI's 16-core args (12g + 10g)
JVM8="-Dkotlin.daemon.jvm.options=-Duser.language=en,-Duser.country=US,-Dfile.encoding=UTF-8,-Xms2g,-Xmx6g,-XX:+HeapDumpOnOutOfMemoryError,-XX:+UseParallelGC -Duser.language=en -Duser.country=US -Dfile.encoding=UTF-8 -Xms4g -Xmx8g -XX:+HeapDumpOnOutOfMemoryError -XX:+UseParallelGC"
JVM16="-Dkotlin.daemon.jvm.options=-Duser.language=en,-Duser.country=US,-Dfile.encoding=UTF-8,-Xms4g,-Xmx10g,-XX:+HeapDumpOnOutOfMemoryError,-XX:+UseParallelGC -Duser.language=en -Duser.country=US -Dfile.encoding=UTF-8 -Xms6g -Xmx12g -XX:+HeapDumpOnOutOfMemoryError -XX:+UseParallelGC"
if [ "$workers" -gt 8 ]; then JVM=$JVM16; jvm=16core; else JVM=$JVM8; jvm=8core; fi

# machine check before the build: 7-Zip 1-thread (pinned) and all-thread score, with the clock 7-Zip measured
(cd "$logs" && curl -sL https://www.7-zip.org/a/7z2600-linux-x64.tar.xz | tar -xJ 7zz) 2>/dev/null
zb() { "$logs/7zz" b 1 -md22 "$@" 2>&1 | awk '/CPU Freq \(MHz\)/{for(i=1;i<=NF;i++) if($i~/^[0-9]+$/ && $i+0>m) m=$i+0} /^Tot:/{v=$NF} END{print v+0, m+0}'; }
read z1 z1mhz < <(taskset -c 0 bash -c "$(declare -f zb); logs=$logs; zb -mmt1")
read zall zallmhz < <(zb)

python3 -I "$here/gen2.py" "$here/profile.json" "$out" --libs "$here/libs.txt" > "$logs/gen.txt"
cd "$out" && echo "sdk.dir=$ANDROID_HOME" > local.properties
cat > "$logs/resolve.gradle" <<'G'
allprojects {
    tasks.register('resolveAll') {
        doLast { project.configurations.findAll { it.canBeResolved }.each { c -> try { c.resolve() } catch (ignored) { } } }
    }
}
G
vmstat 5 > "$logs/vmstat.log" 2>&1 & vm=$!
( while sleep 5; do awk -F': ' '/^cpu MHz/{s+=$2;n++; if($2>m)m=$2} END{printf "%d %d\n", s/n, m}' /proc/cpuinfo; done ) > "$logs/mhz.log" 2>&1 & mz=$!
t0=$(now); ./gradlew --version > "$logs/1-wrapper.log" 2>&1; t1=$(now)
./gradlew resolveAll -I "$logs/resolve.gradle" --console=plain --no-daemon -Dorg.gradle.jvmargs="$JVM" > "$logs/2-resolve.log" 2>&1; t2=$(now)
./gradlew bundleDebug -x app:lintVitalDebug -Pminify=true --no-daemon --no-build-cache --no-configuration-cache \
  -Dorg.gradle.jvmargs="$JVM" --max-workers="$workers" --console=plain --profile > "$logs/3-cold.log" 2>&1; st=$?; t3=$(now)
kill $vm $mz 2>/dev/null
vmsum=$(awk 'NR==2{for(i=1;i<=NF;i++)c[$i]=i;next} NR>2{n++; st+=$c["st"]; if($c["st"]>stm)stm=$c["st"]; wa+=$c["wa"]; us+=$c["us"]+$c["sy"]; si+=$c["si"]; so+=$c["so"]} END{if(n) printf "%.1f %d %.1f %.1f %d %d", st/n, stm, wa/n, us/n, si, so}' "$logs/vmstat.log")
read st_avg st_max wa_avg cpu_avg swap_in swap_out <<< "$vmsum"
mhz_avg=$(awk '{s+=$1;n++} END{if(n) printf "%d", s/n}' "$logs/mhz.log"); mhz_peak=$(awk '$2>m{m=$2} END{print m+0}' "$logs/mhz.log")
cp -r build/reports/profile "$logs/" 2>/dev/null
f() { lscpu | sed -n "s/^$1: *//p" | head -1; }
jq -cn --arg label "${LABEL:-}" --arg model "$(f 'Model name')" --arg family "$(f 'CPU family')" --arg cpumodel "$(f 'Model')" \
  --arg nproc "$(nproc)" --arg tpc "$(f 'Thread(s) per core')" --arg workers "$workers" --arg jvm "$jvm" \
  --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" \
  --arg wrapper_s "$(secs "$t0" "$t1")" --arg resolve_s "$(secs "$t1" "$t2")" --arg cold_s "$(secs "$t2" "$t3")" \
  --arg cold_gradle_s "$(gradle_secs "$logs/3-cold.log")" --arg cold_status "$st" \
  --arg tasks "$(grep -m1 'actionable tasks' "$logs/3-cold.log")" \
  --arg swap_used_mb "$(free -m | awk '/Swap/{print $3}')" \
  --arg max_mhz "$(f 'CPU max MHz')" --arg l3 "$(f 'L3 cache')" --arg runner "${RUNNER_NAME:-}" --arg kernel "$(uname -r)" \
  --arg z1 "$z1" --arg z1_mhz "$z1mhz" --arg z_all "$zall" --arg z_all_mhz "$zallmhz" \
  --arg build_mhz_avg "$mhz_avg" --arg build_mhz_peak "$mhz_peak" --arg cpu_busy_avg "$cpu_avg" \
  --arg steal_avg "$st_avg" --arg steal_max "$st_max" --arg iowait_avg "$wa_avg" --arg swap_in "$swap_in" --arg swap_out "$swap_out" \
  '$ARGS.named' | tee "$logs/twin.json" | sed 's/^/TWIN /'
