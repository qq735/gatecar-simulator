#ifndef GATECAR_VISION_TELEMETRY_H
#define GATECAR_VISION_TELEMETRY_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GATECAR_VISION_MAX_WIDTH 320u
#define GATECAR_VISION_MAX_HEIGHT 240u
#define GATECAR_VISION_MAX_BYTES 76800u

typedef enum {
    GATECAR_VISION_GRAY8 = 0,
    GATECAR_VISION_JPEG = 1
} GateCarVisionFormat;

/* Retains a pointer to an immutable completed camera frame, not a copy.
 * Keep that buffer (e.g. the non-DMA half of a double buffer) alive until done.
 * Do not inspect or modify these fields after begin succeeds. */
typedef struct {
    const uint8_t *data;
    size_t length;
    size_t offset;
    size_t header_length;
    size_t header_offset;
    char header[64];
    uint8_t done;
} GateCarVisionEncoder;

/* Begin one ASCII line: GV1,t_ms,width,height,gray8|jpeg,base64 + LF.
 * t_ms is the camera CAPTURE timestamp using the same wrapping uint32 clock
 * as GC1. Dimensions <=320x240, encoded input <=76800 bytes. gray8 must have
 * exactly width*height bytes; JPEG must be a complete already-compressed frame.
 * Returns 1 on success, 0 on invalid arguments. No image/base64 allocation.
 */
int gatecar_vision_begin(GateCarVisionEncoder *encoder, uint32_t t_ms,
                        uint16_t width, uint16_t height, GateCarVisionFormat format,
                        const uint8_t *data, size_t length);

/* Copies up to capacity bytes into a UART queue/DMA buffer (no terminating NUL).
 * Use a buffer of at least 4 bytes. Returns the bytes copied; when done, returns
 * zero on subsequent calls. Never interleave GC1 or another GV1 inside this
 * line: finish the LF before sending a different frame on the same UART.
 * Called only from foreground: queue one chunk when UART has space, retain it
 * until DMA completes, then request another. Do not spin/wait in an ISR.
 * On a failed enqueue retry the same chunk, not next(), which advances state.
 */
size_t gatecar_vision_next(GateCarVisionEncoder *encoder, char *buffer, size_t capacity);
int gatecar_vision_done(const GateCarVisionEncoder *encoder);

/* Baud-budget example (8N1): gray8 188x120 is about 30.1KB/line: at115200 baud
 * one line takes ~2.62s; at921600 baud ~0.33s. Reduce resolution/rate, use JPEG,
 * or use a separate higher-bandwidth image link for useful camera frame rates.
 * A 64x48 gray8 line takes ~0.36s at115200 baud. Never block control for images.
 */

#ifdef __cplusplus
}
#endif
#endif
