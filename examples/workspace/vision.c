#include "vision.h"
#include "gatecar_draw.h"
static uint8_t processed[GATECAR_CAMERA_PIXELS];
int find_road(const uint8_t *gray, GateCarVisionDebug *vision)
{
    const int width = GATECAR_CAMERA_WIDTH;
    const int height = GATECAR_CAMERA_HEIGHT;
    const int aim_row = height * 2 / 3;
    int aim = -1;
    for (int y = 0; y < height; ++y) {
        int best_start = -1;
        int best_width = 0;
        int start = 0;
        for (int x = 0; x <= width; ++x) {
            int white = x < width && gray[y * width + x] >= 128;
            if (x < width) {
                processed[y * width + x] = white ? 225 : 25;
            }
            if (!white) {
                if (x - start > best_width) {
                    best_start = start;
                    best_width = x - start;
                }
                start = x + 1;
            }
        }
        if (best_width >= 5) {
            int right = best_start + best_width - 1;
            int center = (best_start + right) / 2;
            /* A run reaching the image edge has no visible boundary there. */
            if (best_start > 0) vision->left_x[y] = best_start;
            if (right < width - 1) vision->right_x[y] = right;
            vision->center_x[y] = center;
            if (y == aim_row) aim = center;
        }
    }
    if (aim >= 0) {
        vision->aim_x = aim;
        vision->aim_y = aim_row;
    }
    gatecar_draw_begin(processed);
    gatecar_draw_present();
    return aim;
}
