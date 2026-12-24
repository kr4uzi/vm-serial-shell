// Opening the serial port, including WinPE's unnamed ports.
#pragma once
#include <windows.h>
#include <string>

namespace pesh {
	// opens and configures the port (name: "COM1" or "\\.\COM1"); waits until it can. In WinPE the ports exist
	// but have no COM name: when the port is still missing after 3 attempts, this names them once (name_ports).
	// A port that is busy (another program has it) is only waited for.
	HANDLE open_port(const std::string& name);

	// WinPE: serial.sys creates COMn only for a device with a PortName value, which setup's class installer (msports)
	// would write and WinPE never runs. Writes PortName for every serial port and restarts it with pnputil. The name
	// is the device's DosDeviceName if it has one, else COM1, COM2, ... in the order of the instance IDs
	// (ACPI\PNP0501\1, \2: the firmware's first and second port), so that two ports don't both become COM1.
	// Ports that already have a PortName are left alone: restarting a device breaks the handles open on it.
	void name_ports();
}
