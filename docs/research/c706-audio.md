# C706 speaker path (from vendor firmware analysis, 2026-12-29, unverified on hardware)

How the C706's speaker is wired, recovered from the vendor app image, for the sound cues
([audio.md](../design/audio.md); decisions 261229-084205-55 and -54). Nothing here has been
checked on a unit yet: every row is a hypothesis for the first on-device test below.

## Method

- Input: the vendor app image `ota_0.bin` from the owner's full-flash backup of 2026-12-28
  (`C706_1.9_oversea_V1.967`, IDF `423e6536`). The image stays private: it is not in this
  repository, and no vendor code or disassembly listing is reproduced here.
- Tools, all in the ESP-IDF v5.4.2 container: esptool `image_info` for the segment map, the
  segments wrapped into an ELF at their load addresses, and `xtensa-esp32s3-elf-objdump`.
- Address mapping of this image: DROM file offset = vaddr − 0x3C3A0000, IROM file offset =
  vaddr − 0x41930000 (each segment's data starts 8 bytes after the offset esptool lists).
- The firmware is built on Espressif's ESP-ADF in a Magene fork (`mg_esp_adf`) with its own
  board directory `components/audio_board/magene_c706/` (`board_pins_config.c` path string at
  file 0xD6C9C, `board.c` at 0xE4998); the codec driver is ADF's `es8311.c`. The board getters
  were found by following ADF's log strings into the code that uses them, then reading the
  constants each getter stores or returns.

## Findings

| Item | Value | Where (vaddr / file offset) and how | Confidence |
|---|---|---|---|
| I2S port | I2S0, ESP master, codec slave | `get_i2s_pins` at 0x4220F0C8 / 0x8DF0C8: port 0 gets constants, any other port −1 in every field and the "i2s port %d is not supported" log string (pointer at 0x422066FC); codec config struct 0x3CA3D41C / 0x69D41C (slave, I2S normal format, 48 kHz, 16-bit) | high |
| MCLK | none (−1): the codec takes MCLK from BCLK | the port-0 branch at 0x4220F0FC–0x4220F112 stores five small constants into the pin struct (a run of immediate loads and word stores at offsets 0, 4, 8, 12, 16); offset 0 = −1. `get_es8311_mclk_src` at 0x4238502C / 0xA5502C returns 1 (from SCLK), read at 0x4220E3AF and 0x4220E51B | high |
| BCLK | **GPIO46** | pin struct offset 4 | high |
| WS / LRCK | **GPIO44** | offset 8 | high |
| DOUT (to codec DSDIN) | **GPIO43** | offset 12 | high |
| DIN (from codec ASDOUT, microphone) | GPIO45 (not used by us) | offset 16 | high |
| Field order | mclk, bclk, ws, dout, din | the I2S stream code at 0x4224D674 / 0x91D674 copies the 20-byte struct straight into the IDF `i2s_std_gpio_config_t`, whose order this is (also ADF's `board_i2s_pin_t`) | high |
| Amplifier enable | **GPIO8, active high** | `get_pa_enable_gpio` at 0x42385024 / 0xA55024 returns 8; after codec init (0x4220E845–0x4220E882) it is set up as an output without pulls (mask 1<<8) | high |
| Amplifier switch-on | high, about 1 µs low, high; off = low | `es8311_pa_power` at 0x4220DEFC / 0x8DDEFC (ROM `ets_delay_us` between the writes, a state byte skips repeats); codec init leaves it off; the app switches it on before playback after a 20-tick delay and off after (8 call sites, 0x42213A95–0x4221502A); a direct GPIO, no IO expander | high (pin, level), medium (what the pulse selects) |
| Format | 48 kHz, 16-bit, I2S normal, two slots (BCLK = 32 fs) | codec config; reg 0x02 forced to x8 when MCLK comes from SCLK | high / medium (framing) |
| Volume | reg 0x32 (0xBF = 0 dB, 0.5 dB steps); the vendor's maximum is about 0xBA (−2.5 dB), its middle volume about 0x88 | volume settings at 0x3CA3891C / 0x69891C (range −95.5..+32 dB, board amplifier gain 16 dB), linear curve table 0x3CA38F27; `set_voice_volume` 0x4220DFB8 | medium (exact arithmetic) |

### ES8311 register sequence (as the vendor sends it)

Register = value facts about the codec configuration, from `es8311_codec_init` at 0x4220E178,
the bits / format setters (0x4220EC4C, 0x4220EB84), `es8311_start` (0x4220ED08), the stop and
suspend paths (0x4220E074, 0x4220E990) and the mute function (0x4220DFEA):

- Init: 01=30, 02=00, 03=10, 16=24, 04=10, 05=00, 0B=00, 0C=00, 10=1F, 11=7F, 00=80; reg 00
  bit 6 cleared (slave); 01=3F then bit 7 set (0xBF, MCLK from SCLK); clocks from the
  coefficient table entry for 256 fs (75 entries of 20 bytes at 0x3CA3894C / 0x69894C):
  02=18 (pre-divider 1, x8), 05=00, 03=10, 04=10, 07=00, 08=FF, 06=03; 01 bit 6 and 06 bit 5
  cleared; 13=10, 1B=0A, 1C=6A; the amplifier off.
- 16-bit I2S: 09 and 0A get 0x0C (bits 1:0 = 00 for I2S normal).
- Start: 09 / 0A bit 6 cleared (serial port unmuted), 17=BF, 0E=02, 12=00, 14=1A, 0D=01,
  15=40, 37=08, 45=00, 44=50.
- Stop: 32=00, 17=00, 0E=FF, 12=02, 14=00, 0D=FA (or F9), 15=00, 37=08, ..., 45=01.
- Mute: reg 31 bits 6:5 set (0x60).

Our driver (`c706.devices.es8311`, written from the datasheet's register map) sends the same
values in the same order, with the DAC kept soft-muted at the lowest volume until the volume
is set, and the vendor's stop sequence for standby.

### Pin notes

- Our pin map used none of 8, 43, 44, 45, 46 for anything but GPIO43/44 "aux high": the HAL
  (and the vendor, behind a variant flag in its LCD set-up at 0x4203449D / 0x70449D) drives
  43 and 44 high before the panel starts. I2S takes them over later; the vendor does the same.
  43/44 are also UART0's default pins: the ROM boot log on GPIO43 goes into the codec's DSDIN,
  which is harmless (our console is USB-Serial-JTAG).
- GPIO45 is the codec's ASDOUT and the VDD_SPI voltage strap: never drive it from the ESP.
- GPIO46 is a boot strap; driving it as BCLK after boot is fine.
- The codec is on I2C0 at 0x18, the touch controller's bus (SDA 21, SCL 12).

### Vendor sound features (strings)

The vendor menu: Sound > Button Sound, Notification Sound, Voice Prompt (Cycling status
prompt for start / pause / resume, Navigation prompt for straight / turn / reroute, Climb /
Segment prompt, Low battery prompt), a "Silent mode enabled" message, and a bike bell. Its
prompts are WAV / MP3 files on the eMMC under `/AUDIO/` (`NOTIFY`, `CHINESE/...`, `FACTORY`
with a start-up sound, a sweep and a recording test) with `/AUDIO/audio_config.json`; climb
prompts for approaching, starting and finishing a climb.

## Open questions

- The amplifier part, and what the high-low-high pulse selects (a one-wire mode or gain
  pulse of some class-D parts). Ours is a few microseconds low (Python with interrupts off),
  the vendor's about 1 µs.
- The FreeRTOS tick behind the vendor's 20-tick delay before the amplifier comes on (20 or
  200 ms); we send 20 ms of silence.
- The vendor's default volume.
- Whether MicroPython's `I2S.MONO` at 16 bits produces two 16-bit slots per frame (BCLK =
  32 fs), which the codec's x8 multiplier needs; a scope or logic analyser on GPIO46 settles it
  (512 kHz at 16 kHz).

## On-device verification plan

In order, stopping at the first surprise. The device runs our firmware from the free OTA slot
(decision 261228-181031-05); none of this writes flash.

1. **Self-test `audio`** (Settings > Self-test, or key E at power-on): it already reads the
   ES8311 chip id on I2C0 (expect `83 11`), then plays the 1 kHz "test" cue for 0.3 s at
   −30 dB through the pins above. Listen. The report records `audio_tone` and the pins used.
2. If silent: in the REPL (USB maintenance), with the amplifier held low (`Pin(8, Pin.OUT,
   value=0)`), open `c706.hal.device.Audio` by hand, play the test cue at −40 dB, then step the
   volume up by 6 dB to at most −6 dB. Check that GPIO43/44 are not still held as plain GPIO
   outputs, that BCLK toggles on 46 (32 fs) if a probe is at hand, then try the amplifier held
   plainly high without the pulse, then WS and DOUT swapped.
3. Once a tone is heard: Menu > Sound settings > Test sound at each volume; the owner picks
   comfortable levels for `cues.VOLUMES`.
4. Ride check: start, lap, pause, resume and end a short ride with the defaults; with the
   simulator's radar or a real one, the vehicle and clear cues; toggle Sounds with B, C.
5. Current: the amplifier and codec are off 1.5 s after the last cue; compare the battery
   log (`c706/logs/power.csv`) of a ride with sounds on against one with sounds off.

Risks: never configure GPIO45 as an output (a strap, and the codec drives it). GPIO8 is not used
by anything else in our pin map, so driving it is safe as far as we know. Keep the amplifier off
while I2S starts or stops (pops): `Audio.open()` starts I2S and the codec first and the
amplifier last, `close()` does the reverse. Start quiet: the vendor's own range ends near −2.5
dB with a 16 dB amplifier, and full-scale tones are louder than speech prompts.
