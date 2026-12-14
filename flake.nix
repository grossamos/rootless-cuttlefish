{
  description = "Rootless Cuttlefish: run Android's cvd without root";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      cuttlefish-base = pkgs.callPackage ./pkgs/cuttlefish-base.nix { };
      qemu-libs = pkgs.callPackage ./pkgs/qemu-libs.nix { };
      python = pkgs.python3;
      cvd = pkgs.runCommand "cvd-rootless"
        {
          nativeBuildInputs = [ pkgs.makeWrapper ];
          meta.mainProgram = "cvd";
        } ''
        install -Dm755 ${./cvd-rootless} $out/libexec/cvd-rootless
        cp -r ${./cvd_rootless} $out/libexec/cvd_rootless
        chmod -R u+w $out/libexec
        find $out/libexec -name __pycache__ -prune -exec rm -rf {} +
        substituteInPlace $out/libexec/cvd-rootless \
          --replace-fail '#!/usr/bin/env python3' '#!${python}/bin/python3'
        install -Dm755 ${./pkgs/chroot-launcher.py} $out/libexec/chroot-launcher
        substituteInPlace $out/libexec/chroot-launcher \
          --replace-fail '#!/usr/bin/env python3' '#!${python}/bin/python3'
        makeWrapper $out/libexec/chroot-launcher $out/bin/cvd \
          --set CVD_ROOTLESS_CORE $out/libexec/cvd-rootless \
          --set CVD_ROOTLESS_CFBASE ${cuttlefish-base} \
          --set CVD_ROOTLESS_QEMU_LIBS ${qemu-libs}/lib:${qemu-libs}/lib/pulseaudio \
          --prefix PATH : ${pkgs.lib.makeBinPath (with pkgs; [ slirp4netns dnsmasq iproute2 nftables util-linux ])}
      '';
    in
    {
      packages.${system} = {
        inherit cuttlefish-base qemu-libs cvd;
        default = cvd;
      };
      apps.${system}.default = { type = "app"; program = "${cvd}/bin/cvd"; };
    };
}
