{ lib, pkgs, ... }:

{
  imports = [
    ./examples/phosh/configuration.nix
  ];

  # Disable adbd composite gadget so RNDIS USB networking works cleanly
  mobile.adbd.enable = lib.mkForce false;

  # USB RNDIS networking + DHCP in stage-1 (phone = 172.16.42.1)
  mobile.boot.stage-1.networking.enable = true;

  # Stage-2 SSH over USB-C (auto DHCP server for PC on usb0/rndis0)
  services.openssh = {
    enable = true;
    settings.PermitRootLogin = "prohibit-password";
  };

  users.users.root.openssh.authorizedKeys.keys = [
    "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG+QyzHE8xVIWrDHZTf0M8mmFNC1tcbIOt+PafD8H4S7 @ssh.txt"
  ];

  networking.networkmanager = {
    enable = true;
    unmanaged = [ "usb0" "rndis0" ];
  };
  systemd.network.enable = true;
  systemd.network.networks."10-usb-gadget" = {
    matchConfig.Name = "usb* rndis*";
    address = [ "172.16.42.1/24" ];
    networkConfig = {
      DHCPServer = true;
      ConfigureWithoutCarrier = true;
    };
    dhcpServerConfig = {
      PoolOffset = 1;
      PoolSize = 10;
      EmitRouter = false;
      EmitDNS = false;
    };
  };
  networking.firewall.allowedTCPPorts = [ 22 ];
  networking.firewall.allowedUDPPorts = [ 67 ];

  # French localization (UI, timezone, console & on-screen keyboard)
  time.timeZone = "Europe/Paris";
  i18n.defaultLocale = "fr_FR.UTF-8";
  i18n.extraLocaleSettings = {
    LC_ADDRESS = "fr_FR.UTF-8";
    LC_IDENTIFICATION = "fr_FR.UTF-8";
    LC_MEASUREMENT = "fr_FR.UTF-8";
    LC_MONETARY = "fr_FR.UTF-8";
    LC_NAME = "fr_FR.UTF-8";
    LC_NUMERIC = "fr_FR.UTF-8";
    LC_PAPER = "fr_FR.UTF-8";
    LC_TELEPHONE = "fr_FR.UTF-8";
    LC_TIME = "fr_FR.UTF-8";
  };
  console.keyMap = "fr";
  services.xserver.xkb.layout = "fr";
  programs.dconf.profiles.user.databases = [
    {
      settings."org/gnome/desktop/input-sources" = {
        sources = [ (lib.gvariant.mkTuple [ "xkb" "fr" ]) ];
      };
    }
  ];

  # Recommended for Mali-G77 Panfrost on Exynos 990 + Electron Wayland (Element)
  # + input: the in-call volume keys (exynos-callaudiod reads gpio-keys)
  users.users.alice.extraGroups = [ "render" "input" ];
  environment.variables = {
    PAN_MESA_DEBUG = "noafbc";
    NIXOS_OZONE_WL = "1";
  };

  # chatty-0.8.9 pulls in libcmatrix -> olm-3.2.16 (we only use chatty for SMS/MMS; Matrix uses Element)
  nixpkgs.config.permittedInsecurePackages = [ "olm-3.2.16" ];

  environment.systemPackages = with pkgs; [
    element-desktop
    fluffychat
    chatty
    calls
    mmsd-tng
    alsa-utils
    portfolio-filemanager
    evince
    e2fsprogs
    libgpiod
    evtest
    i2c-tools
    usbutils
    pciutils
    iw
    upower
    mesa-demos
  ];

  # Android apps via Waydroid (kernel binderfs déjà actif, image arm64
  # téléchargée par `waydroid init`). Audio via le socket Pulse de PipeWire.
  virtualisation.waydroid.enable = true;

  system.stateVersion = "26.11";
}
