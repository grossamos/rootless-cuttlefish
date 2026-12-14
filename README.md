# rootless-cuttlefish

Run Android Cuttlefish's real `cvd` without root. Every stock `cvd` subcommand works unchanged;
the one extra is `rootless-shell [cmd]` (a shell or command inside the sandbox).

## Use

```sh
nix run path:. -- create --host_path=DIR/host --product_path=DIR/images
nix run path:. -- fleet
nix run path:. -- stop          # also tears the sandbox down (as do `reset` and the last `rm`)
```

Use `path:` refs (a git ref copies the tree; that breaks on chroot-style stores). Without nix:
`CVD_ROOTLESS_CFBASE=/extracted/cuttlefish-base-deb ./cvd-rootless <args>` (python3 >= 3.9, tools
from `PATH`: unshare setsid mount ip slirp4netns, optionally dnsmasq nft adb; the host libc must match
the unpatched .deb).

`create`/`start` pick a free instance number (a uid-derived number in 1..63 upward (wrapping), skipping registered
instances, busy vsock CIDs and ports) unless `--base_instance_num`/`--instance_nums` is given, and add
`--vm_manager=qemu_cli --gpu_mode=guest_swiftshader --enable_sandbox=false
--report_anonymous_usage_stats=n --cpus=4 --memory_mb=4096` unless you passed them (for `create`,
`ANDROID_HOST_OUT`/`ANDROID_PRODUCT_OUT` become `--host_path`/`--product_path`). Afterwards the host `adb`
(from `PATH`) is connected to `127.0.0.1:PORT`; without adb the serial is printed.

## Environment

`CVD_ROOTLESS_CFBASE` (cuttlefish-base tree, set by the nix wrapper), `CVD_ROOTLESS_QEMU_LIBS`
(extra lib dirs for the bundled qemu), `CVD_ROOTLESS_HOME` (state, default `~/.local/state/cvd-rootless`),
`CVD_ROOTLESS_NO_DEFAULTS=1`, `CVD_ROOTLESS_BASE_INSTANCE`, `CVD_ROOTLESS_CPUS`,
`CVD_ROOTLESS_MEMORY_MB`, `CVD_ROOTLESS_HOST_PORT_OFFSET` (default 10000),
`CVD_ROOTLESS_NIX_ROOT` (physical root of a chroot-style nix store; normally auto-detected).

## How it works

- The first call starts a holder in `unshare -Urmn`: bridges `cvd-ebr`/`cvd-wbr`, nft masquerade,
  dnsmasq DHCP, fake `kvm`/`cvdnetwork`/`render` groups, private `/tmp` and `/var/tmp` (under the state
  dir), a `capability_query.py` overlay on `/usr/lib`; slirp4netns provides outbound network and the
  host forward for adb. The holder also serves a unix socket that runs commands in the sandbox
  (argv, env, cwd, stdio incl. TTY, signals, exit status), because later calls may come from other
  namespaces (each `nix run` is one).
- Chroot-style nix store (`store = local?root=DIR`, no `/nix`): `nix run` runs in a userns chroot where
  new user namespaces fail, so the script re-runs itself through `systemd-run --user`, builds a private
  root with `/nix` bound in, chroots there and continues. See the "chroot-store support" section.
- `cvd-rootless` is one stdlib-only python file; `nix` only wraps it (`flake.nix`, `pkgs/`).
- Tests: `python3 -m unittest discover -s tests`.
