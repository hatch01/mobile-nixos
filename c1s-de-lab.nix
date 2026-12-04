{ lib, pkgs, ... }:

{
  imports = [
    ./c1s-phosh.nix
  ];

  # Extra mobile desktop environments as NixOS specialisations!
  # Switch live over SSH without reflashing:
  #   /nix/var/nix/profiles/system/specialisation/plasma-mobile/bin/switch-to-configuration switch
  #   /nix/var/nix/profiles/system/specialisation/lomiri/bin/switch-to-configuration switch
  #   /nix/var/nix/profiles/system/specialisation/gnome/bin/switch-to-configuration switch
  #   /nix/var/nix/profiles/system/bin/switch-to-configuration switch   (back to Phosh)
  specialisation = {
    plasma-mobile.configuration = {
      services.xserver.desktopManager.phosh.enable = lib.mkForce false;

      services.desktopManager.plasma6.enable = true;
      services.displayManager = {
        sddm = {
          enable = true;
          wayland.enable = true;
        };
        autoLogin = {
          enable = true;
          user = "alice";
        };
        defaultSession = "plasma-mobile";
        sessionPackages = [ pkgs.kdePackages.plasma-mobile ];
      };

      environment.systemPackages = with pkgs.kdePackages; [
        plasma-mobile
        plasma-nano
        plasma-keyboard
        plasma-dialer
        qmlkonsole
        kalk
        kclock
        kweather
        angelfish
      ];
    };

    lomiri.configuration = {
      services.xserver.desktopManager.phosh.enable = lib.mkForce false;

      services.xserver.enable = true;
      services.desktopManager.lomiri.enable = true;
      services.xserver.displayManager.lightdm.enable = true;
      services.displayManager = {
        autoLogin = {
          enable = true;
          user = "alice";
        };
        defaultSession = "lomiri";
      };
    };

    gnome.configuration = {
      services.xserver.desktopManager.phosh.enable = lib.mkForce false;

      services.desktopManager.gnome.enable = true;
      services.displayManager = {
        gdm.enable = true;
        autoLogin = {
          enable = true;
          user = "alice";
        };
      };
    };
  };
}
