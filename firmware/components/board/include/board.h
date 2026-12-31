// Every pin number in the firmware lives here, with one set per board.
// Choose the board with `idf.py menuconfig` -> Board.
#pragma once

#include "sdkconfig.h"

#if CONFIG_BOARD_WROOM1_DEV
#define BOARD_NAME "ESP32-S3-WROOM-1 dev board"
#define BOARD_I2C0_SDA 4
#define BOARD_I2C0_SCL 5

#elif CONFIG_BOARD_XIAO_ESP32S3
#define BOARD_NAME "XIAO ESP32-S3"
#define BOARD_I2C0_SDA 5  // pin D4
#define BOARD_I2C0_SCL 6  // pin D5

#else
#error "No board selected. Run idf.py menuconfig and open the Board menu."
#endif

// Highest I2C speed that both the ESP32-S3 and the LSM6DSOX support.
#define BOARD_I2C_HZ 400000
