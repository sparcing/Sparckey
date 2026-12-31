# Phase 0 bench test

Answers one question: can the ESP32 read three IMUs through one mux at 416 Hz without losing anything?

## Wiring

| From | To |
|---|---|
| ESP32 3V3 | Mux 3.3V (**not** 5 V) |
| ESP32 GND | Mux GND |
| ESP32 GPIO4 | Mux SDA |
| ESP32 GPIO5 | Mux SCL |
| Mux connectors 0, 1, 2 | IMU 0, 1, 2 (one plug-in cable each) |

Don't plug an IMU into the mux's main connector. Pin numbers live in `components/board/include/board.h`.

## Run it

You need [ESP-IDF v5.5](https://docs.espressif.com/projects/esp-idf/en/v5.5.7/esp32s3/get-started/index.html).
If your board has two USB ports, use the one labelled **USB**, not UART. Replace `COM5` with your port.

In an ESP-IDF terminal, from this folder:

```
idf.py -p COM5 flash
```

Then, from `tools/phase0_bench`, with the sensors lying still:

```
pip install -r requirements.txt
python phase0_check.py --port COM5 --imus 0 --seconds 30   # step 4: one IMU
python phase0_check.py --port COM5 --seconds 30 --plot     # step 5: all three, with a live graph
python phase0_check.py --port COM5                         # step 6: the 10-minute gate test
```

Each run starts with a self-test (steps 1 to 3) and ends with PASS or FAIL. Only one program can use the
port at a time, so close `idf.py monitor` first.

## If something fails

| Message | Likely cause |
|---|---|
| Self-test failure | Read the hint printed under it |
| Missing packet numbers | Data was lost between the ESP32 and the laptop. Use the native USB port |
| IMU overflow flags | The ESP32 read the IMUs too slowly |
| Failed I2C reads, or damaged readings | Loose or long wires between the ESP32, mux and IMUs |
| The ESP32 did not answer | Wrong port, or the firmware isn't flashed |
| Build can't find `xtensa-esp32s3-elf-gcc` | Reinstall the ESP-IDF tools. If it disappears again, antivirus is removing it |

Only have the UART port? See `sdkconfig.uart`.

## Tests that don't need hardware

From the repo root. The C tests also need `gcc`, and are skipped without it.

```
python -m unittest discover tools/phase0_bench
```
