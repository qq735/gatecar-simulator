#include "gatecar_draw.h"
#include <stdlib.h>
#include <string.h>
static uint8_t pixels[3 * GATECAR_CAMERA_PIXELS];
static uint8_t published[sizeof(pixels)];
static int image_ready;
static int image_published;
GATECAR_EXPORT void gatecar_draw_reset_frame(void)
{
    image_ready = 0;
    image_published = 0;
}
GATECAR_EXPORT const uint8_t *gatecar_draw_frame(void)
{
    return image_published ? published : NULL;
}
uint8_t *gatecar_draw_begin(const uint8_t *gray)
{
    if (gray == NULL) {
        memset(pixels, 0, sizeof(pixels));
    } else {
        for (size_t i = 0; i < GATECAR_CAMERA_PIXELS; ++i) {
            pixels[3 * i] = gray[i];
            pixels[3 * i + 1] = gray[i];
            pixels[3 * i + 2] = gray[i];
        }
    }
    image_ready = 1;
    return pixels;
}
void gatecar_draw_present(void)
{
    if (!image_ready) return;
    memcpy(published, pixels, sizeof(published));
    image_published = 1;
}
static void put_pixel(int x, int y, uint8_t r, uint8_t g, uint8_t b)
{
    uint8_t *pixel = &pixels[3 * (y * GATECAR_CAMERA_WIDTH + x)];
    pixel[0] = r;
    pixel[1] = g;
    pixel[2] = b;
}
void gatecar_draw_point(int x, int y, uint8_t r, uint8_t g, uint8_t b)
{
    if (image_ready && (unsigned)x < GATECAR_CAMERA_WIDTH && (unsigned)y < GATECAR_CAMERA_HEIGHT) {
        put_pixel(x, y, r, g, b);
    }
}
/* Narrow the visible interval of start + t * delta to one image axis. */
static int clip_axis(double start, double delta, int last_pixel, double *first, double *last)
{
    if (delta == 0) return start >= 0 && start <= last_pixel;
    double enter = -start / delta;
    double exit = (last_pixel - start) / delta;
    if (enter > exit) {
        double swap = enter;
        enter = exit;
        exit = swap;
    }
    if (enter > *first) *first = enter;
    if (exit < *last) *last = exit;
    return *first <= *last;
}
static int nearest_pixel(double coordinate, int last_pixel)
{
    if (coordinate <= 0) return 0;
    if (coordinate >= last_pixel) return last_pixel;
    return (int)(coordinate + 0.5);
}
void gatecar_draw_line(int x0, int y0, int x1, int y1, uint8_t r, uint8_t g, uint8_t b)
{
    if (!image_ready) return;
    const double dx = (double)x1 - x0;
    const double dy = (double)y1 - y0;
    const int right = GATECAR_CAMERA_WIDTH - 1;
    const int bottom = GATECAR_CAMERA_HEIGHT - 1;
    double first = 0;
    double last = 1;
    if (!clip_axis(x0, dx, right, &first, &last) || !clip_axis(y0, dy, bottom, &first, &last)) return;
    int x = nearest_pixel(x0 + first * dx, right);
    int y = nearest_pixel(y0 + first * dy, bottom);
    const int end_x = nearest_pixel(x0 + last * dx, right);
    const int end_y = nearest_pixel(y0 + last * dy, bottom);
    const int span_x = abs(end_x - x);
    const int span_y = -abs(end_y - y);
    const int step_x = x < end_x ? 1 : -1;
    const int step_y = y < end_y ? 1 : -1;
    int error = span_x + span_y;
    for (;;) {
        put_pixel(x, y, r, g, b);
        if (x == end_x && y == end_y) break;
        const int twice = 2 * error;
        if (twice >= span_y) {
            error += span_y;
            x += step_x;
        }
        if (twice <= span_x) {
            error += span_x;
            y += step_y;
        }
    }
}
