# vm-serial-shell

A Claude Code plugin (one skill) that gives agents a command channel into **Windows VMs over an emulated serial
port**: run `cmd.exe` commands and get their output and exit code, and copy files in and out. It works for
**WinPE/WinRE** boot images and full Windows, under **Parallels Desktop** and **QEMU**, from a macOS or Linux
host, without network, shared folders or guest tools (no Parallels Tools, no qemu-guest-agent).

Typical use: testing WinPE/WinRE images (recovery, setup, PXE), where agents would otherwise have to work with
screenshots and typed keystrokes.

```sh
V() { python3 -I skills/vm-serial-shell/scripts/vmsh.py my-vm "$@"; }   # a Parallels VM name, QEMU -name, or socket
V --wait --timeout 300                                   # after power-on
V 'dir X:\ & type X:\Windows\Temp\setup.log'             # output streams, exit code = the command's
V --get 'X:\Windows\Temp\setup.log' setup.log            # copy out
V --put probe.exe 'X:\probe.exe'                         # copy in
```

## Install

```
/plugin marketplace add kr4uzi/vm-serial-shell
/plugin install vm-serial-shell@vm-serial-shell
```

The guest agent `pesh.exe` (x64 and x86) is built by GitHub Actions from `guest/src` and attached to each release.
After installing, fetch it once (checksum-verified) or build it yourself with mingw-w64:

```sh
python3 -I skills/vm-serial-shell/guest/fetch.py     # or: python3 -I skills/vm-serial-shell/guest/build.py
```

## What's inside

| | |
|---|---|
| `skills/vm-serial-shell/SKILL.md` | when and how agents use it: VM setup (Parallels, QEMU), putting pesh into a boot.wim or a Windows install, usage, limits, troubleshooting |
| `skills/vm-serial-shell/scripts/vmsh.py` | host side: stdlib Python 3 (`vmshlib/`, tests in `scripts/tests/`) |
| `skills/vm-serial-shell/guest/src/` | guest side: C++20, Win32 API only, static, no window |
| `skills/vm-serial-shell/references/protocol.md` | the wire protocol |

The protocol is framed (COBS), checksummed (CRC-32) and acknowledged in both directions, because emulated serial
ports have no flow control and drop what overflows. Lost or damaged frames are resent; a new client session aborts
whatever an earlier one left running.

## Limits

- Throughput depends on the hypervisor's UART emulation: on QEMU (macOS, hvf) about 150 KB/s out of the guest and
  12 KB/s into it. Fine for logs, probes and scripts; put large files on a disk or ISO instead.
- One client per port at a time. Commands run without a console: no interactive programs.
- The x86 build does not run on a 64-bit WinRE (its WOW64 is incomplete); use it on 32-bit WinPE or full Windows.

## Development

```sh
python3 -I -m unittest discover -s skills/vm-serial-shell/scripts/tests   # host side, incl. a lossy line
python3 -I skills/vm-serial-shell/guest/build.py --test                   # guest unit test + both builds
```

Releases: bump the version in `.claude-plugin/plugin.json` and `marketplace.json`, then
`claude plugin tag .` creates the `vm-serial-shell--v<version>` tag; pushing it builds and publishes the release.

## License

MIT
