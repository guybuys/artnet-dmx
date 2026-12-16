/**
 * Art-Net to DMX node for one universe.
 *
 * Ethernet (W5500, DHCP) in, DMX512 on the RS485 port out.
 * USB Serial/JTAG console: status, universe <0-32767>.
 */

#include "artnet.h"
#include "board.h"
#include "cli.h"
#include "dmx.h"
#include "eth.h"
#include "settings.h"
#include "driver/gpio.h"
#include "esp_log.h"

#define TAG "main"

static void on_link(bool link_up, void *user_ctx)
{
    (void)user_ctx;
    gpio_set_level(BOARD_LED_LINK, link_up ? 1 : 0);
}

static void leds_init(void)
{
    gpio_config_t io = {
        .pin_bit_mask = (1ULL << BOARD_LED_LINK) | (1ULL << BOARD_LED_DMX) |
                        (1ULL << BOARD_LED_UNUSED_0) | (1ULL << BOARD_LED_UNUSED_1),
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&io));
    gpio_set_level(BOARD_LED_LINK, 0);
    gpio_set_level(BOARD_LED_DMX, 0);
    gpio_set_level(BOARD_LED_UNUSED_0, 0);
    gpio_set_level(BOARD_LED_UNUSED_1, 0);
}

void app_main(void)
{
    ESP_LOGI(TAG, "Art-Net to DMX");
    leds_init();

    esp_err_t err = settings_init();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "settings init failed %s", esp_err_to_name(err));
    }

    bool dmx_ok = dmx_init() == ESP_OK;
    if (!dmx_ok) {
        ESP_LOGE(TAG, "DMX init failed");
    }

    esp_err_t isr = gpio_install_isr_service(0);
    if (isr != ESP_OK && isr != ESP_ERR_INVALID_STATE) {
        ESP_LOGE(TAG, "GPIO ISR service failed %s", esp_err_to_name(isr));
    }

    const eth_board_config_t board = {
        .spi_host = W5500_SPI_HOST,
        .miso_gpio = W5500_MISO_GPIO,
        .mosi_gpio = W5500_MOSI_GPIO,
        .sck_gpio = W5500_SCK_GPIO,
        .cs_gpio = W5500_CS_GPIO,
        .int_gpio = W5500_INT_GPIO,
        .rst_gpio = W5500_RST_GPIO,
        .clock_mhz = W5500_SPI_CLOCK_MHZ,
    };
    err = eth_init(&board);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "Ethernet init failed %s", esp_err_to_name(err));
    }
    eth_set_link_callback(on_link, NULL);

    uint8_t mac[6] = {0};
    if (eth_get_mac(mac) != ESP_OK) {
        ESP_LOGW(TAG, "MAC unavailable, node name will be AN-000000");
    }
    artnet_init(mac, settings_get_universe());
    artnet_start();

    if (dmx_ok) {
        dmx_start();
    }

    err = cli_start();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "CLI failed %s", esp_err_to_name(err));
    }
    ESP_LOGI(TAG, "USB CLI: status | universe <0-32767>");
}
