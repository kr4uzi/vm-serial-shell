---
name: vm-serial-shell
description: Run commands in, read logs from, and copy files into or out of a Windows VM (WinPE/WinRE boot images or full Windows) over an emulated serial port, from a Mac or Linux host, for Parallels Desktop and QEMU. Use it whenever an agent has to drive or inspect a Windows guest that has no network, no shared folders and no guest tools (no Parallels Tools, no qemu-guest-agent, so no prlctl exec), typically WinPE/WinRE/DaRT test images, recovery or setup environments, PXE-booted images, or a VM you'd otherwise automate with screenshots and typed keystrokes. Also use it to add a serial port to a Parallels or QEMU VM, to put the guest agent (pesh.exe) into a boot.wim/winpeshl.ini or a Windows install, or when vmsh.py, pesh.exe or a VM's com1.sock come up.
---

# vm-serial-shell: a command channel into Windows VMs over a serial port

Two programs, our own code (no third-party binaries):
- **pesh.exe** (guest): C++/Win32 only, static, no window. Opens COM1 (or the port you give it), runs commands
  with `cmd.exe`, sends files, receives files. Runs on Windows 7 SP1 through 11 and WinPE 3.1 (DaRT 7) through
  current WinRE, x64 and x86: it needs only `msvcrt.dll`, never the Universal CRT.
- **vmsh.py** (host): stdlib Python 3, macOS or Linux. Talks to the VM's serial port through the Unix socket
  (or TCP port) that Parallels or QEMU puts it on.

The protocol is framed, checksummed and acknowledged (`references/protocol.md`), because emulated serial ports
have no flow control: Parallels drops what overflows. A lost or damaged frame is sent again; nothing gets lost.

Run the host commands in a local session on the Mac or Linux machine with access to the VM's serial socket.
Installing the plugin in a cloud chat alone gives it no access to that socket. If the host is unavailable,
give the user the commands to run there. Keep the socket private because guest commands can run as SYSTEM.

Set `SKILL` to the absolute directory containing **this** `SKILL.md` from the active skill's path. In a checkout
it's `skills/vm-serial-shell` under the repository root. An installed plugin can be elsewhere.
```
$SKILL/scripts/vmsh.py           host tool (package: scripts/vmshlib/, tests: scripts/tests/)
$SKILL/guest/bin/x64/pesh.exe    guest agent for 64-bit Windows/WinPE
$SKILL/guest/bin/x86/pesh.exe    guest agent for 32-bit Windows/WinPE (also runs under WOW64 in full Windows)
$SKILL/guest/start.cmd           starts pesh in the background: the winpeshl.ini entry for WinPE images
$SKILL/guest/install-task.cmd    installs pesh in a full Windows as a boot-time scheduled task
$SKILL/guest/fetch.py            downloads the prebuilt binaries of the matching GitHub release into guest/bin/
$SKILL/guest/src/, build.py      sources and the build (mingw-w64, msvcrt), tests/link_test.cpp
$SKILL/guest/pecheck.py, win7/   checks that a pesh.exe loads on Windows 7 (imports vs. Windows 7 SP1's exports)
$SKILL/references/protocol.md    wire protocol: read only to change it or write another client
```

**The guest binaries are not in the repository.** If the guest already runs pesh, skip this step.
To set up a new guest, get the binaries with
`python3 -I "$SKILL/guest/fetch.py"` (from the GitHub release, checksum-verified; built there by GitHub Actions from
`guest/src`), or build them with `python3 -I "$SKILL/guest/build.py"` (needs an msvcrt mingw-w64, see
"Changing or rebuilding pesh"). If the installation is read-only, pass `--out "$PWD/pesh-bin"` to either script
and use that directory in place of `$SKILL/guest/bin` below.

## Using it (the guest already runs pesh)
```sh
TARGET='my-vm'                     # replace with the VM name or socket
V() { python3 -I "$SKILL/scripts/vmsh.py" "$TARGET" "$@"; }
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
| QEMU 11.1 (hvf), WinRE 11 | 150-220 KB/s | 12-20 KB/s (QEMU's 16550 feeds a guest about one FIFO-full at a time) | 15-57 s (FAT disk or BIOS ISO) |
| QEMU, Windows 10 (task) | ~120 KB/s | ~12 KB/s | 30-47 s |
| QEMU (hvf), Windows 7 SP1 x64 (task; x86 pesh under WOW64 alike) | 155-165 KB/s | 12-24 KB/s | ~35 s after a reboot |
| QEMU (hvf, SeaBIOS), WinPE 3.1 x64 / x86, DaRT 7 x64 | 250-270 KB/s | 22-24 KB/s | 13-15 s from an idle host's BIOS ISO; minutes when the host is busy |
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
- Without pflash, QEMU boots SeaBIOS (BIOS). Windows 7 and WinPE 3.x need it (tested with `-machine q35`).

## Getting pesh into the guest
### WinPE / WinRE image (boot.wim)
pesh must start before anything else in `Windows\System32\winpeshl.ini`, in the background, so it doesn't block
winpeshl: put `guest/start.cmd` next to it (`X:\pesh\start.cmd`) and make that the first entry. Keep a foreground
program after it: WinPE reboots when the last LaunchApps entry exits.
```ini
[LaunchApps]
X:\pesh\start.cmd
%SYSTEMROOT%\System32\cmd.exe
```
- `X:\pesh\start.cmd, COM2` picks another port (one word, so WinPE 3.x passes it too; tested in DaRT 7 with `COM1`).
- WinPE 3.x (Windows 7, DaRT 7) passes only the **first word** of an entry's parameters (tested:
  `cmd.exe, /c start "" X:\pesh\pesh.exe` runs `cmd.exe /c` and pesh never starts; `cmd.exe, /k echo x` gives a
  bare prompt). `start.cmd` needs no parameters, so it works in every WinPE. From WinPE 10 on,
  `%SYSTEMROOT%\System32\cmd.exe, /c start "" X:\pesh\pesh.exe` works too.
- DaRT 7: keep its own entries after it (`%windir%\system32\netstart.exe,-prompt`,
  `%SYSTEMDRIVE%\sources\recovery\recenv.exe`).
- Windows 7's Setup `boot.wim`: boot index 2 (Windows Setup); index 1 stops with "actual SYSTEMROOT directory
  (X:\windows) is different from the configured one".

Write the file as ASCII with CRLF line ends. Use `bin/x86/pesh.exe` for a 32-bit WinPE: the x86 build does
**not** run on a 64-bit WinRE ("side-by-side configuration is incorrect"; its WOW64 is incomplete).

**With wimlib (macOS/Linux; tested):**
```sh
cp clean/boot.wim work/boot.wim                     # always start from a clean copy
cat > update.txt <<EOF
add $SKILL/guest/bin/x64/pesh.exe /pesh/pesh.exe
add $SKILL/guest/start.cmd /pesh/start.cmd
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
mkdir C:\mnt\pesh & copy pesh.exe C:\mnt\pesh\ & copy start.cmd C:\mnt\pesh\ & copy winpeshl.ini C:\mnt\Windows\System32\
dism /Unmount-Wim /MountDir:C:\mnt /Commit
```

Bootable media:
- On Windows, `oscdimg` makes an ISO.
- On a Mac, `hdiutil makehybrid ... -eltorito-platform 0xEF` produced an ISO that edk2 did **not** boot.
- For BIOS (SeaBIOS; Windows 7 and WinPE 3.x need it), `hdiutil makehybrid` with the media's El Torito loader
  works (tested with Windows 7 SP1 and Windows 11 media, WinPE 3.1, DaRT 7 and WinRE 11). `media/` holds
  `bootmgr`, `boot/` (without `bootfix.bin`, the "press any key" prompt) and `sources/boot.wim`:
  ```sh
  hdiutil makehybrid -iso -joliet -eltorito-boot media/boot/etfsboot.com -no-emul-boot -boot-load-size 8 -o pe.iso media
  # QEMU: -machine q35 -drive file=pe.iso,media=cdrom,if=none,id=cd0,readonly=on -device ide-cd,drive=cd0,bus=ide.0 -boot d
  ```
- For QEMU, this works (tested): a raw FAT32 disk with the media files, booted as a UEFI hard disk:
  ```sh
  mkfile -n 1200m pe.img
  DEV=$(hdiutil attach -imagekey diskimage-class=CRawDiskImage -nomount pe.img | head -1 | awk '{print $1}')
  diskutil eraseDisk FAT32 PESH MBR $DEV   # mounts at /Volumes/PESH
  cp -R media/ /Volumes/PESH/              # boot/ efi/ bootmgr bootmgr.efi sources/boot.wim
  hdiutil detach $DEV
  # QEMU: -drive if=none,id=d0,file=pe.img,format=raw -device ide-hd,drive=d0,bus=ide.0,bootindex=0
  ```

In WinPE (3.1 as well as 10 and 11) the serial ports run but have no COM names: setup's class installer never
runs, so serial.sys creates no COMn. pesh handles this. If its port is still missing after 3 s, it names every
unnamed port (COM1, COM2, ... in the order of ACPI\PNP0501\1, \2): it writes the PortName value and links the DOS
name COMn to the device (`DefineDosDevice`), without restarting it. This happens only in WinPE, and ports that
already have a name are left alone. Other programs can then open `COM1` too, but it isn't listed in
`HARDWARE\DEVICEMAP\SERIALCOMM` (`mode com1` says "Illegal device name"). A restart is no option: in WinPE 3.1 a
restarted serial port stays stopped until the next boot (problem 38).

### Full Windows (tested on Windows 7 SP1 and Windows 10 22H2 in QEMU)
Copy `guest/bin/x64/pesh.exe` (or x86) and `guest/install-task.cmd` into the guest: through the image, an ISO,
`prlctl exec` while Parallels Tools exist, or anything else you have. Then run, as administrator:
```bat
install-task.cmd C:\path\with\pesh.exe COM1
```
- It copies pesh to `%ProgramData%\pesh` and creates the scheduled task `pesh`: at boot, as SYSTEM, highest
  privileges, before anyone logs on. It removes the 72-hour run limit and the battery conditions (through the Task
  Scheduler's COM interface from PowerShell 2.0 on: Windows 7 through 11). It also starts the task right away.
- Measured: answers 30-47 s after power-on (Windows 10), about 35 s after a reboot (Windows 7).
- The x86 pesh runs under WOW64 in a 64-bit Windows; its commands are 32-bit `cmd.exe`, so `System32` paths
  are redirected to `SysWOW64` (use `%SystemRoot%\Sysnative\...` for the 64-bit files). Prefer the x64 build.
- Remove it with `schtasks /end /tn pesh & schtasks /delete /tn pesh /f`.
- A Run key (`HKLM\...\Run`) would also work, but only after a logon and in that user's session (untested).

## Troubleshooting
- **`pesh did not answer` / exit 125**, in order:
  1. Is the VM running, and is the socket the one in its config (`prlctl list -i`, `ps` for QEMU)?
  2. Did pesh start? Take a screenshot (`prlctl capture VM --file x.png`; QEMU: QMP `screendump`) and check
     winpeshl.ini. WinPE 3.x (Windows 7, DaRT 7): start it through `start.cmd`, not `cmd.exe, /c start ...`
     (see above). `X:\Windows\System32\winpeshl.log` shows what winpeshl launched, with which command line.
  3. Does the binary load at all? `python3 -I "$SKILL/guest/pecheck.py" "$SKILL"/guest/bin/*/pesh.exe`: a pesh that
     imports the Universal CRT (`api-ms-win-crt-*.dll`, e.g. built with Homebrew's mingw-w64) doesn't start on
     Windows 7 or WinPE 3.x, and nothing tells you so on the serial port.
  4. Is another client connected? Only one is served; a second one hangs. Stop the other vmsh.
  5. Is the guest's pesh older? Protocol 1 (the old line protocol) never answers; vmsh reports any other
     protocol mismatch explicitly.
  6. Boot or firmware still running? Use `--wait`. It sends nothing until pesh says READY: before that, the port
     may be the console of the firmware or boot loader (edk2 reads keystrokes from it).
- **Commands hang until the timeout**: something waits for input or a window (see "No console"). Cancel is
  automatic. Run it in the background with `start ""` and poll its log instead.
- **A transfer was interrupted**: just run the next command; the new session aborts the old transfer and the
  guest deletes a partial upload. `-v` shows resends and dropped frames. Many of them mean a lossy port, and
  frames shrink automatically while they get lost.
- **Garbage in the output**: pass the right `--encoding` (the guest's OEM code page is in the `--wait` line), or
  use `--raw`.
- **Files you added to a boot.wim can't be read in WinPE**: see the wimlib warning above.
- **Windows 7 / WinPE 3.x specifics**:
  - A cancel stops the command and everything it started through a job object. Windows 7 can't nest jobs: if
    whatever started pesh put it into a job, pesh starts commands outside that job when it allows breakaway, and
    otherwise a cancel stops only `cmd.exe` (its children keep running). Neither install-task.cmd's task nor
    WinPE puts pesh into a job (checked).
  - WinPE 3.1 has no `tasklist`, `sc`, `pnputil` or PowerShell; bring your own tools with `--put`.
  - QEMU under hvf: reading the screen of a Windows 7 guest (QMP `screendump`) can abort QEMU; use TCG
    (`accel=tcg`) when you need screenshots.

## Changing or rebuilding pesh
```sh
python3 -I "$SKILL/guest/build.py" --test     # host unit test of frame/link + both mingw builds into guest/bin/
python3 -I -m unittest discover -s "$SKILL/scripts/tests"   # host side, against a fake guest, also on a lossy line
```
**Toolchain:** the binaries must use `msvcrt.dll`, not the Universal CRT, or they don't start on Windows 7 and
WinPE 3.x. build.py takes the first msvcrt toolchain of `--toolchain DIR`, the llvm-mingw in its cache
(`~/.cache/vm-serial-shell`, `--cache DIR`) and `x86_64-w64-mingw32-g++`/`i686-w64-mingw32-g++` on PATH, and
stops with an explanation if there is only a UCRT one.
- Debian/Ubuntu: `apt install g++-mingw-w64-x86-64-posix g++-mingw-w64-i686-posix` targets msvcrt (CI uses it).
- macOS: Homebrew's `mingw-w64` targets the UCRT and is refused. Run `build.py --fetch-toolchain` once: it downloads
  llvm-mingw (pinned release and SHA-256, about 210 MB) and puts its macOS compiler together with the target
  libraries of its msvcrt release (llvm-mingw publishes macOS builds only for the UCRT), about 630 MB in the cache.

After building, build.py runs `pecheck.py`: every DLL and function the binaries import must be in `guest/win7/`,
the exports of Windows 7 SP1's own DLLs (taken from WinPE 3.1, 6.1.7601.17514, without updates); CI runs it too.
The headers are limited to Windows 7 (`_WIN32_WINNT=0x0601`), so a newer API is already a compile error. To allow
another system DLL, add its exports from a Windows 7 SP1 copy: `pecheck.py --exports X.dll`.

The guest layers are
`frame` (COBS + CRC-32) → `link` (sessions, acknowledgements, timeouts) → `operations` (exec/get/put) → `main`/`ports`.
The host mirrors them in `scripts/vmshlib/`. If you change the wire format, bump the protocol version on both sides
(`protocol.hpp`, `protocol.py`) and keep the golden frame in both tests in step.
