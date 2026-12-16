/**
 * DMX512 output on the board RS485 transceiver.
 * Generates break and mark-after-break, then a start code and 512 slots.
 */

#pragma once

#include <stdint.h>
#include "esp_err.h"
#include "artnet.h"

#ifdef __cplusplus
extern "C" {
#endif

esp_err_t dmx_init(void);

/** Start the output task. Sends black until Art-Net data arrives. */
void dmx_start(void);

uint32_t dmx_frames_sent(void);

#ifdef __cplusplus
}
#endif
