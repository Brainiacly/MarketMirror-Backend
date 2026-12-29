# Settings finder (tools/tuner)

A separate program that searches LSTM training settings until five forecasts qualify with the LSTM itself, or until a limit you set is reached.
It uses the server's own training and scoring code, so its scores match the website's. It never changes the live model, the website or the test rules.

## How it decides

- Every run trains at the epochs in the options file (2000 by default) and is scored by the website's own Table 10 rules: each forecast must beat its
  simple baseline and stay inside its limit, and home values must also pass the downturn test. A baseline fallback is not an LSTM win.
- The newest months (24 by default) are never seen by the search. Each run is scored on several earlier windows, so one lucky period cannot win.
- The first runs are deliberately varied; then a tree-based Bayesian optimizer (Optuna TPE) picks what to try next. Clearly losing runs stop after their first window.
- A run that passes every search window is trained again with fresh seeds on all the data and tested on the newest months, as the website tests a model.
  Only when every fresh seed passes does the program write the settings file and stop.
- One row is saved per run: inputs, settings, seed, data version, code version, windows, and each forecast's errors and scores. A run is reused only when
  all of those match, so scores are always comparable.

## On the server

First time only, in the SSH window:

    cd /opt/market && .venv/bin/pip install -r tools/tuner/requirements.txt

Start it in the background, with a hard memory ceiling. It keeps running after you close SSH, gets a small share of the processor next to the
website, and Linux stops it if it ever goes past 7 GB (the program's own limits in tuner.ini are lower, so this is only a safety net):

    sudo systemd-run --unit=mm-tuner --uid=ubuntu --gid=ubuntu --working-directory=/opt/market -p MemoryMax=7G -p CPUWeight=20 /opt/market/.venv/bin/python tools/tuner/tuner.py run

Check on it any time:

    cat /opt/market/runtime/tuner/report.txt         # the one run closest to meeting every requirement so far, and how far each forecast is from passing
    cat /opt/market/runtime/tuner/finalists.txt      # the best check on the newest months so far
    journalctl -u mm-tuner -n 20 --no-pager          # what it is doing now
    systemctl status mm-tuner --no-pager             # running or not, and its memory use

Stop it after the current run (or at once with: sudo systemctl stop mm-tuner):

    cd /opt/market && .venv/bin/python tools/tuner/tuner.py stop

Start it again the same way; it continues the same search (same study name) and reuses every finished run.

## Memory

The server has about 11.7 GB. Each training runs as its own process and is capped at `max_memory_mb` (1500 by default): settings predicted to need
more are skipped, and a run that goes over is stopped. Every 30 seconds the program looks at how much memory the rest of the server is using (the
server's use minus its own) and decides how many trainings to run at once:

- under `busy_ram_percent` (50 by default): one more at a time, up to `max_trainings` (4 by default), while `reserve_mb` (2000 by default) stays free
  with every training counted at its full cap;
- over `busy_ram_percent`: one training, so the program stays under 2 GB (one training at 1500 MB plus about 150 MB for the program itself);
- over `server_ram_percent` (75 by default): no new trainings until it drops.

When it lowers the number, the extra trainings finish the run they are on and then stop; nothing is cut off. `MemoryMax=7G` above is the hard ceiling.
Set `max_trainings = 1` for one training at a time.

## Where it starts

The first runs are the website's 5 best saved models (read-only), fitted into the ranges in tuner.ini; then a deliberately varied spread; then the
optimizer chooses. Set `start_from_saved_models = 0` to start from the spread only.

## Options and limits

The first run copies `tools/tuner/tuner.ini` to `runtime/tuner/tuner.ini`. Edit that copy (for example `nano runtime/tuner/tuner.ini`), then restart.
It sets the epochs, hours and run limits (0 = run until found), threads and priority, the search windows, how many fresh seeds a passing run needs,
the search ranges, which extra inputs may be used and how many at once, and where the data comes from:

- `source = live` (default, on the server): copies the website's verified data read-only. Nothing in the website's database changes.
- `source = download` (any computer): downloads every source with the server's own downloaders. A FRED API key is needed in `.env`.

To use newer data later: `tuner.py data` (or `tuner.py data --source download`), then start `run` again. Runs on different data are kept apart automatically.

## When it finds settings

It writes `runtime/tuner/settings-run-N.json`. Copy it to your computer, then on the website open Admin > Models > Train > Import settings,
choose the file, and press Train and test. The server trains and tests it as usual; approving it is still your decision.

Other commands: `tuner.py report` (write and show the report now), `tuner.py export --run N` (a settings file for any run), `tuner.py rows` (every run as runs.csv).

## On your own computer

From the backend folder: `pip install -r tools/tuner/requirements.txt`, set `source = download` in `runtime/tuner/tuner.ini`, then `python tools/tuner/tuner.py run`.
