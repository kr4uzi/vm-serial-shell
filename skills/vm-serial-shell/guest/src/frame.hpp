// Frames on the wire: 0x00 COBS(type u8 | seq u8 | payload | CRC-32 u32 LE of type..payload) 0x00.
// COBS removes every 0x00 from the frame, so 0x00 always marks a frame boundary: after a lost or corrupted byte the
// receiver drops one frame (bad CRC) and is back in step at the next 0x00. Portable C++.
#pragma once
#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>

namespace pesh {
	uint32_t crc32(const void* data, size_t size, uint32_t crc = 0);  // zlib's CRC-32; chainable like zlib.crc32

	void put_u32(std::string& out, uint32_t value);  // little endian
	void put_u64(std::string& out, uint64_t value);
	uint64_t get_le(const std::string& in, size_t at, int bytes);

	std::string cobs_encode(const std::string& data);
	bool cobs_decode(const std::string& encoded, std::string& data);

	struct Frame {
		uint8_t type = 0;
		uint8_t seq = 0;
		std::string payload;
	};

	std::string encode_frame(uint8_t type, uint8_t seq, const std::string& payload);  // with both delimiters
	bool decode_frame(const std::string& encoded, Frame& frame);  // encoded: between two delimiters

	class FrameDecoder {
	public:
		void feed(const char* data, size_t size, const std::function<void(const Frame&)>& on_frame);
		unsigned long dropped() const { return dropped_; }

	private:
		std::string buffer_;
		bool discarding_ = false;
		unsigned long dropped_ = 0;
	};
}
