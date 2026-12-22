# Face models — licences

IO's People feature runs two models from the OpenCV Zoo
(https://github.com/opencv/opencv_zoo), pinned to commit
`48b10fa505aeb51fbd127fc60a5c660040e823b7`. They are **not** in this repository
or the installers: IO downloads them once, when the user turns face analysis on,
and verifies the SHA-256 below (`io_assistant/faces/assets.py`).

| model | file | licence | sha-256 | size |
|---|---|---|---|---|
| YuNet (face detector) | `face_detection_yunet_2023mar.onnx` | MIT — `YuNet-MIT.txt` (© 2020 Shiqi Yu) | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` | 232,589 B |
| SFace (face recognizer, MobileFaceNet) | `face_recognition_sface_2021dec.onnx` | Apache-2.0 — `SFace-Apache-2.0.txt` | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` | 38,696,353 B |

The licence of each model is the one in its zoo folder (`LICENSE`, and the
folder README's "License" section) at the pinned commit. OpenCV itself
(`opencv-python-headless`, Apache-2.0) ships its own licence in its wheel.

Not used, on purpose: InsightFace/ArcFace weights (non-commercial research
only) and dlib.

One caveat worth knowing: the SFace paper trains on public web face datasets;
the zoo publishes the weights under Apache-2.0 and that is the licence IO
relies on. It is a statement about the weights, not about the training data.
