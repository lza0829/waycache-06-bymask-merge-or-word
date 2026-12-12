`timescale 1ns/1ps
`include "waycache_defs.vh"

// 字节掩码双口径四档样本联检激励（task waycache-06 bytemask merge-or-word）
//
// 同一组已命中的双路缓存行（组 3 / 标记 0x00 / 行基址 0x000C，含字偏移 0..3）
// 上覆盖四档样本，编译期由宏选择口径并把 MASK_POLICY 参数注入 DUT：
//   -DWCMASK_POLICY_MERGE（默认）：按字节并入，未选中字节保留写前旧值
//   -DWCMASK_POLICY_WORD         ：整字覆写，部分掩码也刷新全部四个字节
// 每档样本均执行“写命中 -> 同字读回 -> 政策感知黄金主存逐字/逐字节核对”，
// 终局全片冲刷后再对 256 字 x 4 字节做黄金主存字节对读，并采样脏行四字写回台账。
// 日志标记：MASK_HOOK / MASK_COLD / MASK_CASE / MASK_WB / MASK_GOLDEN / MASK_SUMMARY / WAVE。

module tb_byte_mask_policy;
    // ---- 口径选择宏 -> DUT 参数与日志标签（两套编译镜像，各自冷启动运行） ----
`ifdef WCMASK_POLICY_WORD
    localparam [1:0] SEL_POLICY = `WC_MASK_POLICY_WORD;
    `define BM_POLICY_NAME word
    `define BM_POLICY_STR  "word"
    `define BM_VCD_PATH    "data/runs/bytemask_word.vcd"
`else
    localparam [1:0] SEL_POLICY = `WC_MASK_POLICY_MERGE;
    `define BM_POLICY_NAME merge
    `define BM_POLICY_STR  "merge"
    `define BM_VCD_PATH    "data/runs/bytemask_merge.vcd"
`endif

    reg clk;
    reg rst_n;

    reg                  req_valid;
    wire                 req_ready;
    reg  [1:0]           req_op;
    reg  [`WC_ADDR_W-1:0] req_addr;
    reg  [`WC_DATA_W-1:0] req_wdata;
    reg  [`WC_STRB_W-1:0] req_wstrb;
    wire                 rsp_valid;
    wire [`WC_DATA_W-1:0] rsp_rdata;
    wire                 rsp_hit;
    wire                 rsp_err;

    wire                 mem_req_valid;
    wire                 mem_req_write;
    wire [`WC_ADDR_W-1:0] mem_req_addr;
    wire [`WC_DATA_W-1:0] mem_req_wdata;
    reg                  mem_req_ready;
    reg                  mem_rsp_valid;
    reg  [`WC_DATA_W-1:0] mem_rsp_rdata;
    reg                  mem_rsp_err;

    wire [3:0]           dbg_state;
    wire                 dbg_hit_way;
    wire [1:0]           dbg_mask_policy;

    // 慢存与政策感知黄金参考主存（覆盖前 1024 字地址空间）
    reg [31:0] slow_mem   [0:1023];
    reg [31:0] golden_mem [0:1023];

    reg        mem_busy;
    reg [2:0]  mem_delay;
    reg        mem_is_wr;
    reg [13:0] mem_lat_addr;
    reg [31:0] mem_lat_wdata;
    integer    cyc;
    integer    errors;
    integer    i;
    integer    b;
    integer    golden_byte_mismatch;

    waycache_top #(.MASK_POLICY(SEL_POLICY)) dut (
        .clk              (clk),
        .rst_n            (rst_n),
        .req_valid        (req_valid),
        .req_ready        (req_ready),
        .req_op           (req_op),
        .req_addr         (req_addr),
        .req_wdata        (req_wdata),
        .req_wstrb        (req_wstrb),
        .rsp_valid        (rsp_valid),
        .rsp_rdata        (rsp_rdata),
        .rsp_hit          (rsp_hit),
        .rsp_err          (rsp_err),
        .mem_req_valid    (mem_req_valid),
        .mem_req_write    (mem_req_write),
        .mem_req_addr     (mem_req_addr),
        .mem_req_wdata    (mem_req_wdata),
        .mem_req_ready    (mem_req_ready),
        .mem_rsp_valid    (mem_rsp_valid),
        .mem_rsp_rdata    (mem_rsp_rdata),
        .mem_rsp_err      (mem_rsp_err),
        .err_clear        (1'b0),
        .watchdog_limit   (16'd64),
        .err_sticky       (),
        .err_timeout     (),
        .err_count        (),
        .cnt_req          (),
        .cnt_rd_hit       (),
        .cnt_wr_hit       (),
        .cnt_miss         (),
        .cnt_wb           (),
        .cnt_maint        (),
        .cnt_way_conflict (),
        .dbg_state        (dbg_state),
        .dbg_victim_way   (),
        .dbg_hit_way      (dbg_hit_way),
        .dbg_byte_parity  (),
        .dbg_mask_policy  (dbg_mask_policy)
    );

    initial clk = 1'b0;
    always #5 clk = ~clk;

    // 节拍波形采样：全运行周期逐拍输出标准 WAVE 标记，供时序采样页开窗绘图与日志查验
    always @(posedge clk) begin
        if (rst_n) begin
            $display("WAVE cyc=%0d state=%0d req=%0d rsp=%0d hit=%0d mem_v=%0d mem_w=%0d way=%0d",
                     cyc, dbg_state, req_valid, rsp_valid, rsp_hit,
                     mem_req_valid, mem_req_write, dbg_hit_way);
        end
    end

    // 脏行写回台账钩：在慢存写请求握手拍记录目标字地址与写回字面（替换写回页同源数据）
    always @(posedge clk) begin
        if (rst_n && mem_req_valid && mem_req_ready && mem_req_write) begin
            $display("MASK_WB cyc=%0d policy=%s addr=0x%04x data=0x%08x",
                     cyc, `BM_POLICY_STR, mem_req_addr, mem_req_wdata);
        end
    end

    // 慢存握手模型（2 拍延迟）
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            mem_req_ready <= 1'b1;
            mem_rsp_valid <= 1'b0;
            mem_rsp_rdata <= 32'd0;
            mem_rsp_err   <= 1'b0;
            mem_busy      <= 1'b0;
            mem_delay     <= 3'd0;
            mem_is_wr     <= 1'b0;
            mem_lat_addr  <= 14'd0;
            mem_lat_wdata <= 32'd0;
            cyc           <= 0;
        end else begin
            cyc <= cyc + 1;
            mem_rsp_valid <= 1'b0;
            mem_rsp_err   <= 1'b0;
            if (!mem_busy) begin
                mem_req_ready <= 1'b1;
                if (mem_req_valid && mem_req_ready) begin
                    mem_busy      <= 1'b1;
                    mem_req_ready <= 1'b0;
                    mem_delay     <= 3'd1;
                    mem_is_wr     <= mem_req_write;
                    mem_lat_addr  <= mem_req_addr;
                    mem_lat_wdata <= mem_req_wdata;
                end
            end else begin
                if (mem_delay == 3'd0) begin
                    mem_busy      <= 1'b0;
                    mem_req_ready <= 1'b1;
                    mem_rsp_valid <= 1'b1;
                    if (mem_is_wr) begin
                        slow_mem[mem_lat_addr[9:0]] <= mem_lat_wdata;
                        mem_rsp_rdata <= 32'd0;
                    end else begin
                        mem_rsp_rdata <= slow_mem[mem_lat_addr[9:0]];
                    end
                end else begin
                    mem_delay <= mem_delay - 3'd1;
                end
            end
        end
    end

    // 政策感知字节账目：两种口径共用同一个字节掩码入口，全掩码时两支必然同值
    function [31:0] policy_apply;
        input [1:0]    pol;
        input [31:0]   oldw;
        input [31:0]   neww;
        input [3:0]    stb;
        reg   [31:0]   cur;
        begin
            if (pol == `WC_MASK_POLICY_WORD) begin
                // 整字覆写：四个字节一概取写入侧新字
                policy_apply = neww;
            end else begin
                // 按字节并入：未选中字节保持写前旧值，仅选中通道替换
                cur = oldw;
                if (stb[0]) cur[7:0]   = neww[7:0];
                if (stb[1]) cur[15:8]  = neww[15:8];
                if (stb[2]) cur[23:16] = neww[23:16];
                if (stb[3]) cur[31:24] = neww[31:24];
                policy_apply = cur;
            end
        end
    endfunction

    task automatic do_read_check(input [13:0] addr, input exp_hit, output [31:0] rdata);
        reg [31:0] exp_val;
        begin
            exp_val = golden_mem[addr[9:0]];
            @(negedge clk);
            while (!req_ready) @(negedge clk);
            req_valid = 1'b1;
            req_op    = `WC_OP_READ;
            req_addr  = addr;
            req_wdata = 32'd0;
            req_wstrb = 4'b0000;
            @(negedge clk);
            req_valid = 1'b0;
            while (!rsp_valid) @(posedge clk);
            rdata = rsp_rdata;
            $display("MASK_COLD cyc=%0d addr=0x%04x off=%0d hit=%0d rdata=0x%08x expect=0x%08x check=%s",
                     cyc, addr, addr[1:0], rsp_hit, rsp_rdata, exp_val,
                     ((rsp_err == 1'b0) && (rsp_hit === exp_hit) && (rsp_rdata === exp_val)) ? "pass" : "fail");
            if (rsp_err || rsp_hit !== exp_hit || rsp_rdata !== exp_val) errors = errors + 1;
        end
    endtask

    // 四档样本统一入口：先按当前口径更新黄金主存字节账，再写命中、同字读回并出 MASK_CASE
    task automatic run_sample(
        input [127:0] sid,
        input [13:0]  addr,
        input [31:0]  wdata,
        input [3:0]   strb,
        input [31:0]  oldv
    );
        reg [31:0] expect_w;
        reg [31:0] got_w;
        reg        write_hit_ok;
        reg        read_ok;
        begin
            expect_w = policy_apply(SEL_POLICY, oldv, wdata, strb);
            golden_mem[addr[9:0]] = expect_w;

            // 部分/全掩码写（目标行为已在组 3 路零缓存行内，必为写命中）
            @(negedge clk);
            while (!req_ready) @(negedge clk);
            req_valid = 1'b1;
            req_op    = `WC_OP_WRITE;
            req_addr  = addr;
            req_wdata = wdata;
            req_wstrb = strb;
            @(negedge clk);
            req_valid = 1'b0;
            while (!rsp_valid) @(posedge clk);
            write_hit_ok = (rsp_err == 1'b0) && (rsp_hit === 1'b1);
            if (!write_hit_ok) errors = errors + 1;

            // 双路命中页读回该字
            @(negedge clk);
            while (!req_ready) @(negedge clk);
            req_valid = 1'b1;
            req_op    = `WC_OP_READ;
            req_addr  = addr;
            req_wdata = 32'd0;
            req_wstrb = 4'b0000;
            @(negedge clk);
            req_valid = 1'b0;
            while (!rsp_valid) @(posedge clk);
            got_w  = rsp_rdata;
            read_ok = (rsp_err == 1'b0) && (rsp_hit === 1'b1) && (got_w === expect_w);
            if (!read_ok) errors = errors + 1;

            $display("MASK_CASE policy=%s sample=%0s cyc=%0d addr=0x%04x tag=0x%02x set=%0d off=%0d strb=%b old=0x%08x new=0x%08x expect=0x%08x got=0x%08x hook_pol=%0d check=%s",
                     `BM_POLICY_STR, sid, cyc, addr, addr[13:6], addr[5:2], addr[1:0],
                     strb, oldv, wdata, expect_w, got_w, dbg_mask_policy,
                     read_ok && write_hit_ok ? "pass" : "fail");
        end
    endtask

    task automatic do_flush;
        begin
            @(negedge clk);
            while (!req_ready) @(negedge clk);
            req_valid = 1'b1;
            req_op    = `WC_OP_FLUSH_ALL;
            req_addr  = 14'd0;
            req_wdata = 32'd0;
            req_wstrb = 4'b0000;
            @(negedge clk);
            req_valid = 1'b0;
            while (!rsp_valid) @(posedge clk);
        end
    endtask

    initial begin
        $dumpfile(`BM_VCD_PATH);
        $dumpvars(0, tb_byte_mask_policy);

        errors = 0;
        golden_byte_mismatch = 0;
        req_valid = 1'b0;
        req_op    = `WC_OP_READ;
        req_addr  = 14'd0;
        req_wdata = 32'd0;
        req_wstrb = 4'b0000;

        for (i = 0; i < 1024; i = i + 1) begin
            slow_mem[i]   = 32'hA500_0000 | i;
            golden_mem[i] = 32'hA500_0000 | i;
        end
        // 组 3 / 标记 0x00 行（0x000C..0x000F）的四档样本写前旧字（双口径对调构造）
        slow_mem[12]   = 32'hE0E1_E2E3; // 仅改最低字节档旧字
        golden_mem[12] = 32'hE0E1_E2E3;
        slow_mem[13]   = 32'h0102_0304; // 全掩码整字写对照旧字
        golden_mem[13] = 32'h0102_0304;
        slow_mem[14]   = 32'h1020_3040; // 间隔交叉两字节档旧字
        golden_mem[14] = 32'h1020_3040;
        slow_mem[15]   = 32'h0D0C_0B0F; // 仅改最高字节档旧字
        golden_mem[15] = 32'h0D0C_0B0F;

        rst_n = 1'b0;
        repeat (4) @(posedge clk);
        rst_n = 1'b1;
        repeat (2) @(posedge clk);

        $display("MASK_HOOK policy=%s sel_param=%0d dbg_policy=%0d byte_bypass=connected off_annot=MASK_CASE_off golden_byte_cmp=256x4",
                 `BM_POLICY_STR, SEL_POLICY, dbg_mask_policy);
        if (dbg_mask_policy !== SEL_POLICY) errors = errors + 1;

        // 冷启动首读 0x000C 缺失，回填整行四字，使四档样本全部落在已命中的同一双路行
        begin : cold_fill
            reg [31:0] cold_rdata;
            do_read_check(14'h000C, 1'b0, cold_rdata);
        end

        // 四档样本（顺序固定：低字节 -> 全掩码对照 -> 交叉两字节 -> 高字节）
        run_sample("low",   14'h000C, 32'hE00C_0B0F, 4'b0001, 32'hE0E1_E2E3);
        run_sample("full",  14'h000D, 32'hF0F1_F2F3, 4'b1111, 32'h0102_0304);
        run_sample("cross", 14'h000E, 32'h8899_AABB, 4'b0101, 32'h1020_3040);
        run_sample("high",  14'h000F, 32'hE0E1_E20F, 4'b1000, 32'h0D0C_0B0F);

        // 终局全片冲刷：脏行四字按 off0..3 写回慢存
        do_flush();
        repeat (2) @(posedge clk);

        // 黄金主存字节对读钩：256 字 x 4 字节逐通道严丝合缝核对
        for (i = 0; i < 256; i = i + 1) begin
            for (b = 0; b < 4; b = b + 1) begin
                if (slow_mem[i][8*b +: 8] !== golden_mem[i][8*b +: 8]) begin
                    $display("MASK_GOLDEN_BYTE_FAIL idx=%0d lane=%0d slow=0x%02x gold=0x%02x",
                             i, b, slow_mem[i][8*b +: 8], golden_mem[i][8*b +: 8]);
                    golden_byte_mismatch = golden_byte_mismatch + 1;
                    errors = errors + 1;
                end
            end
        end
        $display("MASK_GOLDEN bytes_checked=%0d mismatch=%0d", 256*4, golden_byte_mismatch);

        $display("MASK_SUMMARY policy=%s samples=4 errors=%0d golden_byte_mismatch=%0d",
                 `BM_POLICY_STR, errors, golden_byte_mismatch);

        if (errors == 0 && golden_byte_mismatch == 0) begin
            $display("SIM_PASS bytemask_%s", `BM_POLICY_STR);
        end else begin
            $display("SIM_FAIL bytemask_%s errors=%0d golden_mismatch=%0d",
                     `BM_POLICY_STR, errors, golden_byte_mismatch);
            $fatal(1);
        end
        $finish;
    end
endmodule
