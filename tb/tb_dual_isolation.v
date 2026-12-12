`timescale 1ns/1ps
`include "waycache_defs.vh"

// 双通道隔离并跑验证激励：通道甲与通道乙访问同组号不同数据时互不污染
module tb_dual_isolation;
    reg clk;
    reg rst_n;

    reg a_req_valid, b_req_valid;
    wire a_req_ready, b_req_ready;
    reg [1:0] a_req_op, b_req_op;
    reg [13:0] a_req_addr, b_req_addr;
    reg [31:0] a_req_wdata, b_req_wdata;
    reg [3:0]  a_req_wstrb, b_req_wstrb;
    wire a_rsp_valid, b_rsp_valid;
    wire [31:0] a_rsp_rdata, b_rsp_rdata;
    wire a_rsp_hit, b_rsp_hit, a_rsp_err, b_rsp_err;

    wire a_mem_req_valid, a_mem_req_write, b_mem_req_valid, b_mem_req_write;
    wire [13:0] a_mem_req_addr, b_mem_req_addr;
    wire [31:0] a_mem_req_wdata, b_mem_req_wdata;
    reg a_mem_req_ready, a_mem_rsp_valid, b_mem_req_ready, b_mem_rsp_valid;
    reg [31:0] a_mem_rsp_rdata, b_mem_rsp_rdata;
    wire [15:0] a_cnt_miss, a_cnt_wb, b_cnt_miss, b_cnt_wb;

    reg [31:0] mem_a [0:1023];
    reg [31:0] mem_b [0:1023];
    integer i;
    integer errors;

    // 邻核通道字节写台账影子字与双线程并发读私有序列
    reg [31:0] led_a_shadow;
    reg [31:0] led_b_shadow;
    reg [31:0] conc_a_data [0:2];
    reg [31:0] conc_b_data [0:2];
    integer    ledger_ok;

    dual_bank_guard dut (
        .clk             (clk),
        .rst_n           (rst_n),
        .a_req_valid     (a_req_valid),
        .a_req_ready     (a_req_ready),
        .a_req_op        (a_req_op),
        .a_req_addr      (a_req_addr),
        .a_req_wdata     (a_req_wdata),
        .a_req_wstrb     (a_req_wstrb),
        .a_rsp_valid     (a_rsp_valid),
        .a_rsp_rdata     (a_rsp_rdata),
        .a_rsp_hit       (a_rsp_hit),
        .a_rsp_err       (a_rsp_err),
        .a_mem_req_valid (a_mem_req_valid),
        .a_mem_req_write (a_mem_req_write),
        .a_mem_req_addr  (a_mem_req_addr),
        .a_mem_req_wdata (a_mem_req_wdata),
        .a_mem_req_ready (a_mem_req_ready),
        .a_mem_rsp_valid (a_mem_rsp_valid),
        .a_mem_rsp_rdata (a_mem_rsp_rdata),
        .a_mem_rsp_err   (1'b0),
        .a_cnt_miss      (a_cnt_miss),
        .a_cnt_wb        (a_cnt_wb),
        .b_req_valid     (b_req_valid),
        .b_req_ready     (b_req_ready),
        .b_req_op        (b_req_op),
        .b_req_addr      (b_req_addr),
        .b_req_wdata     (b_req_wdata),
        .b_req_wstrb     (b_req_wstrb),
        .b_rsp_valid     (b_rsp_valid),
        .b_rsp_rdata     (b_rsp_rdata),
        .b_rsp_hit       (b_rsp_hit),
        .b_rsp_err       (b_rsp_err),
        .b_mem_req_valid (b_mem_req_valid),
        .b_mem_req_write (b_mem_req_write),
        .b_mem_req_addr  (b_mem_req_addr),
        .b_mem_req_wdata (b_mem_req_wdata),
        .b_mem_req_ready (b_mem_req_ready),
        .b_mem_rsp_valid (b_mem_rsp_valid),
        .b_mem_rsp_rdata (b_mem_rsp_rdata),
        .b_mem_rsp_err   (1'b0),
        .b_cnt_miss      (b_cnt_miss),
        .b_cnt_wb        (b_cnt_wb)
    );

    initial clk = 1'b0;
    always #5 clk = ~clk;

    // 独立 1 拍响应慢存甲与乙
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            a_mem_req_ready <= 1'b1;
            a_mem_rsp_valid <= 1'b0;
            a_mem_rsp_rdata <= 32'd0;
            b_mem_req_ready <= 1'b1;
            b_mem_rsp_valid <= 1'b0;
            b_mem_rsp_rdata <= 32'd0;
        end else begin
            a_mem_rsp_valid <= 1'b0;
            if (a_mem_req_valid && a_mem_req_ready) begin
                a_mem_rsp_valid <= 1'b1;
                if (a_mem_req_write) mem_a[a_mem_req_addr[9:0]] <= a_mem_req_wdata;
                else a_mem_rsp_rdata <= mem_a[a_mem_req_addr[9:0]];
            end
            b_mem_rsp_valid <= 1'b0;
            if (b_mem_req_valid && b_mem_req_ready) begin
                b_mem_rsp_valid <= 1'b1;
                if (b_mem_req_write) mem_b[b_mem_req_addr[9:0]] <= b_mem_req_wdata;
                else b_mem_rsp_rdata <= mem_b[b_mem_req_addr[9:0]];
            end
        end
    end

    task automatic run_a(input [1:0] op, input [13:0] addr, input [31:0] wdata);
        begin
            @(negedge clk); while (!a_req_ready) @(negedge clk);
            a_req_valid = 1'b1; a_req_op = op; a_req_addr = addr; a_req_wdata = wdata; a_req_wstrb = 4'b1111;
            @(negedge clk); a_req_valid = 1'b0;
            while (!a_rsp_valid) @(posedge clk);
            $display("BANK_A op=%0d addr=0x%04x hit=%0d rdata=0x%08x", op, addr, a_rsp_hit, a_rsp_rdata);
        end
    endtask

    task automatic run_b(input [1:0] op, input [13:0] addr, input [31:0] wdata);
        begin
            @(negedge clk); while (!b_req_ready) @(negedge clk);
            b_req_valid = 1'b1; b_req_op = op; b_req_addr = addr; b_req_wdata = wdata; b_req_wstrb = 4'b1111;
            @(negedge clk); b_req_valid = 1'b0;
            while (!b_rsp_valid) @(posedge clk);
            $display("BANK_B op=%0d addr=0x%04x hit=%0d rdata=0x%08x", op, addr, b_rsp_hit, b_rsp_rdata);
        end
    endtask

    // 双通道默认口径为按字节并入（dual_bank_guard 内顶层使用 MASK_POLICY 默认值），
    // 台账逐笔按同一字节账核算，保证邻核通道的字节写台账不被另一通道串改。
    function [31:0] ledger_merge;
        input [31:0] oldw;
        input [31:0] neww;
        input [3:0]  stb;
        reg   [31:0] cur;
        begin
            cur = oldw;
            if (stb[0]) cur[7:0]   = neww[7:0];
            if (stb[1]) cur[15:8]  = neww[15:8];
            if (stb[2]) cur[23:16] = neww[23:16];
            if (stb[3]) cur[31:24] = neww[31:24];
            ledger_merge = cur;
        end
    endfunction

    // 单通道字节写台账一步：部分掩码写后立即同字读回，留 LEDGER_A/LEDGER_B 结构化台账
    task automatic mask_ledger_step(
        input integer ch,
        input integer step,
        input [13:0]  addr,
        input [31:0]  wdata,
        input [3:0]   strb,
        input [31:0]  oldv
    );
        reg [31:0] exp_w;
        reg [31:0] got_w;
        reg        ok;
        begin
            exp_w = ledger_merge(oldv, wdata, strb);
            if (ch == 0) begin
                @(negedge clk); while (!a_req_ready) @(negedge clk);
                a_req_valid = 1'b1; a_req_op = `WC_OP_WRITE; a_req_addr = addr;
                a_req_wdata = wdata; a_req_wstrb = strb;
                @(negedge clk); a_req_valid = 1'b0;
                while (!a_rsp_valid) @(posedge clk);

                @(negedge clk); while (!a_req_ready) @(negedge clk);
                a_req_valid = 1'b1; a_req_op = `WC_OP_READ; a_req_addr = addr;
                a_req_wdata = 32'd0; a_req_wstrb = 4'b0000;
                @(negedge clk); a_req_valid = 1'b0;
                while (!a_rsp_valid) @(posedge clk);
                got_w = a_rsp_rdata;
                ok = (a_rsp_err === 1'b0) && (a_rsp_hit === 1'b1) && (got_w === exp_w);
                if (!ok) errors = errors + 1;
                led_a_shadow = exp_w;
                $display("LEDGER_A step=%0d addr=0x%04x strb=0x%1x old=0x%08x new=0x%08x expect=0x%08x got=0x%08x check=%s",
                         step, addr, strb, oldv, wdata, exp_w, got_w, ok ? "pass" : "fail");
            end else begin
                @(negedge clk); while (!b_req_ready) @(negedge clk);
                b_req_valid = 1'b1; b_req_op = `WC_OP_WRITE; b_req_addr = addr;
                b_req_wdata = wdata; b_req_wstrb = strb;
                @(negedge clk); b_req_valid = 1'b0;
                while (!b_rsp_valid) @(posedge clk);

                @(negedge clk); while (!b_req_ready) @(negedge clk);
                b_req_valid = 1'b1; b_req_op = `WC_OP_READ; b_req_addr = addr;
                b_req_wdata = 32'd0; b_req_wstrb = 4'b0000;
                @(negedge clk); b_req_valid = 1'b0;
                while (!b_rsp_valid) @(posedge clk);
                got_w = b_rsp_rdata;
                ok = (b_rsp_err === 1'b0) && (b_rsp_hit === 1'b1) && (got_w === exp_w);
                if (!ok) errors = errors + 1;
                led_b_shadow = exp_w;
                $display("LEDGER_B step=%0d addr=0x%04x strb=0x%1x old=0x%08x new=0x%08x expect=0x%08x got=0x%08x check=%s",
                         step, addr, strb, oldv, wdata, exp_w, got_w, ok ? "pass" : "fail");
            end
        end
    endtask

    initial begin
        errors = 0;
        a_req_valid = 1'b0; b_req_valid = 1'b0;
        a_req_op = 2'd0; b_req_op = 2'd0;
        a_req_addr = 14'd0; b_req_addr = 14'd0;
        a_req_wdata = 32'd0; b_req_wdata = 32'd0;
        a_req_wstrb = 4'b1111; b_req_wstrb = 4'b1111;
        for (i = 0; i < 1024; i = i + 1) begin
            mem_a[i] = 32'hAA00_0000 | i;
            mem_b[i] = 32'hBB00_0000 | i;
        end

        rst_n = 1'b0;
        repeat (4) @(posedge clk);
        rst_n = 1'b1;
        repeat (2) @(posedge clk);

        // 甲乙同时访问相同字地址 0x0010（组 4），写入截然不同的数据
        run_a(`WC_OP_WRITE, 14'h0010, 32'hA1A1_0010);
        run_b(`WC_OP_WRITE, 14'h0010, 32'hB2B2_0010);

        // 甲触发组 4 三路冲突替换写回，不应影响乙的命中与数据
        run_a(`WC_OP_WRITE, 14'h0050, 32'hA1A1_0050);
        run_a(`WC_OP_WRITE, 14'h0090, 32'hA1A1_0090);

        run_b(`WC_OP_READ,  14'h0010, 32'd0);
        if (!b_rsp_hit || b_rsp_rdata !== 32'hB2B2_0010 || b_cnt_wb !== 16'd0) errors = errors + 1;

        run_a(`WC_OP_READ,  14'h0010, 32'd0);
        if (a_rsp_rdata !== 32'hA1A1_0010 || a_cnt_wb < 16'd1) errors = errors + 1;

        // ===== 邻核通道字节写台账：组 7 / 行基址 0x001C，甲乙同址异值、部分掩码逐笔留账 =====
        run_a(`WC_OP_WRITE, 14'h001C, 32'hA7A7_001C);
        run_b(`WC_OP_WRITE, 14'h001C, 32'hB7B7_001C);
        run_a(`WC_OP_WRITE, 14'h001D, 32'hA7A7_001D);
        run_b(`WC_OP_WRITE, 14'h001D, 32'hB7B7_001D);
        run_a(`WC_OP_WRITE, 14'h001E, 32'hA7A7_001E);
        run_b(`WC_OP_WRITE, 14'h001E, 32'hB7B7_001E);
        led_a_shadow = 32'hA7A7_001C;
        led_b_shadow = 32'hB7B7_001C;

        // 甲台账三笔：仅低字节 -> 仅高字节 -> 间隔交叉两字节（strb=0101）
        mask_ledger_step(0, 1, 14'h001C, 32'h0000_00A1, 4'b0001, led_a_shadow);
        mask_ledger_step(0, 2, 14'h001C, 32'hA200_0000, 4'b1000, led_a_shadow);
        mask_ledger_step(0, 3, 14'h001C, 32'h00A3_00A5, 4'b0101, led_a_shadow);
        // 乙台账三笔：同掩码档位但字节值截然不同，台账各自独立不得串改
        mask_ledger_step(1, 1, 14'h001C, 32'h0000_00B1, 4'b0001, led_b_shadow);
        mask_ledger_step(1, 2, 14'h001C, 32'hB200_0000, 4'b1000, led_b_shadow);
        mask_ledger_step(1, 3, 14'h001C, 32'h00B3_00B5, 4'b0101, led_b_shadow);

        // ===== 双核双线程并发读取：fork 两线程同时遍历各自 0x001C..0x001E 私有序列 =====
        fork
            begin : conc_thread_a
                integer ka;
                reg [13:0] ca_addr;
                for (ka = 0; ka < 3; ka = ka + 1) begin
                    ca_addr = 14'h001C + ka[1:0];
                    @(negedge clk);
                    while (!a_req_ready) @(negedge clk);
                    a_req_valid = 1'b1;
                    a_req_op    = `WC_OP_READ;
                    a_req_addr  = ca_addr;
                    a_req_wdata = 32'd0;
                    a_req_wstrb = 4'b0000;
                    @(negedge clk);
                    a_req_valid = 1'b0;
                    while (!a_rsp_valid) @(posedge clk);
                    conc_a_data[ka] = a_rsp_rdata;
                    $display("CONC_A round=%0d addr=0x%04x hit=%0d rdata=0x%08x",
                             ka, ca_addr, a_rsp_hit, a_rsp_rdata);
                end
            end
            begin : conc_thread_b
                integer kb;
                reg [13:0] cb_addr;
                for (kb = 0; kb < 3; kb = kb + 1) begin
                    cb_addr = 14'h001C + kb[1:0];
                    @(negedge clk);
                    while (!b_req_ready) @(negedge clk);
                    b_req_valid = 1'b1;
                    b_req_op    = `WC_OP_READ;
                    b_req_addr  = cb_addr;
                    b_req_wdata = 32'd0;
                    b_req_wstrb = 4'b0000;
                    @(negedge clk);
                    b_req_valid = 1'b0;
                    while (!b_rsp_valid) @(posedge clk);
                    conc_b_data[kb] = b_rsp_rdata;
                    $display("CONC_B round=%0d addr=0x%04x hit=%0d rdata=0x%08x",
                             kb, cb_addr, b_rsp_hit, b_rsp_rdata);
                end
            end
        join

        ledger_ok = 1;
        if (conc_a_data[0] !== 32'hA2A3_00A5) ledger_ok = 0;
        if (conc_a_data[1] !== 32'hA7A7_001D) ledger_ok = 0;
        if (conc_a_data[2] !== 32'hA7A7_001E) ledger_ok = 0;
        if (conc_b_data[0] !== 32'hB2B3_00B5) ledger_ok = 0;
        if (conc_b_data[1] !== 32'hB7B7_001D) ledger_ok = 0;
        if (conc_b_data[2] !== 32'hB7B7_001E) ledger_ok = 0;
        if (conc_a_data[0] === conc_b_data[0]) ledger_ok = 0;
        if (ledger_ok !== 1) errors = errors + 1;
        $display("DUAL_CONCURRENT rounds=3 a0=0x%08x b0=0x%08x independent=%0d check=%s",
                 conc_a_data[0], conc_b_data[0],
                 (conc_a_data[0] !== conc_b_data[0]) ? 1 : 0,
                 ledger_ok ? "pass" : "fail");

        $display("SUMMARY a_miss=%0d a_wb=%0d b_miss=%0d b_wb=%0d errors=%0d",
                 a_cnt_miss, a_cnt_wb, b_cnt_miss, b_cnt_wb, errors);
        if (errors == 0) begin
            $display("SIM_PASS dual_isolation");
        end else begin
            $display("SIM_FAIL dual_isolation errors=%0d", errors);
            $fatal(1);
        end
        $finish;
    end
endmodule
