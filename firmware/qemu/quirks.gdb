# SPDX-License-Identifier: GPL-3.0-or-later
# Guest-side workarounds for what Espressif's QEMU does not emulate. Run by
# firmware/qemu/run.sh against QEMU's gdbstub (QEMU starts halted, -S); the
# flash image itself is not changed. Each one prints a "qemu-gdb:" line to
# DIR/gdb.log when it fires.
#
# 1. No SAR ADC (esp-develop-9.2.2-20261109): the SENS registers (0x60008800)
#    read as 0, so the IDF's ADC self-calibration, a global constructor in
#    esp_adc (adc_hw_calibration, linked because MicroPython has machine.ADC),
#    polls "conversion done" forever before app_main. It returns at once
#    instead; the calibration values stay 0, which nothing at boot reads.
#
# 2. No Bluetooth radio: the BT controller task panics in ROM (r_rf_em_init ->
#    memcpy to 0x3fc00100, LoadStorePIFAddrError) as soon as anything calls
#    BLE().active(True). nimble_port_init() returns ESP_FAIL (-1) instead, so
#    active(True) raises OSError(EIO), as it would if the controller failed to
#    start on a device. run.sh --real-ble leaves this out (to see the panic).
#
# 3. No LCD_CAM peripheral: its registers read as 0, so the first i80 command
#    (esp_lcd_panel_io_tx_param) polls the "transfer done" bit forever, with no
#    timeout and no watchdog. esp_lcd_new_i80_bus() returns
#    ESP_ERR_NOT_SUPPORTED (0x106) instead, so lcd.init() raises OSError.
#    run.sh --real-lcd leaves this out (to see the hang).
#
# The breakpoints stay in place across resets (machine.reset(), panics).
set pagination off
set confirm off
target remote :1234
break adc_hw_calibration
commands
silent
printf "qemu-gdb: returned early from adc_hw_calibration (no SAR ADC in QEMU)\n"
return
continue
end
if $_c706_ble_fail
  break nimble_port_init
  commands
  silent
  printf "qemu-gdb: nimble_port_init returns -1 (no Bluetooth radio in QEMU)\n"
  return -1
  continue
  end
end
if $_c706_lcd_fail
  break esp_lcd_new_i80_bus
  commands
  silent
  printf "qemu-gdb: esp_lcd_new_i80_bus returns ESP_ERR_NOT_SUPPORTED (no LCD_CAM in QEMU)\n"
  return 0x106
  continue
  end
end
continue
