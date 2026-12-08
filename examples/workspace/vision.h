#ifndef GATECAR_EXAMPLE_VISION_H
#define GATECAR_EXAMPLE_VISION_H
#include "gatecar_api_v2.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Process one frame, publish the preview and return the center x or -1. */
int find_road(const uint8_t *gray, GateCarVisionDebug *vision);
#ifdef __cplusplus
}
#endif
#endif
