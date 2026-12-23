# /marketmirror/core/model_names.py
"""Model names: what the administrator calls a model, with the short version number as the fallback."""
import re

MAX = 60


def clean(name):
    """The name as it is saved: spaces tidied, at most 60 characters, printable text only; empty clears it."""
    text = re.sub(r'\s+', ' ', str(name or '')).strip()
    if len(text) > MAX:
        raise ValueError(f'A model name can be at most {MAX} characters.')
    if any(not ch.isprintable() for ch in text):
        raise ValueError('A model name can only use printable characters.')
    return text


def name_of(record):
    """The model's name, or "Model" and the first eight characters of its version when it has none."""
    meta = record.get('metadata_json') or {}
    return meta.get('display_name') or f"Model {str(record.get('id', ''))[:8]}"


def full_name(record):
    """The name with the short version beside it when the model has a name of its own."""
    meta = record.get('metadata_json') or {}
    short = str(record.get('id', ''))[:8]
    return f"{meta['display_name']} ({short})" if meta.get('display_name') else f'Model {short}'
