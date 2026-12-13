#!/usr/bin/env python3
"""Runs skills/av1batch/scripts/av1batch.py, where the script now lives (#11), with the same arguments.

Kept so `python av1batch.py ...` from the repository folder, and an AV1BATCH_SCRIPT that points at this file,
work as before. The script runs in this process as if it had been started directly: its own path is its
__file__ (what --detach starts again), and its exit code is this one.
"""
import os, runpy, sys

if __name__ == "__main__":
    script = os.path.join(os.path.dirname(os.path.realpath(__file__)), "skills", "av1batch", "scripts", "av1batch.py")
    sys.argv[0] = script
    sys.path[0] = os.path.dirname(script)
    runpy.run_path(script, run_name="__main__")
