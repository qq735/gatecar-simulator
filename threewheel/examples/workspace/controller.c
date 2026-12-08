#include "vision.h"
static int aim_x = -1;
static int acquired_line = 0;
void gatecar_reset(void)
{
    aim_x = -1;
    acquired_line = 0;
}
void gatecar_step(const GateCarInputV2 *input, GateCarOutputV2 *output)
{
    if (input->frame_new) {
        aim_x = find_road(input->camera_gray, &output->vision);
        if (aim_x >= 0) {
            acquired_line = 1;
        }
    }
    /* 两帧之间继续使用上一次的结果。长时间收不到新画面就停车。 */
    if (input->kill || input->time_s - input->frame_time_s > .15) {
        return;
    }
    if (aim_x < 0) {
        /* 从蓝色发车区低速直行，限时寻找白线。 */
        if (!acquired_line && input->frame_id > 0 && input->time_s < 1.8) {
            output->enabled = 1;
            output->speed_m_s = .35;
        }
        return;
    }
    /* 瞄点在画面中心左侧时给正的横摆角速度，让车左转。 */
    double error = (GATECAR_CAMERA_WIDTH / 2.0 - aim_x) / (GATECAR_CAMERA_WIDTH / 2.0);
    output->enabled = 1;
    output->speed_m_s = .65;
    output->yaw_rate_deg_s = 110.0 * error;
    if (!input->differential) output->steer_deg = 28.0 * error;
}
