{ mobile-nixos
, fetchFromGitHub
, ...
}:

mobile-nixos.kernel-builder {
  version = "7.2.15";
  configfile = ./config.aarch64;

  src = fetchFromGitHub {
    owner = "pulpoff";
    repo = "linux-r8s";
    rev = "1058a762a9e831bc4eb58b44fc240823dc86bae5";
    hash = "sha256-/Ses8naERGCyLJsFhnDiQ16Z059K+T5QNtmBWbVUnZE=";
  };

  patches = [
    ./0001-arm64-dts-exynos990-c1s-ufs-usb-gpu-touch-reboot.patch
    ./0002-brcmfmac-bcm4375-pcie-exynos990.patch
    ./0003-drm-panfrost-simpledrm-exynos990-fixes.patch
    ./0004-drm-panel-samsung-c1s-backlight.patch
  ];

  isModular = true;
  isCompressed = "gz";
  enableForceLogoPatch = false;
  enableCenteredLinuxLogo = false;
}
