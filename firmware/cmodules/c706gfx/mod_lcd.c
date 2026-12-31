/*
 * lcd: the C706's AXS15231-family 320x480 panel on the ESP32-S3 LCD_CAM i80
 * bus (8-bit), plus the LEDC backlight. MicroPython binding, device only.
 *
 * Ported from c606-oss main/lcd.c and main/backlight.c (GPL-3.0-or-later,
 * c606-oss authors), modified for the C706 MicroPython firmware. Facts:
 * docs/hardware/c706.md (verified on a C706 by c606-oss).
 *
 *   lcd.init()                      i80 bus + panel IO, RD high, INVOFF
 *   lcd.flush(surface, x, y, w, h)  blocking; rounds out to 4 px; returns ms (float)
 *   lcd.backlight(level)            0..1023, LEDC 10-bit 20 kHz on GPIO10
 *   lcd.display(on)                 DISPON / DISPOFF
 *
 * The panel's reset/power is on the nRF: the app sends E2 02 09 .. 02 and
 * waits 150 ms (NrfLink.reset_panel) before lcd.init(). The panel configures
 * itself; only INVOFF is sent, as the vendor does.
 *
 * PSRAM -> panel: the surface lives in PSRAM and a dirty rectangle is not
 * contiguous in memory (stride 640 bytes), so DMA straight from the surface
 * would need one transfer per row plus cache write-back and alignment of
 * every row. Instead each flush copies bands of whole rows (a multiple of 4
 * rows, so every window stays 4-px aligned) into one of two internal-RAM DMA
 * bounce buffers and sends each band as its own CASET/RASET/RAMWR window.
 * The copy of band n+1 overlaps the DMA of band n; the flush then waits for
 * band n's completion (bounded, DONE_TIMEOUT_MS) before sending band n+1's
 * window, so at most one transfer is in flight, a buffer is never rewritten
 * while the DMA reads it, and no esp_lcd call waits without a timeout
 * (2026-12-28: the flush runs without the GIL, see c7gil.h). Same scheme as
 * c606-oss's LVGL port (two 30 KB internal buffers, one window per band);
 * here BOUNCE_LINES = 24 at full width (2 x 15 KB internal RAM).
 *
 * Build: ESP-IDF only (ESP_PLATFORM); compiles to nothing elsewhere, so a
 * unix-port build that globs mod_*.c is unaffected. Needs the esp_lcd
 * component and mod_gfx.h (c7_gfx_get_surface) from the gfx binding.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "py/runtime.h"
#include "py/mphal.h"

#if defined(ESP_PLATFORM)

#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "driver/gpio.h"
#include "driver/ledc.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "esp_err.h"
#include "esp_attr.h"
#include "esp_lcd_panel_io.h"
#if __has_include("esp_lcd_io_i80.h")
#include "esp_lcd_io_i80.h"
#endif

#include "mod_gfx.h"
#include "c7gil.h"
#include "soc/lcd_cam_struct.h"

#define LCD_W            320
#define LCD_H            480
#define LCD_ALIGN        4
#define PIN_DC           40
#define PIN_WR           3
#define PIN_CS           2
#define PIN_RD           39
#define LCD_PCLK_HZ      (20 * 1000 * 1000)
#define BOUNCE_LINES     24                        /* multiple of LCD_ALIGN */
#define BOUNCE_BYTES     (LCD_W * BOUNCE_LINES * 2)
#define DONE_TIMEOUT_MS  200

#define BL_GPIO          10
#define BL_MODE          LEDC_LOW_SPEED_MODE
/* not timer 0 / channel 0 (the vendor's): stays clear of machine.PWM's
 * allocations, which start at the low numbers */
#define BL_TIMER         LEDC_TIMER_3
#define BL_CHANNEL       LEDC_CHANNEL_7
#define BL_FREQ_HZ       20000
#define BL_BITS          LEDC_TIMER_10_BIT

static const int k_data_pins[8] = {4, 38, 5, 48, 6, 47, 7, 11};

static esp_lcd_i80_bus_handle_t s_bus;
static esp_lcd_panel_io_handle_t s_io;
static uint16_t *s_bounce[2];
static SemaphoreHandle_t s_done;
static bool s_bl_ready;
static bool s_dead;               /* a transfer timed out: esp_lcd's queue is stuck */

static void check(esp_err_t err, const char *what) {
    if (err != ESP_OK) {
        mp_raise_msg_varg(&mp_type_OSError, MP_ERROR_TEXT("lcd %s: %s"), what, esp_err_to_name(err));
    }
}

static bool IRAM_ATTR on_color_done(esp_lcd_panel_io_handle_t io, esp_lcd_panel_io_event_data_t *ev, void *ctx) {
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(s_done, &woken);
    return woken == pdTRUE;
}

static void tx_param(uint8_t cmd, const uint8_t *p, size_t n) {
    check(esp_lcd_panel_io_tx_param(s_io, cmd, p, n), "param");
}

static mp_obj_t lcd_init(void) {
    if (s_io) {
        return mp_const_none;
    }
    gpio_config_t rd = {
        .pin_bit_mask = 1ULL << PIN_RD,
        .mode = GPIO_MODE_OUTPUT,
    };
    gpio_set_level(PIN_RD, 1);
    check(gpio_config(&rd), "rd");
    gpio_set_level(PIN_RD, 1);

    if (!s_done) {
        s_done = xSemaphoreCreateCounting(64, 0);
    }
    for (int i = 0; i < 2; i++) {
        if (!s_bounce[i]) {
            s_bounce[i] = heap_caps_aligned_alloc(64, BOUNCE_BYTES, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
        }
    }
    if (!s_done || !s_bounce[0] || !s_bounce[1]) {
        mp_raise_msg(&mp_type_MemoryError, MP_ERROR_TEXT("lcd: no internal DMA memory"));
    }

    esp_lcd_i80_bus_config_t bus = {
        .dc_gpio_num = PIN_DC,
        .wr_gpio_num = PIN_WR,
        .clk_src = LCD_CLK_SRC_DEFAULT,
        .bus_width = 8,
        .max_transfer_bytes = BOUNCE_BYTES,
    };
    for (int i = 0; i < 8; i++) {
        bus.data_gpio_nums[i] = k_data_pins[i];
    }
    check(esp_lcd_new_i80_bus(&bus, &s_bus), "bus");
    /* esp_lcd sends commands by busy-waiting on LCD_CAM's done flag, with no
     * timeout (QEMU: CPU1 spun there for good). The bus set-up above enables
     * the LCD clock, so a peripheral that answers reads it back non-zero;
     * if it reads 0 the peripheral is missing or unclocked: fail now instead
     * of hanging in the first tx_param. */
    if (LCD_CAM.lcd_clock.val == 0) {
        esp_lcd_del_i80_bus(s_bus);
        s_bus = NULL;
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("lcd: LCD_CAM does not respond"));
    }

    esp_lcd_panel_io_i80_config_t io = {
        .cs_gpio_num = PIN_CS,
        .pclk_hz = LCD_PCLK_HZ,
        .trans_queue_depth = 4,
        .on_color_trans_done = on_color_done,
        .user_ctx = NULL,
        .lcd_cmd_bits = 8,
        .lcd_param_bits = 8,
        .dc_levels = {
            .dc_idle_level = 0,
            .dc_cmd_level = 0,
            .dc_dummy_level = 0,
            .dc_data_level = 1,
        },
        /* RGB565 is little-endian in memory; the 8-bit bus must send the high byte first */
        .flags = {
            .swap_color_bytes = 1,
        },
    };
    esp_err_t err = esp_lcd_new_panel_io_i80(s_bus, &io, &s_io);
    if (err != ESP_OK) {
        esp_lcd_del_i80_bus(s_bus);
        s_bus = NULL;
        s_io = NULL;
        check(err, "panel io");
    }
    tx_param(0x20, NULL, 0);   /* INVOFF, as the vendor after its reset */
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(lcd_init_obj, lcd_init);

/* CASET / RASET for [x0, x1) x [y0, y1) (the panel takes inclusive ends).
 * Returns the error instead of raising: the flush loop runs without the GIL. */
static esp_err_t window_nr(int x0, int y0, int x1, int y1) {
    const uint8_t caset[4] = {x0 >> 8, x0 & 0xFF, (x1 - 1) >> 8, (x1 - 1) & 0xFF};
    const uint8_t raset[4] = {y0 >> 8, y0 & 0xFF, (y1 - 1) >> 8, (y1 - 1) & 0xFF};
    esp_err_t err = esp_lcd_panel_io_tx_param(s_io, 0x2A, caset, 4);
    if (err == ESP_OK) {
        err = esp_lcd_panel_io_tx_param(s_io, 0x2B, raset, 4);
    }
    return err;
}

static mp_obj_t lcd_flush(size_t n_args, const mp_obj_t *args) {
    if (!s_io) {
        mp_raise_msg(&mp_type_RuntimeError, MP_ERROR_TEXT("lcd.init() first"));
    }
    if (s_dead) {
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("lcd: bus stopped after a transfer timeout"));
    }
    c7_surface_t *s = c7_gfx_get_surface(args[0]);
    int x = mp_obj_get_int(args[1]);
    int y = mp_obj_get_int(args[2]);
    int w = mp_obj_get_int(args[3]);
    int h = mp_obj_get_int(args[4]);
    int sw = s->w < LCD_W ? s->w : LCD_W;
    int sh = s->h < LCD_H ? s->h : LCD_H;

    int x0 = x < 0 ? 0 : x, y0 = y < 0 ? 0 : y;
    int x1 = x + w > sw ? sw : x + w, y1 = y + h > sh ? sh : y + h;
    if (x1 <= x0 || y1 <= y0) {
        return mp_obj_new_float(0);
    }
    x0 &= ~(LCD_ALIGN - 1);
    y0 &= ~(LCD_ALIGN - 1);
    x1 = (x1 + LCD_ALIGN - 1) & ~(LCD_ALIGN - 1);
    y1 = (y1 + LCD_ALIGN - 1) & ~(LCD_ALIGN - 1);
    if (x1 > sw) x1 = sw;
    if (y1 > sh) y1 = sh;

    int cw = x1 - x0;
    int band = (BOUNCE_BYTES / (cw * 2)) & ~(LCD_ALIGN - 1);
    if (band < LCD_ALIGN) band = LCD_ALIGN;
    if (band * cw * 2 > BOUNCE_BYTES) band = BOUNCE_BYTES / (cw * 2);

    /* Everything below touches no Python object: it runs without the GIL
     * (c7gil.h), so BLE events are handled during the 1-17 ms of a flush.
     * At most one colour transfer is in flight: band k is copied into one
     * bounce buffer while band k-1 is sent from the other, then this waits
     * (bounded) for band k-1 before issuing band k. esp_lcd's tx_param would
     * otherwise wait for in-flight transfers with portMAX_DELAY. */
    esp_err_t err = ESP_OK;
    int timeout = 0;
    int pending = 0;
    int64_t t0;
    C7_GIL_EXIT();
    while (xSemaphoreTake(s_done, 0) == pdTRUE) {
        /* drop completions left over from an earlier flush */
    }
    t0 = esp_timer_get_time();
    for (int row = y0, k = 0; row < y1; row += band, k++) {
        int n = y1 - row < band ? y1 - row : band;
        uint16_t *dst = s_bounce[k & 1];
        const uint16_t *src = s->px + (size_t)row * s->w + x0;
        for (int r = 0; r < n; r++) {
            memcpy(dst + (size_t)r * cw, src + (size_t)r * s->w, (size_t)cw * 2);
        }
        if (pending) {
            if (xSemaphoreTake(s_done, pdMS_TO_TICKS(DONE_TIMEOUT_MS)) != pdTRUE) {
                timeout = 1;
                break;
            }
            pending = 0;
        }
        err = window_nr(x0, row, x1, row + n);
        if (err == ESP_OK) {
            err = esp_lcd_panel_io_tx_color(s_io, 0x2C, dst, (size_t)cw * n * 2);
        }
        if (err != ESP_OK) {
            break;
        }
        pending = 1;
    }
    if (pending && !timeout) {
        if (xSemaphoreTake(s_done, pdMS_TO_TICKS(DONE_TIMEOUT_MS)) != pdTRUE) {
            timeout = 1;
        }
    }
    int64_t t1 = esp_timer_get_time();
    C7_GIL_ENTER();
    if (timeout) {
        /* a transfer that never completes leaves esp_lcd's queue busy, and
         * the next tx_param would wait for it forever: refuse further use */
        s_dead = true;
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("lcd: transfer timeout"));
    }
    check(err, "flush");
    return mp_obj_new_float((t1 - t0) / 1000.0f);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(lcd_flush_obj, 5, 5, lcd_flush);

static void bl_init(void) {
    ledc_timer_config_t t = {
        .speed_mode = BL_MODE,
        .duty_resolution = BL_BITS,
        .timer_num = BL_TIMER,
        .freq_hz = BL_FREQ_HZ,
        .clk_cfg = LEDC_AUTO_CLK,
    };
    check(ledc_timer_config(&t), "ledc timer");
    ledc_channel_config_t c = {
        .gpio_num = BL_GPIO,
        .speed_mode = BL_MODE,
        .channel = BL_CHANNEL,
        .intr_type = LEDC_INTR_DISABLE,
        .timer_sel = BL_TIMER,
        .duty = 0,
        .hpoint = 0,
    };
    check(ledc_channel_config(&c), "ledc channel");
    s_bl_ready = true;
}

static mp_obj_t lcd_backlight(mp_obj_t level_in) {
    mp_int_t level = mp_obj_get_int(level_in);
    if (level < 0) level = 0;
    if (level > 1023) level = 1023;
    if (!s_bl_ready) {
        bl_init();
    }
    check(ledc_set_duty(BL_MODE, BL_CHANNEL, (uint32_t)level), "duty");
    check(ledc_update_duty(BL_MODE, BL_CHANNEL), "duty");
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(lcd_backlight_obj, lcd_backlight);

static mp_obj_t lcd_display(mp_obj_t on) {
    if (!s_io) {
        mp_raise_msg(&mp_type_RuntimeError, MP_ERROR_TEXT("lcd.init() first"));
    }
    if (s_dead) {
        /* as lcd.flush(): tx_param would wait for the stuck queue for ever, and
         * the power-off sequence calls this before it unmounts storage
         * (external review 261230 finding 11b; power.shutdown() takes OSError) */
        mp_raise_msg(&mp_type_OSError, MP_ERROR_TEXT("lcd: bus stopped after a transfer timeout"));
    }
    tx_param(mp_obj_is_true(on) ? 0x29 : 0x28, NULL, 0);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(lcd_display_obj, lcd_display);

static const mp_rom_map_elem_t lcd_module_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_lcd) },
    { MP_ROM_QSTR(MP_QSTR_init), MP_ROM_PTR(&lcd_init_obj) },
    { MP_ROM_QSTR(MP_QSTR_flush), MP_ROM_PTR(&lcd_flush_obj) },
    { MP_ROM_QSTR(MP_QSTR_backlight), MP_ROM_PTR(&lcd_backlight_obj) },
    { MP_ROM_QSTR(MP_QSTR_display), MP_ROM_PTR(&lcd_display_obj) },
    { MP_ROM_QSTR(MP_QSTR_WIDTH), MP_ROM_INT(LCD_W) },
    { MP_ROM_QSTR(MP_QSTR_HEIGHT), MP_ROM_INT(LCD_H) },
};
static MP_DEFINE_CONST_DICT(lcd_module_globals, lcd_module_globals_table);

const mp_obj_module_t lcd_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&lcd_module_globals,
};

MP_REGISTER_MODULE(MP_QSTR_lcd, lcd_user_cmodule);

#endif /* ESP_PLATFORM */
