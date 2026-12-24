#include "ports.hpp"
#include "winutil.hpp"
#include <algorithm>
#include <set>
#include <vector>

namespace pesh {
	void name_ports()
	{
		auto pnputil = system_dir() + L"\\pnputil.exe";
		auto devices = capture(pnputil, L"pnputil.exe /enum-devices /class Ports");
		std::vector<std::string> ids;
		size_t at = 0;
		while ((at = devices.find("Instance ID:", at)) != std::string::npos) {
			at += 12;
			auto begin = devices.find_first_not_of(" \t", at);
			if (begin == std::string::npos)
				break;
			auto end = devices.find_first_of("\r\n", begin);
			auto id = devices.substr(begin, end - begin);
			if (id.find("PNP040") == std::string::npos)  // PNP0400/PNP0401: printer ports
				ids.push_back(id);
		}
		std::sort(ids.begin(), ids.end());

		auto key_of = [](const std::string& id) { return "SYSTEM\\CurrentControlSet\\Enum\\" + id + "\\Device Parameters"; };
		auto value = [](const std::string& key, const char* name) {
			char text[64];
			DWORD size = sizeof text;
			return RegGetValueA(HKEY_LOCAL_MACHINE, key.c_str(), name, RRF_RT_REG_SZ, nullptr, text, &size) == ERROR_SUCCESS ? std::string(text) : std::string();
		};
		// ports that have a name keep it and are left alone: restarting a device breaks the handles open on it
		std::set<std::string> used;
		std::vector<std::string> unnamed;
		for (const auto& id : ids) {
			auto name = value(key_of(id), "PortName");
			if (name.empty())
				unnamed.push_back(id);
			else
				used.insert(name);
		}
		int next = 1;
		for (const auto& id : unnamed) {
			auto key = key_of(id);
			auto name = value(key, "DosDeviceName");
			if (name.empty() || used.count(name)) {
				while (used.count("COM" + std::to_string(next)))
					++next;
				name = "COM" + std::to_string(next);
			}
			used.insert(name);
			RegSetKeyValueA(HKEY_LOCAL_MACHINE, key.c_str(), "PortName", REG_SZ, name.c_str(), static_cast<DWORD>(name.size() + 1));
			capture(pnputil, L"pnputil.exe /restart-device \"" + widen(id) + L"\"");
		}
	}

	HANDLE open_port(const std::string& name)
	{
		auto path = name.rfind("\\\\.\\", 0) == 0 ? name : "\\\\.\\" + name;
		HANDLE port;
		bool named = false;
		for (int attempt = 1; (port = CreateFileA(path.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr)) == INVALID_HANDLE_VALUE; ++attempt) {
			// only for a port that does not exist (not one that is busy), only in WinPE, only once
			if (GetLastError() == ERROR_FILE_NOT_FOUND && attempt >= 3 && !named && is_winpe()) {
				name_ports();
				named = true;
			}
			Sleep(1000);
		}

		DCB dcb{};
		dcb.DCBlength = sizeof dcb;
		GetCommState(port, &dcb);
		dcb.BaudRate = CBR_115200;  // an emulated port ignores it; a real one needs the host to match
		dcb.ByteSize = 8;
		dcb.Parity = NOPARITY;
		dcb.StopBits = ONESTOPBIT;
		dcb.fBinary = TRUE;
		dcb.fOutxCtsFlow = FALSE;
		dcb.fOutxDsrFlow = FALSE;
		dcb.fDsrSensitivity = FALSE;
		dcb.fOutX = FALSE;
		dcb.fInX = FALSE;
		dcb.fNull = FALSE;
		dcb.fErrorChar = FALSE;
		dcb.fDtrControl = DTR_CONTROL_ENABLE;
		dcb.fRtsControl = RTS_CONTROL_ENABLE;
		dcb.fAbortOnError = FALSE;
		SetCommState(port, &dcb);
		SetupComm(port, 1 << 16, 1 << 16);
		PurgeComm(port, PURGE_RXCLEAR | PURGE_TXCLEAR);
		COMMTIMEOUTS timeouts{};  // a read returns as soon as bytes are there, or after 10 ms without any
		timeouts.ReadIntervalTimeout = MAXDWORD;
		timeouts.ReadTotalTimeoutMultiplier = MAXDWORD;
		timeouts.ReadTotalTimeoutConstant = 10;
		timeouts.WriteTotalTimeoutMultiplier = 1;  // a write never blocks for good (a frame that times out is resent)
		timeouts.WriteTotalTimeoutConstant = 5000;
		SetCommTimeouts(port, &timeouts);
		return port;
	}
}
