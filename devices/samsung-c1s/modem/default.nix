{ stdenv
, python3
}:

stdenv.mkDerivation {
  pname = "samsung-c1s-s5123-modem";
  version = "0.1.0";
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
  '';
}
