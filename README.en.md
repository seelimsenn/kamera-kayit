# Kamera Kayıt (camera recorder)

[Türkçe](README.md) · **English**

A Mac app for recording proof-of-concept (POC) videos from a Basler camera. Tested with a Basler
acA2500-60uc. The interface is in Turkish.

![Main screen: live view on the left, settings on the right, record button at the bottom](docs/ekran.png)

*Screenshot from trial mode: the striped pattern comes from Basler's camera emulator.*

## Opening it

The app writes video with ffmpeg. If you don't have it, install it first:

```bash
brew install ffmpeg
```

Then double-click `Kamera Kayıt.command`. The first time, it installs the packages it needs; this can take a
few minutes.

## Connecting the camera

This camera works only over USB 3.0. With a USB 2.0 hub or cable in between it does not open at all; the app
says so on screen.

## Settings

| Setting | What it does |
|---|---|
| Recording area (ROI) | Draw it with the mouse using "Kutu çiz", resize it from the corners, apply with Enter. Or type X, Y, width and height. Values are rounded to the camera's steps (32 pixels horizontally, 2 vertically). A smaller area allows a higher FPS. |
| Auto brightness | Controls exposure and gain together. You choose the target. Each can also be automatic or manual on its own. |
| Exposure | How long the sensor collects light. If a moving part is blurred, shorten the exposure by hand and leave gain on automatic. |
| FPS | At most 60 on the full sensor. If exposure is longer than one frame, FPS drops; the app warns you. |
| Auto sharpness | Sharpens the image in software and saves it into the recording. It cannot turn the lens. |
| Lens adjustment | A bar that shows sharpness while you turn the lens ring by hand. Press "Sıfırla" (reset) when the camera moves. |
| Quality | The five levels below. |

| Quality | Format | Approximate size, full sensor at 60 FPS |
|---|---|---|
| Low | MP4, half resolution | under 1 MB/s |
| Medium | MP4 | 6 MB/s |
| High | MP4 | 16 MB/s |
| Very high | ProRes MOV | 150 MB/s |
| Highest | Lossless MKV (opens with VLC) | 400 MB/s |

Sizes depend on the scene. For training a model, choose lossless or very high and keep auto sharpness off.

## Shortcuts

Space: start or stop recording. F: photo. R: draw the ROI. Z or double click: 1:1 zoom.

## Recorded files

In `kayitlar/<date>/` each video has two more files next to it: `.json` holds the camera settings, `.csv` the
camera time of every frame.

## Development

- `kamera.py` camera, `kayit.py` video writing, `goruntu.py` sharpness and light measurement, `sunucu.py`
  local server, `web/` interface.
- Opening it without a camera: `.venv/bin/python uygulama.py --deneme`
- Tests: `uv pip install --python .venv/bin/python pytest httpx httpx2`, then `.venv/bin/python -m pytest testler`

## How I made it

I wanted my own app for taking proper video from a Basler camera. I decided what it needed to do and wrote
the code together with an AI assistant (Claude). All five quality levels were tried on the real camera, at
full resolution and 60 FPS, with recordings of 4–10 seconds; no frames were dropped. A cable coming loose was
tried only with the camera emulator.

## Font

The interface uses Tomorrow (SIL Open Font License 1.1).
