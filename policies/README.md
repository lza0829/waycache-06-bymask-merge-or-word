# 字节掩码口径策略清单（Byte-Mask Adjudication Policies）

本目录存放「路存 Waycache」字节掩码写裁决的两套互斥口径清单，与
`configs/profiles/byte_mask_merge/profile.cfg`、
`configs/profiles/byte_mask_word/profile.cfg`、
`rtl/data_array.v` 的 `MASK_POLICY` 参数、
`tb/tb_byte_mask_policy.v` 四档样本以及
`harness/bytemask.py` 的独立参考账目共用**同一份 canonical 字节矩阵**。

| 目录 | 口径 | `MASK_POLICY` | 编译选择 | 规则 |
|---|---|---:|---|---|
| `bymask_merge/` | 按字节并入（产品默认） | `0` (`WC_MASK_POLICY_MERGE`) | 无宏 / `WCMASK_POLICY_MERGE` | `result[lane] = strb[lane] ? new[lane] : old[lane]` |
| `bymask_word/` | 整字覆写 | `1` (`WC_MASK_POLICY_WORD`) | `-DWCMASK_POLICY_WORD` | `result = new`（四个字节全部取新字） |

两套口径只在「部分掩码写」上产生分歧；`strb=4'b1111` 全掩码对照档在两边结果
**完全同值**（`0xF0F1F2F3`），不存在两套并行字节账。

## 四档样本与成对对调构造

样本全部落在同一已命中双路行：组 `set=3`（地址 `[5:2]=0011`）、标记 `tag=0x00`
（地址 `[13:6]=00000000`）、行基址 `0x000C`，字偏移 `off=0..3` 即地址
`0x000C..0x000F`。

| 样本 | 地址 | off | strb | 写前旧字 old | 写入新字 new | merge 读回 | word 读回 |
|---|---|---:|---|---|---|---|---|
| low 仅改最低字节 | `0x000C` | 0 | `0001` | `0xE0E1E2E3` | `0xE00C0B0F` | `0xE0E1E20F` | `0xE00C0B0F` |
| full 全掩码对照 | `0x000D` | 1 | `1111` | `0x01020304` | `0xF0F1F2F3` | `0xF0F1F2F3` | `0xF0F1F2F3` |
| cross 间隔交叉两字节 | `0x000E` | 2 | `0101` | `0x10203040` | `0x8899AABB` | `0x109930BB` | `0x8899AABB` |
| high 仅改最高字节 | `0x000F` | 3 | `1000` | `0x0D0C0B0F` | `0xE0E1E20F` | `0xE00C0B0F` | `0xE0E1E20F` |

对调恒等式（切换口径后 low/high 字面成对对调）：

```
merge.low  = 0xE0E1E20F = word.high
merge.high = 0xE00C0B0F = word.low
```

构造方法：令 low 档的 merge 结果等于 high 档写入新字 `new_high=0xE0E1E20F`
（low 档只换 lane0，保留 old_low 的高 24 位 `E0 E1 E2`），同时令 high 档的
merge 结果等于 low 档写入新字 `new_low=0xE00C0B0F`（high 档只换 lane3，保留
old_high 的低 24 位 `0C 0B 0F`）。word 口径下各档读回恒等于本档 new，于是
`word.low = new_low = merge.high`、`word.high = new_high = merge.low`，
对调是矩阵的数学必然，而非仿真巧合。

## 验收与产物

- 一键联检：`sh scripts/run_byte_mask.sh`（两套镜像各跑主运行 + 冷启动复跑、
  双核隔离台账、merge/word 双口径零锁存综合、Python 独立复核）。
- 结构化报告：`data/runs/byte_mask_report.json`；终端门标记 `BYTEMASK_PASS`。
- 波形：`data/runs/bytemask_merge.vcd` / `bytemask_word.vcd`（GTKWave 可开），
  日志内另有逐拍 `WAVE` 采样供网页时序图开窗。
- 网页入口：工作台「字节掩码口径」页（`/api/bytemask`）同时钉住读回字面矩阵、
  地址分段偏移标注、替换写回脏行台账、黄金主存字节对读与双核邻道隔离结果。

**如实声明**：`byte_mask_merge` 与 `byte_mask_word` 是两个独立编译/综合镜像，
联检器分别判定、分别报告；任何一份报告都不会把 merge 的字节保留规则记到 word
口径名下，反之亦然。
