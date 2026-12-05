{ runCommand
, fetchurl
}:

let
  rev = "13f2935a6ac00d066793728624e3e8848a67ae4c";
  base = "https://raw.githubusercontent.com/miguelbarretoo/proprietary_vendor_samsung_c1s/${rev}/proprietary/vendor/firmware";

  brcmBin = fetchurl {
    url = "${base}/bcmdhd_sta.bin_b1";
    hash = "sha256-Fnb0bOVrlvWNxw3gi+qrSrM2LubddRRlqNagAjw8VK0=";
  };

  brcmClm = fetchurl {
    url = "${base}/bcmdhd_clm.blob";
    hash = "sha256-akMRXFiopWoD8ozhYEvPY9+i8k4clI+ZXtXNtUN86Pg=";
  };

  brcmNvram = fetchurl {
    url = "${base}/nvram.txt_CS01_semco_b1";
    hash = "sha256-520qPSOBW5ZnOjooplacyRpTV1EiN0b78QMV4gMclEM=";
  };
in
runCommand "samsung-c1s-firmware" { } ''
  mkdir -p "$out/lib/firmware/brcm"
  cp ${brcmBin}   "$out/lib/firmware/brcm/brcmfmac4375-pcie.bin"
  cp ${brcmClm}   "$out/lib/firmware/brcm/brcmfmac4375-pcie.clm_blob"
  cp ${brcmNvram} "$out/lib/firmware/brcm/brcmfmac4375-pcie.txt"

  # ABOX calliope audio-DSP firmware (voice calls) + speech enhancement,
  # from a stock Exynos 990 vendor tree (Exynoobs/exynos990-common, x1s).
  # The kernel requests them by plain name from the firmware search path.
  for f in ${./abx}/*.bin; do
    cp "$f" "$out/lib/firmware/$(basename "$f")"
  done
''
