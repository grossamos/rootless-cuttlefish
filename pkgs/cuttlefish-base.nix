{ lib, stdenv, fetchurl, dpkg, autoPatchelfHook, xz, wayland, libopus, libcap, libffi, zlib, openssl }:

stdenv.mkDerivation rec {
  pname = "cuttlefish-base";
  version = "1.57.15";

  src = fetchurl {
    url = "https://us-apt.pkg.dev/projects/android-cuttlefish-artifacts/pool/android-cuttlefish/cuttlefish-base_${version}_amd64_f9e409bcd5a67b6b62f533f7a9e61563.deb";
    sha256 = "c5b2f6040dac326c920f0396acd396fd0e6fa756228e7c0bb277710fb6eba85a";
  };

  nativeBuildInputs = [ dpkg autoPatchelfHook ];
  buildInputs = [ stdenv.cc.cc.lib xz wayland libopus libcap libffi zlib openssl ];

  dontConfigure = true;
  dontBuild = true;
  dontStrip = true;
  # DT_RPATH (not RUNPATH) is transitive; the bundled crosvm/gfxstream libs need that
  # (see NOTES.md). autoPatchelfHook uses --set-rpath; we re-force below.
  unpackPhase = "dpkg-deb -x $src .";

  installPhase = ''
    runHook preInstall
    mkdir -p $out
    cp -a usr etc lib $out/ 2>/dev/null || cp -a usr etc $out/
    runHook postInstall
  '';

  # Keep tree layout identical to the .deb: $out/usr/lib/cuttlefish-common/bin/cvd
  postFixup = ''
    for f in $(find $out -type f); do
      head -c4 "$f" | grep -q ELF || continue
      rp=$(patchelf --print-rpath "$f" 2>/dev/null || true)
      [ -n "$rp" ] && patchelf --force-rpath --set-rpath "$rp" "$f" || true
    done
  '';

  meta.platforms = [ "x86_64-linux" ];
}
