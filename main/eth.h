/**
 * W5500 Ethernet with DHCP. Board pins come from board.h.
 */

#pragma once

#include <stdbool.h>
#include "esp_err.h"
#include "esp_netif.h"
#include "driver/spi_master.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    spi_host_device_t spi_host;
    int miso_gpio;
    int mosi_gpio;
    int sck_gpio;
    int cs_gpio;
    int int_gpio;
    int rst_gpio;
    int clock_mhz;
} eth_board_config_t;

esp_err_t eth_init(const eth_board_config_t *board);

esp_err_t eth_get_mac(uint8_t mac[6]);

bool eth_has_link(void);

bool eth_is_up(void);

bool eth_get_ip_info(esp_netif_ip_info_t *out);

bool eth_uses_dhcp(void);

typedef void (*eth_link_cb_t)(bool link_up, void *user_ctx);

/** Register a link callback. If the link is already up, it is called immediately. */
void eth_set_link_callback(eth_link_cb_t cb, void *user_ctx);

#ifdef __cplusplus
}
#endif
