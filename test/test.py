# SPDX-FileCopyrightText: © 2026 Tiny Tapeout B.V.
# SPDX-License-Identifier: Apache-2.0

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

CS_N_IDLE = 1 << 7  # host link deselected (ui[7] high)
SCK = 1 << 5
MOSI = 1 << 6

# The gate level netlist doesn't keep the host_link signals these tests look at
GATES = os.environ.get("GATES") == "yes"

CMD_READ = 0b00
CMD_ADDR = 0b01
CMD_WRITE_LO = 0b10
CMD_WRITE_HI = 0b11


async def start(dut):
    # 10 us clock period (100 kHz)
    cocotb.start_soon(Clock(dut.clk, 10, unit="us").start())
    dut.ena.value = 1
    dut.ui_in.value = CS_N_IDLE
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 1)


async def command(dut, cmd, value=0, nibble=0, host=CS_N_IDLE):
    dut.ui_in.value = host | (cmd << 2) | nibble
    dut.uio_in.value = value
    await ClockCycles(dut.clk, 1)


async def write_word(dut, addr, word):
    await command(dut, CMD_ADDR, addr)
    await command(dut, CMD_WRITE_LO, word & 0xFF)
    await command(dut, CMD_WRITE_HI, word >> 8)


async def read_word(dut, addr):
    await command(dut, CMD_ADDR, addr)
    # The word is available after the third rising edge of clk, counting the one
    # that samples the set address command (see project.v). cocotb sees the values
    # from before the edge it just awaited, so wait for one edge more.
    for _ in range(2):
        await command(dut, CMD_READ)
    return await read_output(dut)


async def read_output(dut):
    """Collect the last word the SRAM read, one nibble at a time."""
    word = 0
    for nibble in range(4):
        await command(dut, CMD_READ, nibble=nibble)
        word |= (dut.uo_out.value.to_unsigned() & 0xF) << (4 * nibble)
    return word


@cocotb.test()
async def test_all_addresses(dut):
    await start(dut)
    # A unique word per address, so that a stuck or swapped address bit shows
    random.seed(1)
    words = random.sample(range(0x10000), 256)
    for addr, word in enumerate(words):
        await write_word(dut, addr, word)
    for addr, word in enumerate(words):
        got = await read_word(dut, addr)
        assert got == word, f"address {addr:#04x}: read {got:#06x}, expected {word:#06x}"


@cocotb.test()
async def test_byte_writes(dut):
    await start(dut)
    await write_word(dut, 0x55, 0xABCD)
    await command(dut, CMD_ADDR, 0x55)
    await command(dut, CMD_WRITE_HI, 0x12)
    assert await read_word(dut, 0x55) == 0x12CD
    await command(dut, CMD_ADDR, 0x55)
    await command(dut, CMD_WRITE_LO, 0x34)
    assert await read_word(dut, 0x55) == 0x1234


@cocotb.test()
async def test_output_holds_during_write(dut):
    await start(dut)
    await write_word(dut, 0x55, 0x1234)
    assert await read_word(dut, 0x55) == 0x1234
    await write_word(dut, 0xAA, 0x5678)
    # The write commands reach the SRAM one clock edge after they are sampled:
    # check uo_out once both writes have been done, before the next read
    for _ in range(2):
        await command(dut, CMD_READ)
    assert dut.uo_out.value.to_unsigned() & 0xF == 0x4
    assert await read_word(dut, 0xAA) == 0x5678


@cocotb.test()
async def test_writes_ignored_during_reset(dut):
    await start(dut)
    await write_word(dut, 0x00, 0x0123)
    await write_word(dut, 0xAA, 0x5678)
    await command(dut, CMD_ADDR, 0xAA)
    dut.rst_n.value = 0
    await command(dut, CMD_WRITE_LO, 0xFF)
    await command(dut, CMD_WRITE_HI, 0xFF)
    dut.rst_n.value = 1
    await command(dut, CMD_READ)
    assert await read_word(dut, 0xAA) == 0x5678
    # The address register resets to 0, so an ungated write would land there
    assert await read_word(dut, 0x00) == 0x0123


@cocotb.test()
async def test_host_pins_do_not_disturb_sram(dut):
    await start(dut)
    await write_word(dut, 0x00, 0xBEEF)
    await command(dut, CMD_ADDR, 0x00)
    # Every SCK / MOSI / CS_n combination, with data on uio_in
    for host in range(8):
        await command(dut, CMD_READ, value=0xFF, host=host << 5)
        assert (dut.uo_out.value.to_unsigned() >> 7) == 0  # MISO is held low for now
    assert await read_word(dut, 0x00) == 0xBEEF


async def spi_bits(dut, value, count=8):
    """Send the top `count` bits of a byte in SPI mode 0, SCK at clk / 8."""
    for i in range(count):
        mosi = MOSI if value & (0x80 >> i) else 0
        dut.ui_in.value = mosi  # SCK low, CS_n low
        await ClockCycles(dut.clk, 4)
        dut.ui_in.value = mosi | SCK
        await ClockCycles(dut.clk, 4)
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, 4)


async def spi_deselect(dut):
    dut.ui_in.value = CS_N_IDLE
    await ClockCycles(dut.clk, 4)


async def record_bytes(dut, received):
    """Append byte_data for every clk cycle byte_valid is high."""
    link = dut.user_project.host_link
    while True:
        await ClockCycles(dut.clk, 1)
        if link.byte_valid.value == 1:
            received.append(link.byte_data.value.to_unsigned())


@cocotb.test(skip=GATES)
async def test_host_link_receives_bytes(dut):
    await start(dut)
    received = []
    cocotb.start_soon(record_bytes(dut, received))
    # Back to back in one CS_n frame. A byte_valid longer than one cycle would
    # show up as a repeated byte.
    sent = [0xA5, 0x01, 0x80, 0x00, 0xFF, 0x3C]
    for value in sent:
        await spi_bits(dut, value)
    await spi_deselect(dut)
    assert received == sent


@cocotb.test(skip=GATES)
async def test_host_link_drops_partial_byte(dut):
    await start(dut)
    received = []
    cocotb.start_soon(record_bytes(dut, received))
    await spi_bits(dut, 0xFF, count=5)
    await spi_deselect(dut)
    assert received == []
    await spi_bits(dut, 0x96)
    await spi_deselect(dut)
    assert received == [0x96]


@cocotb.test(skip=GATES)
async def test_host_link_ignores_sck_when_deselected(dut):
    await start(dut)
    received = []
    cocotb.start_soon(record_bytes(dut, received))
    for _ in range(10):
        dut.ui_in.value = CS_N_IDLE | SCK | MOSI
        await ClockCycles(dut.clk, 4)
        dut.ui_in.value = CS_N_IDLE
        await ClockCycles(dut.clk, 4)
    assert received == []
