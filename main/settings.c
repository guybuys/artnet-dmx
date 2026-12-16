#include "settings.h"

#include "nvs.h"
#include "nvs_flash.h"
#include "esp_log.h"

#define TAG "settings"
#define SETTINGS_NS  "artnet"
#define KEY_UNIVERSE "universe"

static uint16_t s_universe;

esp_err_t settings_init(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "nvs_flash_init failed %s", esp_err_to_name(err));
        return err;
    }

    s_universe = 0;
    nvs_handle_t handle;
    err = nvs_open(SETTINGS_NS, NVS_READONLY, &handle);
    if (err == ESP_ERR_NVS_NOT_FOUND) {
        return ESP_OK;
    }
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "nvs_open failed %s", esp_err_to_name(err));
        return ESP_OK;
    }

    uint16_t stored = 0;
    err = nvs_get_u16(handle, KEY_UNIVERSE, &stored);
    nvs_close(handle);
    if (err == ESP_OK && stored <= 32767) {
        s_universe = stored;
    }
    ESP_LOGI(TAG, "Universe %u", (unsigned)s_universe);
    return ESP_OK;
}

uint16_t settings_get_universe(void)
{
    return s_universe;
}

esp_err_t settings_set_universe(uint16_t universe)
{
    if (universe > 32767) {
        return ESP_ERR_INVALID_ARG;
    }

    nvs_handle_t handle;
    esp_err_t err = nvs_open(SETTINGS_NS, NVS_READWRITE, &handle);
    if (err != ESP_OK) {
        return err;
    }
    err = nvs_set_u16(handle, KEY_UNIVERSE, universe);
    if (err == ESP_OK) {
        err = nvs_commit(handle);
    }
    nvs_close(handle);
    if (err == ESP_OK) {
        s_universe = universe;
        ESP_LOGI(TAG, "Universe set to %u", (unsigned)universe);
    }
    return err;
}
