#include "operations.hpp"
#include "protocol.hpp"
#include <algorithm>

namespace pesh {
	using namespace protocol;

	void Operations::result(uint32_t code)
	{
		std::string payload;
		put_u32(payload, code);
		link_.send(RESULT, payload);
	}

	void Operations::abort()
	{
		switch (state_) {
		case State::exec:
			// the command and everything it started; TerminateProcess if the job could not be set up
			if (job_)
				TerminateJobObject(job_.get(), ERROR_CANCELLED);
			else if (process_)
				TerminateProcess(process_.get(), ERROR_CANCELLED);
			job_.reset();
			process_.reset();
			pipe_.reset();
			break;
		case State::put:  // never leave a partial file behind
			file_.reset();
			DeleteFileW(path_.c_str());
			break;
		case State::get:
			file_.reset();
			break;
		case State::idle:
			break;
		}
		state_ = State::idle;
	}

	void Operations::deliver(uint8_t type, const std::string& payload)
	{
		if (type == CANCEL) {
			if (busy()) {
				abort();
				result(ERROR_CANCELLED);
			}
			return;
		}
		if (type == EXEC || type == GET || type == PUT) {
			if (busy()) {
				result(ERROR_BUSY);
				return;
			}
			uint32_t error = type == EXEC ? start_exec(payload) : type == GET ? start_get(payload) : start_put(payload);
			if (error)
				result(error);
			return;
		}
		if (state_ == State::put) {
			if (type == DATA)
				put_data(payload);
			else if (type == END)
				put_end(payload);
		}
		// anything else (e.g. data for an upload that already failed) is dropped
	}

	void Operations::step()
	{
		if (state_ == State::exec)
			step_exec();
		else if (state_ == State::get)
			step_get();
	}

	// "cmd.exe /d /s /c "<command>"": with /s, cmd strips exactly the outer quotes, so the command runs as given.
	// The command and what it starts go into a job object, so that a cancel stops them all. A program started in the
	// background (start "" prog) keeps running when the command ends normally: the job is closed, not terminated.
	uint32_t Operations::start_exec(const std::string& command)
	{
		SECURITY_ATTRIBUTES inherit{ sizeof inherit, nullptr, TRUE };
		HANDLE read_raw, write_raw;
		if (!CreatePipe(&read_raw, &write_raw, &inherit, 1 << 16))
			return GetLastError();
		Handle read_end(read_raw), write_end(write_raw);
		SetHandleInformation(read_end.get(), HANDLE_FLAG_INHERIT, 0);
		Handle input(CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &inherit, OPEN_EXISTING, 0, nullptr));

		STARTUPINFOW startup{};
		startup.cb = sizeof startup;
		startup.dwFlags = STARTF_USESTDHANDLES;
		startup.hStdInput = input.get();
		startup.hStdOutput = write_end.get();
		startup.hStdError = write_end.get();
		auto cmd = system_dir() + L"\\cmd.exe";
		auto line = L"cmd.exe /d /s /c \"" + widen(command) + L"\"";
		auto start = [&](DWORD flags, Handle& process, Handle& thread) {
			PROCESS_INFORMATION info{};
			if (!CreateProcessW(cmd.c_str(), line.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED | flags,
			                    nullptr, nullptr, &startup, &info))
				return false;
			process.reset(info.hProcess);
			thread.reset(info.hThread);
			return true;
		};
		Handle thread;
		if (!start(0, process_, thread))
			return GetLastError();
		job_.reset(CreateJobObjectW(nullptr, nullptr));
		if (job_ && !AssignProcessToJobObject(job_.get(), process_.get())) {
			// pesh runs in a job itself (whatever started it put it there; not install-task.cmd's task nor WinPE)
			// and the system can't nest jobs (Windows 7; 8 and later can): start the command outside pesh's job
			// instead, if that job allows breakaway. Else no job: a cancel then stops only cmd.exe, not what it
			// started.
			Handle process, again;
			if (start(CREATE_BREAKAWAY_FROM_JOB, process, again) && AssignProcessToJobObject(job_.get(), process.get())) {
				TerminateProcess(process_.get(), ERROR_CANCELLED);  // the first one, still suspended
				process_ = std::move(process);
				thread = std::move(again);
			} else {
				if (process)
					TerminateProcess(process.get(), ERROR_CANCELLED);
				job_.reset();
			}
		}
		ResumeThread(thread.get());
		pipe_ = std::move(read_end);
		exited_ = false;
		state_ = State::exec;
		return 0;
	}

	// sends the output as it comes. Once cmd has exited, sends what is in the pipe at that moment and finishes:
	// a program it left running in the background may hold the pipe open for much longer
	void Operations::step_exec()
	{
		DWORD available = 0;
		if (!PeekNamedPipe(pipe_.get(), nullptr, 0, nullptr, &available, nullptr))
			available = 0;
		if (!exited_ && WaitForSingleObject(process_.get(), 0) == WAIT_OBJECT_0) {
			exited_ = true;
			drain_left_ = available;
		}
		if (exited_)
			available = std::min<DWORD>(available, drain_left_);
		if (available) {
			std::string buffer(std::min<size_t>(available, link_.chunk()), '\0');
			DWORD read = 0;
			if (ReadFile(pipe_.get(), buffer.data(), static_cast<DWORD>(buffer.size()), &read, nullptr) && read) {
				buffer.resize(read);
				link_.send(OUTPUT, std::move(buffer));
				if (exited_)
					drain_left_ -= std::min<unsigned long>(drain_left_, read);
				return;
			}
		}
		if (exited_) {
			DWORD code = 0;
			GetExitCodeProcess(process_.get(), &code);
			job_.reset();
			process_.reset();
			pipe_.reset();
			state_ = State::idle;
			result(code);
		}
	}

	uint32_t Operations::start_get(const std::string& path)
	{
		file_.reset(CreateFileW(widen(path).c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
		                        nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
		LARGE_INTEGER size{};
		if (!file_ || !GetFileSizeEx(file_.get(), &size)) {
			auto error = GetLastError();
			file_.reset();
			return error;
		}
		std::string payload;
		put_u64(payload, static_cast<uint64_t>(size.QuadPart));
		link_.send(SIZE, payload);
		crc_ = 0;
		state_ = State::get;
		return 0;
	}

	void Operations::step_get()
	{
		std::string buffer(link_.chunk(), '\0');
		DWORD read = 0;
		if (!ReadFile(file_.get(), buffer.data(), static_cast<DWORD>(buffer.size()), &read, nullptr)) {
			auto error = GetLastError();
			file_.reset();
			state_ = State::idle;
			result(error);
			return;
		}
		if (read) {
			buffer.resize(read);
			crc_ = crc32(buffer.data(), read, crc_);
			link_.send(DATA, std::move(buffer));
			return;
		}
		file_.reset();
		state_ = State::idle;
		std::string end;
		put_u32(end, crc_);
		link_.send(END, end);
		result(0);
	}

	// written in place, without a temporary file and a rename: in WinPE, a file renamed on X: can't be opened
	uint32_t Operations::start_put(const std::string& payload)
	{
		if (payload.size() < 9)
			return ERROR_INVALID_PARAMETER;
		size_ = get_le(payload, 0, 8);
		path_ = widen(payload.substr(8));
		file_.reset(CreateFileW(path_.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, 0, nullptr));
		if (!file_)
			return GetLastError();
		done_ = 0;
		crc_ = 0;
		state_ = State::put;
		return 0;
	}

	void Operations::put_data(const std::string& data)
	{
		done_ += data.size();
		crc_ = crc32(data.data(), data.size(), crc_);
		DWORD written = 0;
		uint32_t error = 0;
		if (done_ > size_)
			error = ERROR_INVALID_DATA;
		else if (!WriteFile(file_.get(), data.data(), static_cast<DWORD>(data.size()), &written, nullptr))
			error = GetLastError();
		if (error) {
			abort();
			result(error);
		}
	}

	void Operations::put_end(const std::string& payload)
	{
		if (payload.size() == 4 && done_ == size_ && get_le(payload, 0, 4) == crc_) {
			file_.reset();
			state_ = State::idle;
			result(0);
		} else {
			abort();
			result(ERROR_CRC);
		}
	}
}
