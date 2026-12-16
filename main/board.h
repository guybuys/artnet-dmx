/**
 * Pinout of the ELAN ESP32-S3 board, taken from elan_next/main/board.h.
 * One RS485 port (SP3072E) is the single DMX universe output.
 */

#pragma once

#include "driver/spi_master.h"
#include "driver/uart.h"

/* W5500 Ethernet on SPI2. INT is wired, so the driver does not poll. */
#define W5500_INT_GPIO       3
#define W5500_MISO_GPIO      9
#define W5500_MOSI_GPIO      46
#define W5500_SCK_GPIO       10
#define W5500_CS_GPIO        11
#define W5500_RST_GPIO       8
#define W5500_SPI_CLOCK_MHZ  25
#define W5500_SPI_HOST       SPI2_HOST

/* RS485 / DMX. DE is active high; held high because this node only transmits. */
#define DMX_UART_NUM         UART_NUM_2
#define DMX_RX_GPIO          48
#define DMX_TX_GPIO          21
#define DMX_DE_GPIO          47

/* Indicator LEDs, active high.
 * Green (36) is much brighter than orange (37), so activity is on green
 * and the steady link lamp is the dimmer orange one.
 * 38 and 39 are unused and must be driven low or they glow faintly. */
#define BOARD_LED_DMX        36
#define BOARD_LED_LINK       37
#define BOARD_LED_UNUSED_0   38
#define BOARD_LED_UNUSED_1   39
