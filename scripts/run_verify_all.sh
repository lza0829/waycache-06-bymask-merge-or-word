#!/bin/sh
set -e
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# 兼容非特权环境下解压到 /tmp/eda/root 的 iverilog/yosys 工具链；
# 标准 Docker 镜像内工具已在 PATH 中且该目录不存在，此段自动跳过。
if ! command -v iverilog >/dev/null 2>&1 && [ -x /tmp/eda/root/usr/bin/iverilog ]; then
    export PATH="/tmp/eda/root/usr/bin:$PATH"
    if [ -d /tmp/eda/root/usr/lib/x86_64-linux-gnu ]; then
        export LD_LIBRARY_PATH="/tmp/eda/root/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
fi

sh "$ROOT/scripts/run_batch_traces.sh"
sh "$ROOT/scripts/run_synth.sh"
sh "$ROOT/scripts/run_byte_mask.sh"
sh "$ROOT/scripts/check_profiles.sh"
echo "VERIFY_ALL_PASS"
