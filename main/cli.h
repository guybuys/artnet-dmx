#pragma once

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

/** USB Serial/JTAG console: status, universe. */
esp_err_t cli_start(void);

#ifdef __cplusplus
}
#endif
