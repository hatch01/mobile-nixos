{ mobile-nixos
, fetchFromGitHub
, ...
}:

mobile-nixos.kernel-builder {
  version = "6.14.0-rc2-next-20250214";
  configfile = ./config.aarch64;

  src = fetchFromGitHub {
    owner = "exynos990-mainline";
    repo = "linux";
    rev = "dc06c81e108fdcb3a085a861e705f63acf1ca253";
    hash = "sha256-S+5MKuCGlVBib9RZX+81cj6hEFl/SUi7L9eYKsWg3yY=";
  };

  isModular = false;
  isCompressed = "gz";
  enableForceLogoPatch = false;
  enableCenteredLinuxLogo = false;
}
