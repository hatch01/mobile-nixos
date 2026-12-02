{ config, lib, pkgs, ... }:

let
  # When building with `--argstr system aarch64-linux` via binfmt/QEMU on an x86_64 host,
  # cross-compile the kernel natively on x86_64 instead of emulating GCC under QEMU.
  kernelPkgs =
    if pkgs.stdenv.buildPlatform.system == "aarch64-linux" && builtins.currentSystem == "x86_64-linux" then
      import ../../pkgs.nix {
        localSystem = { system = "x86_64-linux"; };
        crossSystem = { config = "aarch64-unknown-linux-gnu"; };
        overlays = [
          (import ../../overlay/overlay.nix)
          (_: _: { inherit (pkgs) systemBuild-structuredConfig; })
        ];
      }
    else
      pkgs;
in
{
  mobile.device.name = "samsung-c1s";
  mobile.device.identity = {
    name = "Galaxy Note20 5G";
    manufacturer = "Samsung";
  };
  mobile.device.supportLevel = "wip";

  mobile.hardware = {
    soc = "exynos-990";
    ram = 1024 * 8;
    screen = {
      width = 1080;
      height = 2400;
    };
  };

  mobile.boot.stage-1 = {
    compression = "xz";
    kernel.package = kernelPkgs.callPackage ./kernel { };
  };

  boot.kernelParams = [
    "console=tty0"
    "clk_ignore_unused"
    "pd_ignore_unused"
  ];

  mobile.system.type = "android";
  mobile.system.android = {
    flashingMethod = "fastboot";
    ab_partitions = false;
    bootimg = {
      header_version = "2";
      dtb = "dtbs/exynos/exynos990-c1s.dtb";
      flash = {
        offset_base = "0x10000000";
        offset_kernel = "0x00008000";
        offset_ramdisk = "0x01000000";
        offset_second = "0x00000000";
        offset_tags = "0x00000100";
        offset_dtb = "0x00000000";
        pagesize = "2048";
      };
    };
  };

  mobile.usb.mode = "gadgetfs";
  mobile.usb.idVendor = lib.mkDefault "18D1";
  mobile.usb.idProduct = lib.mkDefault "D001";
  mobile.usb.gadgetfs.functions = {
    adb = "ffs.adb";
    mass_storage = "mass_storage.0";
    rndis = "rndis.usb0";
  };

  # Ensure s6sy761 binds even if fw_devlink deferred 0-0048 on pmic-1 at early boot
  systemd.services.c1s-touch-bind = {
    description = "Bind Samsung s6sy761 touchscreen if deferred";
    wantedBy = [ "multi-user.target" ];
    before = [ "display-manager.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      if [ -e /sys/bus/i2c/devices/0-0048 ] && [ ! -e /sys/bus/i2c/devices/0-0048/driver ]; then
        echo 0-0048 > /sys/bus/i2c/drivers/s6sy761/bind || true
      fi
    '';
  };

  mobile.kernel.structuredConfig = [
    (helpers: with helpers; {
      FB_SIMPLE = no;
      DRM_SIMPLEDRM = yes;
      DRM_FBDEV_EMULATION = yes;
      FRAMEBUFFER_CONSOLE = yes;
      SCSI_UFSHCD = yes;
      SCSI_UFSHCD_PLATFORM = yes;
      SCSI_UFS_EXYNOS = yes;
      PHY_SAMSUNG_UFS = yes;
      KEYBOARD_GPIO = yes;
      AUTOFS_FS = yes;
      USB_DWC3 = yes;
      USB_DWC3_EXYNOS = yes;
      USB_DWC3_GADGET = yes;
      PHY_EXYNOS5_USBDRD = yes;
      TOUCHSCREEN_S6SY761 = yes;
      I2C_CHARDEV = yes;
      DRM_PANFROST = yes;
      PREEMPT_VOLUNTARY = lib.mkForce no;
      PREEMPT = lib.mkForce yes;
    })
  ];
}
