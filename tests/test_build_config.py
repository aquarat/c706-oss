# SPDX-License-Identifier: GPL-3.0-or-later
"""Static checks of the build configuration: pins agree everywhere, the board
keeps the settings the C706 needs, and (if a build exists) the generated
sdkconfig really has them."""

import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FW = os.path.join(ROOT, "firmware")
BOARD = os.path.join(FW, "boards", "MAGENE_C706")
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
CI_FILES = ["ci.yml"]
RUNNER = "runs-on: ubuntu-24.04"


def read(*parts):
    with open(os.path.join(*parts)) as f:
        return f.read()


def dockerfile_image():
    m = re.search(r"^FROM (\S+)", read(FW, "Dockerfile"), re.M)
    return m.group(1)


def makefile_var(name):
    m = re.search(r"^%s :?= (\S+)" % name, read(FW, "Makefile"), re.M)
    return m.group(1)


def test_image_is_pinned_by_digest():
    img = dockerfile_image()
    assert re.fullmatch(r"docker\.io/espressif/idf:v\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", img), img
    assert img.split(":")[1].split("@")[0] == makefile_var("IDF_REQUIRED")


@pytest.mark.parametrize("wf", CI_FILES)
def test_ci_uses_the_dockerfile_image(wf):
    text = read(WORKFLOWS, wf)
    assert "image: %s" % dockerfile_image() in text
    assert RUNNER in text




def test_micropython_pin():
    assert makefile_var("MPY_TAG") == "v1.29.0"
    assert re.fullmatch(r"[0-9a-f]{40}", makefile_var("MPY_COMMIT"))


def test_build_doc_names_the_pins():
    doc = read(ROOT, "docs", "design", "build.md")
    assert makefile_var("MPY_COMMIT") in doc
    assert dockerfile_image().split("@")[1] in doc


def test_sdkconfig_board_has_c706_settings():
    text = read(BOARD, "sdkconfig.board")
    for line in ("CONFIG_ESPTOOLPY_FLASHMODE_DIO=y", "CONFIG_ESPTOOLPY_FLASHFREQ_80M=y",
                 "CONFIG_ESPTOOLPY_FLASHSIZE_32MB=y", "CONFIG_SPIRAM_MODE_OCT=y",
                 "CONFIG_SPIRAM_SPEED_80M=y", "CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y",
                 "CONFIG_ESP32S3_DATA_CACHE_LINE_64B=y", "CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=n",
                 'CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions-c706.csv"',
                 # the Wi-Fi hotspot (decision 261229-083225-47)
                 "CONFIG_ESP_COEX_SW_COEXIST_ENABLE=y", "CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP=y",
                 "CONFIG_LWIP_MAX_SOCKETS=16"):
        assert re.search("^" + re.escape(line) + "$", text, re.M), line
    assert "FLASHMODE_QIO=y" not in text


def test_board_cmake_enables_octal_psram_and_no_qio():
    text = read(BOARD, "mpconfigboard.cmake")
    quad = text.index("boards/sdkconfig.spiram_quad")
    octal = text.index("boards/sdkconfig.spiram_oct")
    board = text.index("${MICROPY_BOARD_DIR}/sdkconfig.board")
    assert quad < octal < board
    assert "flash_qio" not in text


def test_board_h_keeps_repl_off_tinyusb():
    text = read(BOARD, "mpconfigboard.h")
    for name in ("MICROPY_HW_ENABLE_USBDEV", "MICROPY_HW_USB_CDC", "MICROPY_HW_ENABLE_UART_REPL"):
        assert re.search(r"#define %s\s+\(0\)" % name, text), name
    assert "C706" in text


def test_manifest_freezes_app_and_aioble():
    text = read(BOARD, "manifest.py")
    # paths relative to the manifest, so MAGENE_C706_QEMU can include it
    assert 'package("c706", base_path="../../../src")' in text
    assert 'freeze("modules", ("_boot.py", "main.py", "c706_boot.py"))' in text
    assert 'require("aioble")' in text
    assert "boards/manifest.py\")" not in text.replace("# ", "")  # port manifest not included
    for f in ("_boot.py", "main.py", "c706_boot.py"):
        assert os.path.exists(os.path.join(BOARD, "modules", f))


def test_patches_apply_cleanly_or_are_applied():
    mpy = os.path.join(FW, "micropython")
    if not os.path.isdir(os.path.join(mpy, ".git")):
        pytest.skip("no MicroPython checkout (make -C firmware fetch)")
    text = read(mpy, "ports", "esp32", "mphalport.c")
    assert "stdin_ringbuf_array[8192]" in text or "stdin_ringbuf_array[260]" in text


def test_generated_sdkconfig_if_built():
    path = os.path.join(ROOT, "build", "firmware", "sdkconfig")
    if not os.path.exists(path):
        pytest.skip("no firmware build")
    text = read(path)
    for line in ("CONFIG_ESPTOOLPY_FLASHMODE_DIO=y", "CONFIG_ESPTOOLPY_FLASHSIZE_32MB=y",
                 "CONFIG_ESPTOOLPY_FLASHFREQ_80M=y", "CONFIG_SPIRAM_MODE_OCT=y",
                 "CONFIG_ESP32S3_DATA_CACHE_LINE_64B=y", "CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y",
                 'CONFIG_BT_NIMBLE_SVC_GAP_DEVICE_NAME="C706"', "CONFIG_BT_NIMBLE_ENABLED=y",
                 "CONFIG_ESP_WIFI_ENABLED=y", "CONFIG_ESP_WIFI_SOFTAP_SUPPORT=y",
                 "CONFIG_ESP_COEX_SW_COEXIST_ENABLE=y", "CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP=y",
                 "CONFIG_LWIP_MAX_SOCKETS=16", "CONFIG_LWIP_DHCPS_ADD_DNS=y"):
        assert line in text, line
    assert "CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y" not in text


def test_linked_cmodule_copies_get_esp_platform():
    """The user C modules are compiled twice (main component and the elf
    target) and the link uses the elf copies, which get no -DESP_PLATFORM
    from the IDF: without our own definition mod_gfx.c and mod_c7rt.c were
    linked as their host variants (found in QEMU 2026-12-28)."""
    for mod in ("c706gfx", "c706sys"):
        text = read(FW, "cmodules", mod, "micropython.cmake")
        m = re.search(r"if\(IDF_TARGET\)(.*?)endif\(\)", text, re.S)
        assert m and re.search(r"target_compile_definitions\(usermod_%s INTERFACE ESP_PLATFORM\)" % mod,
                               m.group(1)), mod


def test_linked_cmodules_are_the_esp_variants_if_built():
    path = os.path.join(ROOT, "build", "firmware", "compile_commands.json")
    if not os.path.exists(path):
        pytest.skip("no firmware build")
    import json
    with open(path) as f:
        cmds = json.load(f)
    elf = [c for c in cmds if "micropython.elf.dir" in c.get("output", "")
           and os.path.basename(c["file"]) in ("mod_gfx.c", "mod_c7rt.c", "mod_c706sys.c")]
    if not elf:
        pytest.skip("build predates the elf-target copies")
    for c in elf:
        assert "-DESP_PLATFORM" in c["command"], c["file"]
