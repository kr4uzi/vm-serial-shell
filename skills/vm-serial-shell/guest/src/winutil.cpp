#include "winutil.hpp"

namespace pesh {
	std::wstring widen(const std::string& utf8)
	{
		if (utf8.empty())
			return {};
		int n = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), nullptr, 0);
		std::wstring wide(n, L'\0');
		MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), wide.data(), n);
		return wide;
	}

	std::wstring system_dir()
	{
		wchar_t dir[MAX_PATH];
		auto n = GetSystemDirectoryW(dir, MAX_PATH);
		return std::wstring(dir, n < MAX_PATH ? n : 0);
	}

	bool is_winpe()
	{
		HKEY key;
		if (RegOpenKeyExA(HKEY_LOCAL_MACHINE, "SYSTEM\\CurrentControlSet\\Control\\MiniNT", 0, KEY_READ, &key) != ERROR_SUCCESS)
			return false;
		RegCloseKey(key);
		return true;
	}

	std::string capture(const std::wstring& program, std::wstring command_line)
	{
		SECURITY_ATTRIBUTES inherit{ sizeof inherit, nullptr, TRUE };
		HANDLE read_raw, write_raw;
		if (!CreatePipe(&read_raw, &write_raw, &inherit, 0))
			return {};
		Handle read_end(read_raw), write_end(write_raw);
		SetHandleInformation(read_end.get(), HANDLE_FLAG_INHERIT, 0);
		STARTUPINFOW startup{};
		startup.cb = sizeof startup;
		startup.dwFlags = STARTF_USESTDHANDLES;
		startup.hStdOutput = write_end.get();
		startup.hStdError = write_end.get();
		PROCESS_INFORMATION info{};
		auto started = CreateProcessW(program.c_str(), command_line.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW,
		                              nullptr, nullptr, &startup, &info);
		write_end.reset();
		if (!started)
			return {};
		Handle process(info.hProcess), thread(info.hThread);
		std::string out;
		char buffer[4096];
		DWORD read = 0;
		while (ReadFile(read_end.get(), buffer, sizeof buffer, &read, nullptr) && read)
			out.append(buffer, read);
		WaitForSingleObject(process.get(), INFINITE);
		return out;
	}
}
