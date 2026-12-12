`include "waycache_defs.vh"

// 双路数据存储阵列：16 组 x 2 路 x 4 字（每字 32 位），支持字节写掩码
// MASK_POLICY 为字节掩码口径旁路钩：
//   WC_MASK_POLICY_MERGE（默认）按位并入选中字节，未选中字节保持旧值；
//   WC_MASK_POLICY_WORD  整字覆写，掩码旁路后整个字直接取写入侧新字。
module data_array #(
    parameter [1:0] MASK_POLICY = `WC_MASK_POLICY_MERGE
) (
    input  wire                  clk,
    input  wire                  rst_n,

    input  wire [`WC_IDX_W-1:0]  rd_set_idx,
    input  wire [`WC_OFF_W-1:0]  rd_word_off,
    output wire [`WC_DATA_W-1:0] rd_way0_data,
    output wire [`WC_DATA_W-1:0] rd_way1_data,

    input  wire                  wr_en,
    input  wire [`WC_IDX_W-1:0]  wr_set_idx,
    input  wire                  wr_way_sel,
    input  wire [`WC_OFF_W-1:0]  wr_word_off,
    input  wire [`WC_DATA_W-1:0] wr_data,
    input  wire [`WC_STRB_W-1:0] wr_strb,

    // 当前生效的字节掩码口径（0=按字节并入，1=整字覆写），供顶层观测钩连线
    output wire [1:0]            dbg_mask_policy
);
    reg [`WC_DATA_W-1:0] bank0 [0:(`WC_NUM_SETS * `WC_LINE_WORDS)-1];
    reg [`WC_DATA_W-1:0] bank1 [0:(`WC_NUM_SETS * `WC_LINE_WORDS)-1];

    wire [5:0] rd_slot;
    wire [5:0] wr_slot;
    wire [`WC_DATA_W-1:0] cur_word;
    reg  [`WC_DATA_W-1:0] merged_word;

    assign dbg_mask_policy = MASK_POLICY;
    assign rd_slot = {rd_set_idx, rd_word_off};
    assign wr_slot = {wr_set_idx, wr_word_off};

    assign rd_way0_data = bank0[rd_slot];
    assign rd_way1_data = bank1[rd_slot];
    assign cur_word     = wr_way_sel ? bank1[wr_slot] : bank0[wr_slot];

    // 字节掩码旁路钩：两种口径互斥裁决，但全掩码（wr_strb=4'b1111）时两支输出同值。
    always @(*) begin
        if (MASK_POLICY == `WC_MASK_POLICY_WORD) begin
            // 整字覆写口径：不做逐字节并入，未被掩码选中的字节也一并刷成写入侧新字面。
            merged_word = wr_data;
        end else begin
            // 按字节并入口径：以写前旧字为底，仅掩码选中的字节通道替换为新值。
            merged_word = cur_word;
            if (wr_strb[0]) merged_word[7:0]   = wr_data[7:0];
            if (wr_strb[1]) merged_word[15:8]  = wr_data[15:8];
            if (wr_strb[2]) merged_word[23:16] = wr_data[23:16];
            if (wr_strb[3]) merged_word[31:24] = wr_data[31:24];
        end
    end

    genvar s;
    generate
        for (s = 0; s < (`WC_NUM_SETS * `WC_LINE_WORDS); s = s + 1) begin : gen_data_slot
            always @(posedge clk or negedge rst_n) begin
                if (!rst_n) begin
                    bank0[s] <= {`WC_DATA_W{1'b0}};
                    bank1[s] <= {`WC_DATA_W{1'b0}};
                end else if (wr_en && (wr_slot == s[5:0])) begin
                    if (!wr_way_sel) bank0[s] <= merged_word;
                    else             bank1[s] <= merged_word;
                end
            end
        end
    endgenerate
endmodule
