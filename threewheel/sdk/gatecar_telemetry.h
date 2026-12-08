#ifndef GATECAR_TELEMETRY_H
#define GATECAR_TELEMETRY_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Includes the terminating NUL; the longest valid GC1 line needs 102 bytes. */
#define GATECAR_TELEMETRY_LINE_CAPACITY 128u

/* Fixed-point inputs avoid a target-specific floating-point printf library.
 * Forward wheel motion is positive. Positive yaw is a left turn.
 * seq and t_ms use unsigned 32-bit counters and may wrap through zero. */
typedef struct {
    uint32_t seq;
    uint32_t t_ms;
    int32_t left_mm_s;
    int32_t right_mm_s;
    int32_t yaw_mdeg_s;
    uint32_t battery_mv;
    int32_t left_pwm;                  /* -10000 .. 10000 */
    int32_t right_pwm;                 /* -10000 .. 10000 */
} GateCarTelemetrySample;

/* Initialize to {0}. Both seq and t_ms must advance strictly between frames.
 * Unsigned deltas below 2^31 count as forward, including a wrap through zero.
 * Reinitialize only when starting a new receiver/serial session. */
typedef struct {
    uint32_t seq;
    uint32_t t_ms;
    uint8_t initialized;
} GateCarTelemetryOrder;

/* Wire format (ASCII, period decimal separator, LF):
 * GC1,seq,t_ms,left_m_s,right_m_s,yaw_deg_s,battery_v,left_pwm,right_pwm\n
 * All four physical quantities have exactly three decimal places.
 * Returns the byte count excluding NUL, or zero on invalid PWM, arguments or
 * insufficient capacity. A writable nonempty buffer becomes empty on failure.
 * This stateless function preserves the caller's counters without checking order.
 */
size_t gatecar_telemetry_format(char *buffer, size_t capacity,
                              const GateCarTelemetrySample *sample);

/* Also checks sequence/time order. Commits order only after a full line fits.
 * No memory allocation, hardware access, clock reads or UART writes occur here.
 * Call from the application foreground using a coherent sensor/output snapshot,
 * then queue exactly the returned number of bytes to UART outside the ISR.
 * If UART enqueue fails, retain the complete line for retry; do not re-encode
 * the same sample through the ordered function. Keep DMA buffers alive until
 * their UART transfer completes. The application owns send rate and transport.
 */
size_t gatecar_telemetry_format_ordered(char *buffer, size_t capacity,
                                      GateCarTelemetryOrder *order,
                                      const GateCarTelemetrySample *sample);

#ifdef __cplusplus
}
#endif
#endif
