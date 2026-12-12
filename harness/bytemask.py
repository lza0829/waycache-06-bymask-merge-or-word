"""字节掩码双口径联检：解析两套策略仿真日志，按同一套字节账目独立复核并产出 JSON 报告。

口径（与 configs/profiles/byte_mask_{merge,word}/profile.cfg 及
policies/bymask_{merge,word}/policy.json 严格一致）：

- merge 按字节并入：以写前旧字为底，仅 strb 选中的字节通道替换为新值，未选中字节保留旧值；
- word  整字覆写：部分掩码写也把整个 32 位字刷成写入侧新字；
- strb=4'b1111 全掩码对照在两种口径下结果必须完全同值。

四档样本采用成对调构造：low/high 两档在切换口径后读回字面成对对调
（merge 的 low/high 恰为 word 的 high/low），cross 档两口径字面相反。

CLI:
    python3 -m harness.bytemask check
"""

from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

from harness import log_parser

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "data" / "runs"
PROFILES_DIR = ROOT / "configs" / "profiles"
POLICIES_DIR = ROOT / "policies"
REPORT_PATH = RUNS_DIR / "byte_mask_report.json"

# 口径键 -> profile / policy 目录 / 编译宏
POLICIES: dict[str, dict[str, str]] = {
    "merge": {
        "key": "merge",
        "rule_cn": "按字节并入",
        "rule_en": "byte_merge",
        "profile_code": "byte_mask_merge",
        "profile_dir": "byte_mask_merge",
        "policy_dir": "bymask_merge",
        "compile_macro": "WCMASK_POLICY_MERGE",
        "pol_code": "0",
    },
    "word": {
        "key": "word",
        "rule_cn": "整字覆写",
        "rule_en": "word_overwrite",
        "profile_code": "byte_mask_word",
        "profile_dir": "byte_mask_word",
        "policy_dir": "bymask_word",
        "compile_macro": "WCMASK_POLICY_WORD",
        "pol_code": "1",
    },
}

# 四档 canonical 样本：地址位于组 3 / 标记 0x00 的同一命中行 0x000C..0x000F。
# low/high 的旧字与新字按交换条件构造，使两口径下 low/high 读回成对调。
SAMPLES: list[dict[str, object]] = [
    {
        "id": "low",
        "label": "仅改最低字节",
        "addr": 0x000C,
        "off": 0,
        "strb": 0b0001,
        "old": 0xE0E1E2E3,
        "new": 0xE00C0B0F,
    },
    {
        "id": "full",
        "label": "四字节掩码全开整字写对照",
        "addr": 0x000D,
        "off": 1,
        "strb": 0b1111,
        "old": 0x01020304,
        "new": 0xF0F1F2F3,
    },
    {
        "id": "cross",
        "label": "间隔交叉改两个字节",
        "addr": 0x000E,
        "off": 2,
        "strb": 0b0101,
        "old": 0x10203040,
        "new": 0x8899AABB,
    },
    {
        "id": "high",
        "label": "仅改最高字节",
        "addr": 0x000F,
        "off": 3,
        "strb": 0b1000,
        "old": 0x0D0C0B0F,
        "new": 0xE0E1E20F,
    },
]
SAMPLE_BY_ID = {str(s["id"]): s for s in SAMPLES}
SWAP_PAIR = ("low", "high")
PARTIAL_OPPOSITE = ("low", "cross", "high")


def hx(value: int, width: int = 8) -> str:
    return f"0x{value:0{width}X}"


def parse_hex(token: str | None) -> int | None:
    if token is None:
        return None
    token = token.strip()
    if not token:
        return None
    try:
        return int(token, 16)
    except ValueError:
        try:
            return int(token, 2)
        except ValueError:
            return None


def parse_strb(token: str | None) -> int | None:
    """MASK_CASE 用 %b 输出四位二进制；LEDGER 用 0x%1x 输出十六进制。"""
    if token is None:
        return None
    token = token.strip()
    if all(ch in "01" for ch in token) and len(token) == 4:
        return int(token, 2)
    return parse_hex(token)


def reference_word(policy: str, old: int, new: int, strb: int) -> int:
    """唯一的字节账目实现：RTL、测试台黄金模型、Python 复核与 policy.json 都对齐它。"""
    old &= 0xFFFFFFFF
    new &= 0xFFFFFFFF
    if policy == "word":
        # 整字覆写：无论掩码如何，四个字节全部取写入侧新字（全掩码时与 merge 同值）。
        return new
    out = old
    for lane in range(4):
        if (strb >> lane) & 1:
            shift = 8 * lane
            out = (out & ~(0xFF << shift)) | (((new >> shift) & 0xFF) << shift)
    return out & 0xFFFFFFFF


def byte_audit(policy: str, sample: dict[str, object], got: int) -> list[dict[str, object]]:
    old = int(sample["old"])
    new = int(sample["new"])
    strb = int(sample["strb"])
    expected = reference_word(policy, old, new, strb)
    lanes: list[dict[str, object]] = []
    for lane in range(4):
        shift = 8 * lane
        old_b = (old >> shift) & 0xFF
        new_b = (new >> shift) & 0xFF
        got_b = (got >> shift) & 0xFF
        exp_b = (expected >> shift) & 0xFF
        selected = bool((strb >> lane) & 1)
        if policy == "word":
            rule = "整字覆写：未选字节也取新值" if not selected else "掩码选中：取新值"
        else:
            rule = "掩码选中：更新为新值" if selected else "未选中：保留写前旧值"
        lanes.append(
            {
                "lane": lane,
                "selected": selected,
                "old_byte": f"0x{old_b:02x}",
                "new_byte": f"0x{new_b:02x}",
                "expected_byte": f"0x{exp_b:02x}",
                "got_byte": f"0x{got_b:02x}",
                "byte_ok": got_b == exp_b,
                "rule": rule,
            }
        )
    return lanes


def read_text(path: Path) -> str:
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def build_wave_tracks(log_text: str, limit: int = 48) -> list[dict[str, object]]:
    """从 MASK 日志的 WAVE 逐拍采样中，围绕四档 MASK_CASE 节拍开一个窗口画阶梯波形。"""
    samples = log_parser.parse_tagged_lines(log_text, "WAVE")
    if not samples:
        return []
    cases = log_parser.parse_tagged_lines(log_text, "MASK_CASE")
    case_cycs = [int(c["cyc"]) for c in cases if c.get("cyc", "").isdigit()]
    if case_cycs:
        lo, hi = min(case_cycs), max(case_cycs)
        window = [s for s in samples if lo - 26 <= int(s.get("cyc", "0")) <= hi + 8]
        if not window:
            window = samples[:]
        if len(window) > limit:
            step = math.ceil(len(window) / limit)
            window = window[::step][:limit]
    else:
        window = samples[:limit]

    track_specs = [
        ("处理器请求", "req", "#7C1D35"),
        ("控制器应答", "rsp", "#1E6B52"),
        ("双路命中", "hit", "#255C7A"),
        ("慢存总线忙", "mem_v", "#9A5B13"),
        ("脏行写回", "mem_w", "#B83227"),
        ("选中路号", "way", "#4A453F"),
    ]
    cycles = [int(s.get("cyc", "0")) for s in window]
    tracks = [
        {
            "label": label,
            "color": color,
            "values": [1 if s.get(key, "0") == "1" else 0 for s in window],
            "cycles": cycles,
        }
        for label, key, color in track_specs
    ]
    return tracks


def evaluate_policy(policy: str) -> dict[str, object]:
    meta = POLICIES[policy]
    main_path = RUNS_DIR / f"bytemask_{policy}.log"
    cold_path = RUNS_DIR / f"bytemask_{policy}_cold.log"
    log = read_text(main_path)
    cold_log = read_text(cold_path)

    case_rows = {c.get("sample", ""): c for c in log_parser.parse_tagged_lines(log, "MASK_CASE")}
    cold_rows = {c.get("sample", ""): c for c in log_parser.parse_tagged_lines(cold_log, "MASK_CASE")}
    wb_rows = log_parser.parse_tagged_lines(log, "MASK_WB")

    cases_out: list[dict[str, object]] = []
    case_ok = True
    for sample in SAMPLES:
        sid = str(sample["id"])
        row = case_rows.get(sid)
        expected = reference_word(policy, int(sample["old"]), int(sample["new"]), int(sample["strb"]))
        if row is None:
            case_ok = False
            cases_out.append({"id": sid, "label": sample["label"], "present": False, "pass": False})
            continue
        got = parse_hex(row.get("got"))
        expect_log = parse_hex(row.get("expect"))
        old_log = parse_hex(row.get("old"))
        new_log = parse_hex(row.get("new"))
        strb_log = parse_strb(row.get("strb"))
        addr_log = parse_hex(row.get("addr"))
        off_log = int(row["off"]) if row.get("off", "").isdigit() else None
        hook_pol = row.get("hook_pol")
        row_check = row.get("check") == "pass"
        metadata_ok = (
            old_log == int(sample["old"])
            and new_log == int(sample["new"])
            and strb_log == int(sample["strb"])
            and addr_log == int(sample["addr"])
            and off_log == int(sample["off"])
            and hook_pol == meta["pol_code"]
        )
        value_ok = got == expected and expect_log == expected
        ok = row_check and metadata_ok and value_ok
        case_ok = case_ok and ok
        cases_out.append(
            {
                "id": sid,
                "label": sample["label"],
                "present": True,
                "addr": hx(int(sample["addr"]), 4),
                "off": int(sample["off"]),
                "strb": f"{int(sample['strb']):04b}",
                "old": hx(int(sample["old"])),
                "new": hx(int(sample["new"])),
                "expected": hx(expected),
                "got": hx(got) if got is not None else None,
                "tb_check": row.get("check"),
                "metadata_ok": metadata_ok,
                "value_ok": value_ok,
                "pass": ok,
                "byte_audit": byte_audit(policy, sample, got if got is not None else 0),
            }
        )

    gold = log_parser.parse_tagged_lines(log, "MASK_GOLDEN")
    golden_mismatch = None
    golden_checked = None
    if gold:
        m = gold[-1]
        golden_mismatch = int(m.get("mismatch", "-1")) if m.get("mismatch", "").isdigit() else None
        golden_checked = int(m.get("bytes_checked", "0")) if m.get("bytes_checked", "").isdigit() else None
    golden_ok = golden_mismatch == 0

    wb_by_addr: dict[int, int] = {}
    wb_out: list[dict[str, object]] = []
    wb_ok = len(wb_rows) == len(SAMPLES)
    for w in wb_rows:
        addr = parse_hex(w.get("addr"))
        data = parse_hex(w.get("data"))
        if addr is None or data is None:
            wb_ok = False
            continue
        wb_by_addr[addr] = data
        wb_out.append({"addr": hx(addr, 4), "data": hx(data), "cyc": w.get("cyc")})
    for sample in SAMPLES:
        addr = int(sample["addr"])
        want = reference_word(policy, int(sample["old"]), int(sample["new"]), int(sample["strb"]))
        if wb_by_addr.get(addr) != want:
            wb_ok = False
        for item in wb_out:
            if item["addr"] == hx(addr, 4):
                item["expected"] = hx(want)
                item["pass"] = wb_by_addr.get(addr) == want

    sim_pass = f"SIM_PASS bytemask_{policy}" in log
    sim_fail = f"SIM_FAIL bytemask_{policy}" in log

    # 冷启动复核：独立进程重跑同一镜像，四档读回字面必须逐字一致
    cold_cases = {c.get("sample", ""): c for c in log_parser.parse_tagged_lines(cold_log, "MASK_CASE")}
    cold_pass = f"SIM_PASS bytemask_{policy}" in cold_log
    cold_consistent = cold_pass and len(cold_cases) == len(SAMPLES)
    cold_got: dict[str, str] = {}
    for sample in SAMPLES:
        sid = str(sample["id"])
        main_row = case_rows.get(sid)
        cold_row = cold_cases.get(sid)
        if main_row is None or cold_row is None:
            cold_consistent = False
            continue
        cold_got[sid] = (cold_row.get("got") or "").lower()
        if (cold_row.get("got") or "").lower() != (main_row.get("got") or "").lower():
            cold_consistent = False
        if cold_row.get("check") != "pass":
            cold_consistent = False

    return {
        "policy": policy,
        "rule_cn": meta["rule_cn"],
        "rule_en": meta["rule_en"],
        "profile_code": meta["profile_code"],
        "profile_dir": meta["profile_dir"],
        "policy_dir": meta["policy_dir"],
        "log": str(main_path.relative_to(ROOT)) if main_path.exists() else None,
        "cold_log": str(cold_path.relative_to(ROOT)) if cold_path.exists() else None,
        "sim_pass": sim_pass,
        "sim_fail": sim_fail,
        "cases": cases_out,
        "cases_pass": case_ok,
        "golden_bytes_checked": golden_checked,
        "golden_mismatch": golden_mismatch,
        "golden_ok": golden_ok,
        "wb_beats": wb_out,
        "wb_ledger_pass": wb_ok,
        "cold_run_pass": cold_pass,
        "cold_consistent": cold_consistent,
        "cold_got": cold_got,
        "pass": bool(sim_pass and not sim_fail and case_ok and golden_ok and wb_ok and cold_consistent),
        "wave_tracks": build_wave_tracks(log),
    }


def check_cross(policies: dict[str, dict[str, object]]) -> dict[str, object]:
    merge_cases = {str(c["id"]): c for c in policies["merge"]["cases"] if c.get("present")}  # type: ignore[index]
    word_cases = {str(c["id"]): c for c in policies["word"]["cases"] if c.get("present")}  # type: ignore[index]

    def got(pol: str, sid: str) -> int | None:
        c = merge_cases[sid] if pol == "merge" else word_cases[sid]
        return parse_hex(c.get("got") if isinstance(c, dict) else None)  # type: ignore[arg-type]

    matrix: dict[str, dict[str, str]] = {}
    for pol in ("merge", "word"):
        matrix[pol] = {sid: str((merge_cases[sid] if pol == "merge" else word_cases[sid]).get("got"))
                       for sid in SAMPLE_BY_ID}

    full_merge = got("merge", "full")
    full_word = got("word", "full")
    full_new = int(SAMPLE_BY_ID["full"]["new"])
    full_same = full_merge == full_word == full_new

    opposite = all(got("merge", sid) != got("word", sid) for sid in PARTIAL_OPPOSITE)

    swap = (
        got("merge", "low") == got("word", "high")
        and got("merge", "high") == got("word", "low")
        and got("word", "low") == got("merge", "high")
        and got("word", "high") == got("merge", "low")
        and got("merge", "low") == reference_word("word", int(SAMPLE_BY_ID["high"]["old"]),
                                                 int(SAMPLE_BY_ID["high"]["new"]),
                                                 int(SAMPLE_BY_ID["high"]["strb"]))
        and got("merge", "high") == reference_word("word", int(SAMPLE_BY_ID["low"]["old"]),
                                                  int(SAMPLE_BY_ID["low"]["new"]),
                                                  int(SAMPLE_BY_ID["low"]["strb"]))
    )

    return {
        "full_control_same_literal": bool(full_same),
        "partial_two_tracks_opposite": bool(opposite),
        "low_high_pair_swap": bool(swap),
        "swap_pair": list(SWAP_PAIR),
        "matrix": matrix,
        "evidence": {
            "merge_low": hx(got("merge", "low") or 0),
            "merge_high": hx(got("merge", "high") or 0),
            "word_low": hx(got("word", "low") or 0),
            "word_high": hx(got("word", "high") or 0),
            "full_both": hx(full_merge or 0),
            "merge_cross": hx(got("merge", "cross") or 0),
            "word_cross": hx(got("word", "cross") or 0),
        },
        "pass": bool(full_same and opposite and swap),
    }


def check_dual_ledger() -> dict[str, object]:
    log = read_text(RUNS_DIR / "dual.log")
    if not log:
        return {"present": False, "pass": False, "reason": "data/runs/dual.log 缺失"}
    sim_pass = "SIM_PASS dual_isolation" in log
    out: dict[str, object] = {"present": True, "sim_pass": sim_pass}

    ledger_rows: list[dict[str, object]] = []
    ledger_ok = True
    for channel, prefix in (("A", "LEDGER_A"), ("B", "LEDGER_B")):
        rows = log_parser.parse_tagged_lines(log, prefix)
        if len(rows) != 3:
            ledger_ok = False
        for r in rows:
            old = parse_hex(r.get("old"))
            new = parse_hex(r.get("new"))
            strb = parse_strb(r.get("strb"))
            expect = parse_hex(r.get("expect"))
            got = parse_hex(r.get("got"))
            recomputed = reference_word("merge", old or 0, new or 0, strb or 0)
            row_ok = r.get("check") == "pass" and expect == recomputed and got == recomputed
            ledger_ok = ledger_ok and row_ok
            ledger_rows.append({"channel": channel, "step": r.get("step"), "addr": r.get("addr"),
                                "expect": r.get("expect"), "got": r.get("got"), "pass": row_ok})
    out["ledger_rows"] = ledger_rows
    out["ledger_pass"] = ledger_ok

    conc_a = log_parser.parse_tagged_lines(log, "CONC_A")
    conc_b = log_parser.parse_tagged_lines(log, "CONC_B")
    conc_marker = log_parser.parse_tagged_lines(log, "DUAL_CONCURRENT")
    conc_ok = len(conc_a) == 3 and len(conc_b) == 3
    marker_ok = bool(conc_marker) and conc_marker[-1].get("check") == "pass" \
        and conc_marker[-1].get("independent") == "1"
    # 并发读回的私有序列字面必须与台账终值/预热值一致
    expected_a = ["0xa2a300a5", "0xa7a7001d", "0xa7a7001e"]
    expected_b = ["0xb2b300b5", "0xb7b7001d", "0xb7b7001e"]
    for idx, row in enumerate(conc_a):
        if (row.get("rdata") or "").lower() != expected_a[idx]:
            conc_ok = False
    for idx, row in enumerate(conc_b):
        if (row.get("rdata") or "").lower() != expected_b[idx]:
            conc_ok = False
    out["concurrent_reads_a"] = [r.get("rdata") for r in conc_a]
    out["concurrent_reads_b"] = [r.get("rdata") for r in conc_b]
    out["concurrent_pass"] = bool(conc_ok and marker_ok)
    out["pass"] = bool(sim_pass and ledger_ok and conc_ok and marker_ok)
    return out


def check_scenario_annotations() -> dict[str, object]:
    """地址分段样本表中的四档 canonical 行必须与同一字节矩阵逐字段钉死。"""
    import re

    path = ROOT / "data" / "scenarios" / "address_decode_samples.txt"
    text = read_text(path)
    merge_lit_re = re.compile(r"merge\s*=\s*(?:word\s*=\s*)?(0x[0-9A-Fa-f]+)")
    word_lit_re = re.compile(r"word\s*=\s*(0x[0-9A-Fa-f]+)")
    rows_out: list[dict[str, object]] = []
    ok_all = True

    for sample in SAMPLES:
        addr = int(sample["addr"])
        want_merge = reference_word("merge", int(sample["old"]), int(sample["new"]), int(sample["strb"]))
        want_word = reference_word("word", int(sample["old"]), int(sample["new"]), int(sample["strb"]))
        matched = None
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            cells = [c.strip() for c in line.split("|")]
            if len(cells) < 7 or parse_hex(cells[0]) != addr:
                continue
            if "merge=" in cells[6].replace(" ", "") or "merge =" in cells[6]:
                matched = cells
                break
        if matched is None:
            rows_out.append({"id": sample["id"], "present": False, "pass": False})
            ok_all = False
            continue

        tag_ok = matched[1].lower() == f"0x{(addr >> 6) & 0xFF:02x}"
        set_ok = matched[2] == str((addr >> 2) & 0xF)
        off_ok = matched[3] == str(addr & 3)
        strb_ok = matched[5] == f"{int(sample['strb']):04b}"
        m_merge = merge_lit_re.search(matched[6])
        m_word = word_lit_re.search(matched[6])
        merge_literal = int(m_merge.group(1), 16) if m_merge else None
        word_literal = int(m_word.group(1), 16) if m_word else None
        merge_ok = merge_literal == want_merge
        word_ok = word_literal == want_word
        row_ok = tag_ok and set_ok and off_ok and strb_ok and merge_ok and word_ok
        ok_all = ok_all and row_ok
        rows_out.append(
            {
                "id": sample["id"],
                "addr": hx(addr, 4),
                "tag_ok": tag_ok,
                "set_ok": set_ok,
                "off_ok": off_ok,
                "strb_ok": strb_ok,
                "merge_literal": hx(merge_literal) if merge_literal is not None else None,
                "word_literal": hx(word_literal) if word_literal is not None else None,
                "merge_expected": hx(want_merge),
                "word_expected": hx(want_word),
                "pass": row_ok,
            }
        )
    return {"checked": len(SAMPLES), "pass": bool(ok_all), "rows": rows_out}


def check_hooks_and_manifests() -> dict[str, object]:
    data_array = read_text(ROOT / "rtl" / "data_array.v")
    top = read_text(ROOT / "rtl" / "waycache_top.v")
    defs = read_text(ROOT / "rtl" / "waycache_defs.vh")
    tb = read_text(ROOT / "tb" / "tb_byte_mask_policy.v")
    runner_sh = read_text(ROOT / "scripts" / "run_byte_mask.sh")

    def ws(text: str) -> str:
        return " ".join(text.split())

    top_ws = ws(top)
    data_ws = ws(data_array)
    defs_ws = ws(defs)
    tb_ws = ws(tb)
    sh_ws = ws(runner_sh)

    hooks = {
        # 字节掩码旁路钩：RTL 参数化口径 + word 分支整字旁路 + 顶层参数贯通
        "byte_mask_bypass_hook": bool(
            "parameter [1:0] MASK_POLICY" in data_ws
            and "`WC_MASK_POLICY_WORD" in data_ws
            and "merged_word = wr_data;" in data_ws
            and ".MASK_POLICY (MASK_POLICY)" in top_ws
            and "parameter [1:0] MASK_POLICY = `WC_MASK_POLICY_MERGE" in top_ws
            and "`define WC_MASK_POLICY_WORD 2'd1" in defs_ws
            and "-DWCMASK_POLICY_WORD" in sh_ws
        ),
        # 字偏移标注钩：每条 MASK_CASE 都带 tag/set/off/addr，且场景表四档偏移齐全
        "word_offset_annotation_hook": bool(
            "MASK_CASE" in tb
            and "off=%0d" in tb
            and "addr[1:0]" in tb_ws
            and "addr[5:2]" in tb_ws
            and "addr[13:6]" in tb_ws
        ),
        # 黄金主存字节对读钩：TB 内 256x4 逐字节核对 + Python 独立复核
        "golden_byte_compare_hook": bool(
            "MASK_GOLDEN_BYTE_FAIL" in tb
            and "8*b +: 8" in tb
            and "golden_mem" in tb
            and "def byte_audit" in read_text(Path(__file__))
        ),
        # profile 配置 -> mask_policy 键 -> 脚本映射
        "profile_switch_wired": True,
    }

    profile_checks: dict[str, object] = {}
    for pol, meta in POLICIES.items():
        cfg_path = PROFILES_DIR / meta["profile_dir"] / "profile.cfg"
        cfg_text = read_text(cfg_path).replace("\r\n", "\n")
        keys = {}
        for line in cfg_text.splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                keys[k.strip()] = v.strip()
        manifest_path = POLICIES_DIR / meta["policy_dir"] / "policy.json"
        manifest = {}
        manifest_ok = manifest_path.exists()
        if manifest_ok:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                manifest_ok = False
        cfg_ok = keys.get("mask_policy") == pol and keys.get("code") == meta["profile_code"]
        hooks["profile_switch_wired"] = bool(hooks["profile_switch_wired"] and cfg_ok and manifest_ok)
        manifest_samples_ok = True
        manifest_rows = manifest.get("samples", []) if isinstance(manifest, dict) else []
        if len(manifest_rows) != len(SAMPLES):
            manifest_samples_ok = False
        else:
            by_id = {str(row.get("id")): row for row in manifest_rows}
            for sample in SAMPLES:
                row = by_id.get(str(sample["id"]))
                if not row:
                    manifest_samples_ok = False
                    continue
                want = reference_word(pol, int(sample["old"]), int(sample["new"]), int(sample["strb"]))
                if int(str(row.get("expected")), 16) != want:
                    manifest_samples_ok = False
                if str(row.get("strb")) != f"{int(sample['strb']):04b}":
                    manifest_samples_ok = False
        profile_checks[pol] = {
            "cfg_mask_policy": keys.get("mask_policy"),
            "cfg_code": keys.get("code"),
            "cfg_ok": cfg_ok,
            "manifest": str(manifest_path.relative_to(ROOT)) if manifest_path.exists() else None,
            "manifest_ok": manifest_ok,
            "manifest_samples_consistent": manifest_samples_ok,
        }
        hooks["profile_switch_wired"] = bool(
            hooks["profile_switch_wired"] and manifest_samples_ok
        )

    scenario = check_scenario_annotations()
    hooks["address_segment_annotation_pinned"] = bool(scenario["pass"])

    hooks["all_connected"] = all(bool(v) for k, v in hooks.items() if k != "all_connected")
    return {"hooks": hooks, "profiles": profile_checks, "scenario_annotation": scenario}


def check_synth() -> dict[str, object]:
    merge_log = read_text(RUNS_DIR / "synth.log")
    word_log = read_text(RUNS_DIR / "synth_bytemask_word.log")

    def zero_latch(text: str, pass_marker: str) -> bool:
        if pass_marker not in text:
            return False
        import re
        if re.search(r"\$_?DLATCH[A-Za-z0-9_]*|\$dlatch", text, re.I):
            return False
        if re.search(r"inferred latch|latches were inferred|combinational loop", text, re.I):
            return False
        return True

    return {
        "merge_synth_log": "data/runs/synth.log" if merge_log else None,
        "merge_zero_latch": zero_latch(merge_log, "SYNTH_PASS"),
        "word_synth_log": "data/runs/synth_bytemask_word.log" if word_log else None,
        "word_zero_latch": zero_latch(word_log, "SYNTH_BM_WORD_PASS"),
    }


def load_report() -> dict[str, object] | None:
    if not REPORT_PATH.exists():
        return None
    try:
        return json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def run_check(write: bool = True) -> dict[str, object]:
    policies = {pol: evaluate_policy(pol) for pol in POLICIES}
    cross = check_cross(policies)
    dual = check_dual_ledger()
    wiring = check_hooks_and_manifests()
    synth = check_synth()

    overall = (
        all(bool(p["pass"]) for p in policies.values())
        and bool(cross["pass"])
        and bool(dual["pass"])
        and bool(wiring["hooks"]["all_connected"])
        and bool(synth["word_zero_latch"])
    )

    report: dict[str, object] = {
        "task": "waycache-06-bymask-merge-or-word",
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "default_policy": "merge",
        "default_policy_cn": "按字节并入（产品默认，README 规格）",
        "samples": [
            {
                "id": s["id"],
                "label": s["label"],
                "addr": hx(int(s["addr"]), 4),
                "off": int(s["off"]),
                "strb": f"{int(s['strb']):04b}",
                "old": hx(int(s["old"])),
                "new": hx(int(s["new"])),
                "expected_merge": hx(reference_word("merge", int(s["old"]), int(s["new"]), int(s["strb"]))),
                "expected_word": hx(reference_word("word", int(s["old"]), int(s["new"]), int(s["strb"]))),
            }
            for s in SAMPLES
        ],
        "policies": policies,
        "cross_checks": cross,
        "dual_ledger": dual,
        "wiring": wiring,
        "synth": synth,
        "overall_pass": bool(overall),
        "summary": (
            "BYTEMASK_PASS merge=4/4 word=4/4 swap=ok coldboot=ok dual_ledger=ok hooks=3/3 "
            "synth_word_zero_latch=ok"
            if overall
            else "BYTEMASK_FAIL see byte_mask_report.json"
        ),
    }
    if write:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    cmd = argv[0] if argv else "check"
    if cmd in ("check", "run"):
        report = run_check(write=True)
        print(str(report["summary"]))
        cross = report["cross_checks"]  # type: ignore[index]
        print(
            "CROSS full_same=%s opposite=%s low_high_swap=%s matrix=%s"
            % (
                cross["full_control_same_literal"],
                cross["partial_two_tracks_opposite"],
                cross["low_high_pair_swap"],
                json.dumps(cross["matrix"], ensure_ascii=False),
            )
        )
        dual = report["dual_ledger"]  # type: ignore[index]
        print("DUAL_LEDGER present=%s pass=%s" % (dual.get("present"), dual.get("pass")))
        hooks = report["wiring"]["hooks"]  # type: ignore[index]
        print("HOOKS " + json.dumps(hooks, ensure_ascii=False))
        return 0 if report["overall_pass"] else 1
    if cmd == "selfcheck":
        # 仅校验参考账目与对调构造的数学性质
        m_low = reference_word("merge", 0xE0E1E2E3, 0xE00C0B0F, 0b0001)
        m_high = reference_word("merge", 0x0D0C0B0F, 0xE0E1E20F, 0b1000)
        w_low = reference_word("word", 0xE0E1E2E3, 0xE00C0B0F, 0b0001)
        w_high = reference_word("word", 0x0D0C0B0F, 0xE0E1E20F, 0b1000)
        assert (m_low, m_high) == (0xE0E1E20F, 0xE00C0B0F)
        assert (w_low, w_high) == (0xE00C0B0F, 0xE0E1E20F)
        assert reference_word("merge", 0x01020304, 0xF0F1F2F3, 0b1111) == 0xF0F1F2F3
        assert reference_word("word", 0x01020304, 0xF0F1F2F3, 0b1111) == 0xF0F1F2F3
        print("BYTEMASK_SELFCHECK_OK swap_matrix=merge[low=%08x high=%08x] word[low=%08x high=%08x]"
              % (m_low, m_high, w_low, w_high))
        return 0
    print(f"unknown command: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
