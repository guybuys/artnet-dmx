/**
 * Art-Net node: ArtPollReply plus ArtDmx for one universe.
 * QLC+ discovers the node via ArtPoll. Packets for other universes are ignored.
 */

#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ARTNET_SLOTS     512
#define ARTNET_PORT      6454
/** ArtDmx newer than this is "live" for the activity LED. The DMX output keeps the last frame. */
#define ARTNET_HOLD_US   1000000

typedef struct {
    bool has_frame;
    int64_t age_us;
    uint32_t frames;
    uint16_t universe;
    char short_name[18];
} artnet_rx_info_t;

void artnet_init(const uint8_t mac[6], uint16_t universe);

/** Listen on UDP 6454. Safe to call after artnet_init, before an IP exists. */
void artnet_start(void);

void artnet_set_universe(uint16_t universe);

/** Copy the latest 512 channel values and reception info. */
void artnet_copy_slots(uint8_t slots[ARTNET_SLOTS], artnet_rx_info_t *info);

#ifdef __cplusplus
}
#endif
