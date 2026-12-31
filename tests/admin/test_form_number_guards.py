# /tests/admin/test_form_number_guards.py
# Not a number, infinity and huge values typed into any admin form are refused or ignored: nothing non-finite is ever saved.
import re
from test_admin_pages import repo, client, processes, sign_in, model

def test_no_admin_form_saves_nan_or_infinity(client, repo):
    token = sign_in(client)
    accepted = []
    seen = set()
    for page in ('/admin/models', '/admin/testing', '/admin/settings', '/admin/held', '/admin/data', '/admin/model-library', '/admin/sources'):
        html = client.get(page).text
        for form in re.findall(r'<form[^>]*method="post"[^>]*>.*?</form>', html, re.S):
            action = re.search(r'action="([^"]+)"', form).group(1)
            if any(x in action for x in ('delete', 'remove', 'purge', 'clear', 'restore', 'logout', 'job/', 'reset', 'check', '/test', 'transition', 'start', 'clone', 'export', 'import', 'backup')):
                continue
            fields = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"', form))
            numbers = re.findall(r'<input[^>]*type="number"[^>]*name="([^"]+)"', form) + re.findall(r'<input[^>]*name="([^"]+)"[^>]*type="number"', form)
            for sel in re.findall(r'<select[^>]*name="([^"]+)"[^>]*>(.*?)</select>', form, re.S):
                opt = re.search(r'<option value="([^"]*)"[^>]*selected', sel[1]) or re.search(r'<option value="([^"]*)"', sel[1])
                if opt: fields[sel[0]] = opt.group(1)
            fields['token'] = token
            for n in dict.fromkeys(numbers):
                if (action, n) in seen: continue
                seen.add((action, n))
                for bad in ('nan', 'inf', '-inf', '1e999'):
                    r = client.post(action, data=dict(fields, **{n: bad}), follow_redirects=False)
                    assert r.status_code < 500, (action, n, bad)
                    if r.status_code in (200, 303) and not stored_numbers_are_finite(repo):
                        accepted.append((action, n, bad))
    assert not accepted, accepted


def stored_numbers_are_finite(repo):
    import math
    from marketmirror.forecasting.training_settings import load_saved
    from marketmirror.forecasting import test_settings
    from marketmirror.finance import calc_settings
    settings, epochs = load_saved(repo)
    values = [v for v in vars(settings).values() if isinstance(v, float)] + [v for v in vars(test_settings.load(repo)).values() if isinstance(v, float)]
    return all(math.isfinite(v) for v in values)
