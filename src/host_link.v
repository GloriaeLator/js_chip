/*
 * Copyright (c) 2026 Tiny Tapeout B.V.
 * SPDX-License-Identifier: Apache-2.0
 */

`default_nettype none

// SPI byte receiver (mode 0, most significant bit first).
//
// The inputs must already be synchronized to clk. SCK is treated as data, not
// as a clock: its rising edges are found by comparing it with its previous value,
// so SCK must stay high and low for longer than one clk period each.

module host_link (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       sck_sync,
    input  wire       mosi_sync,
    input  wire       cs_n_sync,
    output wire [7:0] byte_data,  // the received byte, read it while byte_valid is high
    output reg        byte_valid  // high for one clk cycle per received byte
);

  reg        sck_prev;
  reg  [7:0] shift;
  reg  [2:0] bit_count;  // bits received so far in this byte; wraps from 7 to 0

  wire sck_rise = sck_sync && !sck_prev;

  assign byte_data = shift;

  always @(posedge clk) begin
    if (!rst_n) begin
      sck_prev   <= 1'b0;
      shift      <= 8'd0;
      bit_count  <= 3'd0;
      byte_valid <= 1'b0;
    end else begin
      sck_prev   <= sck_sync;
      byte_valid <= 1'b0;  // default; overridden below when the 8th bit arrives

      if (cs_n_sync) begin
        bit_count <= 3'd0;  // deselected: drop any partial byte
      end else if (sck_rise) begin
        shift      <= {shift[6:0], mosi_sync};
        bit_count  <= bit_count + 3'd1;
        byte_valid <= (bit_count == 3'd7);
      end
    end
  end

endmodule
