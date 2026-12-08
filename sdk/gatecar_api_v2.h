#ifndef GATECAR_PLUGIN_API_V2_H
#define GATECAR_PLUGIN_API_V2_H
#include <stdint.h>
#define GATECAR_API_VERSION 2
#define GATECAR_CAMERA_WIDTH 188
#define GATECAR_CAMERA_HEIGHT 120
#define GATECAR_CAMERA_PIXELS (GATECAR_CAMERA_WIDTH * GATECAR_CAMERA_HEIGHT)
#ifdef _WIN32
#define GATECAR_EXPORT __declspec(dllexport)
#else
#define GATECAR_EXPORT __attribute__((visibility("default")))
#endif
#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    int32_t api_version, struct_size;
    double dt_s, time_s;
    double wheelbase_m, track_width_m, counts_per_m, motor_max_speed_m_s;
    double speed_scale, adc_zero, mag_min_sum;
    int32_t adc_l, adc_r, wheel_l, wheel_r;
    double gyro_z_deg_s, visual_error_deg; /* Positive left. */
    int32_t frame_new, line_valid, gap_hint, arm, kill;
    int32_t differential; /* 1 = three wheels, 0 = front steering. */
    uint32_t frame_id;    /* 0 until the first camera frame arrives. */
    double frame_time_s;  /* Capture time, in simulation seconds. */
    uint8_t camera_gray[GATECAR_CAMERA_PIXELS]; /* Row-major, top-left origin. */
} GateCarInputV2;
typedef struct {
    int16_t left_x[GATECAR_CAMERA_HEIGHT];
    int16_t right_x[GATECAR_CAMERA_HEIGHT];
    int16_t center_x[GATECAR_CAMERA_HEIGHT];
    int16_t aim_x, aim_y;
} GateCarVisionDebug; /* Coordinates default to -1 (absent). */
typedef struct {
    double speed_m_s, steer_deg, fan;
    double yaw_rate_deg_s; /* Positive left. Used on the three-wheel model. */
    int32_t enabled, use_pwm;
    int32_t left_pwm, right_pwm; /* Signed duty -10000..10000. Overrides speed and yaw. */
    int32_t gate_state, fault;
    GateCarVisionDebug vision; /* Coordinate metadata for the new frame. */
} GateCarOutputV2;
GATECAR_EXPORT int gatecar_api_version(void);
GATECAR_EXPORT int gatecar_input_size(void);
GATECAR_EXPORT int gatecar_output_size(void);
GATECAR_EXPORT void gatecar_reset(void);
GATECAR_EXPORT void gatecar_step(const GateCarInputV2 *input, GateCarOutputV2 *output);
#ifdef __cplusplus
}
#endif
#endif
