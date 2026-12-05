#!/usr/bin/env python3
"""
s5123_boot.py - Bring Samsung Exynos Modem 5123 (S5123) on c1s to `state online`:
  1. Prepare IPC SHMEM (zero + MEM_BOOT_MAGIC = 0x424F4F54) via s5123-udl --prep
  2. Power-cycle CP via Linux GPIO v2 ioctls and send 64496-byte BOOT over SPI16
  3. Wait for cp2ap_wake 0->1, raise ap2cp_wake=1, bind 13800000.pcie (Gen3 x2)
  4. Upload TOC, MAIN, APM, VSS, NV and send BOOT_DONE via s5123-udl
"""
import ctypes
import fcntl
import os
import shutil
import struct
import subprocess
import sys
import time

GPIO_V2_LINE_FLAG_OUTPUT = 1 << 3
GPIO_V2_GET_LINE_IOCTL = 0xC250B407
GPIO_V2_LINE_SET_VALUES_IOCTL = 0xC010B40F


class GpioV2LineAttribute(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("padding", ctypes.c_uint32), ("val", ctypes.c_uint64)]


class GpioV2LineConfigAttribute(ctypes.Structure):
    _fields_ = [("attr", GpioV2LineAttribute), ("mask", ctypes.c_uint64)]


class GpioV2LineConfig(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_uint64),
        ("num_attrs", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("attrs", GpioV2LineConfigAttribute * 10),
    ]


class GpioV2LineRequest(ctypes.Structure):
    _fields_ = [
        ("offsets", ctypes.c_uint32 * 64),
        ("consumer", ctypes.c_char * 32),
        ("config", GpioV2LineConfig),
        ("num_lines", ctypes.c_uint32),
        ("event_buffer_size", ctypes.c_uint32),
        ("padding", ctypes.c_uint32 * 5),
        ("fd", ctypes.c_int32),
    ]


class GpioV2LineValues(ctypes.Structure):
    _fields_ = [("bits", ctypes.c_uint64), ("mask", ctypes.c_uint64)]


class GpioLine:
    def __init__(self, chip_path, offset, init_val=0, consumer=b"s5123-boot"):
        self.chip_fd = os.open(chip_path, os.O_RDWR)
        req = GpioV2LineRequest()
        req.offsets[0] = offset
        req.consumer = consumer
        req.num_lines = 1
        req.config.flags = GPIO_V2_LINE_FLAG_OUTPUT
        req.config.num_attrs = 1
        req.config.attrs[0].attr.id = 2
        req.config.attrs[0].attr.val = 1 if init_val else 0
        req.config.attrs[0].mask = 1
        fcntl.ioctl(self.chip_fd, GPIO_V2_GET_LINE_IOCTL, req)
        self.fd = req.fd

    def set(self, val):
        v = GpioV2LineValues(bits=1 if val else 0, mask=1)
        fcntl.ioctl(self.fd, GPIO_V2_LINE_SET_VALUES_IOCTL, v)

    def close(self):
        os.close(self.fd)
        os.close(self.chip_fd)


def find_chip(label):
    out = subprocess.check_output(["gpiodetect"]).decode()
    for line in out.splitlines():
        if f"[{label}]" in line:
            return f"/dev/{line.split()[0]}"
    raise RuntimeError(f"GPIO chip {label} not found")


def get_cp2ap_wake():
    s = open("/sys/devices/platform/s5123-cp/status").read()
    idx = s.find("cp2ap_wake ")
    return int(s[idx + 11 : idx + 12]) if idx >= 0 else -1


def main():
    status_path = "/sys/devices/platform/s5123-cp/status"
    force = os.path.exists("/run/s5123-force-boot")
    if force:
        try:
            os.unlink("/run/s5123-force-boot")
        except OSError:
            pass
        print("[s5123-boot] Forced restart requested (radio watchdog).")
    elif os.path.exists(status_path) and "state online" in open(status_path).read():
        print("[s5123-boot] Modem already online, skipping boot.")
        return

    udl_bin = shutil.which("s5123-udl") or "/run/current-system/sw/bin/s5123-udl"

    if not os.path.exists("/dev/spidev0.0"):
        open("/sys/bus/spi/devices/spi0.0/driver_override", "w").write("spidev")
        open("/sys/bus/spi/drivers/spidev/bind", "w").write("spi0.0")

    if os.path.exists("/sys/bus/platform/drivers/exynos990-pcie-gen4/13800000.pcie"):
        open("/sys/bus/platform/drivers/exynos990-pcie-gen4/unbind", "w").write("13800000.pcie")
        time.sleep(0.1)

    subprocess.check_call([udl_bin, "--prep"])

    with open("/dev/disk/by-partlabel/radio", "rb") as f:
        f.seek(0x320)
        boot_img = f.read(64496)

    g_dump = GpioLine(find_chip("gpp8"), 6, init_val=0)
    g_rst = GpioLine(find_chip("gpm9"), 0, init_val=0)
    g_pwr = GpioLine(find_chip("gpm20"), 0, init_val=0)
    try:
        open("/sys/devices/platform/s5123-cp/ap2cp_wake", "w").write("0")
        g_rst.set(0)
        g_pwr.set(0)
        # a forced restart holds the power off longer: the modem that ran
        # needs a real cold dip, not the 150 ms of a first boot
        time.sleep(0.6 if force else 0.15)
        g_pwr.set(1)
        time.sleep(0.05)
        g_rst.set(1)
        time.sleep(0.05)

        fd = os.open("/dev/spidev0.0", os.O_RDWR)
        fcntl.ioctl(fd, 0x40016B01, struct.pack("B", 0))
        fcntl.ioctl(fd, 0x40016B03, struct.pack("B", 8))
        fcntl.ioctl(fd, 0x40046B04, struct.pack("I", 2166667))
        os.write(fd, boot_img)
        os.close(fd)

        t0 = time.time()
        saw_low = False
        while time.time() - t0 < 2.0:
            v = get_cp2ap_wake()
            if v == 0:
                saw_low = True
            elif saw_low and v == 1:
                print(f"[s5123-boot] cp2ap_wake 0->1 ({(time.time()-t0)*1000:.0f} ms)")
                break
            time.sleep(0.005)

        open("/sys/devices/platform/s5123-cp/ap2cp_wake", "w").write("1")
        time.sleep(0.02)
        open("/sys/module/pcie_exynos990_gen4/parameters/stage", "w").write("2")
        open("/sys/bus/platform/drivers/exynos990-pcie-gen4/bind", "w").write("13800000.pcie")
        time.sleep(0.1)
    finally:
        g_pwr.close()
        g_rst.close()
        g_dump.close()

    subprocess.check_call([udl_bin])
    for _ in range(20):
        time.sleep(0.2)
        if "state online" in open(status_path).read():
            print("[s5123-boot] Modem is ONLINE!")
            return
    raise RuntimeError("S5123 modem did not reach state online")


if __name__ == "__main__":
    main()
