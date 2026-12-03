{ runCommand }:

runCommand "samsung-c1s-alsa-ucm2" { } ''
  mkdir -p $out/share/alsa/ucm2/Samsung/c1s $out/share/alsa/ucm2/conf.d/S20FE
  cp ${./S20FE.conf} $out/share/alsa/ucm2/Samsung/c1s/c1s.conf
  cp ${./HiFi.conf} $out/share/alsa/ucm2/Samsung/c1s/HiFi.conf
  ln -s ../../Samsung/c1s/c1s.conf $out/share/alsa/ucm2/conf.d/S20FE/S20FE.conf
''
