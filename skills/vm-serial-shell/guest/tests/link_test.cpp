// Host-side unit test of the portable layers (frame, link). Built and run by build.py --test with the host's
// compiler: c++ -std=c++20 -I../src link_test.cpp ../src/frame.cpp ../src/link.cpp
#include "frame.hpp"
#include "link.hpp"
#include "protocol.hpp"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <string>
#include <vector>

using namespace pesh;
using namespace pesh::protocol;

static int failures = 0;
#define CHECK(x)                                                              \
	do {                                                                      \
		if (!(x)) {                                                           \
			std::printf("%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #x); \
			++failures;                                                       \
		}                                                                     \
	} while (0)

static std::string hex(const std::string& s)
{
	static const char digits[] = "0123456789abcdef";
	std::string out;
	for (unsigned char c : s) {
		out += digits[c >> 4];
		out += digits[c & 15];
	}
	return out;
}

static std::vector<Frame> decode_all(const std::string& bytes)
{
	FrameDecoder decoder;
	std::vector<Frame> frames;
	decoder.feed(bytes.data(), bytes.size(), [&](const Frame& f) { frames.push_back(f); });
	return frames;
}

static void test_frame()
{
	std::string payload("echo\0hi", 7);
	// the same vector as scripts/tests/test_protocol.py: both sides must agree byte for byte
	CHECK(hex(encode_frame(EXEC, 7, payload)) == "000758076563686f076869e503e52100");
	CHECK(crc32("123456789", 9) == 0xCBF43926u);

	std::mt19937 rng(1);
	for (int round = 0; round < 2000; ++round) {
		std::string data(rng() % 1200, '\0');
		for (auto& c : data)
			c = static_cast<char>(rng() % 4 == 0 ? 0 : rng() % 256);
		if (round % 7 == 0)
			data.assign(254 * (1 + round % 3) + round % 2, 'x');  // full COBS blocks
		std::string back;
		CHECK(cobs_decode(cobs_encode(data), back) && back == data);
		CHECK(cobs_encode(data).find('\0') == std::string::npos);
	}

	// garbage, a corrupted frame, then a good one: only the good one comes out
	auto good = encode_frame(OUTPUT, 3, "hello");
	auto bad = encode_frame(OUTPUT, 2, "world");
	bad[4] ^= 0x40;
	auto frames = decode_all(std::string("\x13\x37garbage", 9) + bad + good);
	CHECK(frames.size() == 1 && frames[0].type == OUTPUT && frames[0].seq == 3 && frames[0].payload == "hello");

	// a lost byte in the middle of a frame costs that frame only
	auto lossy = encode_frame(DATA, 1, std::string(300, 'a'));
	lossy.erase(100, 1);
	frames = decode_all(lossy + good);
	CHECK(frames.size() == 1 && frames[0].payload == "hello");
}

struct Harness {
	std::string wire;  // what the guest wrote
	std::vector<std::pair<uint8_t, std::string>> delivered;
	int resets = 0;
	Link link{ {
		[this](const std::string& b) { wire += b; },
		[this](uint8_t t, const std::string& p) { delivered.emplace_back(t, p); },
		[this] { ++resets; },
		[] { return std::string("proto=2\n"); },
	} };

	std::vector<Frame> take()
	{
		auto frames = decode_all(wire);
		wire.clear();
		return frames;
	}
	uint64_t now = 0;  // the time frames from the host arrive at
	void host(uint8_t type, uint8_t seq, const std::string& payload = {})
	{
		auto bytes = encode_frame(type, seq, payload);
		link.receive(bytes.data(), bytes.size(), now);
	}
};

static std::string nonce(uint32_t n)
{
	std::string s;
	put_u32(s, n);
	return s;
}

static void test_link()
{
	Harness h;
	// messages before a session are ignored
	h.host(EXEC, 0, "dir");
	CHECK(h.delivered.empty() && h.take().empty());

	h.host(HELLO, 0, nonce(42) + "proto=2\n");
	auto frames = h.take();
	CHECK(frames.size() == 1 && frames[0].type == HELLO_ACK && frames[0].payload.substr(0, 4) == nonce(42));
	CHECK(frames[0].payload.find("proto=2") != std::string::npos);
	CHECK(h.resets == 1);

	// a resent HELLO (same nonce) is answered again but does not reset
	h.host(HELLO, 0, nonce(42));
	CHECK(h.take().size() == 1 && h.resets == 1);

	// in-order delivery, duplicates acknowledged but not delivered again
	h.host(EXEC, 0, "dir");
	h.host(EXEC, 0, "dir");
	h.host(DATA, 2, "skipped ahead");  // out of order: ignored
	frames = h.take();
	CHECK(frames.size() == 2 && frames[0].type == ACK && frames[0].seq == 0 && frames[1].type == ACK);
	CHECK(h.delivered.size() == 1 && h.delivered[0].second == "dir");

	// sending: one frame in flight, resent after the timeout (initially initial_rto_ms), next one after the ACK
	CHECK(h.link.rto() == initial_rto_ms);
	h.link.send(OUTPUT, "a");
	h.link.send(OUTPUT, "b");
	h.link.tick(1000);
	frames = h.take();
	CHECK(frames.size() == 1 && frames[0].payload == "a" && frames[0].seq == 0);
	h.link.tick(1000 + initial_rto_ms - 1);
	CHECK(h.take().empty());
	h.link.tick(1000 + initial_rto_ms);
	frames = h.take();
	CHECK(frames.size() == 1 && frames[0].payload == "a");
	CHECK(h.link.rto() == 2 * initial_rto_ms);  // backed off
	h.now = 2100;
	h.host(ACK, 5);  // wrong seq: ignored
	h.link.tick(2100);
	CHECK(h.take().empty());
	h.host(ACK, 0);  // "a" was resent: its round trip says nothing (Karn); the backoff ends with the frame
	CHECK(h.link.rto() == initial_rto_ms);
	h.link.tick(2100);
	frames = h.take();
	CHECK(frames.size() == 1 && frames[0].payload == "b" && frames[0].seq == 1);
	h.now = 2200;
	h.host(ACK, 1);  // "b" arrived on the first try after 100 ms: srtt 100, rttvar 50, rto 100 + 200 -> 300
	CHECK(h.link.rto() == 300);

	// frames that need resending make the next ones smaller; clean ones let them grow again
	auto before = h.link.chunk();
	CHECK(before == chunk / 2 + min_chunk);  // halved because "a" was resent, then one clean frame
	h.link.send(OUTPUT, "c");
	h.link.tick(3000);
	h.link.tick(3000 + 300);
	h.link.tick(3000 + 300 + 600);
	CHECK(h.link.chunk() == std::max(before / 4, min_chunk));
	h.now = 4000;
	h.host(ACK, 2);
	h.take();
	h.link.send(OUTPUT, "d");
	h.link.tick(4000);
	h.host(ACK, 3);
	CHECK(h.link.chunk() == std::max(before / 4, min_chunk) + min_chunk);
	h.take();

	// PING is answered with the same seq and payload
	h.host(PING, 9, "p");
	frames = h.take();
	CHECK(frames.size() == 1 && frames[0].type == PONG && frames[0].seq == 9 && frames[0].payload == "p");

	// the host goes away: give up after give_up_ms, reset, ignore messages until the next HELLO
	h.link.send(OUTPUT, "never acknowledged");
	for (uint64_t t = 5000; t <= 5000 + give_up_ms + max_rto_ms; t += 100)
		h.link.tick(t);
	CHECK(h.resets == 2 && !h.link.in_session() && h.link.queued() == 0);
	h.take();
	h.host(EXEC, 1, "late");  // seq 1 is next after the EXEC above, but the session is over
	CHECK(h.delivered.size() == 1);

	// a new HELLO starts over at seq 0
	h.host(HELLO, 0, nonce(43));
	CHECK(h.resets == 3);
	h.take();
	h.host(EXEC, 0, "new");
	CHECK(h.delivered.size() == 2 && h.delivered[1].second == "new");

	// READY every ready_ms while the host is silent and nothing is queued (the session above is idle now)
	h.take();
	h.link.tick(100000);
	auto ready = h.take();
	CHECK(ready.size() == 1 && ready[0].type == READY && ready[0].payload == "proto=2\n");
	h.link.tick(100000 + ready_ms - 1);
	CHECK(h.take().empty());
	h.link.tick(100000 + ready_ms);
	CHECK(h.take().size() == 1);
	h.now = 100000 + ready_ms + 500;
	h.host(PING, 0);  // the host talks: no READY while it does
	h.take();
	h.link.tick(100000 + 2 * ready_ms);
	CHECK(h.take().empty());

}

int main()
{
	test_frame();
	test_link();
	if (failures) {
		std::printf("%d check(s) failed\n", failures);
		return 1;
	}
	std::printf("link_test: all checks passed\n");
	return 0;
}
