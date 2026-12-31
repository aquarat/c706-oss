/*
 * c7rt: small runtime helpers for the C706 firmware (robustness round,
 * decision 261228-104226-28).
 *
 *   c7rt.Buffer(n, kind=0)   n zeroed bytes OUTSIDE the GC heap, buffer
 *                            protocol (read / write), len(), deinit().
 *                            kind 0: PSRAM (internal RAM if there is none),
 *                            kind 1: internal DMA-capable RAM (staging for SD
 *                            reads). ESP32: heap_caps_malloc; other ports
 *                            (the unix port gate): malloc. The collector never
 *                            scans it, so a large cache adds nothing to a
 *                            collection. Freed by deinit() or the finaliser;
 *                            views of a deinit()ed Buffer must not be used.
 *   c7rt.heap()              (internal free, internal largest, PSRAM free,
 *                            PSRAM largest) in bytes, or None off the ESP32
 *   c7rt.crc16_xmodem(data, crc=0)   CRC-16/XMODEM (the nRF link, crash log)
 *   c7rt.crc16_fit(crc, data)        FIT CRC-16, same arguments as
 *                            c706.record.fit.crc16(crc, data)
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <stdlib.h>
#include <string.h>

#include "py/obj.h"
#include "py/runtime.h"
#include "py/mphal.h"

#include "mod_gfx.h"

#if defined(ESP_PLATFORM)
#include "esp_heap_caps.h"
#endif

/* ---- Buffer ---- */

typedef struct {
    mp_obj_base_t base;
    uint8_t *buf;
    size_t len;
    uint8_t kind;
} c7rt_buffer_obj_t;

const mp_obj_type_t c7rt_buffer_type;

static void *ext_alloc(size_t n, int kind) {
    #if defined(ESP_PLATFORM)
    void *p = NULL;
    if (kind == 1) {
        p = heap_caps_aligned_alloc(4, n, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    } else {
        p = heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (p == NULL) {
            p = heap_caps_malloc(n, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
        }
    }
    return p;
    #else
    (void)kind;
    return malloc(n);
    #endif
}

static void ext_free(void *p) {
    #if defined(ESP_PLATFORM)
    heap_caps_free(p);
    #else
    free(p);
    #endif
}

static mp_obj_t c7rt_buffer_make_new(const mp_obj_type_t *type, size_t n_args, size_t n_kw, const mp_obj_t *args) {
    mp_arg_check_num(n_args, n_kw, 1, 2, false);
    mp_int_t n = mp_obj_get_int(args[0]);
    int kind = n_args > 1 ? (int)mp_obj_get_int(args[1]) : 0;
    if (n <= 0 || kind < 0 || kind > 1) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7rt.Buffer(n > 0, kind 0 or 1)"));
    }
    uint8_t *p = ext_alloc((size_t)n, kind);
    if (p == NULL) {
        mp_raise_msg_varg(&mp_type_MemoryError, MP_ERROR_TEXT("c7rt: no %u bytes"), (unsigned)n);
    }
    memset(p, 0, (size_t)n);
    c7rt_buffer_obj_t *self = mp_obj_malloc_with_finaliser(c7rt_buffer_obj_t, type);
    self->buf = p;
    self->len = (size_t)n;
    self->kind = (uint8_t)kind;
    return MP_OBJ_FROM_PTR(self);
}

static mp_obj_t c7rt_buffer_deinit(mp_obj_t self_in) {
    c7rt_buffer_obj_t *self = MP_OBJ_TO_PTR(self_in);
    if (self->buf != NULL) {
        if (c7map_release_memory) {
            c7map_release_memory(self->buf, self->len);   /* a raster job reading it stops first */
        }
        ext_free(self->buf);
        self->buf = NULL;
        self->len = 0;
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(c7rt_buffer_deinit_obj, c7rt_buffer_deinit);

static mp_int_t c7rt_buffer_get_buffer(mp_obj_t self_in, mp_buffer_info_t *bi, mp_uint_t flags) {
    (void)flags;
    c7rt_buffer_obj_t *self = MP_OBJ_TO_PTR(self_in);
    if (self->buf == NULL) {
        return 1;
    }
    bi->buf = self->buf;
    bi->len = self->len;
    bi->typecode = 'B';
    return 0;
}

static mp_obj_t c7rt_buffer_unary_op(mp_unary_op_t op, mp_obj_t self_in) {
    c7rt_buffer_obj_t *self = MP_OBJ_TO_PTR(self_in);
    switch (op) {
        case MP_UNARY_OP_LEN:
            return MP_OBJ_NEW_SMALL_INT(self->len);
        case MP_UNARY_OP_BOOL:
            return mp_obj_new_bool(self->len != 0);
        default:
            return MP_OBJ_NULL;
    }
}

static const mp_rom_map_elem_t c7rt_buffer_locals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___del__), MP_ROM_PTR(&c7rt_buffer_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR_deinit), MP_ROM_PTR(&c7rt_buffer_deinit_obj) },
};
static MP_DEFINE_CONST_DICT(c7rt_buffer_locals_dict, c7rt_buffer_locals_table);

MP_DEFINE_CONST_OBJ_TYPE(
    c7rt_buffer_type,
    MP_QSTR_Buffer,
    MP_TYPE_FLAG_NONE,
    make_new, c7rt_buffer_make_new,
    unary_op, c7rt_buffer_unary_op,
    buffer, c7rt_buffer_get_buffer,
    locals_dict, &c7rt_buffer_locals_dict
    );

/* ---- heap ---- */

static mp_obj_t c7rt_heap(void) {
    #if defined(ESP_PLATFORM)
    mp_obj_t v[4] = {
        mp_obj_new_int_from_uint(heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)),
        mp_obj_new_int_from_uint(heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)),
        mp_obj_new_int_from_uint(heap_caps_get_free_size(MALLOC_CAP_SPIRAM)),
        mp_obj_new_int_from_uint(heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM)),
    };
    return mp_obj_new_tuple(4, v);
    #else
    return mp_const_none;
    #endif
}
static MP_DEFINE_CONST_FUN_OBJ_0(c7rt_heap_obj, c7rt_heap);

/* ---- CRCs ---- */

static mp_obj_t c7rt_crc16_xmodem(size_t n_args, const mp_obj_t *args) {
    mp_buffer_info_t bi;
    mp_get_buffer_raise(args[0], &bi, MP_BUFFER_READ);
    uint32_t crc = n_args > 1 ? (uint32_t)mp_obj_get_int(args[1]) & 0xFFFF : 0;
    const uint8_t *p = bi.buf;
    for (size_t i = 0; i < bi.len; i++) {
        crc ^= (uint32_t)p[i] << 8;
        for (int k = 0; k < 8; k++) {
            crc = (crc & 0x8000) ? ((crc << 1) ^ 0x1021) : (crc << 1);
        }
        crc &= 0xFFFF;
    }
    return MP_OBJ_NEW_SMALL_INT(crc);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7rt_crc16_xmodem_obj, 1, 2, c7rt_crc16_xmodem);

static const uint16_t k_fit_tab[16] = {
    0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
    0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400,
};

static mp_obj_t c7rt_crc16_fit(mp_obj_t crc_in, mp_obj_t data_in) {
    mp_buffer_info_t bi;
    mp_get_buffer_raise(data_in, &bi, MP_BUFFER_READ);
    uint32_t crc = (uint32_t)mp_obj_get_int(crc_in) & 0xFFFF;
    const uint8_t *p = bi.buf;
    for (size_t i = 0; i < bi.len; i++) {
        uint32_t b = p[i];
        uint32_t t = k_fit_tab[crc & 0xF];
        crc = ((crc >> 4) & 0x0FFF) ^ t ^ k_fit_tab[b & 0xF];
        t = k_fit_tab[crc & 0xF];
        crc = ((crc >> 4) & 0x0FFF) ^ t ^ k_fit_tab[(b >> 4) & 0xF];
    }
    return MP_OBJ_NEW_SMALL_INT(crc);
}
static MP_DEFINE_CONST_FUN_OBJ_2(c7rt_crc16_fit_obj, c7rt_crc16_fit);

static const mp_rom_map_elem_t c7rt_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_c7rt) },
    { MP_ROM_QSTR(MP_QSTR_Buffer), MP_ROM_PTR(&c7rt_buffer_type) },
    { MP_ROM_QSTR(MP_QSTR_heap), MP_ROM_PTR(&c7rt_heap_obj) },
    { MP_ROM_QSTR(MP_QSTR_crc16_xmodem), MP_ROM_PTR(&c7rt_crc16_xmodem_obj) },
    { MP_ROM_QSTR(MP_QSTR_crc16_fit), MP_ROM_PTR(&c7rt_crc16_fit_obj) },
};
static MP_DEFINE_CONST_DICT(c7rt_globals, c7rt_globals_table);

const mp_obj_module_t c7rt_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&c7rt_globals,
};

MP_REGISTER_MODULE(MP_QSTR_c7rt, c7rt_user_cmodule);
