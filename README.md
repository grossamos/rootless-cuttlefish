# rootless-cuttlefish

Run Android Cuttlefish's real `cvd` without root.

## Usage

With nix:

```sh
nix run github:grossamos/rootless-cuttlefish -- create --host_path=DIR/host --product_path=DIR/images
nix run github:grossamos/rootless-cuttlefish -- fleet
nix run github:grossamos/rootless-cuttlefish -- stop
```

Without nix (python3 >= 3.9, plus `unshare`, `setsid`, `mount`, `ip` and `slirp4netns` on `PATH`):

```sh
export CVD_ROOTLESS_CFBASE=/path/to/extracted/cuttlefish-base-deb
./cvd-rootless create --host_path=DIR/host --product_path=DIR/images
./cvd-rootless fleet
./cvd-rootless stop
```

The nix package also handles hosts whose nix store is a chroot store (`store = local?root=...`).

Every `cvd` subcommand works as usual. A free instance number and sensible launch flags
(`--cpus`, `--memory_mb`, ...) are filled in unless you pass your own.

## Additional options

`rootless-shell [cmd]` runs a shell (or `cmd`) inside the sandbox, e.g. to use `adb` there.

Environment variables:

- `CVD_ROOTLESS_HOME`: state directory (default `~/.local/state/cvd-rootless`)
- `CVD_ROOTLESS_CFBASE`: extracted cuttlefish-base tree (set by the nix wrapper)
- `CVD_ROOTLESS_NO_DEFAULTS=1`: do not add any default flags
- `CVD_ROOTLESS_CPUS`, `CVD_ROOTLESS_MEMORY_MB`: default `--cpus` and `--memory_mb` (4, 4096)
- `CVD_ROOTLESS_BASE_INSTANCE`: first instance number to try
- `CVD_ROOTLESS_HOST_PORT_OFFSET`: host adb port offset (default 10000)
- `CVD_ROOTLESS_QEMU_LIBS`: extra qemu libs
- `CVD_ROOTLESS_NIX_ROOT`: directory containing `nix/store`, for chroot-store hosts where the launcher cannot detect it

Tests: `python3 -m unittest`
