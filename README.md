# vm-serial-shell

A plugin for **ChatGPT, Codex and Claude Code** that uses an emulated serial port to run `cmd.exe` commands
in Windows VMs, get their output and exit code, and copy files in and out. It works for
**WinPE/WinRE** boot images and full Windows, under **Parallels Desktop** and **QEMU**, from a macOS or Linux
host, without network, shared folders or guest tools (no Parallels Tools, no qemu-guest-agent).

Use it to test WinPE/WinRE images for recovery, setup or PXE boot without relying on screenshots and typed
keystrokes.

Once the guest agent is running, you can also use the Python client directly from a checkout.

```sh
V() { python3 -I skills/vm-serial-shell/scripts/vmsh.py my-vm "$@"; }   # a Parallels VM name, QEMU -name, or socket
V --wait --timeout 300                                   # after power-on
V 'dir X:\ & type X:\Windows\Temp\setup.log'             # output streams, exit code = the command's
V --get 'X:\Windows\Temp\setup.log' setup.log            # copy out
V --put probe.exe 'X:\probe.exe'                         # copy in
```

## Install

### ChatGPT and Codex

Use a **local session on the VM host** with Python 3 and permission to open the serial socket.
A cloud chat alone cannot reach the socket on your Mac or Linux machine. Keep the socket private.
The guest agent can run commands as SYSTEM.

Run these commands on the host to install from GitHub with the **Codex CLI**.

```sh
codex plugin marketplace add kr4uzi/vm-serial-shell
codex plugin add vm-serial-shell@vm-serial-shell
```

In the **ChatGPT desktop app**, open a checkout of this repository as a project, restart the app and
install **VM Serial Shell** from the project's marketplace in **Plugins**. If you installed it with
the CLI on the same machine, restart the app and check **Installed** first.

For ChatGPT accounts with **Plugins → Add ZIP file** on the web, import `vm-serial-shell.zip` from
[Releases](https://github.com/kr4uzi/vm-serial-shell/releases) or [build it from a checkout](#development).
Use a local session for VM access.

Start a new chat or CLI session. Select **VM Serial Shell** with `@` in ChatGPT or `$` in Codex.
For example, if your VM is called `winpe-test`, ask the agent to check the connection.

> Wait for my VM named winpe-test, run `ver` in the guest and show the output and exit code.

### Claude Code

```
/plugin marketplace add kr4uzi/vm-serial-shell
/plugin install vm-serial-shell@vm-serial-shell
```

### Guest setup

Skip this if the guest already runs `pesh.exe`. Otherwise, ask the skill to set up the VM's serial port and
[install the guest agent](skills/vm-serial-shell/SKILL.md#getting-pesh-into-the-guest). GitHub Actions builds
`pesh.exe` (x64 and x86) from `guest/src` and attaches both binaries to each release.
You can also download and verify them or build them with mingw-w64 from a checkout.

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

To test a checkout locally, use `codex plugin marketplace add .` in place of the GitHub command above.
These commands package and check the committed plugin using the same steps as CI.

```sh
mkdir -p dist
git archive -o dist/vm-serial-shell.zip HEAD plugin.json skills LICENSE
python3 -I tests/check_plugin.py dist/vm-serial-shell.zip
```

For a release, bump the version in `plugin.json`, `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`.
Run `claude plugin tag .` to create the `vm-serial-shell--v<version>` tag. Pushing it publishes the plugin ZIP
and both guest binaries.

## License

MIT
