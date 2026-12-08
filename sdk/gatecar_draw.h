#ifndef GATECAR_DRAW_H
#define GATECAR_DRAW_H
#include "gatecar_api_v2.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Copy gray to an editable RGB888 buffer, or start black if gray is NULL.
 * The buffer is 188 x 120 pixels, with three bytes per pixel in R, G, B order.
 * Use the buffer during this gatecar_step call and present it when finished. */
uint8_t *gatecar_draw_begin(const uint8_t *gray);
/* Coordinates use the top-left origin. Points outside the image are ignored. */
void gatecar_draw_point(int x, int y, uint8_t r, uint8_t g, uint8_t b);
/* Draw a one-pixel segment, clipped to the image. Each RGB channel is 0..255. */
void gatecar_draw_line(int x0, int y0, int x1, int y1, uint8_t r, uint8_t g, uint8_t b);
/* Submit a snapshot of the drawing for the current new camera frame. */
void gatecar_draw_present(void);
#ifdef __cplusplus
}
#endif
#endif
