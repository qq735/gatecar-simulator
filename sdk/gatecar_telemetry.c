#include "gatecar_telemetry.h"

/* Never expose a truncated line as a valid frame. */
typedef struct {
    char *buffer;
    size_t capacity;
    size_t used;
    int failed;
} Writer;

static void put_char(Writer *writer, char value)
{
    if (writer->used >= writer->capacity - 1u) {
        writer->failed = 1;
        return;
    }
    writer->buffer[writer->used++] = value;
}

static void put_unsigned(Writer *writer, uint32_t value)
{
    char digits[10];
    unsigned int count = 0;
    do {
        digits[count++] = (char)('0' + value % UINT32_C(10));
        value /= UINT32_C(10);
    } while (value != 0u);
    while (count != 0u) put_char(writer, digits[--count]);
}

static void put_milli_unsigned(Writer *writer, uint32_t value)
{
    uint32_t fraction = value % UINT32_C(1000);
    put_unsigned(writer, value / UINT32_C(1000));
    put_char(writer, '.');
    put_char(writer, (char)('0' + fraction / UINT32_C(100)));
    put_char(writer, (char)('0' + fraction / UINT32_C(10) % UINT32_C(10)));
    put_char(writer, (char)('0' + fraction % UINT32_C(10)));
}

static uint32_t magnitude(int32_t value)
{
    /* Unsigned arithmetic also handles INT32_MIN without signed overflow. */
    return value < 0 ? UINT32_C(0) - (uint32_t)value : (uint32_t)value;
}

static void put_signed(Writer *writer, int32_t value, int milli)
{
    if (value < 0) put_char(writer, '-');
    if (milli) put_milli_unsigned(writer, magnitude(value));
    else put_unsigned(writer, magnitude(value));
}

size_t gatecar_telemetry_format(char *buffer, size_t capacity,
                              const GateCarTelemetrySample *sample)
{
    Writer writer;
    if (buffer == NULL || capacity == 0u) return 0u;
    buffer[0] = '\0';
    if (sample == NULL || sample->left_pwm < -10000 || sample->left_pwm > 10000 ||
        sample->right_pwm < -10000 || sample->right_pwm > 10000) return 0u;
    writer.buffer = buffer;
    writer.capacity = capacity;
    writer.used = 0u;
    writer.failed = 0;
    put_char(&writer, 'G'); put_char(&writer, 'C'); put_char(&writer, '1');
    put_char(&writer, ','); put_unsigned(&writer, sample->seq);
    put_char(&writer, ','); put_unsigned(&writer, sample->t_ms);
    put_char(&writer, ','); put_signed(&writer, sample->left_mm_s, 1);
    put_char(&writer, ','); put_signed(&writer, sample->right_mm_s, 1);
    put_char(&writer, ','); put_signed(&writer, sample->yaw_mdeg_s, 1);
    put_char(&writer, ','); put_milli_unsigned(&writer, sample->battery_mv);
    put_char(&writer, ','); put_signed(&writer, sample->left_pwm, 0);
    put_char(&writer, ','); put_signed(&writer, sample->right_pwm, 0);
    put_char(&writer, '\n');
    if (writer.failed) {
        buffer[0] = '\0';
        return 0u;
    }
    buffer[writer.used] = '\0';
    return writer.used;
}

static int after_u32(uint32_t current, uint32_t previous)
{
    uint32_t delta = current - previous;
    return delta != 0u && delta < UINT32_C(0x80000000);
}

size_t gatecar_telemetry_format_ordered(char *buffer, size_t capacity,
                                      GateCarTelemetryOrder *order,
                                      const GateCarTelemetrySample *sample)
{
    size_t length;
    if (buffer != NULL && capacity != 0u) buffer[0] = '\0';
    if (order == NULL || sample == NULL) return 0u;
    if (order->initialized && (!after_u32(sample->seq, order->seq) ||
                              !after_u32(sample->t_ms, order->t_ms))) return 0u;
    length = gatecar_telemetry_format(buffer, capacity, sample);
    if (length != 0u) {
        order->seq = sample->seq;
        order->t_ms = sample->t_ms;
        order->initialized = 1u;
    }
    return length;
}
