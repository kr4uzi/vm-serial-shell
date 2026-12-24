#include "ports.hpp"
#include "winutil.hpp"
#include <cfgmgr32.h>
#include <setupapi.h>
#include <algorithm>
#include <cstring>
#include <set>
#include <vector>

namespace pesh {
	namespace {
		// GUID_DEVCLASS_PORTS (devguid.h), defined here so that no GUID library is needed
		constexpr GUID ports_class = { 0x4d36e978, 0xe325, 0x11ce, { 0xbf, 0xc1, 0x08, 0x00, 0x2b, 0xe1, 0x03, 0x18 } };

		// the COM name for a port that serial.sys runs without one: a DOS device name (\GLOBAL??\COMn, since pesh
		// runs as SYSTEM) for the port's physical device object; an open goes to the top of its device stack, to
		// serial.sys. No restart of the device: in WinPE 3.x (Windows 7) a restarted serial port does not come back
		// (problem 38, "a previous instance of the driver is still in memory") until the next boot.
		void link(HDEVINFO set, SP_DEVINFO_DATA& device, const std::string& name)
		{
			wchar_t pdo[MAX_PATH];
			if (SetupDiGetDeviceRegistryPropertyW(set, &device, SPDRP_PHYSICAL_DEVICE_OBJECT_NAME, nullptr,
			                                      reinterpret_cast<BYTE*>(pdo), sizeof pdo, nullptr))
				DefineDosDeviceW(DDD_RAW_TARGET_PATH, widen(name).c_str(), pdo);
		}
	}

	void name_ports()
	{
		HDEVINFO set = SetupDiGetClassDevsW(&ports_class, nullptr, nullptr, DIGCF_PRESENT);
		if (set == INVALID_HANDLE_VALUE)
			return;
		std::vector<std::pair<std::string, SP_DEVINFO_DATA>> ports;  // instance ID, device
		SP_DEVINFO_DATA device{};
		device.cbSize = sizeof device;
		for (DWORD i = 0; SetupDiEnumDeviceInfo(set, i, &device); ++i) {
			char id[MAX_DEVICE_ID_LEN];
			if (SetupDiGetDeviceInstanceIdA(set, &device, id, sizeof id, nullptr) && !strstr(id, "PNP040"))  // PNP0400/PNP0401: printer ports
				ports.emplace_back(id, device);
		}
		std::sort(ports.begin(), ports.end(), [](const auto& a, const auto& b) { return a.first < b.first; });

		auto key_of = [](const std::string& id) { return "SYSTEM\\CurrentControlSet\\Enum\\" + id + "\\Device Parameters"; };
		auto value = [](const std::string& key, const char* name) {
			char text[64];
			DWORD size = sizeof text;
			return RegGetValueA(HKEY_LOCAL_MACHINE, key.c_str(), name, RRF_RT_REG_SZ, nullptr, text, &size) == ERROR_SUCCESS ? std::string(text) : std::string();
		};
		// ports that have a name keep it and are left alone
		std::set<std::string> used;
		std::vector<std::pair<std::string, SP_DEVINFO_DATA>*> unnamed;
		for (auto& port : ports) {
			auto name = value(key_of(port.first), "PortName");
			if (name.empty())
				unnamed.push_back(&port);
			else
				used.insert(name);
		}
		int next = 1;
		for (auto* port : unnamed) {
			auto key = key_of(port->first);
			auto name = value(key, "DosDeviceName");
			if (name.empty() || used.count(name)) {
				while (used.count("COM" + std::to_string(next)))
					++next;
				name = "COM" + std::to_string(next);
			}
			used.insert(name);
			RegSetKeyValueA(HKEY_LOCAL_MACHINE, key.c_str(), "PortName", REG_SZ, name.c_str(), static_cast<DWORD>(name.size() + 1));
			link(set, port->second, name);
		}
		SetupDiDestroyDeviceInfoList(set);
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
