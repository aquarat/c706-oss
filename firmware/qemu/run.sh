#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Boot a C706 flash image in Espressif's QEMU. Runs INSIDE the build container
# (tools/qemu.sh and tools/qemu.py start it there); needs the IDF environment
# for gdb and addr2line.
#
#   run.sh --qemu BIN --image FLASH.bin --elf APP.elf --out DIR
#          [--sd SD.img] [--seconds N] [--console stdio|tty|file]
#          [--probe-after N] [--no-gdb] [--real-ble] [--real-lcd]
#
# Machine: esp32s3, 8 MB octal PSRAM, the 16 MB flash image (copied to
# DIR/flash.bin, which the guest may write), optional SD card on SDMMC.
# Serial ports, in QEMU's order:
#   UART0 -> DIR/uart0.log    ROM boot messages; what the app sends to the GNSS
#   UART1 -> stdio (pipes), the terminal (tty) or DIR/console.log: console + REPL
#            of MAGENE_C706_QEMU
#   UART2 -> DIR/uart2.log    what the app sends to the nRF52 (nothing answers)
# QEMU starts halted; gdb (DIR/gdb.log) applies firmware/qemu/quirks.gdb (no
# SAR ADC, Bluetooth radio or LCD_CAM in QEMU) and lets it run. --no-gdb: none
# of that (the image then hangs in the ADC calibration before app_main);
# --real-ble: BLE().active(True) panics in the BT controller; --real-lcd:
# lcd.init() hangs polling the LCD_CAM. --probe-after N: after N seconds, write both CPUs' registers,
# their PCs resolved against APP.elf, and c706_boot's RTC record to
# DIR/probe.txt (for the real image, whose console QEMU cannot show).
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
QEMU="" IMAGE="" ELF="" OUT="" SD="" SECONDS_MAX="" CONSOLE=file PROBE="" GDB=1 BLE_FAIL=1 LCD_FAIL=1
while [ $# -gt 0 ]; do
    case "$1" in
        --qemu) QEMU=$2; shift 2 ;;
        --image) IMAGE=$2; shift 2 ;;
        --elf) ELF=$2; shift 2 ;;
        --out) OUT=$2; shift 2 ;;
        --sd) SD=$2; shift 2 ;;
        --seconds) SECONDS_MAX=$2; shift 2 ;;
        --console) CONSOLE=$2; shift 2 ;;
        --probe-after) PROBE=$2; shift 2 ;;
        --no-gdb) GDB=0; shift ;;
        --real-ble) BLE_FAIL=0; shift ;;
        --real-lcd) LCD_FAIL=0; shift ;;
        *) echo "run.sh: unknown argument $1" >&2; exit 2 ;;
    esac
done
for v in QEMU IMAGE ELF OUT; do
    if [ -z "${!v}" ]; then echo "run.sh: --${v,,} is required" >&2; exit 2; fi
done

if [ -n "${IDF_PATH:-}" ] && ! command -v xtensa-esp32s3-elf-gdb >/dev/null; then
    source "$IDF_PATH/export.sh" >/dev/null 2>&1
fi

mkdir -p "$OUT"
cp "$IMAGE" "$OUT/flash.bin"
MON=/tmp/c706-qemu-monitor.$$.sock

ARGS=(-machine esp32s3 -display none
      -m 8M -global driver=ssi_psram,property=is_octal,value=true
      -drive "file=$OUT/flash.bin,if=mtd,format=raw"
      -serial "file:$OUT/uart0.log")
if [ "$CONSOLE" = stdio ]; then
    # pipes (tools/qemu.py): bytes pass unchanged, Ctrl-A included
    ARGS+=(-serial stdio)
elif [ "$CONSOLE" = tty ]; then
    # a terminal: Ctrl-C goes to the guest; Ctrl-A x quits QEMU, Ctrl-A Ctrl-A sends Ctrl-A
    ARGS+=(-chardev stdio,id=con,mux=on,signal=off -serial chardev:con -mon chardev=con)
else
    ARGS+=(-serial "file:$OUT/console.log")
fi
ARGS+=(-serial "file:$OUT/uart2.log"
       -monitor "unix:$MON,server=on,wait=off"
       -d guest_errors,unimp -D "$OUT/qemu-debug.log")
if [ -n "$SD" ]; then
    ARGS+=(-drive "file=$SD,if=sd,format=raw")
fi
if [ "$GDB" = 1 ]; then
    ARGS+=(-s -S)
    (sleep 1; xtensa-esp32s3-elf-gdb -q -batch -ex "set \$_c706_ble_fail = $BLE_FAIL" \
        -ex "set \$_c706_lcd_fail = $LCD_FAIL" \
        -x "$HERE/quirks.gdb" "$ELF" > "$OUT/gdb.log" 2>&1 || true) &
fi

if [ -n "$PROBE" ]; then
    (
        sleep "$PROBE"
        {
            python3 "$HERE/monitor.py" "$MON" "info registers -a" \
                "xp /8xb 0x500007f8" || true
        } > "$OUT/probe.txt" 2>&1
        pcs=$(grep -o -E '^PC=[0-9a-f]+' "$OUT/probe.txt" | cut -d= -f2 | sed 's/^/0x/' || true)
        if [ -n "$pcs" ]; then
            echo "== PCs in $ELF" >> "$OUT/probe.txt"
            # shellcheck disable=SC2086
            xtensa-esp32s3-elf-addr2line -f -p -e "$ELF" $pcs >> "$OUT/probe.txt" 2>&1 || true
        fi
    ) &
fi

if [ -n "$SECONDS_MAX" ]; then
    exec timeout --signal=TERM "$SECONDS_MAX" "$QEMU" "${ARGS[@]}"
fi
exec "$QEMU" "${ARGS[@]}"
