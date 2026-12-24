#!/usr/bin/env bash
# Build with mingw and try every case against the pretend driver, on Windows itself or under wine. ASIO_SDK=folder also checks our header against Steinberg's.
set -e
cd "$(dirname "$0")"
O=${OUT:-/tmp/lt}; mkdir -p "$O"
W=(env -i "PATH=$PATH" "HOME=$HOME" "WINEPREFIX=${WINEPREFIX:-/tmp/lt-wine}" WINEDEBUG=-all)  # wine falls over on a very full environment
RUN=wine PATHW="winepath -w"
if [ "$OS" = Windows_NT ]; then W=(env) RUN= PATHW="cygpath -aw"; export MSYS_NO_PATHCONV=1; fi
CC="${CXX:-x86_64-w64-mingw32-g++} -O2 -std=c++17 -static -s"
$CC -Wall -Wextra latency.cpp -o "$O/latency-test.exe" -lole32 -luuid -ladvapi32
$CC -Wall -Wextra -shared fake_asio.cpp -o "$O/fake.dll" -lole32 -luuid
[ -n "$ASIO_SDK" ] && $CC -DFAKE_SDK -I"$ASIO_SDK/common" -shared fake_asio.cpp -o "$O/fake_sdk.dll" -lole32 -luuid
use() {  # dll, name
    id='{05050505-0505-0505-0505-050505050505}'
    "${W[@]}" $RUN reg add "HKLM\\SOFTWARE\\ASIO\\${2:-PreSonus Fake}" /v CLSID /d "$id" /f >/dev/null
    "${W[@]}" $RUN reg add "HKCR\\CLSID\\$id\\InprocServer32" /ve /d "$("${W[@]}" $PATHW "$O/$1")" /f >/dev/null
}
"${W[@]}" $RUN "$O/latency-test.exe" --help || echo "won't run: $?"
bad=0
check() {  # name, text that must be there, then VAR=x ... -- arguments
    name=$1 want=$2; shift 2; vars=()
    while [ "$1" != "--" ]; do vars+=("$1"); shift; done; shift
    got=$("${W[@]}" "${vars[@]}" $RUN "$O/latency-test.exe" --yes "$@" 2>/dev/null </dev/null | tr -d '\r') || true
    if grep -qE "$want" <<<"$got"; then echo "ok    $name"; else echo "FAIL  $name"; echo "$got"; bad=1; fi
}
"${W[@]}" $RUN reg delete "HKLM\\SOFTWARE\\ASIO" /f >/dev/null 2>&1 || true
use fake.dll
check "times 64 at (2x64+100)/48"  "^ +64 +4\.75 ms +0 in"            -- --buffer 64 --seconds 3
check "times 32"                    "^ +32 +3\.42 ms +0 in"            -- --buffer 32 --seconds 3
check "every size"                  "^ +256 +12\.75 ms +0 in"          -- --seconds 2
for t in 16 17 19 20 24 25 26 27; do check "sound format $t" "4\.75 ms +0 in" FAKE_TYPE=$t -- --buffer 64 --seconds 2; done
check "counts lost buffers"         "4\.75 ms +([4-9]|1[0-9]) in"      FAKE_DROP=500 -- --buffer 64 --seconds 6
check "sees the timing move"        "Timing moved from 4\.75 to 5\.79" FAKE_SLIP=50 -- --buffer 64 --seconds 8
check "no loop"                     "didn't come back"                 FAKE_DEAD=1 -- --seconds 2
check "one size only"               "only offered one size"            FAKE_FIXED=128 -- --seconds 2
check "asked for a size it lacks"   "only offers its current size, 128" FAKE_FIXED=128 -- --buffer 64 --seconds 2
check "long test"                   "0 in 12 s"                        -- --buffer 64 --soak 0.2
check "no such channel"             "no channel 60"                    -- --channel 60
C="FAKE_CABLE=1 FAKE_TYPE=19"
check "cable loop, back on another input" "back on 5"                   $C FAKE_IN=5 -- --channel 3 --buffer 64 --seconds 3
check "cable loop: time and no dropouts"  "^ +64 +4\\.7[57] ms +0 in"    $C -- --buffer 64 --seconds 5
check "cable loop: counts lost buffers"   "^ +64 +4\\.7[57] ms +([4-9]|1[0-9]) in" $C FAKE_DROP=500 -- --buffer 64 --seconds 6
use fake.dll "ASIO PreSonus Studio 192"
check "two PreSonus drivers: asks which"  "No driver picked"            -- --seconds 1
check "Studio 192 by name, output 3"      "Loop found:  out on 3"       -- --driver "studio 192" --buffer 64 --seconds 2
if [ -f "$O/fake_sdk.dll" ]; then use fake_sdk.dll; check "driver built on Steinberg's header" "4\.75 ms +0 in" -- --driver fake --buffer 64 --seconds 3; fi
exit $bad
