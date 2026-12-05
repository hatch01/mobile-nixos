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
  c1sUcm2 = pkgs.symlinkJoin {
    name = "samsung-c1s-alsa-ucm2-merged";
    paths = [
      pkgs.alsa-ucm-conf
      (pkgs.callPackage ./ucm2 { })
    ];
  };
  c1sModem = pkgs.callPackage ./modem { };
  # org.mobian_project.CallAudio session service for calls (after VibeOS's
  # exynos-callaudiod): drives the card's call switches, which callaudiod
  # (pulled in by GNOME Calls) cannot do and crashes on anyway.
  c1sCallAudiod = pkgs.runCommand "samsung-c1s-exynos-callaudiod" { }
    ''
      mkdir -p $out/lib/exynos-callaudio
      install -m 755 ${./audio/exynos-callaudiod} $out/lib/exynos-callaudio/exynos-callaudiod
    '';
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

  # Firmware blobs for onboard Broadcom BCM4375 PCIe Wi-Fi
  hardware.firmware = [
    (pkgs.callPackage ./firmware { })
  ];

  # ModemManager for S5123 cellular modem (SIM / SMS / MMS / calls)
  networking.modemmanager.enable = true;

  # Keep 16 MiB margin on userdata (auto_resize.rb) instead of letting NixOS growPartition expand to 100%
  boot.growPartition = lib.mkForce false;

  # Use schedutil instead of performance so the 8 Exynos 990 cores scale down to 442-546 MHz at idle
  powerManagement.cpuFreqGovernor = lib.mkDefault "schedutil";

  # Mainline Exynos 990 suspend/resume is not reliable yet; prevent idle lockups
  systemd.targets = {
    sleep.enable = false;
    suspend.enable = false;
    hibernate.enable = false;
    hybrid-sleep.enable = false;
  };

  # Default 3x scaling on 1080x2400 panel (DECON0 DSI-1 or simpledrm Unknown-1), VT1 activation, and working Stevia OSK
  services.xserver.desktopManager.phosh.phocConfig = lib.mkDefault ''
    [output:DSI-1]
    scale = 3

    [output:Unknown-1]
    scale = 3
  '';
  programs.dconf = lib.mkIf config.services.xserver.desktopManager.phosh.enable {
    enable = true;
    profiles.user.databases = [
      {
        settings."mobi/phosh/osk" = {
          # simpledrm reports 0mm physical size, which squashes auto-portrait scaling
          scaling = lib.gvariant.mkEmptyArray lib.gvariant.type.string;
          # gpio-keys (power/volume) must not suppress the on-screen keyboard
          ignore-hw-keyboards = true;
        };
      }
    ];
  };
  systemd.services.phosh = lib.mkIf config.services.xserver.desktopManager.phosh.enable {
    serviceConfig.ExecStartPre = "+${pkgs.kbd}/bin/chvt 1";
    # Use native Wayland text-input-v3 so Stevia shows/hides automatically on text focus
    environment = {
      GTK_IM_MODULE = lib.mkForce "wayland";
      QT_IM_MODULE = lib.mkForce "wayland";
    };
  };
  environment.variables = lib.mkMerge [
    {
      # Force GTK4 apps to render via Panfrost OpenGL ES instead of CPU lavapipe Vulkan
      GSK_RENDERER = "ngl";
      # Expose S20FE (ABOX + CS35L40 + VTS_SLIF) ALSA UCM2 profile (Speaker, Earpiece, Mic) to PipeWire
      ALSA_CONFIG_UCM2 = "${c1sUcm2}/share/alsa/ucm2";
    }
    (lib.mkIf config.services.xserver.desktopManager.phosh.enable {
      GTK_IM_MODULE = lib.mkForce "wayland";
      QT_IM_MODULE = lib.mkForce "wayland";
    })
  ];

  # Ensure systemd user services (PipeWire / WirePlumber) also see ALSA_CONFIG_UCM2
  systemd.user.settings.Manager.DefaultEnvironment = "ALSA_CONFIG_UCM2=${c1sUcm2}/share/alsa/ucm2";

  # org.mobian_project.CallAudio session service (GNOME Calls' speaker/mic
  # buttons): owns the name before callaudiod (shipped by Calls' runtime
  # deps) can D-Bus-activate and crash on this card.
  systemd.user.services.exynos-callaudiod = {
    description = "CallAudio service for samsung-c1s (ABOX call switches)";
    wantedBy = [ "graphical-session.target" ];
    partOf = [ "graphical-session.target" ];
    serviceConfig = {
      ExecStart = (
        pkgs.python3.withPackages (p: [ p.pygobject3 p.evdev ])
      ) + "/bin/python ${c1sCallAudiod}/lib/exynos-callaudio/exynos-callaudiod";
      Restart = "always";
      RestartSec = "2";
    };
    environment = {
      PATH = lib.mkForce "/run/current-system/sw/bin";
      # the user unit may not inherit the session bus address (the name was
      # never owned and D-Bus then auto-activated the crashing callaudiod)
      DBUS_SESSION_BUS_ADDRESS = "unix:path=/run/user/1000/bus";
    };
  };

  # Neutralise callaudiod (GNOME Calls' runtime dep): on this card it
  # answers org.mobian_project.CallAudio, segfaults, and (started by
  # D-Bus activation before our service) pins the name without allowing
  # replacement. Without its binary and activation file it never runs;
  # exynos-callaudiod owns the name from the graphical session's start.
  nixpkgs.overlays = [
    (final: prev: {
      callaudiod = final.runCommand "callaudiod-disabled" { } ''
        mkdir -p $out/share/doc
        echo "stub: callaudiod is replaced by samsung-c1s exynos-callaudiod" \
          > $out/share/doc/README
      '';
    })
  ];

  # Ensure s6sy761 binds even if fw_devlink deferred 0-0048/1-0048 on pmic-1 at early boot
  systemd.services.c1s-touch-bind = {
    description = "Bind Samsung s6sy761 touchscreen if deferred";
    wantedBy = [ "multi-user.target" ];
    before = [ "display-manager.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      for dev in 0-0048 1-0048; do
        if [ -e "/sys/bus/i2c/devices/$dev" ] && [ ! -e "/sys/bus/i2c/devices/$dev/driver" ]; then
          echo "$dev" > /sys/bus/i2c/drivers/s6sy761/bind || true
        fi
      done
    '';
  };

  # Built-in brcmfmac probes in stage-1 before /lib/firmware is mounted; rebind in stage-2
  systemd.services.c1s-wifi-rebind = {
    description = "Rebind Broadcom BCM4375 PCIe Wi-Fi once stage-2 firmware is available";
    wantedBy = [ "multi-user.target" ];
    before = [ "network-pre.target" "NetworkManager.service" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      if [ -e /sys/bus/pci/devices/0000:01:00.0 ] && [ ! -d /sys/class/net/wlp1s0 ]; then
        echo 0000:01:00.0 > /sys/bus/pci/drivers/brcmfmac/unbind 2>/dev/null || true
        sleep 1
        echo 0000:01:00.0 > /sys/bus/pci/drivers/brcmfmac/bind || true
      fi
    '';
  };

  # Read-only extraction of modem NV data from Samsung EFS partition (never mounted or written)
  systemd.services.c1s-efs-import = {
    description = "Import verified S5123 modem NV data from EFS (read-only)";
    wantedBy = [ "multi-user.target" ];
    after = [ "local-fs.target" ];
    path = [ pkgs.util-linux pkgs.e2fsprogs pkgs.coreutils ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      EFS=/dev/disk/by-partlabel/efs
      [ -b "$EFS" ] || exit 0
      blockdev --setro "$(readlink -f "$EFS")" 2>/dev/null || true
      P=/root/modem-private
      if [ ! -s "$P/nv_data.bin" ]; then
        umask 077
        mkdir -p "$P"
        N="$P/.nv_data.bin.new"
        rm -f "$N"
        debugfs -R "dump /nv_data.bin $N" "$EFS" >/dev/null 2>&1 || true
        W=$(debugfs -R "cat /nv_data.bin.md5" "$EFS" 2>/dev/null | tr -d '\n\r ' | tr A-F a-f)
        H=$( { cat "$N" 2>/dev/null; printf Samsung_Android_RIL; } | md5sum | cut -c1-32 )
        if [ -s "$N" ] && [ "''${#W}" = 32 ] && [ "$H" = "$W" ]; then
          mv "$N" "$P/nv_data.bin"
        else
          rm -f "$N"
        fi
      fi
    '';
  };

  # Boot Samsung S5123 5G modem (GPIO + SPI16 + PCIe Gen4 + UDL) and run SIPC5 <-> AT/rmnet0 daemon
  systemd.services.c1s-s5123-modem = {
    description = "Samsung S5123 5G modem boot and SIPC5 <-> AT/rmnet0 bridge";
    wantedBy = [ "multi-user.target" ];
    after = [ "c1s-efs-import.service" "ModemManager.service" ];
    requires = [ "c1s-efs-import.service" ];
    path = [ c1sModem pkgs.libgpiod pkgs.iproute2 pkgs.coreutils ];
    unitConfig = {
      ConditionPathExists = "/root/modem-private/nv_data.bin";
    };
    serviceConfig = {
      ExecStartPre = "${c1sModem}/bin/s5123-boot";
      ExecStart = "${c1sModem}/bin/s5123-cpd";
      Restart = "on-failure";
      RestartSec = 5;
    };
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
      MODULES = yes;
      MODULE_UNLOAD = yes;
      DRM_PANFROST = yes;
      # lk3rd 2.3 overrides /chosen/bootargs; force our kernel cmdline so clocks/PDs stay up,
      # reserve 256M CMA below 4 GiB for DECON0 32-bit scanout, and allow 128K SPI transfers for S5123 boot
      CMDLINE = freeform ''"console=tty0 vt.global_cursor_default=0 clk_ignore_unused pd_ignore_unused exynos_pm_domains.tzpc_smc=0 cma=256M spidev.bufsiz=131072 loglevel=4 lsm=landlock,yama,bpf"'';
      CMDLINE_FORCE = yes;
      CMA_SIZE_SEL_PERCENTAGE = lib.mkForce no;
      CMA_SIZE_SEL_MBYTES = lib.mkForce yes;
      CMA_SIZE_MBYTES = lib.mkForce (freeform "256");
      PREEMPT_VOLUNTARY = lib.mkForce no;
      PREEMPT = lib.mkForce yes;
    })
  ];
}
