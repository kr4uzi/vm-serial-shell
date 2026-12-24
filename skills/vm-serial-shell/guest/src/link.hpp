// The guest's end of the link: sessions (HELLO), acknowledged messages in order, keepalive. Portable C++: bytes go
// out through a callback and time comes in as a parameter, so it is tested on the host (tests/link_test.cpp).
#pragma once
#include "frame.hpp"
#include "protocol.hpp"
#include <cstdint>
#include <deque>
#include <functional>
#include <string>

namespace pesh {
	class Link {
	public:
		struct Callbacks {
			std::function<void(const std::string&)> write;                   // bytes to the port
			std::function<void(uint8_t, const std::string&)> deliver;        // a message from the host, once, in order
			std::function<void()> reset;                                     // a new host, or the host is gone: stop
			std::function<std::string()> info;                               // "key=value\n" lines for HELLO_ACK
		};

		explicit Link(Callbacks callbacks) : cb_(std::move(callbacks)) {}

		void receive(const char* data, size_t size, uint64_t now_ms);
		void send(uint8_t type, std::string payload = {});  // queues a message
		void tick(uint64_t now_ms);                          // sends, resends, gives up, says READY

		size_t queued() const { return queue_.size(); }
		size_t chunk() const { return chunk_; }
		uint64_t rto() const { return rto_ms_; }  // data bytes for the next message: smaller while frames get lost
		bool in_session() const { return session_; }
		std::string stats() const;

	private:
		void handle(const Frame& frame, uint64_t now_ms);
		void measured(uint64_t rtt_ms);
		void transmit(uint8_t type, uint8_t seq, const std::string& payload = {});

		struct Message {
			uint8_t type;
			std::string payload;
		};

		Callbacks cb_;
		FrameDecoder decoder_;
		bool session_ = false;
		uint32_t nonce_ = 0;
		uint8_t tx_seq_ = 0, rx_next_ = 0;
		std::deque<Message> queue_;
		bool in_flight_ = false, resent_this_ = false;
		size_t chunk_ = protocol::chunk;
		uint64_t sent_at_ = 0, first_sent_ = 0;
		uint64_t last_heard_ = 0, last_ready_ = 0;
		bool ever_ready_ = false;
		uint64_t srtt_ms_ = 0, rttvar_ms_ = 0;
		uint64_t base_rto_ms_ = protocol::initial_rto_ms;  // from the measurements
		uint64_t rto_ms_ = protocol::initial_rto_ms;       // base_rto_ms_, doubled per resend of the current frame
		unsigned long resent_ = 0, duplicates_ = 0, give_ups_ = 0;
	};
}
