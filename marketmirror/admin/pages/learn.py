# /marketmirror/admin/pages/learn.py
"""LEARN: a plain-language guide for administrators."""
from fastapi import Request
from marketmirror.admin import ui


def _terms(rows, topic):
    return ui.table(['Official name', 'What it means', 'Where you see it'], rows, f'Terms: {topic}')


def guide(ctx):
    from marketmirror.data.maintenance import REVISION_LIMIT, STOCK_REVISION_LIMIT
    from marketmirror.forecasting.five_series import STALL_RANGES
    from marketmirror.forecasting.test_settings import REPORT_LIMITS, HORIZONS
    from marketmirror.forecasting.training_settings import admin_defaults, EPOCHS, DEFAULT_MOST
    d = admin_defaults()
    limits = ''.join(f'<li><strong>{name}</strong>: ' + ', '.join(f'{REPORT_LIMITS[key][h]:g}{unit} at {h} months' for h in HORIZONS) + '.</li>'
                     for key, name, unit in (('home', 'Home values (MAPE)', '%'), ('rent', 'Rent (MAPE)', '%'), ('stock', 'Stock returns (MAE)', ' points')))
    contents = ''.join(f'<li><a href="#{k}">{t}</a></li>' for k, t in (
        ('purpose', 'What Market Mirror does'), ('pages', 'What each page is for'), ('week', 'What to do each week'),
        ('data', 'Where the numbers come from'), ('estimates', 'Estimates: filling missing months'), ('revisions', 'Held revisions'),
        ('model', 'The forecasting model'), ('prepare', 'How the data is prepared'), ('training', 'Training a model'), ('settings', 'Training settings explained'),
        ('accuracy', 'Testing and accuracy'), ('approve', 'Approving, restoring and deleting'), ('tests', 'System tests and model tests'),
        ('security', 'Sign-in and accounts')))
    body = ui.heading('Learn', 'How Market Mirror works and how to run it. Each term is shown with its official name and what it means.')
    tasks = (('Update data', '/admin/data', 'Data updates → Update data. Watch Last attempted turn to “New data downloaded” or “Checked; no new data”. A failure keeps the earlier data; try again later.'),
             ('Review a held revision', '/admin/held', 'Held revisions → compare the verified and new value → Accept if the source corrected itself, Reject if it looks wrong. Training waits until none are left.'),
             ('Train and review a candidate', '/admin/models', 'Models → Training → Train new model. When testing finishes, open Testing and read each forecast\'s scorecard before you approve.'),
             ('Restore safely', '/admin/backups', 'Backup and restore → pick the newest verified copy → Restore. A restore replaces the whole database; to change only the model in use, restore a model on Models instead.'),
             ('Add or reset an administrator', '/admin/accounts', 'Accounts → choose the action first; it then asks for your password and code.'))
    quick = ('<p><strong>Example:</strong> new data arrived on the 20th. Open Data updates, select Update data, then open Held revisions. If nothing is held, '
             'go to Models and train a new model; approve it only if Testing shows it beat the baseline.</p><ol class="tasks">'
             + ''.join(f'<li><a href="{href}"><strong>{ui.escape(name)}</strong></a> {ui.escape(how)}</li>' for name, href, how in tasks) + '</ol>')
    body += ui.card('What do you need to do?', quick, 'tasks')
    from marketmirror.admin.pages.signin import DOCS
    guides = {'Authenticator.txt': 'Set up or replace an authenticator app', 'Email.txt': 'Turn on alert emails', 'ServerSetup.txt': 'Set up the server',
              'Installation.txt': 'Install Market Mirror from the start'}
    body += ui.card('Server guides', '<ul class="links">' + ''.join(f'<li><a href="/admin/instructions/{d}">{ui.escape(guides.get(d, d))}</a> <span class="hint">({d})</span></li>' for d in DOCS) + '</ul>',
                    'guides', note='Step-by-step guides for work done on the server itself.')
    body += ui.card('Contents', f'<details class="review"><summary>All reference topics</summary><ol class="toc">{contents}</ol></details>')
    body += ui.card('What Market Mirror does', (
        '<p>Market Mirror is an educational simulator. A visitor enters how much cash they have and when they would start. The site then compares two paths month by month: '
        '<strong>buying a home</strong> (down payment, mortgage, taxes, insurance, upkeep, then selling) and <strong>renting and investing</strong> the money instead (rent, with the rest invested in the stock market).</p>'
        '<p>The comparison uses real San Diego home values and rents, U.S. mortgage rates, inflation and stock returns. Comparisons start where the San Diego data begins (the mid-1970s, from the FHFA home price index); nothing earlier is guessed. Months after the latest data are forecast, up to 10 years. '
        'Every month is labeled Historical, Estimated or Forecast so visitors can see how reliable it is. The further a month is from real data, the less reliable it is.</p>'
        '<p>This admin site keeps that data current, trains and tests the forecasting model, and keeps the system safe and backed up.</p>'), 'purpose')
    body += ui.card('What each page is for', ui.table(['Page', 'Use it to'], [
        ['Dashboard', 'See at a glance whether data, the model, tests and backups are healthy.'],
        ['Data updates', 'Update data downloads the newest data. Held revisions lists big changes to past values for you to accept or reject. Sources and rules shows each data provider, its key, and the rules for missing months and revisions.'],
        ['Models', 'Train, test and approve forecasting models; open any model to see its details.'],
        ['System tests and logs', 'Run the system tests that check the program itself works, and read the logs.'],
        ['Alerts', 'See problems that need attention, then clear them.'],
        ['Settings', 'Schedules and jobs, how the public site looks (with its pictures and logo), calculations, notifications, and maintenance with the Danger zone.'],
        ['Accounts', 'Add administrators, reset sign-in, change your password, make new recovery codes.'],
        ['Backup and restore', 'Make a backup or put an earlier backup back.'],
        ['Learn', 'This guide.']], 'Pages'), 'pages')
    body += ui.card('What to do each week', (
        '<ol><li>Open the <strong>Dashboard</strong>. Anything red or amber links to what needs attention.</li>'
        '<li>Check <strong>Held revisions</strong>. Accept a change if the source corrected its data; reject it if it looks like an error.</li>'
        '<li>Check <strong>Alerts</strong>, fix what they describe, then clear them.</li>'
        '<li>Once a month, after new data arrives: <strong>Models</strong> → Train model. When training and testing finish, approve the candidate if it is eligible.</li>'
        '<li>Make sure a recent backup exists in <strong>Backup and restore</strong>.</li></ol>'
        '<p>Data updates, backups and monthly training also run on their own schedule (Data updates → Schedule and missing data); these steps are for checking them.</p>'), 'week')
    body += ui.card('Where the numbers come from', ui.table(['Data', 'Source', 'Plain meaning'], [
        ['Home values (lower, middle, upper tier)', 'Zillow Home Value Index (ZHVI)', 'The typical home value each month, for cheaper, typical and pricier homes.'],
        ['Rent', 'Zillow Observed Rent Index (ZORI)', 'The typical asking rent each month.'],
        ['Older home values', 'FHFA House Price Index', 'A price index going back further than Zillow; scaled to Zillow dollars.'],
        ['Mortgage rates', 'Freddie Mac PMMS 30- and 15-year fixed (via FRED)', 'The average rate lenders offered that month.'],
        ['Inflation', 'Consumer Price Index (CPI-U, BLS via FRED)', 'How much prices rose, used to show today\'s dollars.'],
        ['Stock returns', 'S&P 500 total return (Shiller data)', 'How much the stock market gained or lost each month, with dividends.']], 'Sources')
        + '<p>A value published by the source is <strong>Verified</strong>. Only verified values are used to train the model.</p>', 'data')
    body += ui.card('Estimates: filling missing months', (
        '<p>When a month has no published value, Market Mirror estimates it so comparisons can still run. Estimates are always labeled and are <strong>never used to train the model</strong>. '
        'Open a source in Data updates to see every month, its value and how it was found.</p>')
        + _terms([
            ['Linear interpolation', 'A short gap is filled with a straight line between the months on either side. The gap limit in Settings sets how many missing months in a row are allowed.', 'Data updates → source → Values by month'],
            ['FHFA index scaling', 'Before Zillow begins, home values follow the FHFA index, scaled so it matches Zillow where both exist.', 'Same'],
            ['Rent from the BLS rent indexes', 'Before Zillow rent data (2015), rent follows the government\'s San Diego rent index (yearly, from 1984) with the month-to-month shape of its national rent index, scaled to Zillow\'s rent; before 1984 it follows the national index. Downloaded with every update.', 'Same'],
            ['Rent backfill (mean rent-to-home-value ratio)', 'Only where no rent index reaches: rent is the home value times the average rent-to-value ratio seen later.', 'Same']], 'estimates')
        + '<p>A dash (—) in a table means there is no value for that cell yet, usually because that source has not been downloaded or that model has not been tested. Run Update data or Run model tests to fill it.</p>', 'estimates')
    body += ui.card('Held revisions', (
        f'<p>Sources sometimes change values they published before. Small corrections load normally. A change of more than {REVISION_LIMIT:.0%} of the old value '
        f'(or {STOCK_REVISION_LIMIT * 100:g} percentage points for stock returns) is <strong>held</strong>. The old verified value stays in use until you decide. '
        'You can change this limit on Held revisions.</p>'
        '<p><strong>Accept</strong> when the source genuinely corrected its data. <strong>Reject</strong> when it looks like a mistake; the same value is not held again. '
        'After accepting, run Update data so the change is published. Held values are never estimated: the verified value stays until you accept.</p>'), 'revisions')
    body += ui.card('The forecasting model', (
        '<p>The model is an <strong>LSTM</strong> (long short-term memory network), a kind of neural network built for sequences. It reads the last few years of monthly data '
        '(the <em>lookback</em>) and predicts next month for five series at once: home values in three tiers, rent and stock returns. '
        'Repeating that month after month gives a forecast as far ahead as Settings allows: 10 years past the data by default.</p>'
        '<p>The data is split by time into three parts. <strong>Training</strong>: the model learns from it. <strong>Validation</strong>: used while training to pick the best weights. '
        '<strong>Test</strong>: held back until the end to measure accuracy honestly. The test months are never seen during training.</p>'), 'model')
    body += ui.card('Training a model', (
        f'<p>Select <strong>Train model</strong> on the Models page. Training always runs at least {EPOCHS:,} <strong>epochs</strong> (one epoch is one full pass over the training data). '
        f'It keeps going while it is still improving, up to the most epochs ({DEFAULT_MOST:,} by default), and stops after {STALL_RANGES} ranges with no better one.</p>'
        '<p>Training is split into <strong>ranges</strong> of consecutive epochs. The saved model is not the single best epoch, which could be a lucky guess. It is the middle of the range '
        'whose <em>average</em> validation loss is lowest, so it was good consistently. Open a model to see <em>Where training did well</em>.</p>'
        '<p><strong>Smart alpha</strong>: at the end of each range, if validation got worse, the learning rate is cut and training carries on from where it is; once it stops improving after a cut, the rate climbs back toward its starting value, never above it. '
        'If a step ever produces an invalid number, training goes back to the last good weights with a smaller learning rate.</p>'
        '<p>When training ends, the new model (a <strong>candidate</strong>) is tested straight away. Every model is trained from the start; a model is never continued from another one.</p>'), 'training')
    body += ui.card('Training settings explained', _terms([
        ['Epoch', 'One full pass over the training data.', f'Fewest epochs ({EPOCHS:,}) and Most epochs ({DEFAULT_MOST:,})'],
        ['Learning rate (alpha, α)', f'How big each correction is. Small is slow but steady. Default {d.learning_rate:g}.', 'Basic settings'],
        ['Hidden units', f'How much the LSTM can remember at once. Default {d.hidden}.', 'Basic settings'],
        ['LSTM layers', f'LSTMs stacked on each other. Default {d.layers}.', 'Basic settings'],
        ['Lookback', f'Months of history the model reads for each prediction. Default {d.lookback}.', 'Basic settings'],
        ['Range size (stable window)', f'Consecutive epochs averaged when choosing the best model. Default {d.patience}.', 'Basic settings'],
        ['Layers and their activation functions', 'Input → LSTM layer(s) → optional dense layer → output layer. Inside the LSTM the gates use sigmoid and the memory uses tanh; these are fixed by the LSTM design. The output layer is linear, which forecasting numbers requires.', 'Learn'],
        ['Dense layer activation', 'Adds one layer after the LSTM with this function: Direct linear (no extra layer), ReLU, Leaky ReLU, Tanh or GELU.', 'Advanced settings'],
        ['Backpropagation through time (BPTT)', 'How the model finds out which weights caused an error: the error is traced back through every month in the lookback.', 'Learn'],
        ['Optimizer (weight update method)', 'How the weights move once backpropagation has found the gradients: Adam (default), AdamW, Nadam, RMSprop or SGD with momentum.', 'Advanced settings'],
        ['Train for (the 12-month forecast)', 'Next month only (default), or also the model\'s own 12-month forecast: after 50 epochs on the next month, the 12-month score blends in until epoch 150 and only epochs from then on can be saved; training runs the same 12-month chain the tests run and scores it against the Table 10 limits (5% home, 6% rent, 4 points stock). Inside a limit an error costs a little, outside it costs steeply. Only training months are scored. About three to four times slower.', 'Advanced settings'],
        ['Smart alpha (adaptive learning rate)', 'Raises alpha when progress stalls and lowers it when results get worse.', 'Advanced settings'],
        ['Beta 1 (β₁, momentum)', f'How much each step keeps the direction of earlier steps. Default {d.adam_beta1:g}. Used as momentum by RMSprop and SGD.', 'Advanced settings'],
        ['Beta 2 (β₂)', f'How much each step remembers earlier step sizes. Default {d.adam_beta2:g}. RMSprop uses it as its smoothing constant.', 'Advanced settings'],
        ['Epsilon (ε)', f'A tiny number that keeps steps finite. Default {d.adam_epsilon:g}.', 'Advanced settings'],
        ['Weight decay (L2 regularization)', f'Gently pulls weights toward zero to avoid memorizing noise. Default {d.weight_decay:g} (off).', 'Advanced settings'],
        ['Starting weights and biases (initialization range)', f'Every weight and bias starts at its own random value between the minimum and maximum. Default {d.weight_min:g} to {d.weight_max:g}.', 'Advanced settings'],
        ['Validation loss (balanced mean squared error)', 'How far off the model is on the validation months, with each series weighted equally. Lower is better.', 'Training output and model details']], 'training settings'), 'settings')
    body += ui.card('How the data is prepared for the model', (
        '<p><strong>Units.</strong> Home values and rent are turned into monthly percent changes, so every tier and city is on the same scale; stock returns already are. '
        'Each series is then <strong>standardized</strong> (z-score: minus its average, divided by its spread) so no series dominates because of its size.</p>'
        '<p><strong>No data leakage.</strong> The average and spread used for scaling come from the training months only. Validation and test months are never used to fit '
        'or scale the model, the downturn test refits on earlier data only, and estimated values are never training or test targets.</p>'
        '<p><strong>Why longer forecasts are harder.</strong> The model learns to predict one month ahead, but it is tested 12 months ahead by feeding its own predictions back in, '
        'so small errors add up. Training for the 12-month forecast (Advanced settings) closes that gap by scoring the same chain during training. The lower and upper home tiers move more than the middle tier, so they usually show larger errors.</p>'), 'prepare')
    body += ui.card('Testing and accuracy', (
        '<p>Testing measures each series on the held-back test months and compares the LSTM with a simple <strong>baseline</strong> forecast. '
        'Beating the baseline is the main test. A series uses the LSTM only if it beats the baseline and is within the 12-month limit. Otherwise it uses the baseline if that is within the limit, or it is not forecast. '
        'Each series is then checked at 24, 36, 60 and 120 months ahead where the 24 held-out months allow (so up to 24 months); forecast months within the horizon that passed are labeled tested, and later months, up to 10 years, are a predictive estimate shown beside the standard baseline. '
        'The same rules must also pass in each of the four earlier test periods and, for home values, in the housing downturn; the baseline must meet its limit in every period too. '
        'Stock returns are scored on the return of that single month, so their limit does not grow.</p>'
        f'<ul>{limits}</ul>'
        '<p>There is no tolerance on the limits and no downturn allowance, and the LSTM must always beat the baseline. A limit you loosen on the Test page labels results as meeting your setting, but a forecast is only used when it also meets the standard limit.</p>'
        '<p><strong>Training settings and test settings are separate.</strong> Training settings (Training, step 2) shape how the model learns. '
        'Test settings (Test page) are the pass rules above: the limits at each horizon, and the optional baseline margin. '
        'The values listed here are the defaults; Restore defaults puts them back.</p>')
        + _terms([
            ['MAPE (mean absolute percentage error)', 'The average forecast miss, in percent of the real value.', 'Home values and rent'],
            ['MAE (mean absolute error)', 'The average forecast miss, in percentage points.', 'Stock returns'],
            ['Baseline (statistical benchmark)', 'The last value carried forward (home values and rent) or the long-run average return (stocks), from training months only; the LSTM must beat it to be used.', 'Accuracy table'],
            ['Housing downturn test', 'The model is refit on earlier data and checked on a real housing decline it never saw. Home values must pass it.', 'Model details'],
            ['Eligible', 'Every required check passed; the candidate can be approved.', 'Testing']], 'testing'), 'accuracy')
    body += ui.card('Approving, restoring and deleting', (
        '<ul><li><strong>Approve</strong> puts an eligible candidate in use; forecasts are republished. The previous model is kept.</li>'
        '<li><strong>Reject</strong> keeps a candidate out of use.</li>'
        '<li><strong>Restore</strong> puts an earlier approved model back in use.</li>'
        '<li><strong>Delete</strong> removes a model that is not in use, with its files. The approved model cannot be deleted.</li></ul>'), 'approve')
    body += ui.card('System tests and model tests', (
        '<p><strong>System tests</strong> (System tests and logs) check that the program works: pages, calculations, data checks and security. They also run every time the server starts, '
        'and the site does not start if a required one fails.</p>'
        '<p><strong>Model tests</strong> (Test page) check forecast accuracy against the test rules. They run automatically after training.</p>'), 'tests')
    body += ui.card('Sign-in and accounts', (
        '<p>Every sign-in needs your password and a 6-digit code from your authenticator app (two-factor sign-in). '
        'A new administrator signs in with a temporary password, then chooses their own, scans the QR code and saves ten recovery codes. '
        'A recovery code works once if a phone is lost. Accounts are managed only in Accounts.</p>'), 'security')
    return body


def register(router, ctx):
    @router.get('/admin/learn')
    def learn_page(request: Request):
        row = ctx.require(request)
        return ctx.page('Learn', guide(ctx), row, active='learn')
