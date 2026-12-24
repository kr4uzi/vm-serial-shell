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
}
