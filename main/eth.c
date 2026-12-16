/**
 * W5500 over SPI, DHCP only. Hostname is artnet- plus the last three MAC bytes.
 */

#include "eth.h"

#include "esp_eth.h"
#include "esp_eth_mac_spi.h"
#include "esp_eth_phy.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "driver/spi_master.h"
#include <stdio.h>
#include <string.h>

#define TAG "eth"

static esp_eth_handle_t s_eth_handle;
static esp_netif_t *s_eth_netif;
static bool s_eth_up;
static bool s_link_up;
static eth_link_cb_t s_link_cb;
static void *s_link_ctx;

static void eth_event_handler(void *arg, esp_event_base_t event_base,
                              int32_t event_id, void *event_data)
{
    uint8_t mac[6];
    esp_eth_handle_t eth_handle = *(esp_eth_handle_t *)event_data;

    switch (event_id) {
    case ETHERNET_EVENT_CONNECTED:
        s_link_up = true;
        if (esp_eth_ioctl(eth_handle, ETH_CMD_G_MAC_ADDR, mac) == ESP_OK) {
            ESP_LOGI(TAG, "Link up, MAC %02x:%02x:%02x:%02x:%02x:%02x",
                     mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
        } else {
            ESP_LOGI(TAG, "Link up");
        }
        if (s_link_cb) {
            s_link_cb(true, s_link_ctx);
        }
        break;
    case ETHERNET_EVENT_DISCONNECTED:
        ESP_LOGI(TAG, "Link down");
        s_eth_up = false;
        s_link_up = false;
        if (s_link_cb) {
            s_link_cb(false, s_link_ctx);
        }
        break;
    case ETHERNET_EVENT_START:
        ESP_LOGI(TAG, "Started");
        break;
    case ETHERNET_EVENT_STOP:
        ESP_LOGI(TAG, "Stopped");
        s_eth_up = false;
        s_link_up = false;
        if (s_link_cb) {
            s_link_cb(false, s_link_ctx);
        }
        break;
    default:
        break;
    }
}

static void got_ip_handler(void *arg, esp_event_base_t event_base,
                           int32_t event_id, void *event_data)
{
    ip_event_got_ip_t *event = (ip_event_got_ip_t *)event_data;
    const esp_netif_ip_info_t *ip = &event->ip_info;

    ESP_LOGI(TAG, "Got IP " IPSTR " mask " IPSTR " gw " IPSTR,
             IP2STR(&ip->ip), IP2STR(&ip->netmask), IP2STR(&ip->gw));
    s_eth_up = true;
}

esp_err_t eth_init(const eth_board_config_t *board)
{
    if (board == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    s_eth_up = false;
    s_link_up = false;

    esp_err_t ret = esp_netif_init();
    if (ret != ESP_OK) {
        return ret;
    }
    ret = esp_event_loop_create_default();
    if (ret != ESP_OK && ret != ESP_ERR_INVALID_STATE) {
        return ret;
    }

    spi_bus_config_t bus_cfg = {
        .miso_io_num = board->miso_gpio,
        .mosi_io_num = board->mosi_gpio,
        .sclk_io_num = board->sck_gpio,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = 0,
    };
    ret = spi_bus_initialize(board->spi_host, &bus_cfg, SPI_DMA_CH_AUTO);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "spi_bus_initialize failed %s", esp_err_to_name(ret));
        return ret;
    }

    spi_device_interface_config_t dev_cfg = {
        .mode = 0,
        .clock_speed_hz = board->clock_mhz * 1000 * 1000,
        .queue_size = 16,
        .spics_io_num = board->cs_gpio,
    };

    eth_w5500_config_t w5500_cfg = ETH_W5500_DEFAULT_CONFIG(board->spi_host, &dev_cfg);
    w5500_cfg.int_gpio_num = board->int_gpio;

    eth_mac_config_t mac_cfg = ETH_MAC_DEFAULT_CONFIG();
    mac_cfg.rx_task_stack_size = 4096;
    esp_eth_mac_t *mac = esp_eth_mac_new_w5500(&w5500_cfg, &mac_cfg);
    if (mac == NULL) {
        ESP_LOGE(TAG, "esp_eth_mac_new_w5500 failed");
        spi_bus_free(board->spi_host);
        return ESP_FAIL;
    }

    eth_phy_config_t phy_cfg = ETH_PHY_DEFAULT_CONFIG();
    phy_cfg.reset_gpio_num = board->rst_gpio;
    esp_eth_phy_t *phy = esp_eth_phy_new_w5500(&phy_cfg);
    if (phy == NULL) {
        ESP_LOGE(TAG, "esp_eth_phy_new_w5500 failed");
        mac->del(mac);
        spi_bus_free(board->spi_host);
        return ESP_FAIL;
    }

    esp_eth_config_t eth_cfg = ETH_DEFAULT_CONFIG(mac, phy);
    ret = esp_eth_driver_install(&eth_cfg, &s_eth_handle);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "esp_eth_driver_install failed %s", esp_err_to_name(ret));
        phy->del(phy);
        mac->del(mac);
        spi_bus_free(board->spi_host);
        return ret;
    }

    uint8_t eth_mac[6] = {0};
    bool have_mac = esp_read_mac(eth_mac, ESP_MAC_ETH) == ESP_OK;
    if (have_mac) {
        ret = esp_eth_ioctl(s_eth_handle, ETH_CMD_S_MAC_ADDR, eth_mac);
        if (ret != ESP_OK) {
            ESP_LOGW(TAG, "set MAC failed %s", esp_err_to_name(ret));
        }
    }

    esp_netif_config_t netif_cfg = ESP_NETIF_DEFAULT_ETH();
    s_eth_netif = esp_netif_new(&netif_cfg);
    if (s_eth_netif == NULL) {
        esp_eth_driver_uninstall(s_eth_handle);
        phy->del(phy);
        mac->del(mac);
        spi_bus_free(board->spi_host);
        return ESP_FAIL;
    }

    char hostname[32] = "artnet-dmx";
    if (have_mac) {
        snprintf(hostname, sizeof(hostname), "artnet-%02x%02x%02x",
                 eth_mac[3], eth_mac[4], eth_mac[5]);
    }
    esp_netif_set_hostname(s_eth_netif, hostname);
    ESP_LOGI(TAG, "Hostname %s, DHCP", hostname);

    esp_eth_netif_glue_handle_t glue = esp_eth_new_netif_glue(s_eth_handle);
    ret = esp_netif_attach(s_eth_netif, glue);
    if (ret != ESP_OK) {
        esp_netif_destroy(s_eth_netif);
        esp_eth_del_netif_glue(glue);
        esp_eth_driver_uninstall(s_eth_handle);
        phy->del(phy);
        mac->del(mac);
        spi_bus_free(board->spi_host);
        s_eth_netif = NULL;
        return ret;
    }

    ret = esp_event_handler_register(ETH_EVENT, ESP_EVENT_ANY_ID, &eth_event_handler, NULL);
    if (ret != ESP_OK) {
        return ret;
    }
    ret = esp_event_handler_register(IP_EVENT, IP_EVENT_ETH_GOT_IP, &got_ip_handler, NULL);
    if (ret != ESP_OK) {
        return ret;
    }

    ret = esp_eth_start(s_eth_handle);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "esp_eth_start failed %s", esp_err_to_name(ret));
        return ret;
    }

    ESP_LOGI(TAG, "Ethernet init done, waiting for link and DHCP");
    return ESP_OK;
}

esp_err_t eth_get_mac(uint8_t mac[6])
{
    if (mac == NULL) {
        return ESP_ERR_INVALID_ARG;
    }
    if (s_eth_handle == NULL) {
        memset(mac, 0, 6);
        return ESP_ERR_INVALID_STATE;
    }
    return esp_eth_ioctl(s_eth_handle, ETH_CMD_G_MAC_ADDR, mac);
}

bool eth_has_link(void)
{
    return s_link_up;
}

bool eth_is_up(void)
{
    return s_eth_up;
}

bool eth_get_ip_info(esp_netif_ip_info_t *out)
{
    if (out == NULL || !s_eth_up || s_eth_netif == NULL) {
        return false;
    }
    return esp_netif_get_ip_info(s_eth_netif, out) == ESP_OK;
}

bool eth_uses_dhcp(void)
{
    return true;
}

void eth_set_link_callback(eth_link_cb_t cb, void *user_ctx)
{
    s_link_cb = cb;
    s_link_ctx = user_ctx;
    if (cb != NULL) {
        cb(s_link_up, user_ctx);
    }
}
