#include "gatecar_api_v2.h"
int gatecar_api_version(void) { return GATECAR_API_VERSION; }
int gatecar_input_size(void) { return sizeof(GateCarInputV2); }
int gatecar_output_size(void) { return sizeof(GateCarOutputV2); }
