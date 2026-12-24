#include "link.hpp"
#include "protocol.hpp"
#include <algorithm>

namespace pesh {
	using namespace protocol;

	void Link::receive(const char* data, size_t size, uint64_t now_ms)
	{
		decoder_.feed(data, size, [this, now_ms](const Frame& frame) {
			last_heard_ = now_ms;
			handle(frame, now_ms);
		});
	}

	void Link::measured(uint64_t rtt)
	{
		if (!srtt_ms_) {
			srtt_ms_ = rtt ? rtt : 1;
			rttvar_ms_ = rtt / 2;
		} else {
			uint64_t delta = srtt_ms_ > rtt ? srtt_ms_ - rtt : rtt - srtt_ms_;
			rttvar_ms_ = (3 * rttvar_ms_ + delta) / 4;
			srtt_ms_ = (7 * srtt_ms_ + rtt) / 8;
			if (!srtt_ms_)
				srtt_ms_ = 1;
		}
		base_rto_ms_ = std::clamp(srtt_ms_ + std::max<uint64_t>(4 * rttvar_ms_, 10), min_rto_ms, max_rto_ms);
	}

	void Link::send(uint8_t type, std::string payload)
	{
		queue_.push_back({ type, std::move(payload) });
	}

	void Link::transmit(uint8_t type, uint8_t seq, const std::string& payload)
	{
		cb_.write(encode_frame(type, seq, payload));
	}

	std::string Link::stats() const
	{
		return "dropped=" + std::to_string(decoder_.dropped()) + " resent=" + std::to_string(resent_) +
		       " duplicates=" + std::to_string(duplicates_) + " give_ups=" + std::to_string(give_ups_);
	}

	void Link::handle(const Frame& frame, uint64_t now_ms)
	{
		switch (frame.type) {
		case HELLO: {
			if (frame.payload.size() < 4)
				return;
			auto nonce = static_cast<uint32_t>(get_le(frame.payload, 0, 4));
			// the host resends its HELLO until it gets an answer: the same nonce again is not a new session
			if (!session_ || nonce != nonce_) {
				cb_.reset();
				session_ = true;
				nonce_ = nonce;
				tx_seq_ = rx_next_ = 0;
				queue_.clear();
				in_flight_ = false;
			}
			transmit(HELLO_ACK, 0, frame.payload.substr(0, 4) + cb_.info() + "link=" + stats() + "\n");
			return;
		}
		case PING:
			transmit(PONG, frame.seq, frame.payload);
			return;
		case ACK:
			if (in_flight_ && frame.seq == tx_seq_) {
				in_flight_ = false;
				if (!resent_this_) {  // Karn: only a frame sent once tells the round trip
					chunk_ = std::min(chunk_ + min_chunk, protocol::chunk);
					measured(now_ms - first_sent_);
				}
				rto_ms_ = base_rto_ms_;  // the backoff was for that frame only: losses are handled by smaller frames
				queue_.pop_front();
				++tx_seq_;
			}
			return;
		}
		if (!is_message(frame.type) || !session_)
			return;
		if (frame.seq == rx_next_) {
			transmit(ACK, frame.seq);
			++rx_next_;
			cb_.deliver(frame.type, frame.payload);
		} else if (frame.seq == static_cast<uint8_t>(rx_next_ - 1)) {
			transmit(ACK, frame.seq);  // our acknowledgement got lost and the host sent the frame again
			++duplicates_;
		}
	}

	void Link::tick(uint64_t now_ms)
	{
		bool quiet = !ever_ready_ || (now_ms - last_heard_ >= ready_ms && now_ms - last_ready_ >= ready_ms);
		if (quiet && queue_.empty()) {  // "I am here": a waiting host starts talking only after this
			transmit(READY, 0, cb_.info());
			last_ready_ = now_ms;
			ever_ready_ = true;
		}
		if (!session_ || queue_.empty())
			return;
		if (!in_flight_) {
			transmit(queue_.front().type, tx_seq_, queue_.front().payload);
			in_flight_ = true;
			resent_this_ = false;
			sent_at_ = first_sent_ = now_ms;
		} else if (now_ms - sent_at_ >= rto_ms_) {
			if (now_ms - first_sent_ >= give_up_ms) {  // the host is gone: stop, and wait for the next HELLO
				cb_.reset();
				queue_.clear();
				in_flight_ = false;
				session_ = false;
				++give_ups_;
				return;
			}
			transmit(queue_.front().type, tx_seq_, queue_.front().payload);
			sent_at_ = now_ms;
			++resent_;
			resent_this_ = true;
			chunk_ = std::max(chunk_ / 2, min_chunk);  // big frames don't get through: make the next ones smaller
			rto_ms_ = std::min(rto_ms_ * 2, max_rto_ms);
		}
	}
}
