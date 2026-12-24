// pesh: the guest side of vmsh, a command channel over an emulated serial port into a Windows VM (WinPE/WinRE or full
// Windows). Win32 API only, one thread, no window.
//
//   pesh.exe [port]     port: COM1 (default), COM2, ... or \\.\COMn
//
// WinPE: start it so that it does not block winpeshl, e.g. first in winpeshl.ini [LaunchApps]:
//   %SYSTEMROOT%\System32\cmd.exe, /c start "" X:\pesh\pesh.exe
// Protocol: references/protocol.md. Layers: frame (COBS + CRC-32), link (sessions, acknowledged messages),
// operations (exec, get, put), ports (opening COMn, WinPE's unnamed ports).
#include "link.hpp"
#include "operations.hpp"
#include "ports.hpp"
#include "protocol.hpp"
#include <windows.h>

namespace {
	constexpr char version[] = "2.0";
#if defined(_M_X64) || defined(__x86_64__)
	constexpr char arch[] = "x64";
#else
	constexpr char arch[] = "x86";
#endif

	void write_all(HANDLE port, const std::string& bytes)
	{
		auto* p = bytes.data();
		auto left = static_cast<DWORD>(bytes.size());
		while (left) {
			DWORD written = 0;
			if (!WriteFile(port, p, left, &written, nullptr) || !written) {
				DWORD errors = 0;
				ClearCommError(port, &errors, nullptr);
				return;  // lost: the other side resends or times out
			}
			p += written;
			left -= written;
		}
	}

	std::string info(const std::string& port_name)
	{
		char computer[MAX_COMPUTERNAME_LENGTH + 1] = "";
		DWORD size = sizeof computer;
		GetComputerNameA(computer, &size);
		bool winpe = pesh::is_winpe();
		return "proto=" + std::to_string(pesh::protocol::version) + "\nversion=" + version + "\narch=" + arch +
		       "\nport=" + port_name + "\noemcp=" + std::to_string(GetOEMCP()) + "\nacp=" + std::to_string(GetACP()) +
		       "\ncomputer=" + computer + "\nwinpe=" + (winpe ? "1" : "0") + "\n";
	}
}

int main(int argc, char** argv)
{
	std::string port_name = argc > 1 ? argv[1] : "COM1";
	if (port_name.rfind("\\\\.\\", 0) == 0)
		port_name.erase(0, 4);
	HANDLE port = pesh::open_port(port_name);
	HANDLE* current = &port;  // the port can be reopened; the write callback goes through this

	pesh::Operations* operations = nullptr;
	pesh::Link link({
		[current](const std::string& bytes) { write_all(*current, bytes); },
		[&operations](uint8_t type, const std::string& payload) { operations->deliver(type, payload); },
		[&operations] { operations->abort(); },
		[port_name] { return info(port_name); },
	});
	pesh::Operations ops(link);
	operations = &ops;

	char buffer[8192];
	int failures = 0;
	for (;;) {
		DWORD read = 0;
		if (ReadFile(port, buffer, sizeof buffer, &read, nullptr)) {
			failures = 0;
			link.receive(buffer, read, GetTickCount64());
		} else {
			DWORD errors = 0;
			ClearCommError(port, &errors, nullptr);  // e.g. an overrun: that frame fails its CRC and is sent again
			Sleep(10);
			if (++failures == 300) {  // 3 s of nothing but errors: the device went away (restarted?): open it again
				CloseHandle(port);
				port = pesh::open_port(port_name);
				failures = 0;
			}
		}
		// the next piece of output or file data only when the last one is acknowledged: it is cut at the link's
		// current chunk size, which shrinks while frames get lost
		if (link.queued() == 0)
			ops.step();
		link.tick(GetTickCount64());
	}
}
