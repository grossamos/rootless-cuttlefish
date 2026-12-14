# Ubuntu jammy libs for the bundled (old-glibc, host-linked) qemu-system-aarch64.
# NOT patchelf'd: they must run on the host's glibc (2.35), nixpkgs libpulse needs >= 2.38.
{ lib, stdenv, fetchurl, dpkg }:
let
  base = "http://archive.ubuntu.com/ubuntu/pool/main";
  debs = [
    { p = "p/pulseaudio/libpulse0_15.99.1+dfsg1-1ubuntu2.2_amd64.deb"; h = "3d8558023cb427e6e1d0b52e604c831261716ba102a0169679652051948fef76"; }
    { p = "liba/libasyncns/libasyncns0_0.8-6build2_amd64.deb"; h = "6d223a97b434026e50fb9fcb237d45ed26fd272bb139f0bd793315d55a79901a"; }
    { p = "libs/libsndfile/libsndfile1_1.0.31-2ubuntu0.4_amd64.deb"; h = "bfa499bd23ca9d358a12470dfb10ad8fa17c783abc9e70a8881601896362180d"; }
    { p = "f/flac/libflac8_1.3.3-2ubuntu0.2_amd64.deb"; h = "46ae4ced3fc67e23e173f5b5d8196f8a9235646a337528f135e6a07d3b206b9e"; }
    { p = "libo/libogg/libogg0_1.3.5-0ubuntu3_amd64.deb"; h = "116a95c2ef71057d86f1e20c378247d34a0c8cfa257aecd0f4f36f75fc338de2"; }
    { p = "o/opus/libopus0_1.3.1-0.1build2_amd64.deb"; h = "73225bff2be1b5ef888d00d680f44741e67a096932bd0854db8da7d5488603b5"; }
    { p = "libv/libvorbis/libvorbis0a_1.3.7-1build2_amd64.deb"; h = "1c4195ccfe75a82c0989300762124b2371d34d8e1f99a968032fde64395a23ec"; }
    { p = "libv/libvorbis/libvorbisenc2_1.3.7-1build2_amd64.deb"; h = "3b5c496121c3c06bbda1b01386107c296992ad9b8cc53f5c3b1756382275d40f"; }
  ];
  fetched = map (d: fetchurl {
    url = "${base}/${d.p}";
    name = baseNameOf d.p;
    sha256 = d.h;
  }) debs;
in
stdenv.mkDerivation {
  pname = "qemu-libs";
  version = "jammy";
  nativeBuildInputs = [ dpkg ];
  dontUnpack = true;
  dontConfigure = true;
  dontBuild = true;
  dontFixup = true; # keep Ubuntu ELFs untouched (host glibc)
  installPhase = ''
    mkdir -p $out/stage
    ${lib.concatMapStringsSep "\n" (f: "dpkg-deb -x ${f} $out/stage") fetched}
    mkdir -p $out/lib
    # flatten: libs + pulseaudio/ private dir (libpulsecommon) via relative symlinks
    cp -a $out/stage/usr/lib/x86_64-linux-gnu/. $out/lib/
    rm -rf $out/stage
  '';
  meta.platforms = [ "x86_64-linux" ];
}
