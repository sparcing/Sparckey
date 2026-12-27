#include <math.h>
#include <stdio.h>

#include "bench.h"
#include "board.h"
#include "esp_app_desc.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define PROBE_TIMEOUT_MS 20
#define REST_CHECK_MS 100

static bool check(bool ok, const char *what)
{
    printf("[%s] %s\n", ok ? "PASS" : "FAIL", what);
    return ok;
}

static bool answers(bench_t *bench, uint8_t addr)
{
    return i2c_master_probe(bench->i2c, addr, PROBE_TIMEOUT_MS) == ESP_OK;
}

static bool find_mux(bench_t *bench)
{
    char text[64];
    snprintf(text, sizeof(text), "Step 2: mux answers at 0x%02X", MUX_DEFAULT_ADDR);
    if (check(answers(bench, MUX_DEFAULT_ADDR), text)) {
        return true;
    }

    printf("       Addresses that did answer:");
    int found = 0;
    for (uint8_t addr = 0x08; addr < 0x78; addr++) {
        if (answers(bench, addr)) {
            printf(" 0x%02X", addr);
            found++;
        }
    }
    printf("%s\n", found ? "" : " none");
    if (found) {
        printf("       Hint: 0x71-0x77 means the mux's address jumpers are set.\n");
    } else {
        printf("       Hint: check 3.3V and GND, and that SDA is on GPIO%d and SCL on GPIO%d.\n",
               BOARD_I2C0_SDA, BOARD_I2C0_SCL);
    }
    return false;
}

// Makes sure the mux really opens and closes channels, and that no IMU bypasses it.
static bool check_mux_channels(bench_t *bench)
{
    uint8_t mask = 0xFF;
    bool ok = mux_close_all(&bench->mux) == ESP_OK &&
              mux_read_open_mask(&bench->mux, &mask) == ESP_OK && mask == 0;
    if (!check(ok, "Step 2: mux can close all channels")) {
        return false;
    }

    const esp_err_t default_probe = i2c_master_probe(bench->i2c, IMU_I2C_ADDR_DEFAULT, PROBE_TIMEOUT_MS);
    const esp_err_t alternate_probe = i2c_master_probe(bench->i2c, IMU_I2C_ADDR_ALTERNATE, PROBE_TIMEOUT_MS);
    printf("       Closed-channel probe 0x%02X: %s\n", IMU_I2C_ADDR_DEFAULT, esp_err_to_name(default_probe));
    printf("       Closed-channel probe 0x%02X: %s\n", IMU_I2C_ADDR_ALTERNATE, esp_err_to_name(alternate_probe));
    ok = default_probe != ESP_OK && alternate_probe != ESP_OK;
    if (!check(ok, "Step 2: no IMU answers while all channels are closed")) {
        printf("       Hint: an IMU is plugged into the mux's main connector instead of a numbered one.\n");
    }
    return ok;
}

static bool find_imu(bench_t *bench, int n)
{
    char text[64];
    uint8_t id = 0;
    const bool ok = imu_read_id(&bench->imu[n], &id) == ESP_OK && id == IMU_WHO_AM_I;

    snprintf(text, sizeof(text), "Step 3: IMU %d identifies itself as 0x%02X", n, IMU_WHO_AM_I);
    if (check(ok, text)) {
        return true;
    }

    if (id != 0) {
        printf("       Got 0x%02X, so this is not an LSM6DSOX.\n", id);
    } else if (mux_select(&bench->mux, n) == ESP_OK && answers(bench, IMU_I2C_ADDR_ALTERNATE)) {
        printf("       Hint: it answers at 0x6B. Undo the address jumper on the back of the IMU.\n");
    } else {
        printf("       Hint: nothing answered on mux channel %d. Check that cable.\n", n);
    }
    return false;
}

// A sensor lying still should feel 1 g of gravity.
static bool check_at_rest(bench_t *bench, int n)
{
    imu_t *imu = &bench->imu[n];
    imu_sample_t samples[IMU_MAX_SAMPLES_PER_READ];
    imu_read_result_t read = {0};
    char text[96];

    if (!check(imu_start(imu) == ESP_OK, "        settings accepted")) {
        return false;
    }
    vTaskDelay(pdMS_TO_TICKS(REST_CHECK_MS));
    if (imu_read(imu, samples, &read) != ESP_OK || read.samples == 0 || read.corrupt) {
        return check(false, "        FIFO gives clean data");
    }

    float sum[3] = {0};
    for (size_t i = 0; i < read.samples; i++) {
        for (int axis = 0; axis < 3; axis++) {
            sum[axis] += samples[i].accel[axis] * IMU_ACCEL_G_PER_LSB / read.samples;
        }
    }
    const float g = sqrtf(sum[0] * sum[0] + sum[1] * sum[1] + sum[2] * sum[2]);
    snprintf(text, sizeof(text), "        feels %.2f g at rest (expect about 1)", g);
    const bool ok = check(g > 0.8f && g < 1.2f, text);
    if (!ok) {
        printf("       Hint: keep the sensors still on the table and run TEST again.\n");
    }
    return ok;
}

bool self_test_run(bench_t *bench)
{
    printf("\nSELFTEST BEGIN\n");
    printf("%s, firmware %s\n", BOARD_NAME, esp_app_get_description()->version);
    check(true, "Step 1: the ESP32 is running");

    bool ok = find_mux(bench) && check_mux_channels(bench);
    if (ok) {
        for (int n = 0; n < IMU_COUNT; n++) {
            // Not short-circuited: report every IMU even if an earlier one failed.
            const bool imu_ok = find_imu(bench, n) && check_at_rest(bench, n);
            ok = ok && imu_ok;
        }
    }
    printf("SELFTEST %s\n", ok ? "PASS" : "FAIL");
    fflush(stdout);
    return ok;
}
