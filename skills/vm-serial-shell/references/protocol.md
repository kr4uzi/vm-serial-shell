# vmsh/pesh wire protocol, version 2

Read this only to write another client, change the protocol, or debug at the byte level (`vmsh.py --trace`
prints every frame). Code: `guest/src/{protocol.hpp,frame.cpp,link.cpp,operations.cpp}`,
`scripts/vmshlib/{protocol.py,link.py,operations.py}`. Tests: `guest/tests/link_test.cpp` (both sides share
its golden frame), `scripts/tests/`.

## Why it looks like this
The emulated 16550 has no flow control. Parallels drops what overflows the guest's buffer (an unacknowledged 200 KB
upload lost data in the old line protocol); QEMU doesn't drop, but feeds the guest only about 10-15 KB/s.
The protocol tolerates loss and corruption in either direction:

| Concern | Answer |
| --- | --- |
| a lost or flipped byte | every frame has a CRC-32; a bad frame is dropped and resent |
| finding the next frame after damage | COBS framing: 0x00 occurs only as a frame boundary |
| overflowing the receiver | stop-and-wait: at most one unacknowledged message frame per direction |
| a slow port | the retransmission timeout is measured (Jacobson/Karn), so a 4 KB frame that takes 0.4 s is not resent early |
| a noisy line | frame size adapts: halved on every resend (down to 256 bytes), +256 per frame that got through first time |
| a client that died mid-operation | the next client's HELLO (new nonce) aborts it; the guest also gives up after 60 s without acknowledgements |
| host and guest from different versions | HELLO/HELLO_ACK carry `proto=`; vmsh refuses a mismatch with a clear message |
| a host that connects while the VM is still in firmware | `--wait` sends nothing until the guest's READY: before pesh runs, the port can be the console of the firmware or the boot loader (edk2 reads keystrokes from it) |
| binary data | payloads are raw bytes (no base64); COBS costs about 0.4 % |

## Frames
```
0x00  COBS( type u8 | seq u8 | payload | CRC-32 u32 little endian over type..payload )  0x00
```
CRC-32 is zlib's (`zlib.crc32`, polynomial 0xEDB88320, init and final XOR 0xFFFFFFFF). The leading 0x00 ends any
partial frame left by damage. Golden vector: `EXEC`, seq 7, payload `echo\0hi` encodes to
`000758076563686f076869e503e52100`.

Types below `'A'` (0x41) are link frames: not sequenced, never acknowledged.

| Type | Value | From | Payload |
| --- | --- | --- | --- |
| HELLO | 1 | host | nonce u32, then `key=value\n` text (`proto=2`, `client=vmsh`) |
| HELLO_ACK | 2 | guest | the host's nonce u32, then `proto`, `version`, `arch`, `port`, `oemcp`, `acp`, `computer`, `winpe`, `link` (stats) |
| ACK | 3 | both | none; seq = the message frame acknowledged |
| PING | 4 | host | anything; answered by PONG with the same seq and payload |
| PONG | 5 | guest | |
| READY | 6 | guest | the same `key=value` text as HELLO_ACK; sent every 2 s while the host has been silent for 2 s and nothing is queued |

Messages (sequenced, acknowledged):

| Type | Char | From | Payload |
| --- | --- | --- | --- |
| EXEC | `X` | host | UTF-8 command line, run as `cmd.exe /d /s /c "<line>"` |
| GET | `G` | host | UTF-8 path |
| PUT | `P` | host | size u64, UTF-8 path |
| DATA | `D` | both | file bytes |
| END | `E` | both | CRC-32 u32 of the whole file |
| CANCEL | `C` | host | none |
| OUTPUT | `O` | guest | command output bytes, in the guest's OEM code page |
| SIZE | `S` | guest | size u64 of the file a GET sends |
| RESULT | `R` | guest | u32: exit code (EXEC) or Windows error (GET/PUT/CANCEL; 0 = success) |

## Link rules (both directions)
- Each side numbers its message frames from 0 (u8, wrapping). The receiver delivers seq == expected and ACKs it;
  a repeat of the previous seq is ACKed again but not delivered (its ACK was lost); anything else is ignored.
- The sender keeps one message frame in flight and resends it after the retransmission timeout:
  `srtt + max(4·rttvar, 10 ms)` clamped to 0.2-10 s, initially 1 s, measured only on frames that were not resent
  (Karn), doubled per resend of the same frame, back to the estimate after its ACK.
- The guest produces the next piece of output or file data only when its queue is empty, cut at its current
  frame size, so a backlog of big frames never forms.
- Waiting: a host that does not know whether pesh runs yet (`--wait`) listens for READY before sending anything.
- Session: the host sends HELLO (same nonce on every resend, once a second) until a HELLO_ACK with its nonce
  arrives. A HELLO with a nonce the guest is not in session with aborts the current operation (kills the
  command's job object, deletes a partial upload) and resets both sequence numbers. Message frames outside a
  session are ignored.
- Keepalive: while waiting, the host sends PING after 5 s of silence and gives up after 60 s without any frame.
  The guest aborts the operation and leaves the session when a message frame stays unacknowledged for 60 s.

## Operations (one at a time; a second one gets RESULT 170 = busy)
- **EXEC** → OUTPUT\* → RESULT(exit code). The command runs in a job object; stdin is NUL; stdout and stderr share
  one pipe. When cmd exits, the output already in the pipe is sent and RESULT follows, even if a background
  program it started (`start`) still holds the pipe; that program keeps running.
- **GET** → SIZE → DATA\* → END(crc) → RESULT(0), or RESULT(error) at any point.
- **PUT** → DATA\* → END(crc) → RESULT. The guest writes the target in place (no temporary file and rename:
  renamed files on a WinPE X: drive can't be opened) and deletes it on any failure; a RESULT(error) can arrive
  early (cannot create the file, disk full), and the host stops sending then. 23 = size or CRC mismatch.
- **CANCEL** → RESULT(1223) if an operation was running (killed, partial upload deleted), else nothing. vmsh sends
  it on timeout/Ctrl-C/SIGTERM; if its own send was interrupted, it uses a new HELLO instead.
