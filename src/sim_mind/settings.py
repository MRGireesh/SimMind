"""The mod's own settings, in sim_mind_settings.json next to it. No game imports.

The Claude key is never here: it stays in the companion app on your PC. Delete the file to go back to the
defaults; it is written again with them.
"""
import json
import os

DEFAULTS = {
    'free_furniture': False,        # true: furnishing costs the household nothing
    'keep_talking': True,           # true: the text box opens again after every answer
    'mind_sims': [],                # ids of the Sims whose mind Claude runs (switch it from the Sim's menu)
    'mind_every_seconds': 90,       # the shortest real time between two choices for one Sim
    'mind_show_thoughts': True,     # true: a small card shows what the Sim is thinking when they choose
    'react_on_their_own': True,     # true: Sims Claude plays react by themselves when someone does something to them
    'react_every_seconds': 30,      # the shortest real time between two reactions of one Sim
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


def mind_sims():
    return [str(sim_id) for sim_id in (get('mind_sims') or []) if str(sim_id).isdigit()]


def set_mind(sim_id, on):
    ids = [i for i in mind_sims() if i != str(sim_id)]
    if on:
        ids.append(str(sim_id))
    set_value('mind_sims', ids)


def react_on_their_own():
    return bool(get('react_on_their_own'))


def react_every_seconds():
    try:
        return max(10, int(get('react_every_seconds')))
    except (TypeError, ValueError):
        return 30


def mind_every_seconds():
    try:
        return max(20, int(get('mind_every_seconds')))
    except (TypeError, ValueError):
        return 90


def show_thoughts():
    return bool(get('mind_show_thoughts'))
