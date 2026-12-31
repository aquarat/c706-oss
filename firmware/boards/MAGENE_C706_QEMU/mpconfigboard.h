// SPDX-License-Identifier: GPL-3.0-or-later
// MAGENE_C706_QEMU: the C706 board settings with the REPL on UART1 (QEMU's
// second -serial). See mpconfigboard.cmake.

#include "../MAGENE_C706/mpconfigboard.h"

#undef MICROPY_HW_ENABLE_UART_REPL
#define MICROPY_HW_ENABLE_UART_REPL         (1)
#define MICROPY_HW_UART_REPL                (1)
