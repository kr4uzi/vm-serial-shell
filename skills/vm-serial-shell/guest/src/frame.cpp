#include "frame.hpp"
#include "protocol.hpp"

namespace pesh {
	uint32_t crc32(const void* data, size_t size, uint32_t crc)
	{
		static const auto table = [] {
			struct { uint32_t v[256]; } t{};
			for (uint32_t i = 0; i < 256; ++i) {
				uint32_t c = i;
				for (int k = 0; k < 8; ++k)
					c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
				t.v[i] = c;
			}
			return t;
		}();
		crc = ~crc;
		auto* p = static_cast<const uint8_t*>(data);
		while (size--)
			crc = table.v[(crc ^ *p++) & 0xff] ^ (crc >> 8);
		return ~crc;
	}

	void put_u32(std::string& out, uint32_t value)
	{
		for (int i = 0; i < 4; ++i)
			out += static_cast<char>(value >> (8 * i));
	}

	void put_u64(std::string& out, uint64_t value)
	{
		for (int i = 0; i < 8; ++i)
			out += static_cast<char>(value >> (8 * i));
	}

	uint64_t get_le(const std::string& in, size_t at, int bytes)
	{
		uint64_t value = 0;
		for (int i = bytes - 1; i >= 0; --i)
			value = (value << 8) | static_cast<uint8_t>(in[at + i]);
		return value;
	}

	std::string cobs_encode(const std::string& data)
	{
		std::string out;
		out.reserve(data.size() + data.size() / 254 + 2);
		size_t code_at = 0;
		out += '\1';
		uint8_t code = 1;
		for (unsigned char b : data) {
			if (b) {
				out += static_cast<char>(b);
				if (++code < 0xFF)
					continue;
			}
			out[code_at] = static_cast<char>(code);  // a zero, or a full block of 254 non-zero bytes
			code_at = out.size();
			out += '\1';
			code = 1;
		}
		out[code_at] = static_cast<char>(code);
		return out;
	}

	bool cobs_decode(const std::string& encoded, std::string& data)
	{
		data.clear();
		size_t i = 0;
		while (i < encoded.size()) {
			auto code = static_cast<uint8_t>(encoded[i++]);
			if (!code || i + code - 1 > encoded.size())
				return false;
			data.append(encoded, i, code - 1);
			i += code - 1;
			if (code < 0xFF && i < encoded.size())
				data += '\0';
		}
		return true;
	}

	std::string encode_frame(uint8_t type, uint8_t seq, const std::string& payload)
	{
		std::string raw;
		raw.reserve(payload.size() + 6);
		raw += static_cast<char>(type);
		raw += static_cast<char>(seq);
		raw += payload;
		put_u32(raw, crc32(raw.data(), raw.size()));
		return std::string(1, '\0') + cobs_encode(raw) + std::string(1, '\0');
	}

	bool decode_frame(const std::string& encoded, Frame& frame)
	{
		std::string raw;
		if (!cobs_decode(encoded, raw) || raw.size() < 6)
			return false;
		if (get_le(raw, raw.size() - 4, 4) != crc32(raw.data(), raw.size() - 4))
			return false;
		frame.type = static_cast<uint8_t>(raw[0]);
		frame.seq = static_cast<uint8_t>(raw[1]);
		frame.payload = raw.substr(2, raw.size() - 6);
		return true;
	}

	void FrameDecoder::feed(const char* data, size_t size, const std::function<void(const Frame&)>& on_frame)
	{
		for (size_t i = 0; i < size; ++i) {
			char c = data[i];
			if (c) {
				if (discarding_)
					continue;
				if (buffer_.size() >= protocol::max_encoded) {  // no delimiter for too long: skip to the next one
					discarding_ = true;
					buffer_.clear();
					++dropped_;
					continue;
				}
				buffer_ += c;
				continue;
			}
			if (!discarding_ && !buffer_.empty()) {
				Frame frame;
				if (decode_frame(buffer_, frame))
					on_frame(frame);
				else
					++dropped_;
			}
			buffer_.clear();
			discarding_ = false;
		}
	}
}
