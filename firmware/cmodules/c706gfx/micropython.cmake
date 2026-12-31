# SPDX-License-Identifier: GPL-3.0-or-later
# c706gfx user C module (gfx, c7map, lcd) for the ESP32 firmware.
#
# Sources are globbed: every core/*.c (portable C core, also built for the host
# by host/Makefile) and every mod_*.c (MicroPython bindings) in this directory.
# Adding a file needs no build edit; re-run cmake (firmware/Makefile does, since
# the glob uses CONFIGURE_DEPENDS).
#
# C706GFX_EXCLUDE: optional ;-separated list of file names (e.g. "mod_lcd.c" or
# "core/c7map.c") to leave out. Temporary option for checking the rest of the
# build when a file does not compile; firmware/Makefile sets it from GFX_EXCLUDE.

add_library(usermod_c706gfx INTERFACE)

set(C706GFX_DIR ${CMAKE_CURRENT_LIST_DIR})

file(GLOB C706GFX_CORE_SRC CONFIGURE_DEPENDS ${C706GFX_DIR}/core/*.c)
file(GLOB C706GFX_MOD_SRC CONFIGURE_DEPENDS ${C706GFX_DIR}/mod_*.c)
set(C706GFX_SRC ${C706GFX_CORE_SRC} ${C706GFX_MOD_SRC})

foreach(_c7_ex ${C706GFX_EXCLUDE})
    list(REMOVE_ITEM C706GFX_SRC ${C706GFX_DIR}/${_c7_ex})
    message("c706gfx: excluding ${_c7_ex}")
endforeach()

list(LENGTH C706GFX_SRC _c7_n)
message("c706gfx: ${_c7_n} source files")

# Plain INTERFACE sources, as upstream user modules do. They propagate through
# the main component's link interface to micropython.elf too, so each file is
# compiled twice (main component and elf target; the link uses the elf's
# copies). Restricting them to one target with a generator expression breaks
# py/usermod.cmake's qstr scan, which reads INTERFACE_SOURCES verbatim.
target_sources(usermod_c706gfx INTERFACE ${C706GFX_SRC})

target_include_directories(usermod_c706gfx INTERFACE
    ${C706GFX_DIR}
    ${C706GFX_DIR}/core
)

# mod_lcd.c drives the i80 panel through esp_lcd. The MicroPython main component
# does not list esp_lcd in its REQUIRES, so add its library and its public
# include directories here (the include directories also reach the qstr pass,
# which only sees the usermod include list). Same pattern as esp32_common.cmake
# uses for tinyusb.
if(IDF_TARGET)
    # The elf target's copies (the ones linked, see above) are not an IDF
    # component and do not get the IDF's -DESP_PLATFORM. Without this the
    # linked mod_gfx.c / mod_c7rt.c were their host variants (surfaces and
    # c7rt.Buffer from malloc / the GC heap, c7rt.heap() None; found in QEMU
    # 2026-12-28), and only mod_lcd.c, empty in the elf copy, came from the
    # main component's archive.
    target_compile_definitions(usermod_c706gfx INTERFACE ESP_PLATFORM)
    idf_component_get_property(_c7_lcd_lib esp_lcd COMPONENT_LIB)
    idf_component_get_property(_c7_lcd_dir esp_lcd COMPONENT_DIR)
    idf_component_get_property(_c7_lcd_incs esp_lcd INCLUDE_DIRS)
    foreach(_c7_inc ${_c7_lcd_incs})
        target_include_directories(usermod_c706gfx INTERFACE ${_c7_lcd_dir}/${_c7_inc})
    endforeach()
    # LINK_ONLY: py/usermod.cmake walks INTERFACE_LINK_LIBRARIES to gather
    # sources and includes; a generator expression is not a target, so the walk
    # stops here instead of pulling esp_lcd's whole dependency tree into the
    # usermod include list.
    target_link_libraries(usermod_c706gfx INTERFACE "$<LINK_ONLY:${_c7_lcd_lib}>")
endif()

target_link_libraries(usermod INTERFACE usermod_c706gfx)
