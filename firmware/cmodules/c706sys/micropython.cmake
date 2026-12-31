# SPDX-License-Identifier: GPL-3.0-or-later
# c706sys user C module (power management, reset reason, USB host detection)
# for the ESP32 firmware only. The unix port never sees it: its user-module
# directory is c706gfx/host/mpunix (firmware/Makefile `unix`).

add_library(usermod_c706sys INTERFACE)

target_sources(usermod_c706sys INTERFACE ${CMAKE_CURRENT_LIST_DIR}/mod_c706sys.c)
target_include_directories(usermod_c706sys INTERFACE ${CMAKE_CURRENT_LIST_DIR})

# esp_pm and esp_system are in the MicroPython main component's REQUIRES;
# driver/usb_serial_jtag.h is not, so add that component's include directories
# (also for the qstr pass, which only sees the usermod include list) and link
# it, as c706gfx does for esp_lcd.
if(IDF_TARGET)
    # the elf target's copy (the one linked) gets no -DESP_PLATFORM from the
    # IDF; see c706gfx/micropython.cmake
    target_compile_definitions(usermod_c706sys INTERFACE ESP_PLATFORM)
    idf_component_get_property(_c7s_usj_lib esp_driver_usb_serial_jtag COMPONENT_LIB)
    idf_component_get_property(_c7s_usj_dir esp_driver_usb_serial_jtag COMPONENT_DIR)
    idf_component_get_property(_c7s_usj_incs esp_driver_usb_serial_jtag INCLUDE_DIRS)
    foreach(_c7s_inc ${_c7s_usj_incs})
        target_include_directories(usermod_c706sys INTERFACE ${_c7s_usj_dir}/${_c7s_inc})
    endforeach()
    target_link_libraries(usermod_c706sys INTERFACE "$<LINK_ONLY:${_c7s_usj_lib}>")
    # Panic capture (mod_c706sys.c, decision 261228-213515-44). MicroPython
    # already wraps esp_panic_handler, so the hooks are the IDF's panic entry
    # points and the first call MicroPython's wrapper makes. The options reach
    # the micropython.elf link through usermod -> the main component's link
    # interface (as MicroPython's own --wrap options do).
    target_link_options(usermod_c706sys INTERFACE
        -Wl,--wrap=panicHandler
        -Wl,--wrap=xt_unhandled_exception
        -Wl,--wrap=esp_panic_handler_feed_wdts
    )
endif()

target_link_libraries(usermod INTERFACE usermod_c706sys)
