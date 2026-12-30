"""The mod's own settings, in sim_mind_settings.json next to it. No game imports.

The Claude key is never here: it stays in the companion app on your PC. Delete the file to go back to the
defaults; it is written again with them.
"""
import json
import os

DEFAULTS = {
    'free_furniture': False,        # true: furnishing costs the household nothing
    'keep_talking': True,           # true: the text box opens again after every answer
}
PATH = [None]
_cache = {}


def load(folder):
    PATH[0] = os.path.join(folder, 'sim_mind_settings.json')
    _cache.clear()
    _cache.update(DEFAULTS)
    try:
        with open(PATH[0], encoding='utf-8') as f:
            data = json.load(f)
        for key, value in data.items():
            if key in DEFAULTS and isinstance(value, type(DEFAULTS[key])):
                _cache[key] = value
    except (OSError, ValueError, AttributeError):
        pass
    save()
    return dict(_cache)


def save():
    if not PATH[0]:
        return
    try:
        with open(PATH[0], 'w', encoding='utf-8') as f:
            json.dump(_cache, f, indent=2)
    except OSError:
        pass


def get(key):
    return _cache.get(key, DEFAULTS.get(key))


def set_value(key, value):
    if key in DEFAULTS:
        _cache[key] = value
        save()


def free_furniture():
    return bool(get('free_furniture'))


def keep_talking():
    return bool(get('keep_talking'))
