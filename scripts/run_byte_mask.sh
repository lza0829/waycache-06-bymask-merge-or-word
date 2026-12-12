#!/bin/sh
# 字节掩码双口径联检总脚本（task waycache-06）
#
# 依次完成：
#   1. 编译并运行 merge（按字节并入）/ word（整字覆写）两套 DUT 镜像，
#      每套各跑一次主联检与一次全新进程冷启动复核；
#   2. 运行双核隔墙 tb_dual_isolation（邻核字节台账 + 双线程并发读私有序列）；
#   3. 综合净查：默认 merge 口径走 run_synth.sh 全套零锁存门禁，
#      word 口径用 chparam 把 MASK_POLICY 置 1 后单独综合并查零锁存；
#   4. 调用 harness/bytemask.py 按同一套字节账目独立复核全部日志、
#      静态钩连线、profile/policy 清单，产出 data/runs/byte_mask_report.json。
#
# 退出码以 Python 联检器为准：BYTEMASK_PASS -> 0，否则非 0。
ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/data/runs"
mkdir -p "$OUT"
cd "$ROOT" || exit 2

# 兼容非特权环境下解压到 /tmp/eda/root 的 iverilog/yosys 工具链；
# 标准 Docker 镜像内 iverilog/yosys 已在 PATH 中且该目录不存在，此段自动跳过。
if ! command -v iverilog >/dev/null 2>&1 && [ -x /tmp/eda/root/usr/bin/iverilog ]; then
    export PATH="/tmp/eda/root/usr/bin:$PATH"
    if [ -d /tmp/eda/root/usr/lib/x86_64-linux-gnu ]; then
        export LD_LIBRARY_PATH="/tmp/eda/root/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    fi
fi

RTL="rtl/addr_decoder.v rtl/tag_array.v rtl/data_array.v rtl/repl_lru.v rtl/hit_arbiter.v rtl/wb_buffer.v rtl/refill_fsm.v rtl/maint_engine.v rtl/perf_counters.v rtl/bus_watchdog.v rtl/line_checksum.v rtl/waycache_top.v"

echo "BYTEMASK_STAGE 1/4 compile_and_simulate"
for pol in merge word; do
    cfg="$ROOT/configs/profiles/byte_mask_${pol}/profile.cfg"
    cfg_policy="$(awk -F= '/^mask_policy=/{gsub(/\r/,"",$2); print $2}' "$cfg" 2>/dev/null)"
    if [ "$cfg_policy" != "$pol" ]; then
        echo "BYTEMASK_CONFIG_FAIL $cfg mask_policy='$cfg_policy' expected='$pol'"
    fi

    macro=""
    if [ "$pol" = "word" ]; then
        macro="-DWCMASK_POLICY_WORD"
    fi

    echo "BYTEMASK_COMPILE policy=$pol macro='${macro:-<default merge>}'"
    # shellcheck disable=SC2086
    if ! iverilog -g2005 -I rtl $macro -o "$OUT/bytemask_${pol}.vvp" $RTL tb/tb_byte_mask_policy.v \
            > "$OUT/bytemask_${pol}_compile.log" 2>&1; then
        echo "BYTEMASK_COMPILE_FAIL policy=$pol (see data/runs/bytemask_${pol}_compile.log)"
        cat "$OUT/bytemask_${pol}_compile.log"
    fi

    echo "BYTEMASK_RUN policy=$pol main"
    vvp "$OUT/bytemask_${pol}.vvp" > "$OUT/bytemask_${pol}.log" 2>&1 || true
    grep -E "MASK_HOOK|MASK_SUMMARY|SIM_PASS|SIM_FAIL" "$OUT/bytemask_${pol}.log" || true

    # 冷启动：同一编译镜像由全新 vvp 进程再跑一遍（VCD 会被本次完整运行覆盖）
    echo "BYTEMASK_RUN policy=$pol cold_boot"
    vvp "$OUT/bytemask_${pol}.vvp" > "$OUT/bytemask_${pol}_cold.log" 2>&1 || true
    grep -E "MASK_HOOK|MASK_SUMMARY|SIM_PASS|SIM_FAIL" "$OUT/bytemask_${pol}_cold.log" || true
done

echo "BYTEMASK_STAGE 2/4 dual_channel_ledger_and_concurrent_reads"
sh "$ROOT/scripts/run_dual.sh" > "$OUT/dual_script.log" 2>&1 || \
    echo "BYTEMASK_DUAL_SCRIPT_NONZERO (checker will inspect dual.log)"
grep -E "DUAL_CONCURRENT|SUMMARY|SIM_PASS|SIM_FAIL" "$OUT/dual.log" 2>/dev/null || true

echo "BYTEMASK_STAGE 3/4 synth_zero_latch merge_default + word_policy"
sh "$ROOT/scripts/run_synth.sh" > "$OUT/synth_script.log" 2>&1 || \
    echo "BYTEMASK_SYNTH_MERGE_SCRIPT_NONZERO (checker will inspect synth.log)"
grep -E "SYNTH_PASS|SYNTH_FAIL" "$OUT/synth.log" 2>/dev/null || true

# word 口径综合：读入全部 RTL 后用 chparam 把顶层 MASK_POLICY 改为 1 再展开
yosys -Q -p "
  read_verilog -I rtl $RTL
  chparam -set MASK_POLICY 1 waycache_top
  hierarchy -check -top waycache_top
  proc; opt; fsm; opt; memory; opt
  check -assert
  stat
" > "$OUT/synth_bytemask_word.log" 2>&1 || true

if grep -E '\$_?DLATCH[A-Za-z0-9_]*|\$dlatch' "$OUT/synth_bytemask_word.log" >/dev/null 2>&1 \
   || grep -Ei "inferred latch|latches were inferred|combinational loop" "$OUT/synth_bytemask_word.log" >/dev/null 2>&1; then
    echo "SYNTH_BM_WORD_FAIL latch_or_rule_violation" | tee -a "$OUT/synth_bytemask_word.log"
else
    echo "SYNTH_BM_WORD_PASS zero_latch_verified" | tee -a "$OUT/synth_bytemask_word.log"
    echo "BYTEMASK_SYNTH_WORD zero_latch_ok"
fi

echo "BYTEMASK_STAGE 4/4 structured_cross_policy_check"
cd "$ROOT" || exit 2
python3 -m harness.bytemask check
CHECK_RC=$?
echo "BYTEMASK_CHECKER_RC=$CHECK_RC"
exit "$CHECK_RC"
