#!/usr/bin/env bash
set -eo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
work="${XQ_RUNTIME:-$here/../../.xiangqi}"
mkdir -p "$work"
cd "$work"
touch COLCON_IGNORE
if [[ ! -f lib/pyffish-0.0.91.dist-info/METADATA ]]; then
    /usr/bin/python3 -m pip install --target "$PWD/lib" --upgrade pyffish==0.0.91
fi
if [[ ! -x engine/usr/games/fairy-stockfish && ! -x /usr/games/fairy-stockfish ]]; then
    apt-get download fairy-stockfish
    dpkg-deb -x "$(ls -t fairy-stockfish_*.deb | head -n1)" engine
fi
sim_dir="$here/../hri_ur3e_sim/sim"
if [[ "${1:-}" != --demo && (! -f build/libxiangqi_suction.so ||
          "$sim_dir/suction.cpp" -nt build/libxiangqi_suction.so ||
          "$sim_dir/CMakeLists.txt" -nt build/libxiangqi_suction.so) ]]; then
    cmake -S "$sim_dir" -B build -DCMAKE_POLICY_VERSION_MINIMUM=3.5
    cmake --build build
fi
