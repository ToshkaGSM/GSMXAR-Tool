// CRC-16/ARC used by the plain PAC container. No filesystem or device access.
#include <array>
#include <cstddef>
#include <cstdint>

extern "C" __declspec(dllexport) uint16_t pac_crc(uint16_t initial, const uint8_t* src, size_t count) {
    constexpr static auto lut = [] {
        std::array<uint16_t, 256> table{};
        for (size_t i = 0; i != table.size(); ++i) {
            uint16_t state = static_cast<uint16_t>(i);
            for (int j = 0; j < 8; ++j) {
                state = (state >> 1) ^ ((state & 1) ? 0xA001 : 0);
            }
            table[i] = state;
        }
        return table;
    }();
    for (size_t i = 0; i < count; ++i)
        initial = (initial >> 8) ^ lut[(initial ^ src[i]) & 255];
    return initial;
}
