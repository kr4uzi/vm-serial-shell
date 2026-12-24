// The wire protocol shared with the host (scripts/vmshlib/protocol.py); described in references/protocol.md.
// Portable: no Windows headers, so the frame and link layers can be tested on the host.
#pragma once
#include <cstddef>
#include <cstdint>

namespace pesh::protocol {
	constexpr int version = 2;

	// link frames: not sequenced, never acknowledged
	constexpr uint8_t HELLO = 1;      // host: nonce u32 + "key=value\n" text
	constexpr uint8_t HELLO_ACK = 2;  // guest: the host's nonce u32 + "key=value\n" text (proto, version, arch, ...)
	constexpr uint8_t ACK = 3;        // seq = the message frame acknowledged
	constexpr uint8_t PING = 4;       // host, while it waits; answered by PONG with the same seq and payload
	constexpr uint8_t PONG = 5;
	constexpr uint8_t READY = 6;      // guest, every ready_ms while the host is silent: "key=value\n" text as in HELLO_ACK.
	                                  // A waiting host listens for it before it sends anything: until pesh runs, the
	                                  // port may belong to the firmware's or a boot loader's console, which would take
	                                  // the host's bytes as keystrokes

	// messages: sequenced per direction, sent stop-and-wait, acknowledged by ACK
	constexpr uint8_t EXEC = 'X';     // host: UTF-8 command line for cmd.exe
	constexpr uint8_t GET = 'G';      // host: UTF-8 path
	constexpr uint8_t PUT = 'P';      // host: size u64 + UTF-8 path
	constexpr uint8_t DATA = 'D';     // both: file bytes (upload or download)
	constexpr uint8_t END = 'E';      // both: CRC-32 u32 of the whole file
	constexpr uint8_t CANCEL = 'C';   // host: stop the current operation (answered by RESULT 1223)
	constexpr uint8_t OUTPUT = 'O';   // guest: command output bytes (the guest's OEM code page)
	constexpr uint8_t SIZE = 'S';     // guest: size u64 of the file a GET sends
	constexpr uint8_t RESULT = 'R';   // guest: u32, the exit code of a command or the Windows error of an operation

	constexpr bool is_message(uint8_t type) { return type >= 'A'; }

	constexpr size_t chunk = 4096;          // data bytes per frame the guest sends, at most
	constexpr size_t min_chunk = 256;       // ... and at least: halved on every resend, +256 per clean frame
	constexpr size_t max_encoded = 70000;   // a longer frame is garbage (the host sends at most 64 KiB of data)
	// resend an unacknowledged message after the retransmission timeout: estimated from the round trips of frames
	// that were not resent (Jacobson/Karn, as TCP), doubled on each resend of the same frame. A slow port (QEMU feeds a guest about
	// 10-15 KB/s) needs longer than a fixed timeout would give a 4 KB frame.
	constexpr uint64_t initial_rto_ms = 1000, min_rto_ms = 200, max_rto_ms = 10000;
	constexpr uint64_t give_up_ms = 60000;  // the host is gone if it acknowledges nothing for this long
	constexpr uint64_t ready_ms = 2000;     // READY when the host has sent nothing for this long
}
