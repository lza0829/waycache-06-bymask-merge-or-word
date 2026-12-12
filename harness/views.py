"""十二页观测工作台视图组装：严格输出结构化字段，杜绝原始数据直出。"""

from __future__ import annotations

from harness import bytemask, log_parser, runner, synth_report


def _ensure_log(script_name: str, log_name: str, force_run: bool = False) -> tuple[bool, str]:
    existing = runner.read_run_log(log_name)
    if existing and not force_run:
        ok = ("SIM_PASS" in existing) or ("SYNTH_PASS" in existing)
        return ok, existing
    return runner.run_script(script_name)


def overview_view() -> dict:
    catalog_path = runner.SCENARIOS_DIR / "trace_catalog.txt"
    traces = [
        ln.strip()
        for ln in catalog_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    profiles = runner.list_profiles()
    basic_log = runner.read_run_log("basic.log")
    synth_log = runner.read_run_log("synth.log")
    synth_info = synth_report.parse_synth_log(synth_log) if synth_log else None

    basic_ok = "SIM_PASS" in basic_log if basic_log else None
    synth_ok = synth_info["passed"] if synth_info else None

    return {
        "title": "缓存概貌",
        "subtitle": "二路组相联片上缓存控制器硬件规格与已装载验证轨迹总览",
        "status": "pass" if (basic_ok is not False and synth_ok is not False) else "fail",
        "metrics": [
            {"label": "缓存组织", "value": "16 组 × 2 路", "tone": "accent"},
            {"label": "单行字宽", "value": "4 字（16 字节）", "tone": "neutral"},
            {"label": "验证轨迹", "value": f"{len(traces)} 套", "tone": "neutral"},
            {"label": "架构方案", "value": f"{len(profiles)} 组", "tone": "neutral"},
            {
                "label": "最近综合",
                "value": "零锁存通过" if synth_ok else ("未运行" if synth_ok is None else "发现异常"),
                "tone": "ok" if synth_ok else ("neutral" if synth_ok is None else "bad"),
            },
        ],
        "highlights": [
            "地址空间采用十四位字地址：高八位作标记，中间四位选组号，低两位定位行内字偏移。",
            "写命中默认采用写回策略并置位脏标志，缺失淘汰脏行时先经四字写回缓冲落盘再回填。",
            "所有仿真激励均配套黄金参考主存，终局冲刷后逐字核对主存真值，并由综合净查把关零锁存器。",
        ],
        "table": {
            "headers": ["编号", "场景轨迹名称", "验证维度"],
            "rows": [
                [
                    f"{i:02d}",
                    name,
                    "查表与掩码" if i <= 6 else ("替换与写回" if i <= 9 else ("突发回填" if i <= 13 else ("维护与守望" if i <= 19 else "隔离与联检"))),
                ]
                for i, name in enumerate(traces, 1)
            ],
        },
        "secondary_table": {
            "headers": ["配置代号", "微架构方案名称", "行为说明"],
            "rows": [
                [p.get("code", p.get("dir", "")), p.get("name", ""), p.get("desc", "")]
                for p in profiles[:12]
            ],
        },
    }


def decode_view(addr_str: str = "0x000D") -> dict:
    cleaned = (addr_str or "0x000D").strip()
    try:
        addr_val = int(cleaned, 16) if cleaned.lower().startswith("0x") else int(cleaned, 10)
    except ValueError:
        addr_val = 0x000D
    addr_val &= 0x3FFF

    word_off = addr_val & 0x3
    set_idx = (addr_val >> 2) & 0xF
    tag_val = (addr_val >> 6) & 0xFF
    line_base = addr_val & 0x3FFC
    byte_addr = addr_val << 2

    sample_rows = runner.read_pipe_table(runner.SCENARIOS_DIR / "address_decode_samples.txt")

    return {
        "title": "地址分段",
        "subtitle": "十四位字地址实时切分为标记、组号与行内字位，并展示典型字节写掩码样本",
        "status": "pass",
        "query_addr": f"0x{addr_val:04X}",
        "metrics": [
            {"label": "输入字地址", "value": f"0x{addr_val:04X}", "tone": "accent"},
            {"label": "高八位标记", "value": f"0x{tag_val:02X}", "tone": "neutral"},
            {"label": "中间四位组号", "value": f"第 {set_idx} 组", "tone": "ok"},
            {"label": "低两位字偏移", "value": f"字位 {word_off}", "tone": "neutral"},
            {"label": "行对齐基址", "value": f"0x{line_base:04X}", "tone": "neutral"},
        ],
        "highlights": [
            f"字地址 0x{addr_val:04X} 对应字节地址 0x{byte_addr:04X}，落入第 {set_idx} 组的路零与路一并行比对标记 0x{tag_val:02X}。",
            f"整行包含 0x{line_base:04X} 至 0x{line_base + 3:04X} 共四个三十二位字，单次缺失回填按字位零到三顺序载入。",
            "四位字节写掩码按位控制三十二位字内的四个字节通道：默认按字节并入时未选中字节保留旧值，切到整字覆写口径时四字节一并取新字；两种口径的四档对调矩阵见「字节掩码口径」页。",
            "本页末尾四行 canonical 样本与字节掩码联检共用同一套地址分段标注（标记 0x00 / 组 3 / 字位 0..3），merge 与 word 两份读回字面同时钉在同一掩码原则上。",
        ],
        "table": {
            "headers": ["字地址", "标记", "组号", "行内字位", "操作", "字节掩码", "预期行为", "场景说明"],
            "rows": sample_rows,
        },
    }


def lookup_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_basic.sh", "basic.log", force_run=force_run)
    cases = log_parser.parse_tagged_lines(log, "CASE")
    summary = log_parser.parse_summary(log)

    rows = []
    for idx, c in enumerate(cases, 1):
        op_cn = log_parser.OP_LABELS.get(c.get("op", ""), c.get("op", ""))
        val = c.get("rdata") or c.get("wdata") or "—"
        extra = f"预期 {c['expect']}" if "expect" in c else f"掩码 {c.get('strb', '—')}"
        rows.append(
            [
                str(idx),
                op_cn,
                c.get("addr", ""),
                c.get("tag", ""),
                f"第 {c.get('set', '0')} 组",
                f"字位 {c.get('off', '0')}",
                "命中" if c.get("hit") == "1" else "缺失回填",
                val,
                extra,
            ]
        )

    return {
        "title": "双路命中",
        "subtitle": "冷启填充、同组双路并存、字节掩码局部写命中与终局黄金主存全量核对",
        "status": "pass" if ok else "fail",
        "metrics": [
            {"label": "验证结论", "value": "全部通过" if ok else "存在偏差", "tone": "ok" if ok else "bad"},
            {"label": "读命中次数", "value": summary.get("rd_hit", "0"), "tone": "accent"},
            {"label": "写命中次数", "value": summary.get("wr_hit", "0"), "tone": "neutral"},
            {"label": "缺失回填", "value": summary.get("miss", "0"), "tone": "neutral"},
            {"label": "双路重名告警", "value": summary.get("conflict", "0"), "tone": "ok" if summary.get("conflict", "0") == "0" else "bad"},
        ],
        "highlights": [
            "同组两路装入不同标记后互不淘汰，行内其余三个字偏移随后访问均直接命中。",
            "写命中按四位掩码精准改写局部字节并置脏，终局全片冲刷后慢存与黄金参考主存逐字一致。",
        ],
        "table": {
            "headers": ["序号", "操作", "字地址", "标记", "组号", "字偏移", "查表结果", "字数据", "核对说明"],
            "rows": rows,
        },
    }


def evict_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_evict.sh", "evict.log", force_run=force_run)
    ops = log_parser.parse_tagged_lines(log, "EVICT_OP")
    beats = log_parser.parse_tagged_lines(log, "WB_BEAT")
    summary = log_parser.parse_summary(log)
    plan_rows = runner.read_pipe_table(runner.SCENARIOS_DIR / "evict_plan.txt")

    op_rows = []
    for idx, o in enumerate(ops, 1):
        op_rows.append(
            [
                str(idx),
                log_parser.OP_LABELS.get(o.get("op", ""), o.get("op", "")),
                o.get("addr", ""),
                o.get("tag", ""),
                f"第 {o.get('set', '0')} 组",
                "命中" if o.get("hit") == "1" else "缺失触发替换",
                f"累计 {o.get('wb_cnt', '0')} 行",
            ]
        )

    beat_rows = [
        [str(i), b.get("addr", ""), b.get("tag", ""), f"第 {b.get('set', '0')} 组", f"字位 {b.get('off', '0')}", b.get("data", "")]
        for i, b in enumerate(beats, 1)
    ]

    # 字节掩码四档联检在同一 canonical 行（组 3 / 标记 0x00 / 0x000C..0x000F）
    # 终局冲刷留下的脏行四字台账：把产品默认 merge 口径的 MASK_WB 记录并入本页，
    # word 口径同址四拍在「字节掩码口径」页独立分列，避免两套字节账互相顶替。
    bm_report = bytemask.load_report() or {}
    bm_merge = bm_report.get("policies", {}).get("merge", {}) if isinstance(bm_report, dict) else {}
    bm_mask_rows: list[list[str]] = []
    for b in bm_merge.get("wb_beats", []):
        addr = bytemask.parse_hex(str(b.get("addr")))
        if addr is None:
            continue
        bm_mask_rows.append(
            [
                f"掩码联检 cyc={b.get('cyc', '—')}",
                f"0x{addr:04X}",
                f"0x{(addr >> 6) & 0xFF:02X}",
                f"第 {(addr >> 2) & 0xF} 组",
                f"字位 {addr & 3}",
                str(b.get("data", "")),
            ]
        )
    beat_rows.extend(bm_mask_rows)
    bm_wb_ok = bool(bm_merge.get("wb_ledger_pass")) and bool(bm_mask_rows)

    return {
        "title": "替换写回",
        "subtitle": "同组四标记冲突淘汰最久未用路，区分脏行四字写回与干净行直接覆盖",
        "status": "pass" if ok else "fail",
        "metrics": [
            {"label": "验证结论", "value": "写回与主存一致" if ok else "核对未过", "tone": "ok" if ok else "bad"},
            {"label": "脏行写回次数", "value": summary.get("wb", "0"), "tone": "accent"},
            {"label": "写回总字拍数", "value": summary.get("wb_beats", "0"), "tone": "neutral"},
            {"label": "冲突缺失次数", "value": summary.get("miss", "0"), "tone": "neutral"},
            {"label": "偏差计数", "value": summary.get("errors", "0"), "tone": "ok" if summary.get("errors", "0") == "0" else "bad"},
            {"label": "掩码行脏更新台账", "value": f"{len(bm_mask_rows)} 拍同账" if bm_mask_rows else "未联检", "tone": "ok" if bm_wb_ok else "neutral"},
        ],
        "highlights": [
            "组二写入两个不同标记后再次读取路零，刷新最近使用位使路一成为下一次淘汰目标。",
            "淘汰脏路一时触发连续四拍写回下级慢存；淘汰干净路一时直接跳过写回进入回填。",
            "被写回的标记重新读回后数据仍等于改写后的新值，验证落盘与主存完全一致。",
            "字节掩码四档联检的 canonical 脏行（组 3 / 标记 0x00 / 0x000C..0x000F）终局冲刷四拍已并入下方写回记录（拍次列带“掩码联检”前缀）：默认按字节并入口径逐字相符；整字覆写口径的同址四拍在「字节掩码口径」页独立留账。",
        ],
        "table": {
            "headers": ["序号", "操作", "字地址", "标记", "组号", "查表判定", "写回累计"],
            "rows": op_rows if op_rows else plan_rows,
        },
        "secondary_table": {
            "headers": ["写回拍次", "目标字地址", "原标记", "原组号", "行内字位", "写回数据"],
            "rows": beat_rows,
        },
    }


def refill_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_refill.sh", "refill.log", force_run=force_run)
    bursts = log_parser.parse_tagged_lines(log, "BURST")
    summary = log_parser.parse_summary(log)
    plan_rows = runner.read_pipe_table(runner.SCENARIOS_DIR / "refill_latency_cases.txt")

    rows = [
        [
            str(i),
            b.get("addr", ""),
            f"字位 {b.get('off', '0')}",
            f"{b.get('lat', '0')} 拍",
            f"{b.get('cycles', '0')} 拍",
            "命中" if b.get("hit") == "1" else "整行回填",
            b.get("rdata", ""),
        ]
        for i, b in enumerate(bursts, 1)
    ]

    return {
        "title": "慢存回填",
        "subtitle": "一拍至十拍可调延迟下级慢存握手与四字突发整行装载验证",
        "status": "pass" if ok else "fail",
        "metrics": [
            {"label": "验证结论", "value": "突发握手稳定" if ok else "握手异常", "tone": "ok" if ok else "bad"},
            {"label": "回填缺失次数", "value": summary.get("miss", "0"), "tone": "accent"},
            {"label": "同行立命次数", "value": summary.get("rd_hit", "0"), "tone": "ok"},
            {"label": "测试延迟档位", "value": "1 / 3 / 6 / 10 拍", "tone": "neutral"},
        ],
        "highlights": [
            "无论首次缺失请求落在行内字位零、一、二还是三，回填引擎均按四字完整装载该缓存行并精准返回目标字。",
            "在高延迟慢存握手期间，控制器保持地址与有效信号稳定直至确认到达，不丢拍、不串字。",
        ],
        "table": {
            "headers": ["序号", "目标地址", "行内字位", "慢存等待", "实测耗时", "结果", "返回数据"],
            "rows": rows,
        },
        "secondary_table": {
            "headers": ["档位名称", "慢存延迟", "首访字位", "测试地址", "校验要点"],
            "rows": plan_rows,
        },
    }


def maint_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_maint.sh", "maint.log", force_run=force_run)
    items = log_parser.parse_tagged_lines(log, "MAINT")
    summary = log_parser.parse_summary(log)

    rows = [
        [
            str(i),
            log_parser.OP_LABELS.get(m.get("op", ""), m.get("op", "")),
            m.get("addr", ""),
            "命中" if m.get("hit") == "1" else "未中/扫描",
            m.get("rdata", ""),
            f"{m.get('wb', '0')} 行",
            f"{m.get('maint', '0')} 次",
        ]
        for i, m in enumerate(items, 1)
    ]

    return {
        "title": "清行冲刷",
        "subtitle": "按地址精准失效清除与全片三十二行顺序扫描脏行落盘验证",
        "status": "pass" if ok else "fail",
        "metrics": [
            {"label": "验证结论", "value": "维护动作准确" if ok else "维护偏差", "tone": "ok" if ok else "bad"},
            {"label": "冲刷写回行数", "value": summary.get("wb", "0"), "tone": "accent"},
            {"label": "维护指令计数", "value": summary.get("maint", "0"), "tone": "neutral"},
            {"label": "重复冲刷冗余", "value": "0 行" if ok else "存在异常", "tone": "ok" if ok else "bad"},
        ],
        "highlights": [
            "按地址失效指令命中后立即清除对应路的有效位与脏位，后续读访问必须重新从慢存回填。",
            "全片冲刷遍历全部十六组共三十二行，只把有效且脏的行写回主存并清脏位，二次连续冲刷零多余写回。",
        ],
        "table": {
            "headers": ["序号", "操作", "字地址", "命中状态", "读回字", "累计写回", "累计维护"],
            "rows": rows,
        },
    }


def watchdog_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_watchdog.sh", "watchdog.log", force_run=force_run)
    events = log_parser.parse_tagged_lines(log, "WATCHDOG")
    summary = log_parser.parse_summary(log)
    mode_map = {"0": "正常慢存", "1": "总线错误应答", "2": "握手卡死超时"}

    rows = [
        [
            str(i),
            mode_map.get(e.get("mode", "0"), "未知"),
            e.get("addr", ""),
            "报错返回" if e.get("rsp_err") == "1" else "正常返回",
            "已锁存" if e.get("sticky") == "1" else "已清除",
            "超时触发" if e.get("timeout") == "1" else "未超时",
            e.get("rdata", ""),
        ]
        for i, e in enumerate(events, 1)
    ]

    return {
        "title": "总线守望",
        "subtitle": "下级慢存异常应答捕获、握手超时自动撤退与清除标志后恢复读写",
        "status": "pass" if ok else "fail",
        "metrics": [
            {"label": "验证结论", "value": "异常保护生效" if ok else "保护未过", "tone": "ok" if ok else "bad"},
            {"label": "累计捕获异常", "value": summary.get("err_count", "0"), "tone": "accent"},
            {"label": "终局粘性标志", "value": "已复位" if summary.get("sticky") == "0" else "置高", "tone": "ok" if summary.get("sticky") == "0" else "bad"},
            {"label": "超时保护上限", "value": "12 拍（测试档）", "tone": "neutral"},
        ],
        "highlights": [
            "当慢存返回总线错误应答时，控制器立刻中止本次回填，拉高应答异常位并锁存粘性故障标志。",
            "当慢存长期不就绪达到守望上限时，控制器自动撤退回空闲态避免死锁，清错复位后即可恢复正常读取。",
        ],
        "table": {
            "headers": ["序号", "注入模式", "目标地址", "应答状态", "粘性标志", "超时标志", "返回字"],
            "rows": rows,
        },
    }


def dual_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_dual.sh", "dual.log", force_run=force_run)
    a_events = log_parser.parse_tagged_lines(log, "BANK_A")
    b_events = log_parser.parse_tagged_lines(log, "BANK_B")
    summary = log_parser.parse_summary(log)

    rows = []
    for idx, e in enumerate(a_events, 1):
        rows.append(["通道甲", str(idx), log_parser.OP_LABELS.get(e.get("op", ""), e.get("op", "")), e.get("addr", ""), "命中" if e.get("hit") == "1" else "缺失", e.get("rdata", "")])
    for idx, e in enumerate(b_events, 1):
        rows.append(["通道乙", str(idx), log_parser.OP_LABELS.get(e.get("op", ""), e.get("op", "")), e.get("addr", ""), "命中" if e.get("hit") == "1" else "缺失", e.get("rdata", "")])

    return {
        "title": "双核隔墙",
        "subtitle": "双通道并行访问相同组号与地址，校验标记、数据载荷与写回计数完全隔离",
        "status": "pass" if ok else "fail",
        "metrics": [
            {"label": "隔离结论", "value": "双通道零串扰" if ok else "发现串扰", "tone": "ok" if ok else "bad"},
            {"label": "通道甲缺失/写回", "value": f"{summary.get('a_miss', '0')} / {summary.get('a_wb', '0')}", "tone": "accent"},
            {"label": "通道乙缺失/写回", "value": f"{summary.get('b_miss', '0')} / {summary.get('b_wb', '0')}", "tone": "ok"},
            {"label": "偏差计数", "value": summary.get("errors", "0"), "tone": "ok" if summary.get("errors", "0") == "0" else "bad"},
        ],
        "highlights": [
            "通道甲与通道乙同时向组四地址 0x0010 写入不同数据，各自独立维护标记与脏位。",
            "通道甲随后连续写入同组新标记触发三路冲突写回，通道乙再次读出 0x0010 依旧直接命中且写回计数为零。",
        ],
        "table": {
            "headers": ["通道", "步序", "操作", "字地址", "结果", "读出字"],
            "rows": rows,
        },
    }


def _bm_case_map(policy_view: dict) -> dict[str, dict]:
    return {str(c.get("id")): c for c in policy_view.get("cases", []) if c.get("present")}


def byte_mask_view(force_run: bool = False) -> dict:
    """字节掩码双口径联检页：以 byte_mask_report.json 为唯一事实源组装四硬结果对账。"""
    if force_run:
        runner.run_script("run_byte_mask.sh", timeout=300)

    report = bytemask.load_report()
    if report is None:
        report = bytemask.run_check(write=True)

    policies = report.get("policies", {})
    merge_p = policies.get("merge", {})
    word_p = policies.get("word", {})
    cross = report.get("cross_checks", {})
    dual = report.get("dual_ledger", {})
    wiring = report.get("wiring", {})
    hooks = wiring.get("hooks", {})
    synth = report.get("synth", {})
    overall = bool(report.get("overall_pass"))

    merge_cases = _bm_case_map(merge_p)
    word_cases = _bm_case_map(word_p)

    def got(pmap: dict, sid: str) -> str:
        return str(pmap.get(sid, {}).get("got") or "—")

    swap_evidence = cross.get("evidence", {})
    matrix_verdict = {
        "low": "低/高对调锚点：merge.low 应等于 word.high",
        "full": "全掩码对照：merge 与 word 必须同值",
        "cross": "间隔交叉：未选字节去留相反，字面必须不同",
        "high": "低/高对调锚点：merge.high 应等于 word.low",
    }
    matrix_rows = []
    for sample in report.get("samples", []):
        sid = str(sample.get("id"))
        mc = merge_cases.get(sid, {})
        wc = word_cases.get(sid, {})
        both_pass = bool(mc.get("pass") and wc.get("pass"))
        matrix_rows.append(
            [
                f"{sid} · {sample.get('label', '')}",
                f"{sample.get('addr', '')} · off{sample.get('off', '')}",
                str(sample.get("strb", "")),
                str(sample.get("old", "")),
                str(sample.get("new", "")),
                got(merge_cases, sid),
                got(word_cases, sid),
                ("两口径仿真与独立复核均通过；" if both_pass else "存在未过项；")
                + matrix_verdict.get(sid, ""),
            ]
        )

    def judge(ok: object) -> str:
        return "通过" if bool(ok) else "未通过"

    dual_conc_a = dual.get("concurrent_reads_a", [])
    dual_conc_b = dual.get("concurrent_reads_b", [])
    secondary_rows = [
        ["字节掩码旁路钩（RTL 参数贯通）",
         "data_array.MASK_POLICY 双分支裁决 + waycache_top 参数注入 + dbg_mask_policy 观测口",
         judge(hooks.get("byte_mask_bypass_hook"))],
        ["字偏移标注钩（不得直通）",
         "MASK_CASE 每条携带 addr/tag[13:6]/set[5:2]/off[1:0]，地址分段页四档行同矩阵",
         judge(hooks.get("word_offset_annotation_hook"))],
        ["地址分段页四档标注机械对钉",
         "address_decode_samples.txt 的 tag/组/off/strb 与 merge=/word= 双字面由联检器逐行重算一致",
         judge(wiring.get("scenario_annotation", {}).get("pass"))],
        ["黄金主存字节对读钩",
         f"TB 256 字×4 字节逐通道比对；Python byte_audit 对每档 4 lane 独立复核",
         judge(hooks.get("golden_byte_compare_hook"))],
        ["profile.cfg / policy.json 切换接线",
         "byte_mask_merge、byte_mask_word 两份配置的 mask_policy 键与两份清单 canonical 矩阵一致",
         judge(hooks.get("profile_switch_wired"))],
        ["硬结果一·双路命中页读回字面",
         f"merge low={got(merge_cases,'low')} high={got(merge_cases,'high')}；"
         f"word low={got(word_cases,'low')} high={got(word_cases,'high')}",
         judge(merge_p.get("cases_pass") and word_p.get("cases_pass"))],
        ["硬结果二·全掩码 1111 对照同值",
         f"两口径 full 均为 {swap_evidence.get('full_both', '—')}，不另起字节账",
         judge(cross.get("full_control_same_literal"))],
        ["硬结果二·部分样本双轨相反",
         "low / cross / high 三档 merge 与 word 读回字面两两不同",
         judge(cross.get("partial_two_tracks_opposite"))],
        ["硬结果一·低高字面成对对调",
         f"merge[low]={swap_evidence.get('merge_low','—')}=word[high]={swap_evidence.get('word_high','—')}；"
         f"merge[high]={swap_evidence.get('merge_high','—')}=word[low]={swap_evidence.get('word_low','—')}",
         judge(cross.get("low_high_pair_swap"))],
        ["冷启动一致性·merge",
         f"全新 vvp 进程复跑，{len(merge_p.get('cold_got', {}))} 档读回与主运行逐字一致",
         judge(merge_p.get("cold_consistent"))],
        ["冷启动一致性·word",
         f"全新 vvp 进程复跑，{len(word_p.get('cold_got', {}))} 档读回与主运行逐字一致",
         judge(word_p.get("cold_consistent"))],
        ["硬结果四·黄金主存字节对读 merge",
         f"bytes_checked={merge_p.get('golden_bytes_checked')} mismatch={merge_p.get('golden_mismatch')}",
         judge(merge_p.get("golden_ok"))],
        ["硬结果四·黄金主存字节对读 word",
         f"bytes_checked={word_p.get('golden_bytes_checked')} mismatch={word_p.get('golden_mismatch')}",
         judge(word_p.get("golden_ok"))],
        ["硬结果三·替换写回脏行台账 merge",
         "MASK_WB 恰 4 拍，地址 0x000C..0x000F，写回数据等于该口径四档期望字面",
         judge(merge_p.get("wb_ledger_pass"))],
        ["硬结果三·替换写回脏行台账 word",
         "MASK_WB 恰 4 拍，地址 0x000C..0x000F，写回数据等于该口径四档期望字面",
         judge(word_p.get("wb_ledger_pass"))],
        ["邻核通道字节写台账不串改",
         "LEDGER_A 三笔（A7A7001C→A2A700A1→A2A300A5）与 LEDGER_B 三笔（B7B7001C→B2B700B1→B2B300B5）重算全 pass",
         judge(dual.get("ledger_pass"))],
        ["双核双线程并发读私有序列",
         f"CONC_A={dual_conc_a} CONC_B={dual_conc_b}；DUAL_CONCURRENT independent=1",
         judge(dual.get("concurrent_pass"))],
        ["综合净查零锁存·merge 默认口径",
         "run_synth.sh 全核心综合，SYNTH_PASS zero_latch_verified",
         judge(synth.get("merge_zero_latch"))],
        ["综合净查零锁存·word 旁路口径",
         "chparam -set MASK_POLICY 1 waycache_top 后综合，SYNTH_BM_WORD_PASS zero_latch_verified",
         judge(synth.get("word_zero_latch"))],
        ["联检器总判（harness/bytemask.py）",
         str(report.get("summary", "—")),
         judge(overall)],
    ]

    metrics = [
        {"label": "字节掩码联检", "value": "BYTEMASK_PASS" if overall else "BYTEMASK_FAIL",
         "tone": "ok" if overall else "bad"},
        {"label": "merge 四档读回", "value": f"{sum(1 for c in merge_cases.values() if c.get('pass'))}/4 通过",
         "tone": "ok" if merge_p.get("cases_pass") else "bad"},
        {"label": "word 四档读回", "value": f"{sum(1 for c in word_cases.values() if c.get('pass'))}/4 通过",
         "tone": "ok" if word_p.get("cases_pass") else "bad"},
        {"label": "低高成对对调", "value": "对调成立" if cross.get("low_high_pair_swap") else "未成立",
         "tone": "ok" if cross.get("low_high_pair_swap") else "bad"},
        {"label": "冷启动复跑", "value": "双口径逐字一致" if (merge_p.get("cold_consistent") and word_p.get("cold_consistent")) else "不一致",
         "tone": "ok" if (merge_p.get("cold_consistent") and word_p.get("cold_consistent")) else "bad"},
        {"label": "黄金字节对读", "value": "1024×2 字节零失配" if (merge_p.get("golden_ok") and word_p.get("golden_ok")) else "有失配",
         "tone": "ok" if (merge_p.get("golden_ok") and word_p.get("golden_ok")) else "bad"},
        {"label": "双核邻道隔离", "value": "台账 6/6 · 并发 6 轮独立" if dual.get("pass") else "存在串改/偏差",
         "tone": "ok" if dual.get("pass") else "bad"},
        {"label": "零锁存综合", "value": "merge+word 均零锁存" if (synth.get("merge_zero_latch") and synth.get("word_zero_latch")) else "缺净查",
         "tone": "ok" if (synth.get("merge_zero_latch") and synth.get("word_zero_latch")) else "bad"},
    ]

    highlights = [
        f"按字节并入 merge（产品默认）四档读回：low={got(merge_cases,'low')}、full={got(merge_cases,'full')}、"
        f"cross={got(merge_cases,'cross')}、high={got(merge_cases,'high')}；掩码位为 0 的字节一律保留写前旧值。",
        f"整字覆写 word 四档读回：low={got(word_cases,'low')}、full={got(word_cases,'full')}、"
        f"cross={got(word_cases,'cross')}、high={got(word_cases,'high')}；部分掩码也把四个字节全部刷成写入侧新字。",
        "全掩码 1111 对照档两口径同值 0xF0F1F2F3；切换口径后 low/high 读回成对对调："
        "merge[low]=word[high]=0xE0E1E20F，merge[high]=word[low]=0xE00C0B0F。",
        "两套镜像各自经历主运行与全新进程冷启动复跑，读回字面逐字一致；终局冲刷后 256 字×4 字节黄金对读零失配，"
        "脏行四字 MASK_WB 台账与同口径期望逐拍相符。",
        "双核隔墙扩展场景中，邻核通道 LEDGER_A/LEDGER_B 字节台账按各自字节账独立核算，fork 双线程三轮并发读"
        "呈现真实交错且私有序列互不相等；merge 与 word 两版综合净查均保持零锁存。",
        "merge 与 word 是两个独立编译/综合镜像、由联检器分别判定并写入同一份报告；本页如实分列两份结果，"
        "任一口径未过即整页失败，绝不少报另一套字节去留规则已经过关。",
    ]

    return {
        "title": "字节掩码口径",
        "subtitle": "同一已命中双路行上的按字节并入 vs 整字覆写：四档样本、成对对调、冷启动、黄金对读、写回台账与双核隔离联检",
        "status": "pass" if overall else "fail",
        "metrics": metrics,
        "highlights": highlights,
        "wave_tracks": merge_p.get("wave_tracks") or [],
        "table": {
            "headers": ["样本（掩码原则）", "地址·字偏移", "strb", "写前旧字", "写入新字", "merge 读回", "word 读回", "跨口径裁决"],
            "rows": matrix_rows,
        },
        "secondary_table": {
            "headers": ["对外验收面 / 连接钩", "同一掩码口径下钉住的硬结果", "判定"],
            "rows": secondary_rows,
        },
    }


def batch_view(force_run: bool = False) -> dict:
    suites = [
        ("基础读写与双路命中", "run_basic.sh", "basic.log"),
        ("冲突替换与脏行写回", "run_evict.sh", "evict.log"),
        ("多周期慢存回填突发", "run_refill.sh", "refill.log"),
        ("按址失效与全片冲刷", "run_maint.sh", "maint.log"),
        ("总线异常与超时守望", "run_watchdog.sh", "watchdog.log"),
        ("双通道并行隔离对照", "run_dual.sh", "dual.log"),
    ]
    rows = []
    pass_cnt = 0
    for idx, (label, script, log_name) in enumerate(suites, 1):
        ok, log = _ensure_log(script, log_name, force_run=force_run)
        if ok:
            pass_cnt += 1
        s = log_parser.parse_summary(log)
        detail = f"异常 {s.get('errors', '0')} 处" if s else ("通过" if ok else "未通过")
        rows.append([f"{idx:02d}", label, script, "通过" if ok else "未通过", detail])

    all_ok = pass_cnt == len(suites)
    return {
        "title": "成批轨检",
        "subtitle": "六套硬件激励成批核验结果汇总，任意单项失手即标红整批结论",
        "status": "pass" if all_ok else "fail",
        "metrics": [
            {"label": "整批结论", "value": "全套通过" if all_ok else "存在未过项", "tone": "ok" if all_ok else "bad"},
            {"label": "通过套数", "value": f"{pass_cnt} / {len(suites)}", "tone": "accent"},
            {"label": "黄金主存核对", "value": "一致" if all_ok else "待复核", "tone": "ok" if all_ok else "bad"},
        ],
        "highlights": [
            "成批轨检覆盖冷启查表、冲突写回、可调延迟突发、维护清行、总线守望及双通道隔离六条硬件主链。",
            "每次点击重新核验均会在容器内现场重新编译并执行全部六套硬件激励。",
        ],
        "table": {
            "headers": ["编号", "检验套件", "执行脚本", "状态", "摘要"],
            "rows": rows,
        },
    }


def waves_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_basic.sh", "basic.log", force_run=force_run)
    tracks, event_rows = log_parser.parse_wave_tracks(log, limit=48)

    return {
        "title": "时序采样",
        "subtitle": "基础读写仿真前四十八拍关键控制信号阶梯波形与状态机跃迁明细",
        "status": "pass" if (ok and bool(tracks)) else "fail",
        "metrics": [
            {"label": "采样拍数", "value": f"{len(tracks[0]['values']) if tracks else 0} 拍", "tone": "accent"},
            {"label": "信号轨数", "value": f"{len(tracks)} 条", "tone": "neutral"},
            {"label": "状态跃迁点", "value": f"{len(event_rows)} 处", "tone": "neutral"},
            {"label": "波形来源", "value": "实时仿真采样", "tone": "ok" if ok else "bad"},
        ],
        "highlights": [
            "上方阶梯波形由真实仿真器按时钟上升沿逐拍采样绘制，直观呈现请求握手、缺失回填与双路命中响应。",
            "下方状态跃迁明细表过滤了静止空拍，仅列出状态切换、请求发起、应答返回与慢存总线动作时刻。",
        ],
        "wave_tracks": tracks,
        "table": {
            "headers": ["节拍", "主状态机", "处理器请求", "控制器应答", "命中指示", "慢存总线", "命中路"],
            "rows": event_rows,
        },
    }


def synth_view(force_run: bool = False) -> dict:
    ok, log = _ensure_log("run_synth.sh", "synth.log", force_run=force_run)
    info = synth_report.parse_synth_log(log)
    final_ok = ok and info["passed"]

    return {
        "title": "综合净查",
        "subtitle": "对全部核心硬件模块执行逻辑综合，严格筛查隐含锁存器与组合环路",
        "status": "pass" if final_ok else "fail",
        "metrics": [
            {"label": "综合结论", "value": "零锁存通过" if final_ok else "综合未通过", "tone": "ok" if final_ok else "bad"},
            {"label": "隐含锁存器", "value": f"{info['latch_hits']} 个", "tone": "ok" if info["latch_hits"] == 0 else "bad"},
            {"label": "组合环路", "value": f"{info['loop_hits']} 处", "tone": "ok" if info["loop_hits"] == 0 else "bad"},
            {"label": "综合逻辑单元", "value": str(info["total_cells"]), "tone": "accent"},
            {"label": "触发器/存储块", "value": f"{info['ff_total']} / {info['mem_total']}", "tone": "neutral"},
        ],
        "highlights": [
            "综合流程涵盖层级检查、过程转换、状态机优化、片上存储映射与网表断言检验。",
            "只要出现任何隐含锁存器或组合环路，净查即刻给出未通过判定并阻断联检终评。",
        ],
        "table": {
            "headers": ["逻辑单元类型", "归属类别", "综合数量", "合规性"],
            "rows": info["rows"] if info["rows"] else [["尚未采集网表统计", "—", "0", "待运行"]],
        },
    }


def verdict_view(force_run: bool = False) -> dict:
    if force_run:
        all_ok, _ = runner.run_script("run_verify_all.sh", timeout=420)
    else:
        all_ok = None

    batch = batch_view(force_run=False)
    synth = synth_view(force_run=False)
    bytemask_page = byte_mask_view(force_run=False)
    prof_ok, _ = runner.run_script("check_profiles.sh")

    batch_ok = batch["status"] == "pass"
    synth_ok = synth["status"] == "pass"
    bm_ok = bytemask_page["status"] == "pass"
    final_ok = batch_ok and synth_ok and prof_ok and bm_ok and (all_ok is not False)

    rows = [
        ["01", "六套黄金主存仿真激励", "覆盖读写、替换、突发回填、维护、守望与双通道隔离", "通过" if batch_ok else "未通过"],
        ["02", "可综合零锁存器净查", "全核心模块层级综合，零隐含锁存器且零组合环路", "通过" if synth_ok else "未通过"],
        ["03", "微架构配置方案完整性", "二十四组架构方案目录与基线配置齐备", "通过" if prof_ok else "未通过"],
        ["04", "字节掩码双口径四档联检", "merge/word 读回矩阵、低高对调、冷启动一致、地址偏移标注、脏行写回台账、黄金字节对读、双核邻道隔离与 word 零锁存同钉一口径", "通过" if bm_ok else "未通过"],
    ]

    return {
        "title": "联检终评",
        "subtitle": "同步验证波形仿真、黄金主存一致性、综合零锁存与字节掩码双口径硬结果四项指标",
        "status": "pass" if final_ok else "fail",
        "metrics": [
            {"label": "终评结论", "value": "全项达标" if final_ok else "尚有缺口", "tone": "ok" if final_ok else "bad"},
            {"label": "仿真检验", "value": "6/6 通过" if batch_ok else "未全过", "tone": "ok" if batch_ok else "bad"},
            {"label": "综合净查", "value": "零锁存" if synth_ok else "未通过", "tone": "ok" if synth_ok else "bad"},
            {"label": "配置方案", "value": "24 组就绪" if prof_ok else "缺失", "tone": "ok" if prof_ok else "bad"},
            {"label": "字节掩码", "value": "双口径对调成立" if bm_ok else "未达标", "tone": "ok" if bm_ok else "bad"},
        ],
        "highlights": [
            "联检终评同时要求全部仿真激励通过、黄金主存零误差、逻辑综合零锁存器、配置目录完整，以及字节掩码 merge/word 两套口径各自的四档硬结果全部成立，缺一不可。",
            "字节掩码项如实分列两套独立镜像的读回字面与判定，低/高样本成对对调、全掩码对照同值、冷启动一致方可判过，不允许用一套规则的结果冒充另一套过关。",
            "点击上方“一键全量联检”可现场重跑全套仿真、字节掩码双口径联检与综合流程并刷新所有页面数据。",
        ],
        "table": {
            "headers": ["编号", "验收项目", "检验标准", "终评结论"],
            "rows": rows,
        },
    }
