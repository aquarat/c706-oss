# SPDX-License-Identifier: GPL-3.0-or-later
"""Everest ES8311 mono codec over I2C: playback only (DAC to the speaker
amplifier), codec as I2S slave, its master clock taken from BCLK.

    codec = ES8311(i2c, addr=0x18)
    codec.chip_id()           # (0x83, 0x11) on an ES8311
    codec.start(bits=16)      # reset, clocks, serial port, DAC on, muted
    codec.volume(db)          # DAC volume -95.5 .. MAX_DB dB in 0.5 dB steps
    codec.mute(False)
    codec.stop()              # DAC muted and powered down (standby)

Written from the ES8311 datasheet's register map; the order follows what
ESP-ADF's open-source es8311 driver does and what the C706's vendor firmware
sends (docs/research/c706-audio.md, from vendor firmware analysis,
2026-12-29, unverified on hardware):

  clocks   reg 0x01 bit 7: MCLK from SCLK (BCLK; the C706 has no MCLK line),
           reg 0x02 pre-multiplier x8: BCLK = 32 fs (16-bit samples in two
           slots) gives the 256 fs the dividers below assume, at any rate
           (pre-divider 1, ADC / DAC dividers 1, single speed, OSR 0x10,
           LRCK divider 0x00FF)
  port     reg 0x09 (in) / 0x0A (out): 16-bit I2S, bit 6 mutes
  DAC      reg 0x12 power, 0x13 output drive, 0x31 bits 6:5 mute, 0x32 volume
           (0xBF = 0 dB), 0x37 ramp / EQ bypass
  ADC      set up as the vendor does; nothing reads the microphone

Runs on MicroPython 1.29 and CPython 3.11+ (any object with
writeto_mem / readfrom_mem, e.g. machine.I2C or a test fake).
"""

ADDR = 0x18
CHIP_ID = (0x83, 0x11)
VOL_0DB = 0xBF
MAX_DB = -2.5          # the vendor never goes above reg 0x32 = 0xBA
MIN_DB = -95

# (register, value) in order: slave mode, clock tree from SCLK x8, 16-bit I2S,
# DAC path up but muted at the lowest volume; the tail is the vendor's start
# order (the ADC comes up with it, as there; nothing reads it)
_START = (
    (0x45, 0x00),      # GP control: normal
    (0x01, 0x30),      # clocks: MCLK and BCLK on while setting up
    (0x02, 0x00),
    (0x03, 0x10),      # ADC: single speed, OSR 16
    (0x16, 0x24),
    (0x04, 0x10),      # DAC OSR 16
    (0x05, 0x00),      # ADC / DAC clock dividers 1
    (0x0B, 0x00),
    (0x0C, 0x00),
    (0x10, 0x1F),      # system: reference and bias up
    (0x11, 0x7F),
    (0x00, 0x80),      # CSM on, slave mode
    (0x01, 0xBF),      # all clocks on, MCLK from SCLK (bit 7)
    (0x02, 0x18),      # pre-divider 1, pre-multiplier x8
    (0x05, 0x00),
    (0x03, 0x10),
    (0x04, 0x10),
    (0x07, 0x00),      # LRCK divider 0x00FF (256 fs)
    (0x08, 0xFF),
    (0x06, 0x03),      # BCLK divider (unused as slave), BCLK not inverted
    (0x13, 0x10),      # DAC output to the amplifier drive
    (0x1B, 0x0A),      # ADC high-pass (as the vendor; the ADC is not used)
    (0x1C, 0x6A),
    (0x31, 0x60),      # DAC soft mute until mute(False)
    (0x32, 0x00),      # DAC volume at its minimum until volume()
    (0x09, 0x0C),      # serial in: 16-bit I2S, unmuted
    (0x0A, 0x0C),      # serial out: 16-bit I2S
    (0x17, 0xBF),      # ADC volume (as the vendor)
    (0x0E, 0x02),      # ADC modulator (as the vendor's start)
    (0x12, 0x00),      # DAC powered up
    (0x14, 0x1A),      # analog PGA (as the vendor)
    (0x0D, 0x01),      # analog power up
    (0x15, 0x40),
    (0x37, 0x08),      # DAC ramp, EQ bypassed
    (0x45, 0x00),
    (0x44, 0x50),
)

# standby: DAC muted and down, ADC and analog off (the vendor's stop order)
_STOP = (
    (0x31, 0x60),
    (0x32, 0x00),
    (0x17, 0x00),
    (0x0E, 0xFF),      # ADC down
    (0x12, 0x02),      # DAC down
    (0x14, 0x00),
    (0x0D, 0xFA),      # analog down
    (0x15, 0x00),
    (0x37, 0x08),
    (0x45, 0x01),
)


def volume_reg(db):
    """Register 0x32 value for a DAC volume in dB (clamped to MIN_DB .. MAX_DB)."""
    if db > MAX_DB:
        db = MAX_DB
    if db < MIN_DB:
        db = MIN_DB
    v = VOL_0DB + int(db * 2)
    return 0 if v < 0 else v


class ES8311:
    def __init__(self, i2c, addr=ADDR):
        self.i2c = i2c
        self.addr = addr
        self._b = bytearray(1)
        self.writes = 0

    def write(self, reg, val):
        self._b[0] = val & 0xFF
        self.i2c.writeto_mem(self.addr, reg, self._b)
        self.writes += 1

    def read(self, reg):
        return self.i2c.readfrom_mem(self.addr, reg, 1)[0]

    def chip_id(self):
        return self.read(0xFD), self.read(0xFE)

    def _seq(self, seq):
        for r, v in seq:
            self.write(r, v)

    def start(self):
        """Reset and set up for playback; the DAC stays muted at the lowest
        volume until volume() and mute(False). Raises OSError on a bus error."""
        self._seq(_START)

    def stop(self):
        self._seq(_STOP)

    def volume(self, db):
        self.write(0x32, volume_reg(db))

    def mute(self, on):
        self.write(0x31, 0x60 if on else 0x00)
