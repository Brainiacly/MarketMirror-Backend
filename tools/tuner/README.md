# Settings finder (tools/tuner)

A separate program that searches LSTM training settings until five forecasts qualify with the LSTM itself, or until a limit you set is reached.
It uses the server's own training and scoring code, so its scores match the website's. It never changes the live model, the website or the test rules.

## How it decides

- Every run trains at the epochs in the options file (2000 by default) and is scored by the website's own Table 10 rules: each forecast must beat its
  simple baseline and stay inside its limit, and home values must also pass the downturn test. A baseline fallback is not an LSTM win.
  Every search window is tested exactly as the website tests a model, downturn test included.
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
website, and Linux stops it if it ever goes past 2 GB (the program's own cap in tuner.ini is lower, so this is only a safety net):

    sudo systemd-run --unit=mm-tuner --uid=ubuntu --gid=ubuntu --working-directory=/opt/market -p MemoryMax=2G -p CPUWeight=20 /opt/market/.venv/bin/python tools/tuner/tuner.py run

Check on it any time:

    cat /opt/market/runtime/tuner/report.txt         # the one run closest to meeting every requirement so far, and how far each forecast is from passing
    cat /opt/market/runtime/tuner/finalists.txt      # the best check on the newest months so far
    journalctl -u mm-tuner -n 20 --no-pager          # what it is doing now
    systemctl status mm-tuner --no-pager             # running or not, and its memory use

Stop it after the current run (or at once with: sudo systemctl stop mm-tuner):

    cd /opt/market && .venv/bin/python tools/tuner/tuner.py stop

Start it again the same way; it continues the same search (same study name) and reuses every finished run.

## Memory

The server has about 11.7 GB. The program trains one model at a time, using every processor (at low priority, so the website still goes first), and typically uses 0.5 to 1 GB. Three limits keep it there:
`max_memory_mb` in tuner.ini (1500 by default) skips settings predicted to need more and stops a run that goes over; `server_ram_percent` (75 by default)
makes it wait before a run while the whole server is busy; and `MemoryMax=2G` above is the hard ceiling.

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

Model test log: after every run the finder rewrites `runtime/tuner/model_tests.csv`, every model test it has run (one row per run, test window and
forecast, failed and skipped runs included), with `model_tests_README.txt` describing each column. `tuner.py log` writes them now.

Random models (beta): `tuner.py random --models 50` trains and tests random models made the way the website's Random makes them: every setting
between its own lowest and highest value, every on or off setting (each extra input too) a 50% coin flip, each run with its own seed (the seed
column in the log), so the seed remakes it. They are logged with stage `random` and stay out of the search report. To run them in the background:

    sudo systemd-run --unit=mm-random --uid=ubuntu --gid=ubuntu --working-directory=/opt/market -p MemoryMax=2G -p CPUWeight=20 /opt/market/.venv/bin/python tools/tuner/tuner.py random --models 50

## On your own computer

From the backend folder: `pip install -r tools/tuner/requirements.txt`, set `source = download` in `runtime/tuner/tuner.ini`, then `python tools/tuner/tuner.py run`.
