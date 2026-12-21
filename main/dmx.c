/**
 * DMX512 transmitter.
 *
 * A 0x00 byte at 8N2 is nine low bits (start + data) followed by two high
 * stop bits. At 51136 baud that is a 176 µs break and a 39 µs mark-after-break.
 * The slot bytes then go out at 250000 baud, 8N2, which divides cleanly from
 * both the 40 MHz and 80 MHz UART clocks on this chip.
 *
 * The SP3072E driver enable stays high. This node never receives on the bus.
 */

#include "dmx.h"

#include "board.h"
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <string.h>

#define TAG "dmx"

#define DMX_DATA_BAUD   250000
#define DMX_BREAK_BAUD  51136

static uint32_t s_frames_sent;

static void dmx_send_frame(const uint8_t slots[ARTNET_SLOTS])
{
    uint8_t frame[1 + ARTNET_SLOTS];
    frame[0] = 0x00;
    memcpy(&frame[1], slots, ARTNET_SLOTS);

    uart_flush_input(DMX_UART_NUM);

    const uint8_t break_byte = 0x00;
    uart_set_baudrate(DMX_UART_NUM, DMX_BREAK_BAUD);
    uart_write_bytes(DMX_UART_NUM, &break_byte, 1);
    uart_wait_tx_done(DMX_UART_NUM, pdMS_TO_TICKS(10));

    uart_set_baudrate(DMX_UART_NUM, DMX_DATA_BAUD);
    uart_write_bytes(DMX_UART_NUM, frame, sizeof(frame));
    uart_wait_tx_done(DMX_UART_NUM, pdMS_TO_TICKS(40));
    s_frames_sent++;
}

static void dmx_task(void *arg)
{
    uint8_t slots[ARTNET_SLOTS];
    bool live = false;

    ESP_LOGI(TAG, "DMX output started");
    while (true) {
        artnet_rx_info_t info;
        artnet_copy_slots(slots, &info);
        bool now_live = info.has_frame && info.age_us >= 0 && info.age_us < ARTNET_HOLD_US;
        if (!info.has_frame) {
            memset(slots, 0, sizeof(slots));
        }
        if (now_live != live) {
            live = now_live;
            gpio_set_level(BOARD_LED_DMX, live ? 1 : 0);
            ESP_LOGI(TAG, "%s", live ? "DMX live" : (info.has_frame ? "DMX holding" : "DMX blackout"));
        }
        dmx_send_frame(slots);
    }
}

esp_err_t dmx_init(void)
{
    gpio_config_t de = {
        .pin_bit_mask = 1ULL << DMX_DE_GPIO,
        .mode = GPIO_MODE_OUTPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_DISABLE,
    };
    ESP_ERROR_CHECK(gpio_config(&de));
    gpio_set_level(DMX_DE_GPIO, 1);

    uart_config_t cfg = {
        .baud_rate = DMX_DATA_BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_2,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };

    esp_err_t err = uart_driver_install(DMX_UART_NUM, 256, 0, 0, NULL, 0);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "uart_driver_install failed %s", esp_err_to_name(err));
        return err;
    }
    err = uart_param_config(DMX_UART_NUM, &cfg);
    if (err != ESP_OK) {
        return err;
    }
    err = uart_set_pin(DMX_UART_NUM, DMX_TX_GPIO, DMX_RX_GPIO, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
    if (err != ESP_OK) {
        return err;
    }

    ESP_LOGI(TAG, "UART%d TX %d RX %d DE %d, DE held high",
             (int)DMX_UART_NUM, DMX_TX_GPIO, DMX_RX_GPIO, DMX_DE_GPIO);
    return ESP_OK;
}

void dmx_start(void)
{
    if (xTaskCreatePinnedToCore(dmx_task, "dmx", 5120, NULL, 6, NULL, 1) != pdPASS) {
        ESP_LOGE(TAG, "dmx task create failed");
    }
}

uint32_t dmx_frames_sent(void)
{
    return s_frames_sent;
}
