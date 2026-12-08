#!/usr/bin/env python3
"""Open a camera once and report its resolution. Nothing is saved or sent.

On macOS, run this first: the camera permission prompt can only be raised from a
program's main thread, which this script uses and the backend does not.
"""

import argparse
import sys

import cv2


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=int, default=0)
    index = parser.parse_args().index
    capture = cv2.VideoCapture(index)
    try:
        ok, image = capture.read() if capture.isOpened() else (False, None)
    finally:
        capture.release()
    if not ok:
        sys.exit(f"Camera {index} unavailable. Allow camera access for your terminal app.")
    print(f"Camera {index} works: {image.shape[1]}x{image.shape[0]}")


if __name__ == "__main__":
    main()
