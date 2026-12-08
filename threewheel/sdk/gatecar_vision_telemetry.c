#include "gatecar_vision_telemetry.h"

static size_t append_u32(char *buffer, size_t used, uint32_t value)
{
    char digits[10];
    unsigned count = 0;
    do {
        digits[count++] = (char)('0' + value % UINT32_C(10));
        value /= UINT32_C(10);
    } while (value != 0u);
    while (count != 0u) buffer[used++] = digits[--count];
    return used;
}

int gatecar_vision_begin(GateCarVisionEncoder *encoder, uint32_t t_ms,
                        uint16_t width, uint16_t height, GateCarVisionFormat format,
                        const uint8_t *data, size_t length)
{
    size_t used = 0;
    const char *name;
    if (encoder == NULL) return 0;
    encoder->done = 1u;
    encoder->data = NULL;
    if (data == NULL || length == 0u || length > GATECAR_VISION_MAX_BYTES ||
        width == 0u || height == 0u || width > GATECAR_VISION_MAX_WIDTH ||
        height > GATECAR_VISION_MAX_HEIGHT) return 0;
    if (format == GATECAR_VISION_GRAY8) {
        if (length != (uint32_t)width * (uint32_t)height) return 0;
        name = "gray8";
    } else if (format == GATECAR_VISION_JPEG) {
        if (length < 4u || data[0] != 0xffu || data[1] != 0xd8u ||
            data[length - 2u] != 0xffu || data[length - 1u] != 0xd9u) return 0;
        name = "jpeg";
    } else return 0;
    encoder->header[used++] = 'G'; encoder->header[used++] = 'V';
    encoder->header[used++] = '1'; encoder->header[used++] = ',';
    used = append_u32(encoder->header, used, t_ms);
    encoder->header[used++] = ',';
    used = append_u32(encoder->header, used, width);
    encoder->header[used++] = ',';
    used = append_u32(encoder->header, used, height);
    encoder->header[used++] = ',';
    while (*name != '\0') encoder->header[used++] = *name++;
    encoder->header[used++] = ',';
    encoder->header_length = used;
    encoder->header_offset = 0u;
    encoder->data = data;
    encoder->length = length;
    encoder->offset = 0u;
    encoder->done = 0u;
    return 1;
}

size_t gatecar_vision_next(GateCarVisionEncoder *encoder, char *buffer, size_t capacity)
{
    static const char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    size_t used = 0;
    if (encoder == NULL || buffer == NULL || capacity < 4u || encoder->done) return 0u;
    while (encoder->header_offset < encoder->header_length && used < capacity)
        buffer[used++] = encoder->header[encoder->header_offset++];
    while (encoder->offset < encoder->length && capacity - used >= 4u) {
        size_t remaining = encoder->length - encoder->offset;
        uint8_t a = encoder->data[encoder->offset++];
        uint8_t b = remaining > 1u ? encoder->data[encoder->offset++] : 0u;
        uint8_t c = remaining > 2u ? encoder->data[encoder->offset++] : 0u;
        buffer[used++] = alphabet[a >> 2];
        buffer[used++] = alphabet[((a & 3u) << 4) | (b >> 4)];
        buffer[used++] = remaining > 1u ? alphabet[((b & 15u) << 2) | (c >> 6)] : '=';
        buffer[used++] = remaining > 2u ? alphabet[c & 63u] : '=';
    }
    if (encoder->header_offset == encoder->header_length && encoder->offset == encoder->length && used < capacity) {
        buffer[used++] = '\n';
        encoder->done = 1u;
    }
    return used;
}

int gatecar_vision_done(const GateCarVisionEncoder *encoder)
{
    return encoder == NULL || encoder->done != 0u;
}
