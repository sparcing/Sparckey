# Running the first two tests

1. **Phase 0 test:** checks on a desk that the ESP32 can read all three IMUs without losing data.
2. **Glove test:** checks that we can tell when a finger taps, and which finger it was.

Do them in this order. Both use the same firmware, so you only flash the ESP32 once.

## Before you start

- **Wiring:** connect everything as shown in the [Phase 0 wiring table](../firmware/test_apps/phase0_test/README.md#wiring).
- **Code:** pull the latest `main`.
- **Python:** 3.11 or newer.
- **ESP-IDF:** install [v5.5](https://docs.espressif.com/projects/esp-idf/en/v5.5.7/esp32s3/get-started/index.html).
- **USB:** plug into the port labelled **USB**, not UART.

## 1. Flash the ESP32

Search for "ESP-IDF" in the Windows Start menu and open its terminal. It doesn't open in our repo, so go to your
Sparckey folder first:

```
cd C:\path\to\Sparckey
cd firmware/test_apps/phase0_test
idf.py -p COM5 flash
```

Replace `COM5` with your port, which is listed in Device Manager under **Ports (COM & LPT)**. The first build is slow.

If it can't connect, hold **BOOT**, press and release **RESET**, let go of **BOOT**, and run the command again.
Press **RESET** once it finishes.

## 2. Phase 0 test

Leave the sensors still on the desk. Open a normal terminal in the Sparckey folder and run:

```
cd tools/phase0_bench
pip install -r requirements.txt
python phase0_check.py --seconds 30
```

This should end with `PASS, but this was a short or partial run`. If it does, run the full 10-minute test:

```
python phase0_check.py
```

You want `PASS: Phase 0 data gate met.` If you get a FAIL, read the hint it prints and check
[If something fails](../firmware/test_apps/phase0_test/README.md#if-something-fails). Don't move on to the glove until
this passes.

## 3. Put the IMUs on the glove

Use a right-handed glove. Unplug the USB cable, then tape the IMUs on:

| Mux channel | Where the IMU goes |
|---|---|
| 0 | Back of the hand |
| 1 | Thumb, outer segment |
| 2 | Index finger, middle segment |

Tape them tightly, because a sensor that wobbles blurs the taps. Leave enough slack in the cables to bend your fingers.

## 4. Glove test

Plug back in. In the same terminal as step 2, run:

```
cd ../tap_test
python tap_test.py
```

Keep your hand still until the window says **Ready**. Then tap the table with your thumb and index finger, one at a time,
and check that the matching bar jumps the most. If the wrong one does, two IMUs are on the wrong mux channels.

Now try these:

1. **Tap the table.** Your index finger should type `J`, and your thumb should type a space (shown as `␣`).
2. **Try to fool it.** Wave your hand, bump the table and tap your middle finger. Nothing should be typed.
3. **Get a score.** Click the window, then type `J` and space on a real keyboard with the glove on. Leave a short gap
   between presses, because taps closer than about 0.2 s can be missed.

If it misses soft taps, drag the slider left. If random bumps get through, drag it right.

When you're done, close the window and send the team the score and the slider's final value. The default setting has only
been tried on simulated data, so real results matter even if they're bad.

## Common problems

| Problem | Fix |
|---|---|
| `Could not tell which port is the ESP32` | Add your port to the command, such as `--port COM5` |
| The port is busy or access is denied | Close `idf.py monitor` and any other test, because only one program can use the port |
| `The ESP32 did not answer` | Check the port, press **RESET** and try again. If that fails, flash it again |
| The glove test says the self-test failed | Keep your hand still while it starts, then check the cable of the IMU it names |
| The window says data was lost, or there is no data from an IMU | A cable is loose, often from bending your fingers |

To save runs and tune the settings, see the [tap test README](../tools/tap_test/README.md).
