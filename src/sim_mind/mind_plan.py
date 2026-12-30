"""Claude as a Sim's own mind: what the Sim may choose from, what is sent, and how the choice is checked.
No game imports, so the tests can check it.

The game lists what the Sim could really do right now (objects around them, the Sims nearby, being alone).
Claude picks one of those by its id, so it can never ask for something the game does not offer.
"""
import re

from sim_mind import acting

MAX_CHOICES = 120
MAX_THOUGHT = 200
# Interactions Claude is never offered: tools, cheats, selling and deleting things, and adult content.
BLOCKED = ('debug', 'cheat', 'sell', 'delete', 'destroy', 'reset', 'testing', 'tuning', 'woohoo', 'try_for_baby',
           'tryforbaby', 'wickedwhims', 'ww_', 'nsfw', 'sex', 'nude', 'naked', 'strip', 'kill', 'death', 'die_',
           'move_out', 'moveout', 'evict', 'divorce', 'break_up', 'breakup', 'sim_mind', 'simmind', 'cas_', 'buy_',
           'mod_', 'stalk')
MOTIVES = ('hunger', 'energy', 'bladder', 'hygiene', 'fun', 'social')


FAMILY_LIFE = ('try_for_baby', 'tryforbaby')     # allowed only between partners, in a household's own mind
_allowing = []


class allowing(object):
    """with allowing(FAMILY_LIFE): ... lets those words through for a moment, for a couple's menu."""

    def __init__(self, words):
        self.words = tuple(words)

    def __enter__(self):
        _allowing.append(self.words)

    def __exit__(self, *_):
        _allowing.pop()


def usable(name):
    low = str(name or '').lower()
    allowed = set(word for words in _allowing for word in words)
    return bool(low) and not any(word in low for word in BLOCKED if word not in allowed or
                                 any(hard in low for hard in HARD_BLOCKED))


HARD_BLOCKED = ('woohoo', 'wickedwhims', 'ww_', 'nsfw', 'sex', 'nude', 'naked', 'strip')


def words(name):
    """fridge_GrabSnack -> grab snack. Tuning names to plain words."""
    text = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(name or ''))
    text = re.sub(r'[_\-:.]+', ' ', text)
    text = re.sub(r'\b(si|super interaction|interaction|mixer|object|obj|base|generic|social|sim|sims|picker|recipe|proxy)\b', ' ',
                  text, flags=re.I)
    return ' '.join(text.lower().split())


def label(thing, interaction):
    """'Fridge: grab snack'. The object's words are not repeated in the interaction's."""
    thing_words = words(thing)
    action_words = words(interaction)
    for word in thing_words.split():
        action_words = re.sub(r'\b' + re.escape(word) + r'\b', ' ', action_words)
    action_words = ' '.join(action_words.split()) or 'use'
    return '{}: {}'.format(thing_words.capitalize() or 'Object', action_words)[:80]


def social_actions(age_a, age_b, family):
    """The socials a Sim may choose towards one other Sim. Romance stays off for under 18s and family."""
    return [a for a in acting.allowed_actions(age_a, age_b, family) if a in acting.SOCIALS]


def need_percent(value, low=-100.0, high=100.0):
    try:
        value, low, high = float(value), float(low), float(high)
    except (TypeError, ValueError):
        return None
    if high <= low:
        return None
    return int(round(max(0.0, min(1.0, (value - low) / (high - low))) * 100))


def mind_request(me, needs, doing, people, choices, goal, recent, persona, heard):
    """me: facts.describe(); needs: {'hunger': 35, ...} in percent full; people: nearby Sims with how they get
    along; choices: [{'id', 'what'}]; recent: what the Sim chose lately; heard: what others did to them lately."""
    return {'sim': me, 'needs': {k: int(v) for k, v in needs.items() if v is not None},
            'doing': [str(d)[:80] for d in doing][:6], 'people': people[:6],
            'choices': [{'id': str(c['id']), 'what': str(c['what'])[:90]} for c in choices][:MAX_CHOICES],
            'goal': str(goal or '')[:300], 'recent': [str(r)[:300] for r in recent][-8:],
            'persona': str(persona or '')[:1500], 'heard': [str(h)[:300] for h in heard][-8:]}


def _text(value, limit):
    return ' '.join(value.split())[:limit] if isinstance(value, str) else ''


def clean_mind(reply, choice_ids):
    """(choice id, thought, line to say, goal, error)."""
    if not isinstance(reply, dict):
        return None, '', '', '', 'The answer could not be read.'
    if reply.get('error'):
        return None, '', '', '', _text(reply.get('error'), 300)
    choice = reply.get('choice')
    if choice not in choice_ids:
        return None, '', '', '', 'Claude chose something the game did not offer.'
    return (choice, _text(reply.get('thought'), MAX_THOUGHT), _text(reply.get('say'), 300),
            _text(reply.get('goal'), 300), None)


# ---- what a talking Sim does along with their words ------------------------------------------

MAX_DO = 3
# The game's outfit categories a Sim can change into, as the game names them, with plain words for each.
OUTFITS = (('EVERYDAY', 'everyday clothes'), ('FORMAL', 'formal clothes'), ('ATHLETIC', 'workout clothes'),
           ('SLEEP', 'sleepwear'), ('PARTY', 'party clothes'), ('SWIMWEAR', 'swimwear'),
           ('HOTWEATHER', 'hot weather clothes'), ('COLDWEATHER', 'cold weather clothes'))
# Self interactions that are about clothes are offered once, through the outfit choices, not again by name.
CLOTHES_WORDS = ('outfit', 'clothes', 'clothing', 'dress', 'swimsuit', 'spin')


ROMANCE_WORDS = ('romance', 'romantic', 'flirt', 'kiss', 'woohoo', 'date', 'propose', 'marry', 'engage',
                 'make out', 'makeout', 'cuddle', 'seduc', 'love', 'smooch', 'slow dance', 'lovey')


def romantic(text):
    low = str(text or '').lower().replace('_', ' ')
    return any(word in low for word in ROMANCE_WORDS)


def outfit_words(category):
    return dict(OUTFITS).get(str(category or '').upper(), '')


def about_clothes(name):
    low = str(name or '').lower()
    return any(word in low for word in CLOTHES_WORDS)


def clean_do(reply, choice_ids):
    """The ids of what the Sim does, in order: only ids the game offered, each once, at most MAX_DO."""
    if not isinstance(reply, dict):
        return []
    wanted = reply.get('do')
    if not isinstance(wanted, (list, tuple)):
        return []
    out = []
    for item in wanted:
        if isinstance(item, str) and item in choice_ids and item not in out and item != 'wait':
            out.append(item)
        if len(out) >= MAX_DO:
            break
    return out
