// What the host asks for: run a command, send a file, receive a file. One operation at a time; the main loop calls
// step() whenever the link has room, so data is produced only as fast as the host acknowledges it.
#pragma once
#include "link.hpp"
#include "winutil.hpp"
#include <cstdint>
#include <string>

namespace pesh {
	class Operations {
	public:
		explicit Operations(Link& link) : link_(link) {}

		void deliver(uint8_t type, const std::string& payload);  // a message from the host
		void step();                                              // more output or file data, or the end
		void abort();                                             // stop without a result (new host, host gone)
		bool busy() const { return state_ != State::idle; }

	private:
		enum class State { idle, exec, get, put };

		void result(uint32_t code);
		uint32_t start_exec(const std::string& command);
		void step_exec();
		uint32_t start_get(const std::string& path);
		void step_get();
		uint32_t start_put(const std::string& payload);
		void put_data(const std::string& data);
		void put_end(const std::string& payload);

		Link& link_;
		State state_ = State::idle;
		// exec
		Handle job_, process_, pipe_;
		bool exited_ = false;
		unsigned long drain_left_ = 0;
		// get, put
		Handle file_;
		std::wstring path_;
		uint64_t size_ = 0, done_ = 0;
		uint32_t crc_ = 0;
	};
}
