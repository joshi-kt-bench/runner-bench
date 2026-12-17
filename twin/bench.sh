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
JVM="-Dkotlin.daemon.jvm.options=-Duser.language=en,-Duser.country=US,-Dfile.encoding=UTF-8,-Xms2g,-Xmx6g,-XX:+HeapDumpOnOutOfMemoryError,-XX:+UseParallelGC -Duser.language=en -Duser.country=US -Dfile.encoding=UTF-8 -Xms4g -Xmx8g -XX:+HeapDumpOnOutOfMemoryError -XX:+UseParallelGC"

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
t0=$(now); ./gradlew --version > "$logs/1-wrapper.log" 2>&1; t1=$(now)
./gradlew resolveAll -I "$logs/resolve.gradle" --console=plain --no-daemon -Dorg.gradle.jvmargs="$JVM" > "$logs/2-resolve.log" 2>&1; t2=$(now)
./gradlew bundleDebug -x app:lintVitalDebug -Pminify=true --no-daemon --no-build-cache --no-configuration-cache \
  -Dorg.gradle.jvmargs="$JVM" --max-workers="$workers" --console=plain --profile > "$logs/3-cold.log" 2>&1; st=$?; t3=$(now)
kill $vm 2>/dev/null
cp -r build/reports/profile "$logs/" 2>/dev/null
f() { lscpu | sed -n "s/^$1: *//p" | head -1; }
jq -cn --arg label "${LABEL:-}" --arg model "$(f 'Model name')" --arg family "$(f 'CPU family')" --arg cpumodel "$(f 'Model')" \
  --arg nproc "$(nproc)" --arg tpc "$(f 'Thread(s) per core')" --arg workers "$workers" \
  --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" \
  --arg wrapper_s "$(secs "$t0" "$t1")" --arg resolve_s "$(secs "$t1" "$t2")" --arg cold_s "$(secs "$t2" "$t3")" \
  --arg cold_gradle_s "$(gradle_secs "$logs/3-cold.log")" --arg cold_status "$st" \
  --arg tasks "$(grep -m1 'actionable tasks' "$logs/3-cold.log")" \
  --arg swap_used_mb "$(free -m | awk '/Swap/{print $3}')" \
  '$ARGS.named' | tee "$logs/twin.json" | sed 's/^/TWIN /'
