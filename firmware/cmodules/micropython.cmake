# SPDX-License-Identifier: GPL-3.0-or-later
# All user C modules of the C706 firmware. firmware/Makefile passes this file as
# USER_C_MODULES. Add a module by including its micropython.cmake here.
#
# C706GFX=OFF leaves the whole c706gfx module out (temporary option for checking
# the rest of the build when its C files do not compile; see docs/design/build.md).

if(NOT DEFINED C706GFX OR C706GFX)
    include(${CMAKE_CURRENT_LIST_DIR}/c706gfx/micropython.cmake)
endif()

# c706sys: esp_pm / reset reason / USB host detection (device only).
# C706SYS=OFF leaves it out; the Python side then runs without DFS.
if(NOT DEFINED C706SYS OR C706SYS)
    include(${CMAKE_CURRENT_LIST_DIR}/c706sys/micropython.cmake)
endif()
