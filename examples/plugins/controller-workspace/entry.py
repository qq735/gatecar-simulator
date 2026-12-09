SOURCE = '''#include "gatecar_api_v2.h"
#include "gatecar_plugin_parameters.h"
void gatecar_reset(void) {}
void gatecar_step(const GateCarInputV2 *i, GateCarOutputV2 *o) {
    double sum=0; int count=0;
    for(int row=GATECAR_CAMERA_HEIGHT-1;row>=0;row--) {
        sum=0;count=0;
        for(int x=0;x<GATECAR_CAMERA_WIDTH;x++) if(i->camera_gray[row*GATECAR_CAMERA_WIDTH+x]>128) {sum+=x;count++;}
        if(count>=3) break;
    }
    double error=count ? (GATECAR_CAMERA_WIDTH/2.0-sum/count)/(GATECAR_CAMERA_WIDTH/2.0) : 0;
    double turn=error*GATECAR_PARAM_GAIN;
    if(turn>1) turn=1; if(turn<-1) turn=-1;
    o->enabled=count>=3;
    o->speed_m_s=o->enabled ? GATECAR_PARAM_SPEED_M_S : 0;
    o->steer_deg=turn*25;
    o->yaw_rate_deg_s=turn*100;
}
'''


def setup(ctx):
    ctx.provide('controller.workspace', {
        'schema': 'gatecar.controller.v1', 'name': 'C 双车型基础循线', 'language': 'workspace',
        'requires': {'engines': ['differential', 'front_steer']},
        'parameters': {
            'speed_m_s': {'type': 'number', 'min': 0, 'max': 1, 'default': .3},
            'gain': {'type': 'number', 'min': 0, 'max': 5, 'default': 1}
        }, 'files': [{'path': 'controller.c', 'text': SOURCE}]
    })
