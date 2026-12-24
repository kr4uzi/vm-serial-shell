// Small Win32 helpers.
#pragma once
#include <windows.h>
#include <string>

namespace pesh {
	std::wstring widen(const std::string& utf8);
	std::wstring system_dir();  // e.g. X:\Windows\System32
	bool is_winpe();            // HKLM\SYSTEM\CurrentControlSet\Control\MiniNT exists

	// runs a program to the end and returns its output (stdout and stderr); "" if it can't start
	std::string capture(const std::wstring& program, std::wstring command_line);

	// a handle closed when it goes out of scope
	class Handle {
	public:
		Handle() = default;
		explicit Handle(HANDLE h) : h_(h == INVALID_HANDLE_VALUE ? nullptr : h) {}
		Handle(const Handle&) = delete;
		Handle& operator=(const Handle&) = delete;
		Handle(Handle&& other) noexcept : h_(other.release()) {}
		Handle& operator=(Handle&& other) noexcept
		{
			reset(other.release());
			return *this;
		}
		~Handle() { reset(); }

		HANDLE get() const { return h_; }
		explicit operator bool() const { return h_ != nullptr; }
		HANDLE release()
		{
			auto h = h_;
			h_ = nullptr;
			return h;
		}
		void reset(HANDLE h = nullptr)
		{
			if (h_)
				CloseHandle(h_);
			h_ = h == INVALID_HANDLE_VALUE ? nullptr : h;
		}

	private:
		HANDLE h_ = nullptr;
	};
}
