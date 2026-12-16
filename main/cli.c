#include "cli.h"

#include "artnet.h"
#include "dmx.h"
#include "eth.h"
#include "settings.h"
#include "esp_console.h"
#include "esp_log.h"
#include <stdio.h>
#include <stdlib.h>

#define TAG "cli"

static int cmd_status(int argc, char **argv)
{
    (void)argc;
    (void)argv;

    uint8_t mac[6] = {0};
    bool have_mac = eth_get_mac(mac) == ESP_OK;
    esp_netif_ip_info_t ip;
    bool have_ip = eth_get_ip_info(&ip);

    uint8_t slots[ARTNET_SLOTS];
    artnet_rx_info_t rx;
    artnet_copy_slots(slots, &rx);

    printf("link: %s\n", eth_has_link() ? "up" : "down");
    if (have_ip) {
        printf("ip: " IPSTR " (%s)\n", IP2STR(&ip.ip), eth_uses_dhcp() ? "dhcp" : "static");
    } else {
        printf("ip: none\n");
    }
    if (have_mac) {
        printf("mac: %02x:%02x:%02x:%02x:%02x:%02x\n",
               mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    }
    printf("name: %s\n", rx.short_name[0] ? rx.short_name : "-");
    printf("universe: %u\n", (unsigned)rx.universe);
    printf("artdmx: %lu\n", (unsigned long)rx.frames);
    if (!rx.has_frame) {
        printf("last artdmx: never\n");
        printf("dmx: blackout\n");
    } else if (rx.age_us < ARTNET_HOLD_US) {
        printf("last artdmx: %lld ms\n", (long long)(rx.age_us / 1000));
        printf("dmx: live\n");
    } else {
        printf("last artdmx: %lld ms\n", (long long)(rx.age_us / 1000));
        printf("dmx: blackout\n");
    }
    printf("dmx frames: %lu\n", (unsigned long)dmx_frames_sent());
    return 0;
}

static int cmd_universe(int argc, char **argv)
{
    if (argc < 2) {
        printf("universe: %u\n", (unsigned)settings_get_universe());
        return 0;
    }

    char *end = NULL;
    long value = strtol(argv[1], &end, 10);
    if (end == argv[1] || *end != '\0' || value < 0 || value > 32767) {
        printf("universe must be 0..32767\n");
        return 1;
    }

    esp_err_t err = settings_set_universe((uint16_t)value);
    if (err != ESP_OK) {
        printf("save failed: %s\n", esp_err_to_name(err));
        return 1;
    }
    artnet_set_universe((uint16_t)value);
    printf("universe %ld saved\n", value);
    return 0;
}

esp_err_t cli_start(void)
{
    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t repl_config = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    repl_config.prompt = "artnet> ";

    esp_console_register_help_command();

    const esp_console_cmd_t status = {
        .command = "status",
        .help = "Show link, IP, universe and DMX state",
        .func = &cmd_status,
    };
    const esp_console_cmd_t universe = {
        .command = "universe",
        .help = "Show or set the Art-Net universe (0-32767), saved in NVS",
        .hint = "[0-32767]",
        .func = &cmd_universe,
    };
    ESP_ERROR_CHECK(esp_console_cmd_register(&status));
    ESP_ERROR_CHECK(esp_console_cmd_register(&universe));

#if defined(CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG)
    esp_console_dev_usb_serial_jtag_config_t hw_config = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    esp_err_t err = esp_console_new_repl_usb_serial_jtag(&hw_config, &repl_config, &repl);
#else
    esp_err_t err = ESP_ERR_NOT_SUPPORTED;
#endif
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "console init failed %s", esp_err_to_name(err));
        return err;
    }
    return esp_console_start_repl(repl);
}
