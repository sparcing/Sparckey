# Tap test

Answers one question: with three IMUs on a glove, can we tell when a finger taps, and which finger it was?
An index tap types `J` and a thumb tap types a space. The laptop does all the thinking, so the ESP32 keeps
the Phase 0 firmware (`firmware/test_apps/phase0_test`).

## Set up

| Mux channel | Where the IMU goes |
|---|---|
| 0 | Back of the hand |
| 1 | Thumb, outer segment |
| 2 | Index finger, middle segment |

Pass the Phase 0 test on the desk first. Fix the IMUs on tightly, because a sensor that wobbles blurs the taps.

```
pip install -r requirements.txt
python tap_test.py --demo     # no glove needed: see how it should look
python tap_test.py            # the real thing (add --port COM5 if it can't find the board)
```

Keep your hand still until the window says Ready. Add `--hand left` for a left glove.

## What to try

1. **Tap a table** with your index finger, then your thumb. The right letter should appear.
2. **Try to fool it.** Wave your hand, bump the table and tap your middle finger. Nothing should be typed.
3. **Get a score.** Click the window and type `J` and space on a real keyboard with the glove on. Each key press
   is compared with the taps. Leave about 0.2 s between taps, because closer ones can be missed.

If soft taps are missed, drag the slider left. If other knocks get through, drag it right.

## Save runs and find better settings

```
python tap_test.py --save userA                   # typing J and space on a real keyboard
python tap_test.py --save userA --session idle    # moving around without tapping
python tap_test.py --tune                         # tries many settings on everything saved
```

Runs go in `data/`, in the format from section 12 of the master spec. The window records every key you press
while it is selected, so never type anything private into it. To judge new settings fairly, test them on a new run,
not on the ones they were tuned on.

## Tests that don't need hardware

From the repo root:

```
python -m unittest discover tools/tap_test
```

They use a pretend glove (`fake_glove.py`) with made-up motion. They show that the program works, not how accurate
it will be on a real hand.
