#!/usr/bin/env bash
# Build benchmark on a generated Android project. Same script on every runner.
#   1. generate the project (seconds, identical bytes everywhere)
#   2. Gradle distribution + plugins + all dependencies  (timed, network)
#   3. cold assembleDebug, no build cache                (timed, CPU)
#   4. ABI change in :foundation:core:api, assembleDebug (timed, incremental)
# Writes synth.json (one SYNTH line in the log) and keeps every Gradle log.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${SYNTH_OUT:-$PWD/synth-out}
args=${SYNTH_ARGS:---features 60 --services 30 --files 32}
export JAVA_HOME=${JAVA_HOME_17_X64:-${JAVA_HOME:-}}
export ANDROID_HOME=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
logs=$PWD/synth-logs; mkdir -p "$logs"

now() { date +%s.%N; }
secs() { echo "$2 - $1" | bc; }
gradle_secs() { awk '/BUILD (SUCCESSFUL|FAILED) in/{t=0; for(i=1;i<=NF;i++){ if($i~/^[0-9]+h$/)t+=$i*3600; if($i~/^[0-9]+m$/)t+=$i*60; if($i~/^[0-9]+s$/)t+=$i } print t}' "$1" | tail -1; }

[ -n "$ANDROID_HOME" ] || { echo "no Android SDK (ANDROID_HOME unset)"; exit 1; }
python3 -I "$here/gen.py" "$out" $args > "$logs/gen.txt"
cd "$out" && echo "sdk.dir=$ANDROID_HOME" > local.properties

cat > "$logs/resolve.gradle" <<'EOF'
allprojects {
    tasks.register('resolveAll') {
        doLast {
            project.configurations.findAll { it.canBeResolved }.each { c ->
                try { c.resolve() } catch (ignored) { }
            }
        }
    }
}
EOF
flags=(--console=plain --no-build-cache --stacktrace)

t0=$(now); ./gradlew --version > "$logs/1-wrapper.log" 2>&1; t1=$(now)
./gradlew resolveAll -I "$logs/resolve.gradle" "${flags[@]}" > "$logs/2-resolve.log" 2>&1; t2=$(now)
./gradlew assembleDebug "${flags[@]}" > "$logs/3-cold.log" 2>&1; cold_status=$?; t3=$(now)
sed -i 's/fun config(key: String): String?/fun config(key: String): String?\n    fun extra(): Int = 0/' foundation/core/api/src/main/java/bench/foundation/core/api/CoreService.kt
./gradlew assembleDebug "${flags[@]}" > "$logs/4-incremental.log" 2>&1; incr_status=$?; t4=$(now)
./gradlew --stop > /dev/null 2>&1

f() { lscpu | sed -n "s/^$1: *//p" | head -1; }
jq -cn --arg label "${LABEL:-}" --arg model "$(f 'Model name')" --arg family "$(f 'CPU family')" \
  --arg cpumodel "$(f 'Model')" --arg nproc "$(nproc)" --arg tpc "$(f 'Thread(s) per core')" \
  --arg mem_mb "$(awk '/^MemTotal:/{printf "%.0f",$2/1024}' /proc/meminfo)" --arg args "$args" \
  --arg wrapper_s "$(secs "$t0" "$t1")" --arg resolve_s "$(secs "$t1" "$t2")" \
  --arg cold_s "$(secs "$t2" "$t3")" --arg cold_gradle_s "$(gradle_secs "$logs/3-cold.log")" --arg cold_status "$cold_status" \
  --arg incr_s "$(secs "$t3" "$t4")" --arg incr_gradle_s "$(gradle_secs "$logs/4-incremental.log")" --arg incr_status "$incr_status" \
  --arg cold_tasks "$(grep -m1 'actionable tasks' "$logs/3-cold.log")" \
  --arg incr_tasks "$(grep -m1 'actionable tasks' "$logs/4-incremental.log")" \
  '$ARGS.named' | tee "$logs/synth.json" | sed 's/^/SYNTH /'
