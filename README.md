# 路存（Waycache）—— 二路组相联片上缓存控制器

路存是一套可综合的二路组相联片上缓存控制器硬件设计与验证工程，配套仿真激励、综合零锁存器检验、字节掩码双口径联检及中文观测工作台。

## 硬件规格

- **地址空间**：14 位字地址（覆盖 16384 个 32 位字，对应 64 KB 字节寻址）
  - 高 8 位（`[13:6]`）：行标记
  - 中间 4 位（`[5:2]`）：组号（共 16 组）
  - 低 2 位（`[1:0]`）：行内字偏移（每行 4 个 32 位字，即 16 字节）
- **相联度**：2 路组相联（每组路零、路一并行比对标记，共 32 个缓存行、128 个 32 位字）
- **默认策略**：写分配 + 写回缓冲 + 组内最近最少用替换 + 按位四字节写掩码合并
- **字节掩码双口径可切换**：`data_array.MASK_POLICY` 参数（`rtl/waycache_defs.vh` 常量）支持
  - `WC_MASK_POLICY_MERGE (2'd0)`：**按字节并入**（产品默认）——掩码位为 0 的字节保留写前旧值，仅选中字节取新值；
  - `WC_MASK_POLICY_WORD (2'd1)`：**整字覆写**——部分掩码写也把四个字节全部刷成写入侧新字；
  - `strb=4'b1111` 全掩码对照在两种口径下结果完全同值，不另起字节账。
- **维护与守望**：支持按地址精准失效、全片脏行扫描冲刷、下级慢存异常应答粘性锁存与握手超时自动撤退
- **双核隔墙**：`dual_bank_guard` 双通道各自独立请求/存储/计数，邻核字节写台账与双线程并发读私有序列互不串改

## 字节掩码双口径联检（task waycache-06）

四档样本固定落在同一已命中行（组 3 / 标记 `0x00` / 行基址 `0x000C`，字偏移 0..3），
RTL、测试台黄金模型、`policies/bymask_*/policy.json` 与 `harness/bytemask.py`
共用同一份 canonical 字节矩阵：

| 样本 | 地址 | off | strb | 旧字 old | 新字 new | merge 读回 | word 读回 |
|---|---|---:|---|---|---|---|---|
| low 仅改最低字节 | `0x000C` | 0 | `0001` | `0xE0E1E2E3` | `0xE00C0B0F` | `0xE0E1E20F` | `0xE00C0B0F` |
| full 全掩码对照 | `0x000D` | 1 | `1111` | `0x01020304` | `0xF0F1F2F3` | `0xF0F1F2F3` | `0xF0F1F2F3` |
| cross 间隔交叉两字节 | `0x000E` | 2 | `0101` | `0x10203040` | `0x8899AABB` | `0x109930BB` | `0x8899AABB` |
| high 仅改最高字节 | `0x000F` | 3 | `1000` | `0x0D0C0B0F` | `0xE0E1E20F` | `0xE00C0B0F` | `0xE0E1E20F` |

切换口径后 low/high 读回字面成对对调：`merge[low]=word[high]=0xE0E1E20F`、
`merge[high]=word[low]=0xE00C0B0F`。两套镜像各自再跑一次全新进程冷启动复核，
读回字面逐字一致。

一键执行完整字节掩码联检（两套编译镜像 × 主运行/冷启动、双核台账与并发读、
merge/word 双口径零锁存综合、Python 独立复核并产出报告）：

```bash
sh scripts/run_byte_mask.sh
# 成功末行：BYTEMASK_PASS merge=4/4 word=4/4 swap=ok coldboot=ok dual_ledger=ok hooks=3/3 synth_word_zero_latch=ok
# 结构化报告：data/runs/byte_mask_report.json
# 波形：data/runs/bytemask_merge.vcd、data/runs/bytemask_word.vcd（GTKWave 可开）
python3 -m harness.bytemask selfcheck   # 仅校验参考账目与对调构造的数学性质
```

联检同时钉住四类对外硬结果于同一掩码口径：① 双路命中页四档读回字面；
② 地址分段页 `data/scenarios/address_decode_samples.txt` 四行偏移标注；
③ 替换写回页 `MASK_WB` 脏行四字台账（`0x000C..0x000F`）；
④ 黄金主存 256 字 × 4 字节对读（`mismatch=0`），外加双核邻道台账/并发隔离与
word 口径综合零锁存。merge 与 word 独立判定、分别报告，绝不互相顶替。

## 目录结构

- `rtl/`：13 个可综合硬件设计文件（地址译码、标记阵列、数据阵列含 `MASK_POLICY` 旁路钩、替换决策、命中仲裁、写回缓冲、回填状态机、维护引擎、性能计数、总线守望、奇偶校验、双通道隔离壳与顶层控制器）
- `tb/`：7 套自检仿真激励（6 套基线 + `tb_byte_mask_policy.v` 双口径四档联检；均配套黄金参考主存逐字/逐字节对照）
- `scripts/`：仿真、综合与联检脚本（`run_byte_mask.sh` 为字节掩码总入口，已并入 `run_verify_all.sh`）
- `configs/profiles/`：24 组微架构行为配置方案（含 `byte_mask_merge` / `byte_mask_word` 的 `mask_policy` 机器可读键）
- `policies/bymask_merge/`、`policies/bymask_word/`：两套口径的 canonical 样本清单与对调契约（`policy.json`），`policies/README.md` 说明唯一字节账
- `data/scenarios/`：24 套验证场景轨迹数据与地址分段样本表（含字节掩码四档行）
- `harness/` 与 `backend/`：结构化检验解析（含 `bytemask.py` 联检器）与接口服务（端口 `13500`）
- `frontend/`：十三页中文观测工作台（端口 `8500`，含「字节掩码口径」页 `/bytemask`）

## 快速启动与验证

```bash
docker compose up -d --build
```

启动后访问观测工作台：`http://127.0.0.1:8500`（「字节掩码口径」页位于顶部导航「架构与查表」组）

在容器内运行完整联合检验（六套仿真 + 字节掩码双口径联检 + 逻辑综合零锁存检查 + 配置完整性）：

```bash
docker compose exec api sh /app/scripts/run_verify_all.sh
# 末行 VERIFY_ALL_PASS 表示全部门禁通过
```

也可单独触发字节掩码联检页的现场重跑：`POST http://127.0.0.1:13500/api/bytemask`
（工作台「字节掩码口径」页的「双口径四档联检」按钮等价）。
