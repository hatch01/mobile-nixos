{ stdenv
, python3
, bash
, alsa-utils
, coreutils
, util-linux
, gnugrep
, gnused
}:

stdenv.mkDerivation {
  pname = "samsung-c1s-s5123-modem";
  version = "0.2.0";
  src = ./.;

  dontConfigure = true;

  buildPhase = ''
    $CC -O2 -Wall s5123_udl.c -o s5123-udl
  '';

  installPhase = ''
    mkdir -p $out/bin
    install -m 755 s5123-udl $out/bin/s5123-udl
    install -m 755 s5123_boot.py $out/bin/s5123-boot
    install -m 755 s5123_cpd.py $out/bin/s5123-cpd
    sed -i "1s|^#!.*|#!${python3}/bin/python3|" $out/bin/s5123-boot $out/bin/s5123-cpd

    # exynos-callaudio: routes a call's audio inside ABOX (calliope firmware).
    # Runs the tools it needs straight from the store: the daemon spawns it
    # from a systemd unit that has no system PATH.
    install -m 755 exynos-callaudio $out/bin/exynos-callaudio
    sed -i "1s|^#!.*|#!${bash}/bin/bash|" $out/bin/exynos-callaudio
    sed -i "2i export PATH=${alsa-utils}/bin:${util-linux}/bin:${coreutils}/bin:${gnugrep}/bin:${gnused}/bin:\$PATH" $out/bin/exynos-callaudio
  '';
}
