/**
 * Art-Net 4 subset used by QLC+: OpPoll / OpPollReply and OpDmx.
 * Only the configured 15-bit port address is copied to the DMX output.
 * The latest packet wins; nothing is queued.
 */

#include "artnet.h"

#include "eth.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "lwip/sockets.h"
#include <errno.h>
#include <unistd.h>
#include <stdio.h>
#include <string.h>

#define TAG "artnet"

#define OP_POLL       0x2000
#define OP_POLL_REPLY 0x2100
#define OP_DMX        0x5000

#define POLL_REPLY_LEN 239

static SemaphoreHandle_t s_lock;
static uint8_t s_slots[ARTNET_SLOTS];
static uint8_t s_mac[6];
static char s_short_name[18];
static char s_long_name[64];
static uint16_t s_universe;
static uint32_t s_frames;
static int64_t s_last_us;
static bool s_has_frame;
static int64_t s_last_poll_log_us;
static int64_t s_last_ignore_log_us;

static void ip_octets(const esp_ip4_addr_t *ip, uint8_t out[4])
{
    out[0] = (uint8_t)esp_ip4_addr1(ip);
    out[1] = (uint8_t)esp_ip4_addr2(ip);
    out[2] = (uint8_t)esp_ip4_addr3(ip);
    out[3] = (uint8_t)esp_ip4_addr4(ip);
}

static bool build_poll_reply(uint8_t pkt[POLL_REPLY_LEN])
{
    esp_netif_ip_info_t ip;
    if (!eth_get_ip_info(&ip)) {
        return false;
    }

    uint16_t universe;
    uint8_t mac[6];
    char short_name[18];
    char long_name[64];

    xSemaphoreTake(s_lock, portMAX_DELAY);
    universe = s_universe;
    memcpy(mac, s_mac, sizeof(mac));
    memcpy(short_name, s_short_name, sizeof(short_name));
    memcpy(long_name, s_long_name, sizeof(long_name));
    xSemaphoreGive(s_lock);

    memset(pkt, 0, POLL_REPLY_LEN);
    memcpy(pkt, "Art-Net", 7);
    pkt[8] = (uint8_t)(OP_POLL_REPLY & 0xFF);
    pkt[9] = (uint8_t)(OP_POLL_REPLY >> 8);
    ip_octets(&ip.ip, &pkt[10]);
    pkt[14] = (uint8_t)(ARTNET_PORT & 0xFF);
    pkt[15] = (uint8_t)(ARTNET_PORT >> 8);
    pkt[16] = 0;
    pkt[17] = 1;
    pkt[18] = (uint8_t)((universe >> 8) & 0x7F);
    pkt[19] = (uint8_t)((universe >> 4) & 0x0F);
    /* Status1: indicator normal (bits 6-4 = 011), authority front panel (bits 3-2 = 01). */
    pkt[23] = 0x34;
    memcpy(&pkt[26], short_name, sizeof(short_name));
    memcpy(&pkt[44], long_name, sizeof(long_name));
    memcpy(&pkt[108], "#0001 [0000] OK", 15);
    pkt[173] = 1;
    pkt[174] = 0x80;
    pkt[182] = 0x80;
    pkt[190] = (uint8_t)(universe & 0x0F);
    pkt[200] = 0x00;
    memcpy(&pkt[201], mac, sizeof(mac));
    ip_octets(&ip.ip, &pkt[207]);
    pkt[211] = 1;
    /* Status2: DHCP configured, DHCP capable, 15-bit port address. */
    pkt[212] = 0x0E;
    return true;
}

static void handle_dmx(const uint8_t *buf, int len)
{
    if (len < 18) {
        return;
    }
    uint8_t subuni = buf[14];
    uint8_t net = buf[15] & 0x7F;
    uint16_t addr = ((uint16_t)net << 8) | subuni;

    uint16_t universe;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    universe = s_universe;
    xSemaphoreGive(s_lock);

    if (addr != universe) {
        int64_t now = esp_timer_get_time();
        if (now - s_last_ignore_log_us > 5000000) {
            s_last_ignore_log_us = now;
            ESP_LOGW(TAG, "ArtDmx universe %u ignored (node is %u)",
                     (unsigned)addr, (unsigned)universe);
        }
        return;
    }

    unsigned dlen = ((unsigned)buf[16] << 8) | buf[17];
    unsigned available = (unsigned)len - 18;
    if (dlen > available) {
        dlen = available;
    }
    if (dlen > ARTNET_SLOTS) {
        dlen = ARTNET_SLOTS;
    }
    if (dlen == 0) {
        return;
    }

    xSemaphoreTake(s_lock, portMAX_DELAY);
    memcpy(s_slots, &buf[18], dlen);
    if (dlen < ARTNET_SLOTS) {
        memset(&s_slots[dlen], 0, ARTNET_SLOTS - dlen);
    }
    s_frames++;
    s_last_us = esp_timer_get_time();
    s_has_frame = true;
    xSemaphoreGive(s_lock);
}

static void handle_packet(int fd, const uint8_t *buf, int len, const struct sockaddr_in *from)
{
    if (len < 10 || memcmp(buf, "Art-Net", 7) != 0 || buf[7] != 0) {
        return;
    }
    uint16_t op = (uint16_t)buf[8] | ((uint16_t)buf[9] << 8);

    if (op == OP_DMX) {
        handle_dmx(buf, len);
        return;
    }
    if (op != OP_POLL) {
        return;
    }

    uint8_t reply[POLL_REPLY_LEN];
    if (!build_poll_reply(reply)) {
        return;
    }
    sendto(fd, reply, sizeof(reply), 0, (const struct sockaddr *)from, sizeof(*from));

    int64_t now = esp_timer_get_time();
    if (now - s_last_poll_log_us > 5000000) {
        s_last_poll_log_us = now;
        ESP_LOGI(TAG, "ArtPoll from %s, universe %u",
                 inet_ntoa(from->sin_addr), (unsigned)s_universe);
    }
}

static int open_socket(void)
{
    int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (fd < 0) {
        ESP_LOGE(TAG, "socket failed errno %d", errno);
        return -1;
    }
    int yes = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));
    setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &yes, sizeof(yes));

    struct sockaddr_in addr = {0};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(ARTNET_PORT);
    addr.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        ESP_LOGW(TAG, "bind %d failed errno %d", ARTNET_PORT, errno);
        close(fd);
        return -1;
    }
    return fd;
}

static void artnet_task(void *arg)
{
    int fd = -1;
    uint8_t buf[18 + ARTNET_SLOTS];

    while (true) {
        if (fd < 0) {
            fd = open_socket();
            if (fd < 0) {
                vTaskDelay(pdMS_TO_TICKS(1000));
                continue;
            }
            ESP_LOGI(TAG, "Listening on UDP %d", ARTNET_PORT);
        }

        struct sockaddr_in from;
        socklen_t from_len = sizeof(from);
        int n = recvfrom(fd, buf, sizeof(buf), 0, (struct sockaddr *)&from, &from_len);
        if (n < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                continue;
            }
            ESP_LOGW(TAG, "recvfrom errno %d", errno);
            close(fd);
            fd = -1;
            vTaskDelay(pdMS_TO_TICKS(200));
            continue;
        }
        handle_packet(fd, buf, n, &from);
    }
}

void artnet_init(const uint8_t mac[6], uint16_t universe)
{
    if (s_lock == NULL) {
        s_lock = xSemaphoreCreateMutex();
    }
    if (universe > 32767) {
        universe = 0;
    }
    memset(s_slots, 0, sizeof(s_slots));
    memcpy(s_mac, mac, sizeof(s_mac));
    snprintf(s_short_name, sizeof(s_short_name), "AN-%02X%02X%02X", mac[3], mac[4], mac[5]);
    snprintf(s_long_name, sizeof(s_long_name), "Art-Net DMX %02X%02X%02X", mac[3], mac[4], mac[5]);
    s_universe = universe;
    s_frames = 0;
    s_last_us = 0;
    s_has_frame = false;
    ESP_LOGI(TAG, "Node %s, universe %u", s_short_name, (unsigned)s_universe);
}

void artnet_start(void)
{
    if (s_lock == NULL) {
        uint8_t mac[6] = {0};
        artnet_init(mac, 0);
    }
    if (xTaskCreatePinnedToCore(artnet_task, "artnet", 6144, NULL, 5, NULL, 0) != pdPASS) {
        ESP_LOGE(TAG, "task create failed");
    }
}

void artnet_set_universe(uint16_t universe)
{
    if (universe > 32767 || s_lock == NULL) {
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_universe = universe;
    xSemaphoreGive(s_lock);
    ESP_LOGI(TAG, "Universe now %u", (unsigned)universe);
}

void artnet_copy_slots(uint8_t slots[ARTNET_SLOTS], artnet_rx_info_t *info)
{
    if (slots == NULL) {
        return;
    }
    if (s_lock == NULL) {
        memset(slots, 0, ARTNET_SLOTS);
        if (info != NULL) {
            memset(info, 0, sizeof(*info));
        }
        return;
    }

    xSemaphoreTake(s_lock, portMAX_DELAY);
    memcpy(slots, s_slots, ARTNET_SLOTS);
    if (info != NULL) {
        info->has_frame = s_has_frame;
        info->frames = s_frames;
        info->universe = s_universe;
        memcpy(info->short_name, s_short_name, sizeof(info->short_name));
        if (s_has_frame) {
            info->age_us = esp_timer_get_time() - s_last_us;
        } else {
            info->age_us = 0;
        }
    }
    xSemaphoreGive(s_lock);
}
