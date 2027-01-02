# Keyboardless Keyboard: Master Spec

**Status:** Draft v0.2 · **Last updated:** 2027-01-02 · **Team:** 3 people · **Primary dev OS:** Windows

This is the single reference for the project: what we are building, the parts, the firmware, the model, the laptop app, known limits, the order of work, and the budget. Update it when a decision changes, and log the change in [Decision log](#18-decision-log).

---

## Contents

1. [Project overview](#1-project-overview)
2. [How it works](#2-how-it-works)
3. [Hardware components](#3-hardware-components)
4. [Hardware design details](#4-hardware-design-details)
5. [Firmware](#5-firmware)
6. [The model and decoder](#6-the-model-and-decoder)
7. [Laptop app (backend)](#7-laptop-app-backend)
8. [Calibration](#8-calibration)
9. [Latency budget](#9-latency-budget)
10. [Limitations and risks](#10-limitations-and-risks)
11. [Development workflow](#11-development-workflow)
12. [Data collection plan](#12-data-collection-plan)
13. [Testing and success metrics](#13-testing-and-success-metrics)
14. [Cost estimate](#14-cost-estimate)
15. [Safety, privacy and security](#15-safety-privacy-and-security)
16. [Repository and tooling](#16-repository-and-tooling)
17. [Open questions](#17-open-questions)
18. [Decision log](#18-decision-log)
19. [References and prior art](#19-references-and-prior-art)
20. [Glossary](#20-glossary)

---

## 1. Project overview

### What we are building

A pair of gloves that lets you type on any surface (a table, your lap) as if a keyboard were there. Motion sensors on each finger detect when a finger taps and how it is bent. A small computer on the wrist turns those taps into keystrokes, and a word-prediction model fixes the mistakes, the way a phone keyboard autocorrects. To the computer, the glove looks like an ordinary keyboard.

### Why

- Type without carrying a keyboard: on a couch, in a lab, with AR/VR headsets, or at a standing desk.
- Keep QWERTY muscle memory. Users don't have to learn a new layout.

### Goals

| Goal | Description |
|---|---|
| G1 | Detect finger taps on a surface reliably, with very few false taps while idle |
| G2 | Turn taps into text at a usable speed and accuracy with the help of a language model |
| G3 | Appear to any computer as a standard keyboard (USB or Bluetooth), with no driver |
| G4 | Optional laptop app that improves accuracy with a bigger model |
| G5 | Battery powered, wireless, wearable for a few hours |

### Non-goals (for now)

- Typing in mid-air. This is a stretch goal for after surface typing works (see [Phase 6](#phase-6-stretch-goals)).
- Phones and tablets as the main target. They will work through the on-chip keyboard mode, but we won't build a mobile app.
- A full product with certification, manufacturing or retail packaging.

### Core design decision: keys relative to the hand, not the table

IMUs (motion sensors) can't track absolute position for more than a fraction of a second, because small errors grow quickly (see [Limitations](#10-limitations-and-risks)). So the glove never tries to know where the hand is on the table. It works out:

1. **When** a tap happens (the impact spike).
2. **Which finger** tapped.
3. **How that finger was bent and spread** at the moment of the tap (which row and column it was reaching for).

Because the keys are defined relative to the hand, the user can lift their hands, move, and come back without recalibrating.

---

## 2. How it works

### System diagram

```mermaid
flowchart LR
    subgraph Glove["Each glove"]
        IMU["6 IMUs<br/>5 fingers + back of hand"] -->|I2C via 2 muxes| MCU["XIAO ESP32-S3<br/>on the wrist"]
        HAP["Haptic motor"] --- MCU
        BAT["LiPo battery"] --- MCU
    end
    MCU -->|"USB or BLE keyboard (HID)<br/>letters"| OS["Computer OS<br/>(any app)"]
    MCU -->|"USB serial or BLE data<br/>key probabilities"| APP["Laptop tray app<br/>(optional, bigger model)"]
    APP -->|"corrected word"| MCU
```

### Data flow for one keystroke

1. Each IMU samples acceleration and rotation about 416 times a second and stores readings in its own buffer (FIFO).
2. The ESP32-S3 reads all six buffers in batches.
3. A **tap detector** spots the impact spike and decides which finger it came from.
4. A **per-tap model** looks at a short window of motion around the tap and outputs a probability for each key that finger could have meant.
5. The **decoder** combines those probabilities with a word list or language model and keeps the most likely words so far.
6. The glove immediately types its best-guess letter as a normal keyboard.
7. When the user taps space, the decoder picks the best whole word. If it differs from what was typed, the glove sends backspaces and the corrected word.

### Two halves, one keyboard

The two gloves work like a split mechanical keyboard. The **right glove is the main unit** that connects to the computer. The **left glove** sends its taps to the right glove over a wireless link. The computer sees one keyboard.

---

## 3. Hardware components

Prices are USD list prices from the linked pages as of December 2026 and will change. Quantities are **per glove** unless noted.

| # | Component | Qty per glove | Unit price | What it does | Link |
|---|---|---|---|---|---|
| 1 | Seeed Studio XIAO ESP32-S3 | 1 | $7.49 | The brain. Reads sensors, runs the models, acts as a USB/Bluetooth keyboard, charges the battery | [seeedstudio.com](https://www.seeedstudio.com/XIAO-ESP32S3-p-5627.html) |
| 2 | Adafruit LSM6DSOX 6-DoF IMU (STEMMA QT) | 6 | $11.95 | Motion sensors. One per finger and one on the back of the hand | [adafruit.com](https://www.adafruit.com/products/4438) |
| 3 | SparkFun Qwiic Mux, 8-channel (TCA9548A) | 2 | $6.95 | Lets several identical sensors share the I2C bus | [sparkfun.com](https://www.sparkfun.com/sparkfun-qwiic-mux-breakout-8-channel-tca9548a.html) |
| 4 | Adafruit DRV2605L haptic driver (STEMMA QT) | 1 | $7.95 | Drives the vibration motor with crisp "click" effects | [adafruit.com](https://www.adafruit.com/products/2305) |
| 5 | Adafruit vibrating mini motor disc | 1 | $1.95 | Buzzes on each registered keystroke so the user knows it counted | [adafruit.com](https://www.adafruit.com/product/1201) |
| 6 | Adafruit LiPo battery, 3.7 V 500 mAh | 1 | $7.95 | Powers the glove. About 29 × 36 × 4.75 mm, 10.5 g | [adafruit.com](https://adafruit.com/products/1578) |
| 7 | STEMMA QT / Qwiic cable, 300 mm | 8 | $1.25 | Plug-in wiring from the muxes to each sensor and the haptic driver | [adafruit.com](https://www.adafruit.com/products/5384) |
| 8 | STEMMA QT to male header cable, 150 mm | 2 | $0.95 | Connects the XIAO's pins to the two muxes | [adafruit.com](https://www.adafruit.com/products/4209) |
| 9 | Thin snug glove (cycling liner or similar) | 1 | ~$15 (estimate) | The base garment the sensors attach to | Any store |
| 10 | Mounting and wiring supplies | 1 set | ~$15 (estimate) | Velcro or silicone finger rings, heat shrink, hookup wire, headers, JST-PH battery connector | Any store |

**Bench board:** Phase 0 uses the ESP32-S3-WROOM-1 dev board we already have. It has the same ESP32-S3 chip as the XIAO, so code moves over with mostly pin changes, but it's too big to wear on the wrist. The XIAO is still the board for the compact glove.

**Alternative IMUs if the LSM6DSOX is out of stock** (it was at the time of writing): [Adafruit LSM6DS3TR-C](https://www.adafruit.com/products/4503) ($9.95), a cheaper entry-level part with a selectable I2C address, or [Adafruit LSM6DSO32](https://www.adafruit.com/products/4692), which has the same pinout and firmware as the LSM6DSOX. Use the same IMU model on every finger.

### What each component does, in detail

**XIAO ESP32-S3 (the brain).** A thumb-sized board, 21 × 17.5 mm, with a dual-core 240 MHz processor, 8 MB flash and 8 MB PSRAM. We chose it because:
- It has **native USB**, so it can show up as a keyboard and a serial port at the same time over one cable. The original ESP32 can't do this.
- It has **Bluetooth Low Energy** for wireless keyboard mode.
- It has a **built-in LiPo charger**, so no separate charging board is needed.
- Its **vector instructions** speed up the small neural network.
- 8 MB of flash is enough for a word list of tens of thousands of words.

**LSM6DSOX IMUs (the sensors).** Each one combines a 3-axis accelerometer (linear motion and gravity) and a 3-axis gyroscope (rotation). On each finger:
- The **accelerometer** catches the sharp spike when the fingertip hits the surface, which tells us *when* and *which finger*.
- The **gyroscope plus gravity** gives the finger's angle, which tells us *which row* (how bent) and roughly *which column* (how spread).
- The **back-of-hand IMU** is the reference. Finger angles are measured relative to it, so tilting the whole hand or typing on your lap doesn't confuse the system.

Each IMU has a 3 KB FIFO buffer (up to 9 KB with compression), about 0.6 s of data at 416 Hz, so the ESP32 can read data in batches instead of every sample. It draws about 0.55 mA in high-performance mode. The breakout board is 25.6 × 17.8 × 4.6 mm and 1.7 g, which fits on the back of a finger segment. We'll mount it on the middle segment of each finger and the thumb's outer segment.

**I2C multiplexers (TCA9548A).** All six IMUs are the same model, and the LSM6DSOX only offers two I2C addresses. The mux works like a switch: the ESP32 tells it which channel to connect, then talks to the sensor on that channel. Every sensor can keep the same address, because only one channel is open at a time. One mux has enough channels for all six IMUs. We use two, one on each of the ESP32-S3's two I2C buses, only to split the data load (see [4.2](#42-i2c-bus-layout-and-bandwidth)).

**DRV2605L haptic driver + vibration motor.** Gives a short buzz each time a keystroke registers. This matters a lot for a keyboard with no keys: users type more consistently with feedback, and they notice missed taps immediately. The driver has over 100 built-in effects, so a crisp "click" is one register write.

**LiPo battery.** 500 mAh at 3.7 V. Estimated runtime is about 5 hours (see [4.4](#44-power-budget)). The battery has a JST-PH connector, but the XIAO has solder pads, so we need a matching connector or have to solder it.

**STEMMA QT cables.** Plug-in 4-wire cables (power, ground, data, clock). They mean the first prototype needs almost no soldering, so sensors can be swapped in minutes.

---

## 4. Hardware design details

### 4.1 Sensor placement

| Sensor | Location | Why there |
|---|---|---|
| IMU 0 | Back of hand, over the metacarpals | Reference frame for all finger angles |
| IMU 1 | Thumb, outer segment | Thumb mainly taps space |
| IMU 2–5 | Index to pinky, middle segment | Captures both knuckle bends that set the row, and moves strongly on each tap |
| Haptic motor | Inside of the wrist strap | Felt clearly, away from the sensors |
| XIAO + muxes + battery | Wrist, in a small case or pouch | Keeps weight off the fingers |

Sensors must sit firmly. Any wobble between sensor and finger shows up as noise and changes between sessions. Use a snug ring (silicone or Velcro) around each finger segment, not just glue on loose fabric.

### 4.2 I2C bus layout and bandwidth

**Which bus when:** every breakout-board prototype uses **I2C with muxes**. The custom PCB (Phase 5) uses **SPI**.

| Stage | Board | Sensor bus | What changes from the stage before |
|---|---|---|---|
| Phase 0 bench | ESP32-S3-WROOM-1 dev board | I2C, 1 mux, 3 IMUs | n/a |
| Glove prototypes | WROOM-1 or XIAO | I2C, 2 muxes, 6 IMUs | Second bus and mux; pin numbers if the board changes |
| Custom PCB | WROOM-1 module on our PCB | SPI, no muxes | New hardware, plus the bus code (see [5.4](#54-firmware-libraries)) |

The full glove layout is:

The ESP32-S3 has **two I2C controllers**, and Espressif's docs cap each bus at **400 kHz** (Fast mode).

```
I2C bus 0 (400 kHz) -> Mux A -> ch0: back-of-hand IMU, ch1: thumb IMU, ch2: index IMU
I2C bus 1 (400 kHz) -> Mux B -> ch0: middle IMU, ch1: ring IMU, ch2: pinky IMU, ch3: DRV2605L haptics
```

**Bandwidth check.** At 400 kHz, each byte takes 9 clock cycles, so one bus can move at most about 44 KB/s. In FIFO mode, each accelerometer or gyroscope reading is 7 bytes (1 tag + 6 data), so one IMU sample with both is 14 bytes.

| Sample rate | Per bus (3 IMUs) | Share of the 44 KB/s ceiling | Verdict |
|---|---|---|---|
| 416 Hz | 3 × 14 × 416 ≈ 17.5 KB/s | ~39% plus overhead | Safe. **Default for the prototype** |
| 833 Hz | ≈ 35 KB/s | ~79% plus overhead | Too tight once mux switching and addressing are counted |

So the prototype samples at **416 Hz**. Measure the real throughput in Phase 0 before relying on these numbers.

**Why not SPI from the start?** SPI is about 25 times faster (the LSM6DSOX allows up to 10 MHz) and needs no muxes, because each sensor gets its own chip select (CS) wire. But I2C is fast enough at 416 Hz, we already have the muxes, and SPI has costs on a breakout-board glove:
- It needs 6 soldered wires per sensor instead of a 4-wire plug-in cable.
- Six IMUs (9 pins) plus haptics (2 pins) would use all 11 XIAO pins. I2C uses 4, which leaves room for a battery-level pin and five fingertip sensors (Q6).

If Phase 2 shows that 416 Hz is too slow, try SPI on the breakout boards then instead of waiting for the PCB.

### 4.3 Data link to the laptop

| Link | Use | Delay | Notes |
|---|---|---|---|
| USB (wired) | Development and data recording | ~1 ms | One cable shows up as a keyboard **and** a serial (COM) port |
| BLE (wireless) | Normal use | 7.5–30 ms per packet | Standard keyboard service plus a custom data service |
| Left to right glove | Normal use | To be measured | BLE (as split keyboards do) or ESP-NOW. Test both in Phase 4 |

Raw data from one glove during recording is about 6 IMUs × 12 bytes × 416 Hz ≈ 30 KB/s, which is trivial over USB. That's why all early development uses USB.

### 4.4 Power budget

| Load | Current (approx.) |
|---|---|
| XIAO ESP32-S3 with BLE active | ~85 mA (Seeed's figure) |
| 6 IMUs at 0.55 mA | ~3.3 mA |
| Haptic motor, 3 V, short pulses (~10% duty while typing) | ~6 mA average |
| **Total** | **~95 mA** |

500 mAh ÷ 95 mA ≈ **5 hours** of active typing. Treat this as an estimate and measure it in Phase 4. Power-saving modes (BLE sleep between keystrokes, IMUs in low-power mode while idle) can extend it later.

### 4.5 Wiring durability

Fingers flex thousands of times an hour. Rules:
- Route cables along the back of the fingers, with a small slack loop over each knuckle.
- Use strain relief (heat shrink, a dab of hot glue) where a cable meets a board.
- Never let a solder joint sit on a bending part of the glove.
- Keep spares of the sensors and cables (budgeted in [section 14](#14-cost-estimate)).

---

## 5. Firmware

Written in C with **ESP-IDF** (Espressif's official framework, built on FreeRTOS). Arduino is fine for Phase 0 bench tests, but ESP-IDF gives better control over USB, BLE, timing and memory.

Two rules keep the later board and bus changes small:
- **All pin numbers live in one header file**, with one set per board.
- **Only the bus code knows about I2C and the muxes.** Everything above it asks for "samples from IMU n".

### 5.1 Firmware tasks

| Task | Core | Rate | Job |
|---|---|---|---|
| `sensor_task`, one per I2C bus | 1 | Every ~10 ms | Reads the FIFOs of the IMUs on its bus and timestamps the samples |
| `tap_task` | 1 | Per new data | Runs the tap detector and per-tap model, and emits key probabilities |
| `decoder_task` | 0 | Per tap | Updates the candidate words and picks the best-guess letter and the word on space |
| `output_task` | 0 | Per event | Sends HID keystrokes over USB or BLE, and data packets to the laptop app |
| `link_task` | 0 | Continuous | Left-to-right glove link (right glove only receives) |
| `ui_task` | 0 | Per event | Haptic feedback, mode gestures, battery level, status LED |

**Why one sensor task per bus:** a read makes its task wait until the bus is done. With a single task, the second bus would sit idle until the first one finished. One IMU takes about 2 ms to read (measured), so six in a row would take 12 ms of every 10 ms. With two tasks, both buses move data at the same time. Only `output_task` sends data to the laptop, so packets never get mixed up.

### 5.2 Processing pipeline

1. **Sampling.** Every IMU runs at 416 Hz with accelerometer and gyroscope in FIFO mode. Readings are timestamped so all six line up.
2. **Orientation.** A small sensor-fusion filter (a Madgwick or Mahony filter) estimates each IMU's orientation from the gyroscope and gravity. Finger angles = finger orientation relative to the back-of-hand orientation.
3. **Tap detection.** A rule-based first version: the acceleration spike on one finger crosses a threshold and is clearly bigger than on its neighbours. It's replaced later by a small learned detector trained on recorded data.
4. **Per-tap key model.** Takes a window of about 100 ms around the tap (all six IMUs, plus finger angles) and outputs a probability for each key that hand can type.
5. **Decoder.** Combines the per-tap probabilities with word frequencies (see [section 6](#6-the-model-and-decoder)).
6. **Output.** Types the best-guess letter at once; on space, corrects the word if needed.

### 5.3 Modes and gestures

| Mode | Behaviour | How to switch (initial proposal) |
|---|---|---|
| Text mode | Autocorrect on | Default |
| Raw mode | No correction; every tap is typed exactly as classified. For passwords, code, terminals | Tap all four fingers of the left hand at once |
| Pause | Glove ignores all motion | Make a fist and hold for 1 s |
| Calibrate | Runs the quick calibration (section 8) | Hold both hands flat on home row for 3 s after waking |

Gestures will be tuned once real data shows which ones never happen by accident.

### 5.4 Firmware libraries

| Need | Library |
|---|---|
| USB keyboard + serial on one cable | `esp_tinyusb` (TinyUSB composite device) |
| Bluetooth keyboard | NimBLE (BLE HID over GATT) |
| Neural network on the chip | TensorFlow Lite Micro (`esp-tflite-micro`) or Espressif ESP-DL |
| IMU driver | ST's LSM6DSOX C driver (platform-independent). We supply its register read and write functions, so moving to SPI means replacing those and dropping the mux code |

---

## 6. The model and decoder

There are two parts, and they run in different places.

| Part | Input | Output | Runs on |
|---|---|---|---|
| **Per-tap key model** | ~100 ms of IMU data around one tap | Probability for each key the tapping hand covers | Laptop (Phases 2–4), then the ESP32-S3 (Phase 5) |
| **Decoder** | The sequence of per-tap probabilities in the current word | The most likely word(s) | ESP32-S3 (word list) and/or laptop (bigger model) |

### 6.1 Per-tap key model

- **Architecture:** start with a small 1D convolutional network (a few thousand to tens of thousands of parameters). Compare it against two simpler models, LDA (a weighted sum of the readings for each key) and gradient-boosted trees on hand-made features, so we know the network is earning its place. If it doesn't clearly win, keep the simpler one.
- **Score to beat:** in a quick test, LDA picked the right key out of 7 index-finger keys 91% of the time, and had it in its top 2 99% of the time. That was one person, one session, on a real keyboard with the old sensor positions, so expect lower scores on new sessions and people.
- **Output classes:** every key that people actually press with that hand, with any finger, plus space, backspace and enter. This is not the fixed touch-typing set: many people press B with the right hand, so B can belong to both hands. Each hand has its own model, and it can only recognise habits that are in its training data or the user's calibration.
- **Size target for the chip:** under 100 KB after 8-bit quantization, under 5 ms per tap.
- **Training data:** see [section 12](#12-data-collection-plan).

### 6.2 Decoder

The decoder answers: "given these uncertain taps, what word did they mean?"

1. Keep a list of the top N candidate spellings (beam search, N ≈ 8–32).
2. For each new tap, extend every candidate with each possible key, weighted by the per-tap probability.
3. Score each candidate by how common it is as a word or word prefix, using a **word list with frequencies** stored as a prefix tree.
4. On space, commit the top word.

| Version | Where | Language knowledge | Notes |
|---|---|---|---|
| On-chip | ESP32-S3 | Word list with frequencies (20–50k words) plus word-pair (bigram) frequencies | Works on any device with no app |
| Laptop | Tray app | A neural language model of any size | Better on rare words and context; easy to retrain |

Research systems show that finger identity plus a language model is already usable. TypeAnywhere decoded text from **which finger tapped alone**, with no position information, and reached about 44 WPM in a lap-typing test. Our per-finger angle data gives the decoder more to work with than that.

### 6.3 Autocorrect behaviour

- Letters appear immediately (best guess per tap). There is no waiting on the model.
- Words are corrected only at word boundaries (space, punctuation, enter).
- The correction is backspaces plus the new word.
- In raw mode, there is no correction.

---

## 7. Laptop app (backend)

### 7.1 Do we need it?

No, not for the glove to work. With the on-chip decoder, the glove is a plain keyboard. The laptop app is an **optional upgrade** for better accuracy, and the main **development tool** for recording data and testing models.

### 7.2 Windows is our primary platform, and it works with no setup

Windows lets an ordinary program type into other apps with the `SendInput` function. The user doesn't need to install a driver or change a setting. This is the easiest of the three desktop systems, so **we don't need macOS for development**.

| OS | How the app types | One-time user setup | Caveats |
|---|---|---|---|
| **Windows (primary)** | `SendInput` | **None** | Can't type into windows running as administrator unless the app is also run as administrator. Can't type on the lock screen or UAC prompts (the glove's own keyboard mode still works there) |
| macOS (optional test) | `CGEvent` | Grant Accessibility permission | Only needed if we want to support Macs |
| Linux (optional) | `uinput` virtual keyboard | udev rule for `/dev/uinput` | Works on X11 and Wayland |
| iOS / Android | Not supported | n/a | Use the glove's on-chip keyboard mode |

macOS is worth testing once in Phase 5, to confirm the plain keyboard mode works there too. It shouldn't be on the critical path.

### 7.3 How the app talks to the glove

- **USB:** the glove appears as a COM port. The app reads it with `pyserial`.
- **Bluetooth:** the app subscribes to the glove's custom data service with `bleak` (a Python BLE library that supports Windows).

### 7.4 Avoiding out-of-order typing

If the glove types raw letters while the app types corrections, the two streams can interleave when the user keeps typing. Solution: **the app sends the corrected word back to the glove, and the glove does all the typing.** There is then one output stream in the right order. The round trip adds about 2–30 ms, once per word.

### 7.5 Packaging

| Phase | Form |
|---|---|
| Phases 1–4 | Python scripts run from a terminal (fine for the team) |
| Phase 5+ | Tray app (`pystray`) packaged with PyInstaller, started at login from the Windows Startup folder. No terminal needed |

---

## 8. Calibration

| Layer | When | How long | What it does |
|---|---|---|---|
| Per user | Once, stored in flash | ~5 min | Learns the user's finger lengths, typing style and their own finger-to-key habits |
| Per wear | Each time the gloves go on | ~5 s | Sensors sit slightly differently each time. User rests hands on home row, then taps each finger once |
| Continuous | Automatically, while typing | None | Re-zeroes gyroscope drift whenever the hands rest. Uses confidently decoded words to fine-tune the key model |

**Lifting the hands off the table does not need recalibration**, because keys are defined relative to the hand.

---

## 9. Latency budget

Target: **under 60 ms from tap to letter on screen**.

| Stage | Typical time | Notes |
|---|---|---|
| IMU sampling | ~2.4 ms | One sample period at 416 Hz |
| FIFO read | ≤ 10 ms | Batch read interval |
| Tap detection and classification | 10–30 ms | Needs a short window after the impact spike |
| Per-tap model on ESP32-S3 | 1–5 ms | Target |
| USB keyboard output | ~1 ms | |
| BLE keyboard output | 7.5–30 ms | Depends on the connection interval the computer accepts |
| Laptop model (if used) | 1–10 ms | Only affects corrections, not first letters |

**How to measure:** film the glove and the screen with a phone in slow-motion mode (240 fps ≈ 4 ms per frame), with an LED on the glove that lights when a tap is detected. Count frames from finger contact to the letter appearing.

---

## 10. Limitations and risks

### 10.1 Physics and hardware

| Limitation | Impact | Mitigation |
|---|---|---|
| **IMUs can't track position.** Integrating acceleration twice gives an error that grows with time squared: with a 0.02 g bias, about 2 mm after 0.15 s but about 10 cm after 1 s | Can't know where the hand is on the table | Hand-relative keys; only measure short motions between taps, resetting at each tap |
| **Whole-hand movement is invisible.** Sliding the hand sideways (to reach Backspace or the number row) doesn't change finger angles | Keys outside the home area are hard | Dedicated gestures or chords for those keys; short-motion estimate between taps |
| **Finger coupling.** Middle, ring and pinky share tendons and move together | Harder to tell which finger tapped | Compare spike sizes across fingers; learned classifier; more training data |
| **I2C bandwidth** (section 4.2) | Caps the sample rate at ~416 Hz | SPI on the custom PCB |
| **Sensor slippage** on the finger | Noise and drift between sessions | Snug rings; per-wear calibration |
| **Cable fatigue** | Intermittent sensor dropouts | Strain relief, slack loops, spares; flex PCB later |
| **Bulk and weight** of breakout boards (25.6 × 17.8 mm each) | Less comfortable; may alter typing | Custom tiny boards in Phase 5 |
| **Battery life ~5 h** (estimate) | Not a full workday | Power-saving modes; bigger battery |
| **Surface differences** (hard table vs soft lap) | Weaker, slower spikes on soft surfaces | Collect training data on both; adaptive thresholds |

### 10.2 Firmware

| Limitation | Impact | Mitigation |
|---|---|---|
| False taps while gesturing, scratching, or picking up a mug | Garbage text | Pause gesture; train on "not typing" data; require a home-row-like posture |
| Dropped or misaligned samples across six sensors | Wrong classifications | Timestamps, FIFO watermark interrupts, sample counters in packets |
| Wi-Fi (ESP-NOW) and BLE share one radio | Latency jitter on the glove-to-glove link | Measure; fall back to BLE-only |
| Backspace-rewriting breaks in terminals, Vim, and fields with their own autocomplete | Wrong edits | Raw mode; later, per-app rules in the laptop app |
| Keyboard shortcuts (Ctrl+C) need modifier keys | Hard to type | Modifier gestures or chords; defer to Phase 6 |

### 10.3 Model and decoder

| Limitation | Impact | Mitigation |
|---|---|---|
| Names, slang, code, and words not in the word list | Autocorrect "fixes" them wrongly | Raw mode; learn the user's own words; show alternatives (laptop app) |
| Little training data at first | Low accuracy | Keyboard-labelled data trick (section 12) |
| Each user types differently | A model trained on us may not suit others | Per-user calibration and fine-tuning |
| On-chip model size limited by memory | Weaker decoding without the laptop | Quantization; hybrid mode |

### 10.4 Laptop app (backend)

| Limitation | Impact | Mitigation |
|---|---|---|
| Can't type into administrator windows on Windows (unless elevated) or secure screens | Some apps get no corrections | The glove's own keyboard output still works there |
| Needs to be running | No upgrade without it | It's optional by design; auto-start at login |
| macOS needs Accessibility permission | Extra setup step | Only if we support Macs |
| No iOS/Android support | Phones get the on-chip decoder only | Accept for this project |

### 10.5 Overall project risks

| Risk | Likelihood | Impact | Early warning | Response |
|---|---|---|---|---|
| Finger ID accuracy too low with IMUs | Medium | High | Phase 2 results | Add fingertip piezo/force sensors, or switch to chorded typing |
| Typing speed stays far below a real keyboard | High | Medium | Phase 3 WPM | Reframe as "type anywhere", not "replace the keyboard" |
| Hardware takes longer than expected | Medium | Medium | Phase 1 slips | Keep prototypes on breakouts; delay the custom PCB |
| Team member unavailable | Medium | Medium | n/a | Document everything here and in the repo; pair on critical parts |

---

## 11. Development workflow

No calendar dates. Each phase has a **goal**, **what each person does**, and a **gate**: the condition to move on. Phases can overlap once the gate of the previous one is close.

### Team roles

| Role | Owns | Also helps with |
|---|---|---|
| **A: Hardware** | Glove build, wiring, mounting, power, later the custom PCB and enclosure | Data recording sessions |
| **B: Firmware** | ESP-IDF code: sensor drivers, timing, USB/BLE, on-chip models | Hardware bring-up |
| **C: ML and laptop app** | Recording tools, tap detector, key model, decoder, Windows app | Firmware model integration |

### Workflow overview

```mermaid
flowchart TD
    P0["Phase 0<br/>Bench setup"] --> P1["Phase 1<br/>One-hand data glove"]
    P1 --> P2["Phase 2<br/>Tap + finger detection"]
    P2 --> P3["Phase 3<br/>Typing on the laptop"]
    P3 --> P4["Phase 4<br/>Two hands + feedback"]
    P4 --> P5["Phase 5<br/>Standalone glove"]
    P5 --> P6["Phase 6<br/>Stretch goals"]
```

### Phase 0: Bench setup

**Goal:** prove each part works on a desk, and set up the tools.

**Hardware:** the parts we already have: one ESP32-S3-WROOM-1 dev board, one mux and three LSM6DSOX IMUs. This is the same IMU load each bus carries in the full glove, so the result tells us whether the Phase 1 design will work.

```
WROOM-1 -> I2C bus 0 (400 kHz) -> Mux A (0x70) -> ch0: IMU 0, ch1: IMU 1, ch2: IMU 2
```

| From | To | Notes |
|---|---|---|
| WROOM-1 3V3 | Mux 3.3V | Not 5 V |
| WROOM-1 GND | Mux GND | |
| WROOM-1 GPIO4 | Mux SDA | Our choice of pin; other free GPIOs work too |
| WROOM-1 GPIO5 | Mux SCL | Same |
| Mux ch0, ch1, ch2 | IMU 0, 1, 2 | One STEMMA QT cable each. Leave every IMU at its default address (0x6A) |

| Person | Tasks |
|---|---|
| A | Wire the bench setup above. Order the remaining Phase 1 parts (section 14) |
| B | Install ESP-IDF on Windows and work through the bring-up steps below. **Measure real I2C throughput with 3 IMUs on one bus** |
| C | Set up the Python environment and a live plot of streamed IMU data |

**Bring-up steps**, in order, so a fault is easy to find:
1. Flash a test program and see its output on the laptop.
2. Find the mux at address 0x70.
3. Open each mux channel in turn and read that IMU's `WHO_AM_I` register (0x0F). It should return 0x6C.
4. Stream one IMU at 416 Hz through its FIFO.
5. Stream all three, and record how long each read of all three takes.
6. Run the 10-minute gate test.

**Watch the serial speed.** Three IMUs produce about 15 KB/s before packet headers, and a UART at the default 115200 baud carries only about 11.5 KB/s. Use the board's native USB port, or set the UART to 921600 baud. Send binary packets, not text.

**Gate:** 3 IMUs streaming to the laptop at 416 Hz for 10 minutes with no FIFO overrun flags and no gaps in the packet counters; plot visible on the laptop. Don't judge dropped samples by the total count alone, because each IMU's own clock runs slightly fast or slow.

### Phase 1: One-hand data glove

**Goal:** a wearable right-hand glove that records clean data. No typing yet.

| Person | Tasks |
|---|---|
| A | Build the right glove: 6 IMUs, 2 muxes, USB powered (no battery yet). Use a XIAO on the wrist, or the WROOM-1 board strapped to the forearm |
| B | Firmware for all 6 IMUs on both buses, timestamped packets over USB serial |
| C | Recording app: shows a target phrase, records IMU data and keyboard keystrokes with timestamps, saves to files |

**Gate:** 30 minutes of labelled typing recorded (section 12), with all six sensors working.

### Phase 2: Tap and finger detection (offline)

**Goal:** know from recorded data when a tap happened and which finger did it.

| Person | Tasks |
|---|---|
| A | Improve mounting based on the data (wobble, slipping sensors). Start the left glove |
| B | Port a simple rule-based tap detector to firmware and compare it with the offline version |
| C | Train and evaluate the tap detector and finger classifier in Python |

**Gate:** on held-out sessions, tap recall ≥ 97%, false taps ≤ 1 per minute of idle movement, finger ID accuracy ≥ 95%. These are our targets, not known results.

### Phase 3: Typing on the laptop (first real prototype)

**Goal:** type real sentences with one glove, with all processing on the laptop.

**Prototype features:**
- One hand (right), the other hand's letters typed on a real keyboard (or both hands once the left glove is ready).
- Per-tap key model + word-list decoder in Python.
- Text appears in any Windows app through `SendInput`.
- Best-guess letters immediately, corrections on space.
- Raw mode toggle.

| Person | Tasks |
|---|---|
| A | Finish the left glove |
| B | Stream per-tap features instead of raw data; latency instrumentation (tap LED) |
| C | Per-tap key model, decoder, `SendInput` output |

**Gate:** a team member can type the test phrases (section 13) with ≤ 10% character errors after correction, and latency is measured end to end.

### Phase 4: Two hands, feedback, calibration

**Goal:** a complete two-hand system you could hand to a friend.

**Added features:**
- Both gloves, left sending to right.
- Haptic click on each registered tap.
- The 5-second per-wear calibration.
- Pause and raw-mode gestures.
- Battery power and BLE to the laptop.

| Person | Tasks |
|---|---|
| A | XIAO on both gloves (if not already), batteries, wrist housing, haptic motor mounting; measure battery life |
| B | Glove-to-glove link (BLE vs ESP-NOW test), BLE data link, haptics, gestures |
| C | Calibration flow, two-hand models, decoder improvements, collect data from 3+ people |

**Gate:** 15 minutes of wireless two-hand typing without a crash, and battery life measured.

### Phase 5: Standalone glove

**Goal:** works on any computer with no app.

**Added features:**
- Per-tap key model running on the ESP32-S3 (quantized).
- On-chip word-list decoder.
- Glove appears as a standard USB and BLE keyboard.
- Laptop app becomes an optional tray app that improves corrections (sends words back to the glove).
- Test on a Mac and on a phone in plain keyboard mode.
- Custom PCB or flex boards for the sensors (optional), using SPI. Before ordering, test SPI on the WROOM-1 board with wires as long as the real finger wires (about 300 mm), starting at 1–4 MHz. Keep 416 Hz unless we plan to convert the training data or retrain. Keep one I2C bus for the DRV2605L, which has no SPI.

| Person | Tasks |
|---|---|
| A | Custom sensor boards / flex PCB, smaller wrist enclosure |
| B | Port models to the chip, HID over USB and BLE, OTA updates |
| C | Model quantization, on-chip decoder data (word list in flash), tray app packaging |

**Gate:** type on a borrowed Windows laptop with nothing installed, at accuracy close to Phase 4.

### Phase 6: Stretch goals

Pick based on interest and results:
- Typing in mid-air (gyroscope-based keystroke detection, learned "virtual surface").
- Thumb-to-finger tap mode.
- Shortcut and modifier gestures (Ctrl, Alt, arrows).
- Personal dictionary and per-app rules.
- Bigger neural language model in the laptop app.
- Power optimization for a full workday.

---

## 12. Data collection plan

### The labelling trick

**Wear the glove while typing on a real keyboard.** The keyboard records exactly which key was pressed and when, so every tap gets a label for free. This produces large labelled datasets quickly.

The catch: pressing real keys isn't quite the same motion as tapping a flat table. So also record:
1. **Keyboard sessions** (lots of data, automatic labels).
2. **Printed-keyboard sessions:** typing on a paper keyboard on a table, following on-screen phrases. Labels come from the phrase text, aligned with detected taps.
3. **Lap sessions:** same as 2, on the lap.
4. **"Not typing" sessions:** talking with hands, using a mouse, picking up objects, scratching. Teaches the detector what isn't a tap.

### Recording format

One folder per session:

```
data/
  2026-12-20_userA_keyboard_01/
    imu.csv          # timestamp_us, sensor_id, ax, ay, az, gx, gy, gz
    keys.csv         # timestamp_us, key, down/up  (keyboard sessions)
    labels.csv       # timestamp_us, key          (collect.py sessions: only the good taps)
    prompts.csv      # timestamp_us, phrase       (printed-keyboard sessions)
    meta.json        # user, hand, surface, firmware version, glove version, notes
```

### How we find the good taps

- `imu.csv` has every IMU reading from the whole session, including mistakes and resting.
- `labels.csv` has only the good taps: the time, and the key that was pressed. A tap is good if the key matched the letter on the screen and wasn't taken back with Backspace.

To get the training data, loop through `labels.csv`. For each tap, find the same time in `imu.csv` and take the acceleration and gyroscope readings from just before to just after it (about 100–200 ms in total). Those readings plus the key are one training example. Mistakes are still in `imu.csv`, but nothing in `labels.csv` points to them, so they are never used.

### Rules

- Record from **at least 3 people** (the whole team), more in Phase 4.
- Keep some sessions **held out** from training for honest testing. Split by session, never by random taps.
- **Never record real passwords or private messages.** Use the test phrase set only.

---

## 13. Testing and success metrics

| Metric | How measured | Prototype target (Phase 3) | Final target (Phase 5) |
|---|---|---|---|
| Tap detection recall | Detected taps ÷ real taps, held-out data | ≥ 97% | ≥ 99% |
| False taps while idle | Taps detected per minute of "not typing" data | ≤ 1 / min | ≤ 0.2 / min |
| Finger ID accuracy | Correct finger ÷ detected taps | ≥ 95% | ≥ 98% |
| Character error rate (CER) after correction | Edit distance between typed and target phrase ÷ length | ≤ 10% | ≤ 3% |
| Typing speed | Words per minute on test phrases | ≥ 15 WPM | ≥ 30 WPM |
| Tap-to-screen latency | Slow-motion video method (section 9) | ≤ 80 ms | ≤ 60 ms |
| Battery life | Continuous typing test | n/a | ≥ 4 h |

These targets are ours to set. For context, TypeAnywhere reported about 44 WPM and a 1.37% CER for lap typing in its study.

**Test phrases:** use a standard text-entry phrase set (such as MacKenzie and Soukoreff's set, widely used in text-entry research) so results are comparable between sessions and with published work.

---

## 14. Cost estimate

All prices in USD from section 3. Allow **about 15% extra for shipping and tax**. For CAD, multiply by the current USD-to-CAD exchange rate, and check Canadian distributors, which may be cheaper once shipping and duty are included.

### Per glove

| Item | Qty | Unit | Subtotal |
|---|---|---|---|
| XIAO ESP32-S3 | 1 | $7.49 | $7.49 |
| LSM6DSOX IMU | 6 | $11.95 | $71.70 |
| I2C mux | 2 | $6.95 | $13.90 |
| DRV2605L haptic driver | 1 | $7.95 | $7.95 |
| Vibration motor | 1 | $1.95 | $1.95 |
| LiPo 500 mAh | 1 | $7.95 | $7.95 |
| STEMMA QT cable 300 mm | 8 | $1.25 | $10.00 |
| STEMMA QT to header cable | 2 | $0.95 | $1.90 |
| Glove (estimate) | 1 | $15.00 | $15.00 |
| Mounting and wiring supplies (estimate) | 1 | $15.00 | $15.00 |
| **Per glove total** | | | **$152.84** |

### By phase

| Purchase | Contents | Parts | With ~15% shipping/tax |
|---|---|---|---|
| **Phases 0–3: one glove + spares** | 1 glove + spares kit (2 IMUs, 1 XIAO, 4 cables = $36.39) | $189.23 | **≈ $218** |
| **Phase 4: second glove** | 1 glove | $152.84 | **≈ $176** |
| **Full two-glove prototype** | Both gloves + spares | $342.07 | **≈ $393** |
| Phase 5 custom PCB (optional, rough) | Small batch of sensor/flex boards with assembly, 3D-printed wrist cases | $150–400 (rough estimate, get quotes) | — |
| Tools, only if the team has none (rough) | Soldering iron kit, multimeter, flush cutters | $50–100 (rough estimate) | — |

**Expected total for the project:** about **$400 USD** for a working two-glove prototype, and **$550–900** if we build custom boards and need tools.

**Software cost:** $0. ESP-IDF, Python, PyTorch, TensorFlow Lite Micro and all listed libraries are free.

---

## 15. Safety, privacy and security

### Battery safety

- Charge only through the XIAO's built-in charger. Never charge a swollen or damaged battery.
- Insulate the battery from skin and sharp edges; keep it in the wrist housing, not against the palm.
- Don't leave gloves charging unattended during early prototypes.
- Unplug the battery when soldering.

### Privacy

The glove sees every keystroke, including passwords. Rules for the team:
- Recording is **opt-in** and only during labelled sessions with test phrases.
- Raw data and models stay on our own machines unless the person whose data it is agrees.
- The laptop app keeps no keystroke logs by default.
- Delete any session that accidentally captured private text.

### Security

- Use BLE pairing with bonding and encryption (standard for BLE keyboards) so nearby devices can't read keystrokes.
- Firmware updates (OTA) should be signed before the glove is used outside the team.

---

## 16. Repository and tooling

### Structure

```
keyboardless-keyboard/
  docs/              # this spec, wiring diagrams, meeting notes, decision log
  hardware/          # wiring diagrams, KiCad files (Phase 5), enclosure CAD
  firmware/          # ESP-IDF projects
    components/      # board (pin numbers), imu, mux, stream (data to the laptop), haptics, hid, link, models
    main/            # the glove firmware
    test_apps/       # small standalone test programs, such as phase0_bench
    host_tests/      # tests for the plain C code, run on a laptop
  ml/                # Python: data loading, training, evaluation, notebooks
  host/              # Windows recording app and tray app
  data/              # recordings (in git, under nicknames)
  tools/             # scripts: flashing, log conversion, latency analysis
```

### Tools

| Area | Tool |
|---|---|
| Firmware | ESP-IDF (VS Code extension on Windows) |
| ML | Python 3.11+, NumPy, pandas, PyTorch, scikit-learn |
| Laptop app | Python: `pyserial`, `bleak`, `pystray`, Windows `SendInput` via `ctypes` or `pynput`; PyInstaller |
| Hardware | KiCad (custom PCB), any 3D CAD for enclosures |
| Collaboration | Git + GitHub, issues per phase, this spec in `docs/` |

### Conventions

- One branch per feature; merge with a pull request reviewed by one other teammate.
- Every recording session records the firmware and glove version in `meta.json`.
- Update this spec when a decision changes, and add a row to the decision log.

---

## 17. Open questions

| # | Question | Decide by |
|---|---|---|
| Q1 | Is 416 Hz enough for tap detection, or do we need a higher rate and SPI before the PCB? | End of Phase 2 |
| Q2 | Middle segment vs base segment for the finger IMUs? | Phase 1 (test both) |
| Q3 | BLE or ESP-NOW for the glove-to-glove link? | Phase 4 |
| Q4 | Which gestures for raw mode, pause, and modifier keys? | Phase 4 |
| Q5 | Which word list and frequencies for the on-chip decoder (size vs accuracy)? | Phase 5 |
| Q6 | Do we need fingertip force/piezo sensors as a backup tap detector? | End of Phase 2 |
| Q7 | Custom PCB or keep breakouts for the final version? | Start of Phase 5 |

---

## 18. Decision log

| Date | Decision | Reason |
|---|---|---|
| 2026-12-18 | ESP32-S3 (XIAO) as the controller | Native USB (keyboard + serial on one cable), BLE, LiPo charger, enough memory for models |
| 2026-12-18 | Keys defined relative to the hand, not the table | IMUs can't track absolute position; avoids recalibrating after lifting the hands |
| 2026-12-18 | 6 IMUs per hand (one per finger + back of hand) | Enough for finger angles; 3 per finger adds wiring with little gain |
| 2026-12-18 | 416 Hz sample rate on two I2C buses with muxes | Fits the 400 kHz I2C limit with margin |
| 2026-12-18 | Windows as the primary development and host platform | `SendInput` needs no user setup; macOS only as an optional test |
| 2026-12-18 | Laptop app is optional; corrections go back through the glove | Plug-and-play keyboard on any device; one ordered output stream |
| 2026-12-18 | Surface typing first; mid-air typing is a stretch goal | Surface taps give a clear signal and feedback; air typing is harder |
| 2026-12-22 | I2C with muxes for every breakout-board prototype; SPI on the custom PCB | I2C is fast enough at 416 Hz, we have the muxes, and it needs fewer wires and pins. The bus then changes only once, when the hardware changes anyway |
| 2026-12-22 | Phase 0 runs on the ESP32-S3-WROOM-1 dev board with 1 mux and 3 IMUs | We already have these parts; same chip as the XIAO, but too big for the wrist |
| 2026-12-31 | Recordings go in git, under the nicknames JC, TM and CJ | They're small (about 5 MB compressed for a 6-minute session), and everyone trains on the same data. The repo is public, so no real names |
| 2026-12-31 | The bench board's mux is wired to GPIO 4 (SDA) and GPIO 5 (SCL), not 8 and 9 | Matches the real wiring, and `board.h` |
| 2027-01-02 | One sensor task per I2C bus | A single task would read the buses one after the other, which is too slow for six IMUs |
| 2027-01-02 | Each hand learns the keys its user presses with it, not a fixed touch-typing set | People type differently, for example B with the right index finger |

---

## 19. References and prior art

- **TapType** (ETH Zürich, CHI 2022): ten-finger typing on surfaces from wrist-worn accelerometers, combining finger probabilities from a Bayesian neural network with an n-gram language model. [arXiv:2410.06001](https://arxiv.org/abs/2410.06001)
- **TypeAnywhere** (University of Washington and Google, CHI 2022): QWERTY typing on any surface using only which finger tapped, decoded by a modified BERT model; built on the Tap Strap wearable. [Paper (PDF)](https://faculty.washington.edu/wobbrock/pubs/chi-22.03.pdf)
- **ESP-IDF I2C documentation (ESP32-S3)**: two I2C controllers, up to 400 kHz. [docs.espressif.com](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-reference/peripherals/i2c.html)
- **Component pages:** see the links in [section 3](#3-hardware-components).

---

## 20. Glossary

| Term | Meaning |
|---|---|
| IMU | Inertial measurement unit: a chip with an accelerometer and a gyroscope |
| Accelerometer | Measures linear acceleration, including gravity |
| Gyroscope | Measures how fast something rotates |
| FIFO | A buffer in the IMU that stores readings until the processor collects them |
| I2C | A 4-wire bus (power, ground, data, clock) that connects several chips |
| I2C address | The number a chip answers to on an I2C bus. Two chips on the same bus can't share one unless a mux separates them |
| SPI | A faster bus that needs more wires. Each chip is picked by its own CS wire instead of an address |
| CS | Chip select: the SPI wire that tells one chip it's its turn to talk |
| Mux | Multiplexer: a switch that connects the processor to one of several devices |
| ESP32-S3 | The processor chip we use |
| WROOM-1 | Espressif's ESP32-S3 module (chip, flash and antenna). Our bench dev board is built around it |
| XIAO | Seeed's thumb-sized ESP32-S3 board, used on the wrist |
| HID | Human Interface Device: the standard USB/Bluetooth protocol for keyboards and mice |
| BLE | Bluetooth Low Energy |
| ESP-NOW | Espressif's direct radio link between two ESP32 chips |
| Per-tap model | The neural network that turns one tap's motion into key probabilities |
| Decoder | Combines tap probabilities with word knowledge to pick words |
| Beam search | Keeping the top few candidate words at each step instead of all of them |
| WPM | Words per minute (5 characters = 1 word) |
| CER | Character error rate: the share of characters wrong after typing |
| Raw mode | Typing with autocorrect off |
| OTA | Over-the-air firmware update |
