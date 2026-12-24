---
name: vm-serial-shell
description: Run commands in, read logs from, and copy files into or out of a Windows VM (WinPE/WinRE boot images or full Windows) over an emulated serial port, from a Mac or Linux host, for Parallels Desktop and QEMU. Use it whenever an agent has to drive or inspect a Windows guest that has no network, no shared folders and no guest tools (no Parallels Tools, no qemu-guest-agent, so no prlctl exec), typically WinPE/WinRE/DaRT test images, recovery or setup environments, PXE-booted images, or a VM you'd otherwise automate with screenshots and typed keystrokes. Also use it to add a serial port to a Parallels or QEMU VM, to put the guest agent (pesh.exe) into a boot.wim/winpeshl.ini or a Windows install, or when vmsh.py, pesh.exe or a VM's com1.sock come up.
---

# vm-serial-shell: a command channel into Windows VMs over a serial port

Two programs, our own code (no third-party binaries):
- **pesh.exe** (guest): C++/Win32 only, static, no window. Opens COM1 (or the port you give it), runs commands
  with `cmd.exe`, sends files, receives files.
- **vmsh.py** (host): stdlib Python 3, macOS or Linux. Talks to the VM's serial port through the Unix socket
  (or TCP port) that Parallels or QEMU puts it on.

The protocol is framed, checksummed and acknowledged (`references/protocol.md`), because emulated serial ports
have no flow control: Parallels drops what overflows. A lost or damaged frame is sent again; nothing gets lost.

`$SKILL` below is this skill's base directory (where this SKILL.md is; as a plugin, inside
`~/.claude/plugins/`).
```
$SKILL/scripts/vmsh.py           host tool (package: scripts/vmshlib/, tests: scripts/tests/)
$SKILL/guest/bin/x64/pesh.exe    guest agent for 64-bit Windows/WinPE
$SKILL/guest/bin/x86/pesh.exe    guest agent for 32-bit Windows/WinPE (also runs under WOW64 in full Windows)
$SKILL/guest/install-task.cmd    installs pesh in a full Windows as a boot-time scheduled task
$SKILL/guest/fetch.py            downloads the prebuilt binaries of the matching GitHub release into guest/bin/
$SKILL/guest/src/, build.py      sources and the build (mingw-w64), tests/link_test.cpp
$SKILL/references/protocol.md    wire protocol: read only to change it or write another client
```

**The guest binaries are not in the repository.** If `$SKILL/guest/bin/` is missing, get them first:
`python3 -I "$SKILL/guest/fetch.py"` (from the GitHub release, checksum-verified; built there by GitHub Actions from
`guest/src`), or build them with `python3 -I "$SKILL/guest/build.py"` (needs mingw-w64).

## Using it (the guest already runs pesh)
```sh
V() { python3 -I "$SKILL/scripts/vmsh.py" <TARGET> "$@"; }
V --wait --timeout 300                 # after power-on: waits (silently) until pesh is up, prints its info
V 'dir X:\ & type X:\Windows\Temp\my.log'   # cmd.exe command line; output streams; exit code = the command's
V --timeout 600 'X:\tools\long-job.exe /x'  # default timeout 120 s; 0 = none
V -- echo -starts-with-a-dash               # everything after -- is the command, as it is
V --get 'X:\Windows\Temp\my.log' my.log     # copy out ('-' as LOCAL = stdout)
V --put build/probe.exe 'X:\probe.exe'      # copy in
```
TARGET is one of:
- a socket path, e.g. `~/vms/win/com1.sock`
- `tcp:HOST:PORT`
- a **VM name**: a Parallels VM (`prlctl list -i NAME`, its serial device with a socket), or a running QEMU
  started with `-name NAME` (its `-serial` options in order).

`--com 2` picks the VM's second serial port.

Behaviour worth knowing:
- **Exit codes:** the command's own (0-254). 255 also stands for larger codes, which go to stderr as hex.
  1 means a transfer failed in the guest (the Windows error is printed). 124 is a timeout (the command was
  cancelled). 125 means no connection, no answer, or a protocol mismatch. 130 is Ctrl-C or SIGTERM (the guest
  operation is cancelled).
- **Commands** run as `cmd.exe /d /s /c "<your line>"`, so the line runs exactly as written: `&`, `|`, `>` and
  `%VAR%` work as in a cmd window. Inside a nested `cmd /c "..."` or `start`, escape with `^&` and `^>`, or put the
  steps into a .cmd file and `--put` it.
- **No console:** stdin is NUL and there is no window, so interactive programs fail or wait forever
  (`pause`, `choice`, `timeout /t`, `set /p`, prompts, anything that needs Enter). For a delay, use
  `ping -n 6 127.0.0.1 >nul` in full Windows; WinPE has no network stack, so ping returns at once there and the
  delay needs a loop or a program. Commands run as the account pesh runs under (SYSTEM in WinPE and with
  install-task.cmd).
- **Background programs:** `start "" prog.exe` (or `start "" /b`) returns at once and the program keeps running
  after the command ends. A **cancel** (timeout, Ctrl-C, SIGTERM, or a new client taking over) kills the command
  *and everything it started* (job object).
- **Output** is decoded from the guest's OEM code page (WinPE en-US: 437); `--encoding cp850` overrides it, `--raw`
  passes the bytes through. Commands and paths may contain any Unicode (sent as UTF-8, run with the W APIs).
- **One client at a time** per port. A new vmsh process starts a new session, which **aborts whatever the
  previous one left running** (so a killed or timed-out vmsh never blocks the next). If several agents share a
  VM, coordinate (a lock) rather than racing on its socket.
- **Uploads** are written in place, without a temporary file and rename (renamed files on WinPE's X: can't be
  opened). A failed or interrupted upload deletes the partial file. **Downloads** appear locally only when
  complete and CRC-checked.
- `-v` prints link statistics (resends, dropped frames); `--trace` prints every frame.

### Speeds measured (2026-12, this Mac)
| VM | guest → host (output, --get) | host → guest (--put) | pesh ready after power-on |
| --- | --- | --- | --- |
| QEMU 11.1 (hvf), WinRE 11 | 150-170 KB/s | ~12 KB/s (QEMU's 16550 feeds a guest about one FIFO-full at a time) | 37-57 s (from a FAT disk) |
| QEMU, Windows 10 (task) | ~120 KB/s | ~12 KB/s | 30 s |
| Parallels Desktop 19.4, WinRE 11 | ~52 KB/s | ~63 KB/s | 43 s (from an ISO) |

So for QEMU, fetching logs is fast, but don't push big files: put them on a second disk or ISO instead.

## Setting up the VM's serial port (host side)
**Parallels** (VM stopped; Parallels creates the socket while the VM runs):
```sh
prlctl set VM --device-add serial --socket ~/vms/VM/com1.sock --socket-mode server
prlctl list -i VM | grep serial     # serial0 (+) socket='...' mode=server  -> COM1 in the guest
```
Unix socket paths are limited to about 104 bytes on macOS, so keep the path short.

**QEMU**: one socket per port, in order COM1, COM2. Use absolute paths, so `vmsh.py NAME` can find them.
```sh
qemu-system-x86_64 -name myvm ... \
  -chardev socket,id=s0,path=/abs/path/com1.sock,server=on,wait=off -serial chardev:s0 \
  -chardev socket,id=s1,path=/abs/path/com2.sock,server=on,wait=off -serial chardev:s1
# or: -serial tcp:127.0.0.1:4555,server=on,wait=off   ->  vmsh.py tcp:127.0.0.1:4555
```
QEMU on macOS (hvf) with Windows guests:
- Use `-cpu Skylake-Client-v4`: `-cpu host` with more than one vCPU bluescreens Windows.
- For UEFI, use Homebrew's firmware: `-drive if=pflash,format=raw,readonly=on,file=/usr/local/share/qemu/edk2-x86_64-code.fd`
  plus a writable copy of `edk2-i386-vars.fd`.
- Without pflash, QEMU boots SeaBIOS (BIOS).

## Getting pesh into the guest
### WinPE / WinRE image (boot.wim)
pesh must start before anything else in `Windows\System32\winpeshl.ini`, through `start`, so it doesn't block
winpeshl. Keep a foreground program after it: WinPE reboots when the last LaunchApps entry exits.
```ini
[LaunchApps]
%SYSTEMROOT%\System32\cmd.exe, /c start "" X:\pesh\pesh.exe
%SYSTEMROOT%\System32\cmd.exe, /k echo test image
```
Write the file as ASCII with CRLF line ends. Use `bin/x86/pesh.exe` for a 32-bit WinPE: the x86 build does
**not** run on a 64-bit WinRE ("side-by-side configuration is incorrect"; its WOW64 is incomplete).

**With wimlib (macOS/Linux; tested):**
```sh
cp clean/boot.wim work/boot.wim                     # always start from a clean copy
cat > update.txt <<EOF
add $SKILL/guest/bin/x64/pesh.exe /pesh/pesh.exe
add $PWD/winpeshl.ini /Windows/System32/winpeshl.ini
EOF
wimlib-imagex update work/boot.wim 1 < update.txt   # index 1 = WinRE; the boot image of a setup boot.wim is 2
```
Warning: if you run `wimlib-imagex update` a second time on the same WIM to replace files, WinPE lists the
replaced files but can't read them ("A device attached to the system is not functioning"). The WIM still
verifies on the host. Either start from a clean copy each time (tested), or run
`wimlib-imagex optimize work/boot.wim` after the update (also tested; it rewrites the WIM).

**With DISM (Windows host with the ADK; untested here, standard procedure):**
```bat
dism /Mount-Wim /WimFile:C:\work\boot.wim /Index:1 /MountDir:C:\mnt
mkdir C:\mnt\pesh & copy pesh.exe C:\mnt\pesh\ & copy winpeshl.ini C:\mnt\Windows\System32\
dism /Unmount-Wim /MountDir:C:\mnt /Commit
```

Bootable media:
- On Windows, `oscdimg` makes an ISO.
- On a Mac, `hdiutil makehybrid ... -eltorito-platform 0xEF` produced an ISO that edk2 did **not** boot.
- For QEMU, this works (tested): a raw FAT32 disk with the media files, booted as a UEFI hard disk:
  ```sh
  mkfile -n 1200m pe.img
  DEV=$(hdiutil attach -imagekey diskimage-class=CRawDiskImage -nomount pe.img | head -1 | awk '{print $1}')
  diskutil eraseDisk FAT32 PESH MBR $DEV   # mounts at /Volumes/PESH
  cp -R media/ /Volumes/PESH/              # boot/ efi/ bootmgr bootmgr.efi sources/boot.wim
  hdiutil detach $DEV
  # QEMU: -drive if=none,id=d0,file=pe.img,format=raw -device ide-hd,drive=d0,bus=ide.0,bootindex=0
  ```

In WinPE the serial ports exist but have no COM names: setup's class installer never runs, so serial.sys creates
no COMn. pesh handles this. If its port is still missing after 3 s, it writes a PortName for every unnamed port
(COM1, COM2, ... in the order of ACPI\PNP0501\1, \2) and restarts those devices with pnputil. This happens only in
WinPE, and ports that already have a name are left alone.

### Full Windows (tested on Windows 10 22H2 in QEMU)
Copy `guest/bin/x64/pesh.exe` (or x86) and `guest/install-task.cmd` into the guest: through the image, an ISO,
`prlctl exec` while Parallels Tools exist, or anything else you have. Then run, as administrator:
```bat
install-task.cmd C:\path\with\pesh.exe COM1
```
- It copies pesh to `%ProgramData%\pesh` and creates the scheduled task `pesh`: at boot, as SYSTEM, highest
  privileges, before anyone logs on. It removes the 72-hour run limit and the battery conditions (PowerShell,
  Windows 8 and later; on Windows 7 the limit stays). It also starts the task right away.
- Measured: answers 30 s after power-on.
- Remove it with `schtasks /end /tn pesh & schtasks /delete /tn pesh /f`.
- A Run key (`HKLM\...\Run`) would also work, but only after a logon and in that user's session (untested).

## Troubleshooting
- **`pesh did not answer` / exit 125**, in order:
  1. Is the VM running, and is the socket the one in its config (`prlctl list -i`, `ps` for QEMU)?
  2. Did pesh start? Take a screenshot (`prlctl capture VM --file x.png`; QEMU: QMP `screendump`) and check
     winpeshl.ini.
  3. Is another client connected? Only one is served; a second one hangs. Stop the other vmsh.
  4. Is the guest's pesh older? Protocol 1 (the old line protocol) never answers; vmsh reports any other
     protocol mismatch explicitly.
  5. Boot or firmware still running? Use `--wait`. It sends nothing until pesh says READY: before that, the port
     may be the console of the firmware or boot loader (edk2 reads keystrokes from it).
- **Commands hang until the timeout**: something waits for input or a window (see "No console"). Cancel is
  automatic. Run it in the background with `start ""` and poll its log instead.
- **A transfer was interrupted**: just run the next command; the new session aborts the old transfer and the
  guest deletes a partial upload. `-v` shows resends and dropped frames. Many of them mean a lossy port, and
  frames shrink automatically while they get lost.
- **Garbage in the output**: pass the right `--encoding` (the guest's OEM code page is in the `--wait` line), or
  use `--raw`.
- **Files you added to a boot.wim can't be read in WinPE**: see the wimlib warning above.

## Changing or rebuilding pesh
```sh
python3 -I $SKILL/guest/build.py --test     # host unit test of frame/link + both mingw builds into guest/bin/
python3 -I -m unittest discover -s $SKILL/scripts/tests   # host side, against a fake guest, also on a lossy line
```
Needs `x86_64-w64-mingw32-g++` and `i686-w64-mingw32-g++` (`brew install mingw-w64`). The guest layers are
`frame` (COBS + CRC-32) → `link` (sessions, acknowledgements, timeouts) → `operations` (exec/get/put) → `main`/`ports`.
The host mirrors them in `scripts/vmshlib/`. If you change the wire format, bump the protocol version on both sides
(`protocol.hpp`, `protocol.py`) and keep the golden frame in both tests in step.
