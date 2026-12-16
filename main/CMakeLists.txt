idf_component_register(
    SRCS "main.c" "eth.c" "dmx.c" "artnet.c" "settings.c" "cli.c"
    INCLUDE_DIRS "."
    REQUIRES driver esp_netif esp_event esp_eth esp_timer nvs_flash console lwip
)
