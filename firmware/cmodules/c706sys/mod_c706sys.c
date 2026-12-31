/*
 * c706sys: small ESP-IDF system calls the Python side has no other way to make.
 * MicroPython binding, device only (ESP32-S3); not part of the unix port.
 *
 *   c706sys.pm_configure(max_mhz=240, min_mhz=80, light_sleep=False)
 *        esp_pm_configure(): dynamic frequency scaling. The CPU runs at
 *        max_mhz while any task (or ISR) runs and drops to min_mhz when both
 *        cores are idle (the IDF's per-core "rtos" CPU_FREQ_MAX lock is
 *        released in the idle hook and taken again on the next interrupt).
 *        machine.freq(f) can only set max = min. Raises OSError on failure.
 *        docs/design/power.md, decision 261228-105529-27-cpu-dfs-80-240.
 *   c706sys.pm_get() -> (max_mhz, min_mhz, light_sleep)
 *   c706sys.reset_reason() -> int    esp_reset_reason() (esp_reset_reason_t)
 *   c706sys.RESET_NAMES              tuple of names, index = reset_reason()
 *   c706sys.usb_host() -> bool       a USB host is sending start-of-frame
 *        packets to the USB-Serial-JTAG port (usb_serial_jtag_is_connected();
 *        the IDF's connection monitor runs on the tick hook because the
 *        console is on USB-Serial-JTAG). A charger without data lines reads
 *        False. Untested on a C706.
 *   c706sys.heap_info() -> (free, min_free, largest)   internal RAM (IDF heap,
 *        MALLOC_CAP_INTERNAL): free now, lowest free since boot, largest block
 *   c706sys.app_elf_sha() -> str     SHA-256 of this image's ELF (64 hex digits;
 *        the panic handler prints the first 9); names the ELF for addr2line
 *
 * Panic capture (decision 261228-213515-44-panic-capture-in-rtc-memory,
 * docs/design/diag.md "Native crashes"):
 *   c706sys.crash_read() -> bytes | None   the record a panic left in RTC
 *        memory (CRASH_SIZE bytes, layout below), None when there is none
 *   c706sys.crash_clear()                  forget it (after it is on the eMMC)
 *   c706sys.crash_test(kind, 0xC706)       TEST HOOK, REPL only: crash now.
 *        kind: "abort", "assert", "load", "store", "divzero", "intwdt",
 *        "stack". Never called by the firmware; the second argument guards
 *        against a slip of the keyboard.
 *
 * MicroPython already wraps esp_panic_handler (ports/esp32/panichandler.c),
 * and a symbol can be wrapped once, so the capture hooks two other places
 * (micropython.cmake adds the -Wl,--wrap options):
 *   1. panicHandler / xt_unhandled_exception, the IDF's panic entry points
 *      (called from the exception vectors and from the task watchdog). Runs
 *      first, possibly with the flash cache off, so only IRAM code and
 *      DRAM / RTC data: register values from the exception frame.
 *   2. esp_panic_handler_feed_wdts, which MicroPython's wrapper calls first
 *      thing, after the IDF re-enabled the cache: the backtrace, the task
 *      names, the abort / assert / stack-overflow message and the ELF SHA.
 * The record lives in RTC slow memory (RTC_NOINIT_ATTR): it survives panic,
 * watchdog and software resets and is lost at power-on (magic and CRC-32 tell
 * garbage from a record). Nothing is written to flash at panic time.
 *
 * Why 80 MHz and not 40 as the floor: on the ESP32-S3 the APB clock is
 * 80 MHz for every PLL-derived CPU frequency (80/160/240) and drops to the
 * XTAL frequency below that. With min_mhz = 80 the APB never changes, so
 * APB-clocked peripherals (LEDC backlight PWM on LEDC_AUTO_CLK, I2C, SDMMC)
 * keep their timing. machine.UART uses the XTAL clock on the S3 anyway
 * (machine_uart.c, UART_SCLK_XTAL) and the i80 LCD bus uses PLL_F160M.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "py/runtime.h"
#include "py/objtuple.h"

#if defined(ESP_PLATFORM)

#include <assert.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>

#include "esp_err.h"
#include "esp_pm.h"
#include "esp_system.h"
#include "driver/usb_serial_jtag.h"
#include "driver/uart.h"
#include "nvs_flash.h"
#include "esp_flash.h"

#include "esp_attr.h"
#include "esp_cpu.h"
#include "esp_cpu_utils.h"
#include "esp_debug_helpers.h"
#include "esp_memory_utils.h"
#include "esp_timer.h"
#include "esp_app_desc.h"
#include "esp_heap_caps.h"
#include "esp_private/panic_internal.h"
#include "esp_private/panic_reason.h"
#include "xtensa_context.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static void check(esp_err_t err, const char *what) {
    if (err != ESP_OK) {
        mp_raise_msg_varg(&mp_type_OSError, MP_ERROR_TEXT("c706sys %s: %s"), what, esp_err_to_name(err));
    }
}

static mp_obj_t c706sys_pm_configure(size_t n_args, const mp_obj_t *pos_args, mp_map_t *kw_args) {
    enum { ARG_max_mhz, ARG_min_mhz, ARG_light_sleep };
    static const mp_arg_t allowed[] = {
        { MP_QSTR_max_mhz, MP_ARG_INT, {.u_int = 240} },
        { MP_QSTR_min_mhz, MP_ARG_INT, {.u_int = 80} },
        { MP_QSTR_light_sleep, MP_ARG_KW_ONLY | MP_ARG_BOOL, {.u_bool = false} },
    };
    mp_arg_val_t args[MP_ARRAY_SIZE(allowed)];
    mp_arg_parse_all(n_args, pos_args, kw_args, MP_ARRAY_SIZE(allowed), allowed, args);
    int max_mhz = args[ARG_max_mhz].u_int;
    int min_mhz = args[ARG_min_mhz].u_int;
    /* the S3's PLL-derived frequencies; below 80 the APB clock would change */
    if ((max_mhz != 80 && max_mhz != 160 && max_mhz != 240)
        || (min_mhz != 80 && min_mhz != 160 && min_mhz != 240) || min_mhz > max_mhz) {
        mp_raise_ValueError(MP_ERROR_TEXT("max/min must be 80, 160 or 240 MHz, min <= max"));
    }
    esp_pm_config_t pm = {
        .max_freq_mhz = max_mhz,
        .min_freq_mhz = min_mhz,
        .light_sleep_enable = args[ARG_light_sleep].u_bool,
    };
    check(esp_pm_configure(&pm), "pm_configure");
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_KW(c706sys_pm_configure_obj, 0, c706sys_pm_configure);

static mp_obj_t c706sys_pm_get(void) {
    esp_pm_config_t pm = {0};
    check(esp_pm_get_configuration(&pm), "pm_get");
    mp_obj_t t[3] = {
        MP_OBJ_NEW_SMALL_INT(pm.max_freq_mhz),
        MP_OBJ_NEW_SMALL_INT(pm.min_freq_mhz),
        mp_obj_new_bool(pm.light_sleep_enable),
    };
    return mp_obj_new_tuple(3, t);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_pm_get_obj, c706sys_pm_get);

static mp_obj_t c706sys_reset_reason(void) {
    return MP_OBJ_NEW_SMALL_INT((int)esp_reset_reason());
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_reset_reason_obj, c706sys_reset_reason);

static mp_obj_t c706sys_usb_host(void) {
    return mp_obj_new_bool(usb_serial_jtag_is_connected());
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_usb_host_obj, c706sys_usb_host);

// uart_rx_threshold(uart_num, n): the RX FIFO "full" interrupt threshold of a
// UART machine.UART already installed. MicroPython sets it to 1 when
// timeout_char is 0 (one interrupt per byte) and leaves the IDF default of 120
// (8 bytes of headroom in the 128-byte FIFO, 0.7 ms at 115200) otherwise;
// hal/device.py asks for 64 (review 261228-efficiency-review-2 E3).
static mp_obj_t c706sys_uart_rx_threshold(mp_obj_t uart_in, mp_obj_t n_in) {
    mp_int_t u = mp_obj_get_int(uart_in);
    mp_int_t n = mp_obj_get_int(n_in);
    if (u < 0 || u >= UART_NUM_MAX || n < 1 || n > 120) {
        mp_raise_ValueError(MP_ERROR_TEXT("uart or threshold out of range"));
    }
    esp_err_t e = uart_set_rx_full_threshold((uart_port_t)u, (int)n);
    return mp_obj_new_bool(e == ESP_OK);
}
static MP_DEFINE_CONST_FUN_OBJ_2(c706sys_uart_rx_threshold_obj, c706sys_uart_rx_threshold);

// ---- start-up hook (mpconfigboard.h MICROPY_BOARD_STARTUP) ----
// The vendor's nvs partition is never erased: boardctrl_startup() would erase
// it on ESP_ERR_NVS_NO_FREE_PAGES / ESP_ERR_NVS_NEW_VERSION_FOUND.
static esp_err_t c706_nvs_status = ESP_OK;

void boardctrl_startup(void);

void c706_board_startup(void) {
    esp_err_t r = nvs_flash_init();
    c706_nvs_status = r;
    if (r == ESP_ERR_NVS_NO_FREE_PAGES || r == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        // what boardctrl_startup() does besides NVS: the physical flash size.
        // Its "vfs" partition is not needed (no flash filesystem on the C706).
        esp_flash_get_physical_size(NULL, &esp_flash_default_chip->size);
        return;
    }
    boardctrl_startup();    // nvs_flash_init() again returns ESP_OK: no erase
}

// ---- soft-reset hooks (mpconfigboard.h MICROPY_BOARD_END_SOFT_RESET and
// MICROPY_BOARD_SOFT_RESET_THREADS_ENDED; patches 0003 and 0004) ----
// c706gfx/mod_c7map.c; weak so a build without c7map still links.
void c7map_worker_quiesce(void) __attribute__((weak));
void c7map_worker_threads_ended(void) __attribute__((weak));

// first thing of the soft reset: the map job on the core-0 worker
void c706_board_end_soft_reset(void) {
    if (c7map_worker_quiesce) {
        c7map_worker_quiesce();
    }
}

// after mp_thread_deinit(): a route search slice whose thread was deleted
void c706_board_soft_reset_threads_ended(void) {
    if (c7map_worker_threads_ended) {
        c7map_worker_threads_ended();
    }
}

static mp_obj_t c706sys_nvs_status(void) {
    return MP_OBJ_NEW_SMALL_INT(c706_nvs_status);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_nvs_status_obj, c706sys_nvs_status);

static mp_obj_t c706sys_heap_info(void) {
    mp_obj_t t[3] = {
        mp_obj_new_int_from_uint(heap_caps_get_free_size(MALLOC_CAP_INTERNAL)),
        mp_obj_new_int_from_uint(heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL)),
        mp_obj_new_int_from_uint(heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL)),
    };
    return mp_obj_new_tuple(3, t);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_heap_info_obj, c706sys_heap_info);

static mp_obj_t c706sys_app_elf_sha(void) {
    /* all 32 bytes: esp_app_get_elf_sha256() stops at CONFIG_APP_RETRIEVE_LEN_ELF_SHA (9) */
    static const char hex[] = "0123456789abcdef";
    const uint8_t *sha = esp_app_get_description()->app_elf_sha256;
    char buf[64];
    for (int i = 0; i < 32; i++) {
        buf[2 * i] = hex[sha[i] >> 4];
        buf[2 * i + 1] = hex[sha[i] & 15];
    }
    return mp_obj_new_str(buf, sizeof(buf));
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_app_elf_sha_obj, c706sys_app_elf_sha);

/* ---- panic capture --------------------------------------------------------
 *
 * Record layout, little endian, CRASH_SIZE bytes; c706.diag.crashlog.parse_panic
 * decodes it (struct "<IHHIIqIIIIBBBB8s96s16s16s32II"). Bump CRASH_VERSION on
 * any change.
 *
 *   0 magic "C7PN"      4 version      6 size        8 count (panics since clear)
 *  12 flags (CF_*)     16 uptime_us (esp_timer at the panic, 0 if not reached)
 *  24 pc  28 exccause  32 excvaddr  36 sp (a1)
 *  40 core  41 bt_n  42 other_core  43 reserved
 *  44 elf_sha[8]       52 details[96] (abort / assert / stack overflow text)
 * 148 task[16] (running on the faulting core)  164 other_task[16]
 * 180 bt[32] (PCs, innermost first)            308 crc32 of bytes 0..307
 */
#define CRASH_MAGIC 0x4E503743u     /* "C7PN" */
#define CRASH_VERSION 1
#define CRASH_BT_MAX 32
#define CF_PSEUDO 0x01      /* exccause is a PANIC_RSN_* (panicHandler path) */
#define CF_ABORT 0x02       /* abort(), assert, stack overflow hook, task WDT */
#define CF_FULL 0x04        /* second stage ran: backtrace, tasks, details, sha */
#define CF_BT_CORRUPT 0x08
#define CF_BT_MORE 0x10     /* deeper than CRASH_BT_MAX */

typedef struct {
    uint32_t magic;
    uint16_t version;
    uint16_t size;
    uint32_t count;
    uint32_t flags;
    int64_t uptime_us;
    uint32_t pc;
    uint32_t exccause;
    uint32_t excvaddr;
    uint32_t sp;
    uint8_t core;
    uint8_t bt_n;
    uint8_t other_core;
    uint8_t reserved;
    uint8_t elf_sha[8];
    char details[96];
    char task[16];
    char other_task[16];
    uint32_t bt[CRASH_BT_MAX];
    uint32_t crc;
} c706_crash_t;

_Static_assert(sizeof(c706_crash_t) == 312, "crash record layout");
_Static_assert(offsetof(c706_crash_t, bt) == 180, "crash record layout");
_Static_assert(offsetof(c706_crash_t, crc) == 308, "crash record layout");

static RTC_NOINIT_ATTR c706_crash_t s_crash;
static volatile uint32_t s_entered;     /* core + 1 of the first core in the panic */
static volatile uint32_t s_full;
static void *s_frame;

/* CRC-32 (zlib / binascii.crc32), bitwise: IRAM, no table in flash */
static uint32_t IRAM_ATTR crash_crc(const volatile uint8_t *p, size_t n) {
    uint32_t c = 0xFFFFFFFFu;
    while (n--) {
        c ^= *p++;
        for (int k = 0; k < 8; k++) {
            c = (c >> 1) ^ (0xEDB88320u & (0u - (c & 1u)));
        }
    }
    return ~c;
}

static bool crash_valid(void) {
    return s_crash.magic == CRASH_MAGIC && s_crash.version == CRASH_VERSION
           && s_crash.size == sizeof(c706_crash_t)
           && s_crash.crc == crash_crc((const uint8_t *)&s_crash, offsetof(c706_crash_t, crc));
}

/* Stage 1: may run with the flash cache disabled (IRAM, DRAM and RTC only). */
static void IRAM_ATTR crash_enter(void *frame, bool pseudo) {
    XtExcFrame *f = (XtExcFrame *)frame;
    uint32_t core = esp_cpu_get_core_id();
    if (f == NULL) {
        return;
    }
    if (pseudo && ((f->exccause == PANIC_RSN_INTWDT_CPU0 && core != 0)
                   || (f->exccause == PANIC_RSN_INTWDT_CPU1 && core != 1))) {
        return;     /* the other core's half of an interrupt watchdog */
    }
    if (!esp_cpu_compare_and_set(&s_entered, 0, core + 1)) {
        return;     /* a panic inside the panic, or the second core */
    }
    s_frame = frame;
    volatile uint8_t *raw = (volatile uint8_t *)&s_crash;
    uint32_t count = (s_crash.magic == CRASH_MAGIC && s_crash.version == CRASH_VERSION
                      && s_crash.size == sizeof(c706_crash_t)
                      && s_crash.crc == crash_crc(raw, offsetof(c706_crash_t, crc)))
                     ? s_crash.count : 0;
    for (size_t i = 0; i < sizeof(c706_crash_t); i++) {
        raw[i] = 0;
    }
    s_crash.magic = CRASH_MAGIC;
    s_crash.version = CRASH_VERSION;
    s_crash.size = sizeof(c706_crash_t);
    s_crash.count = count + 1;
    s_crash.flags = (pseudo ? CF_PSEUDO : 0) | (g_panic_abort ? CF_ABORT : 0);
    s_crash.pc = f->pc;
    s_crash.exccause = f->exccause;
    s_crash.excvaddr = f->excvaddr;
    s_crash.sp = f->a1;
    s_crash.core = core;
    s_crash.other_core = 0xFF;
    s_crash.crc = crash_crc(raw, offsetof(c706_crash_t, crc));
}

static void crash_copy(char *dst, size_t n, const char *src) {
    size_t i = 0;
    if (src != NULL) {
        for (; i + 1 < n && src[i]; i++) {
            dst[i] = src[i];
        }
    }
    for (; i < n; i++) {
        dst[i] = 0;
    }
}

/* Stage 2: the cache is on again (MicroPython's esp_panic_handler wrapper). */
static void crash_complete(void) {
    if (s_entered == 0 || s_full || s_frame == NULL) {
        return;
    }
    s_full = 1;
    c706_crash_t *c = &s_crash;
    XtExcFrame *f = (XtExcFrame *)s_frame;
    c->uptime_us = esp_timer_get_time();

    esp_backtrace_frame_t fr = {
        .pc = (uint32_t)f->pc, .sp = (uint32_t)f->a1, .next_pc = (uint32_t)f->a0, .exc_frame = f,
    };
    int n = 0;
    c->bt[n++] = esp_cpu_process_stack_pc(fr.pc);
    bool corrupt = !esp_stack_ptr_is_sane(fr.sp);
    while (n < CRASH_BT_MAX && fr.next_pc != 0 && !corrupt) {
        if (!esp_backtrace_get_next_frame(&fr)) {
            corrupt = true;
        }
        c->bt[n++] = esp_cpu_process_stack_pc(fr.pc);
    }
    c->bt_n = n;
    if (corrupt) {
        c->flags |= CF_BT_CORRUPT;
    } else if (fr.next_pc != 0) {
        c->flags |= CF_BT_MORE;
    }

    TaskHandle_t t = xTaskGetCurrentTaskHandleForCore(c->core);
    crash_copy(c->task, sizeof(c->task), t ? pcTaskGetName(t) : NULL);
    #if SOC_CPU_CORES_NUM > 1
    c->other_core = c->core ? 0 : 1;
    t = xTaskGetCurrentTaskHandleForCore(c->other_core);
    crash_copy(c->other_task, sizeof(c->other_task), t ? pcTaskGetName(t) : NULL);
    #endif
    if (g_panic_abort) {
        c->flags |= CF_ABORT;
        crash_copy(c->details, sizeof(c->details), g_panic_abort_details);
    }
    memcpy(c->elf_sha, esp_app_get_description()->app_elf_sha256, sizeof(c->elf_sha));
    c->flags |= CF_FULL;
    c->crc = crash_crc((const uint8_t *)c, offsetof(c706_crash_t, crc));
}

/* the wrapped symbols (micropython.cmake: -Wl,--wrap=...) */
void __real_panicHandler(void *frame);
void __real_xt_unhandled_exception(void *frame);
void __real_esp_panic_handler_feed_wdts(void);

void IRAM_ATTR __wrap_panicHandler(void *frame) {
    crash_enter(frame, true);
    __real_panicHandler(frame);
}

void IRAM_ATTR __wrap_xt_unhandled_exception(void *frame) {
    crash_enter(frame, false);
    __real_xt_unhandled_exception(frame);
}

#ifdef CONFIG_ESP_PANIC_HANDLER_IRAM
#error "crash_complete() calls flash code; mark it IRAM_ATTR before enabling ESP_PANIC_HANDLER_IRAM"
#endif

void __wrap_esp_panic_handler_feed_wdts(void) {
    __real_esp_panic_handler_feed_wdts();
    crash_complete();
}

static mp_obj_t c706sys_crash_read(void) {
    if (s_crash.magic != CRASH_MAGIC) {
        return mp_const_none;
    }
    /* raw bytes; the Python side checks version, size and CRC (and says so) */
    return mp_obj_new_bytes((const byte *)&s_crash, sizeof(s_crash));
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_crash_read_obj, c706sys_crash_read);

static mp_obj_t c706sys_crash_clear(void) {
    bool had = crash_valid();
    memset(&s_crash, 0, sizeof(s_crash));
    return mp_obj_new_bool(had);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c706sys_crash_clear_obj, c706sys_crash_clear);

/* ---- crash_test: test hook ---- */

static volatile int s_sink;
static volatile uintptr_t s_bad_addr = 4;   /* unmapped: LoadProhibited / StoreProhibited */

static void __attribute__((noinline)) crash_recurse(int depth) {
    volatile char pad[160];
    pad[0] = (char)depth;
    pad[sizeof(pad) - 1] = (char)depth;
    vTaskDelay(1);      /* a context switch runs FreeRTOS's stack canary check */
    if (depth < 1000) {
        crash_recurse(depth + 1);
    }
    s_sink += pad[0];
}

static void crash_stack_task(void *arg) {
    (void)arg;
    crash_recurse(0);
    vTaskDelete(NULL);
}

static mp_obj_t c706sys_crash_test(mp_obj_t kind_in, mp_obj_t key_in) {
    if (mp_obj_get_int(key_in) != 0xC706) {
        mp_raise_ValueError(MP_ERROR_TEXT("crash_test is a test hook: pass 0xC706"));
    }
    const char *kind = mp_obj_str_get_str(kind_in);
    if (!strcmp(kind, "abort")) {
        abort();
    } else if (!strcmp(kind, "assert")) {
        __assert_func(__FILE__, __LINE__, __func__, "c706sys.crash_test");
    } else if (!strcmp(kind, "load")) {
        s_sink = *(volatile int *)s_bad_addr;
    } else if (!strcmp(kind, "store")) {
        *(volatile int *)s_bad_addr = 1;
    } else if (!strcmp(kind, "divzero")) {
        volatile int zero = 0;
        s_sink = 7 / zero;
    } else if (!strcmp(kind, "intwdt")) {
        portDISABLE_INTERRUPTS();
        for (;;) {
            s_sink++;
        }
    } else if (!strcmp(kind, "stack")) {
        xTaskCreate(crash_stack_task, "c706crash", 2048, NULL, 5, NULL);
        vTaskDelay(pdMS_TO_TICKS(2000));
        mp_raise_msg(&mp_type_RuntimeError, MP_ERROR_TEXT("stack overflow not detected"));
    } else {
        mp_raise_ValueError(MP_ERROR_TEXT("kind: abort assert load store divzero intwdt stack"));
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_2(c706sys_crash_test_obj, c706sys_crash_test);

/* esp_reset_reason_t in ESP-IDF 5.4 (esp_system.h), same order and names as
 * c706.diag.crashlog.IDF_REASONS */
static const mp_rom_obj_tuple_t c706sys_reset_names_obj = {
    {&mp_type_tuple}, 16, {
        MP_ROM_QSTR(MP_QSTR_unknown), MP_ROM_QSTR(MP_QSTR_power_on), MP_ROM_QSTR(MP_QSTR_external),
        MP_ROM_QSTR(MP_QSTR_software), MP_ROM_QSTR(MP_QSTR_panic), MP_ROM_QSTR(MP_QSTR_int_watchdog),
        MP_ROM_QSTR(MP_QSTR_task_watchdog), MP_ROM_QSTR(MP_QSTR_watchdog), MP_ROM_QSTR(MP_QSTR_deep_sleep),
        MP_ROM_QSTR(MP_QSTR_brownout), MP_ROM_QSTR(MP_QSTR_sdio), MP_ROM_QSTR(MP_QSTR_usb),
        MP_ROM_QSTR(MP_QSTR_jtag), MP_ROM_QSTR(MP_QSTR_efuse), MP_ROM_QSTR(MP_QSTR_power_glitch),
        MP_ROM_QSTR(MP_QSTR_cpu_lockup),
    }
};

static const mp_rom_map_elem_t c706sys_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_c706sys) },
    { MP_ROM_QSTR(MP_QSTR_pm_configure), MP_ROM_PTR(&c706sys_pm_configure_obj) },
    { MP_ROM_QSTR(MP_QSTR_pm_get), MP_ROM_PTR(&c706sys_pm_get_obj) },
    { MP_ROM_QSTR(MP_QSTR_reset_reason), MP_ROM_PTR(&c706sys_reset_reason_obj) },
    { MP_ROM_QSTR(MP_QSTR_usb_host), MP_ROM_PTR(&c706sys_usb_host_obj) },
    { MP_ROM_QSTR(MP_QSTR_RESET_NAMES), MP_ROM_PTR(&c706sys_reset_names_obj) },
    { MP_ROM_QSTR(MP_QSTR_heap_info), MP_ROM_PTR(&c706sys_heap_info_obj) },
    { MP_ROM_QSTR(MP_QSTR_uart_rx_threshold), MP_ROM_PTR(&c706sys_uart_rx_threshold_obj) },
    { MP_ROM_QSTR(MP_QSTR_nvs_status), MP_ROM_PTR(&c706sys_nvs_status_obj) },
    { MP_ROM_QSTR(MP_QSTR_app_elf_sha), MP_ROM_PTR(&c706sys_app_elf_sha_obj) },
    { MP_ROM_QSTR(MP_QSTR_crash_read), MP_ROM_PTR(&c706sys_crash_read_obj) },
    { MP_ROM_QSTR(MP_QSTR_crash_clear), MP_ROM_PTR(&c706sys_crash_clear_obj) },
    { MP_ROM_QSTR(MP_QSTR_crash_test), MP_ROM_PTR(&c706sys_crash_test_obj) },
    { MP_ROM_QSTR(MP_QSTR_CRASH_SIZE), MP_ROM_INT(sizeof(c706_crash_t)) },
};
static MP_DEFINE_CONST_DICT(c706sys_globals, c706sys_globals_table);

const mp_obj_module_t c706sys_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&c706sys_globals,
};

MP_REGISTER_MODULE(MP_QSTR_c706sys, c706sys_user_cmodule);

#endif /* ESP_PLATFORM */
