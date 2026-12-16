/**
 * NVS settings. The only persisted value in this version is the Art-Net universe.
 */

#pragma once

#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

esp_err_t settings_init(void);

/** Art-Net port address, 0 .. 32767. Default 0. */
uint16_t settings_get_universe(void);

esp_err_t settings_set_universe(uint16_t universe);

#ifdef __cplusplus
}
#endif
