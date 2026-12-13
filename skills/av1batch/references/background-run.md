# Background runs (`--detach`)

Read this when `--detach` prints anything other than `Started in the background`, or the user asks what running in the background does or whether a background run is still going.

## What `--detach` does

- It starts the run apart from the terminal and this session.
- It waits until the run holds the root's lock and has opened its log. The encoder test before that can take a minute or two.
- Then it prints `Started in the background: PID <pid>` with the log path and the run's raw output file (`<root>/.av1batch/run.out`, UTF-8) and returns 0. That 0 means only that the conversion is under way, not that it will succeed.
- On macOS, when `caffeinate` is there, the run also keeps the Mac awake until it ends.
- Other runs on the same root write to the same `run.out`. Each line a background run writes there starts with its token in brackets (`[<token>] `), the token in its header line `=== <time> --detach <token>: <command>`.
- A background run writes each line whole, once it ends, so ffmpeg's progress line usually reaches `run.out` when that file's encode ends: a message of the same run that ends its line first (an archive message) takes the progress line out with it. For the progress, read the log (`progress.md` in this folder).

## Other outcomes

- The run ended before it confirmed its start (another run on the root, no encoder): `--detach` prints the end of that run's output and its exit code instead. It shows only the lines that start with that run's token, without the tag (the token inside another run's line, as in its path, does not count), so another run's lines (its PID, its `Result:` line) are not shown as this run's. A run that already finished gives its own exit code.
- The run has not confirmed its start within 5 minutes: it says `Could not confirm that the background run started` and returns 1. Check `run.out` and the log before starting again.

## Is it still going?

Read the log as `progress.md` in this folder describes; this run's outcome is the `Result:` line after `=== run start (pid <pid>)` with its PID.
