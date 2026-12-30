"""What the mod sends to the companion app, and how it checks what comes back. No game imports.

The companion app does the talking with Claude. Whatever it returns is checked here again before the game
acts on it, so a broken or odd answer can only ever show as a short message.
"""
from sim_mind import acting

MAX_SAY = 400
MAX_CHOICES = 90
MAX_ITEMS = 12
MAX_OFFSET = 8.0            # metres from the Sim that a furnishing item may be put
ROTATIONS = (0, 90, 180, 270)
AGES = ('CHILD', 'TEEN', 'YOUNGADULT', 'ADULT', 'ELDER')
GENDERS = ('MALE', 'FEMALE')


def _text(value, limit):
    if not isinstance(value, str):
        return ''
    return ' '.join(value.split())[:limit]


def _number(value, low, high, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:    # NaN
        return default
    return max(low, min(high, number))


def chat_request(sim, speaker, text, persona, memory, allowed, choices=(), event=None):
    """sim and speaker are plain dicts from facts.describe(). choices: what the Sim can really do now,
    [{'id', 'what'}], of which Claude may pick a few to do along with its words. event: {'adult': bool} when
    text is not words but something the speaker just did to the Sim, so the Sim reacts to it."""
    body = {'sim': sim, 'speaker': speaker, 'text': _text(text, 1000), 'persona': _text(persona, 1500),
            'memory': [_text(line, 300) for line in memory][-12:], 'actions': list(allowed),
            'choices': [{'id': str(c['id']), 'what': _text(c.get('what'), 90)} for c in choices][:MAX_CHOICES]}
    if event is not None:
        body['event'] = {'adult': bool(event.get('adult'))}
    return body


def tidy_line(text):
    """One sentence as it streams in, cleaned the same way as a whole answer."""
    return _text(text, MAX_SAY)


def clean_chat(reply, allowed):
    """(line, action, error). line is what the Sim says; action is one of the allowed actions or None."""
    if not isinstance(reply, dict):
        return '', None, 'The answer could not be read.'
    if reply.get('error'):
        return '', None, _text(reply.get('error'), 300)
    say = _text(reply.get('say'), MAX_SAY)
    action = acting.pick(reply.get('action'), allowed)
    if not say and action is None:
        return '', None, 'The Sim had nothing to say.'
    return say, action, None


def furnish_request(text, kinds, funds, free, area):
    return {'text': _text(text, 1000), 'kinds': sorted(kinds), 'funds': int(funds), 'free': bool(free),
            'area': area}


def clean_furnish(reply, kinds):
    """(items, line, error). Each item: {'kind', 'x', 'z', 'rotation'}, offsets in metres from the Sim."""
    if not isinstance(reply, dict):
        return [], '', 'The answer could not be read.'
    if reply.get('error'):
        return [], '', _text(reply.get('error'), 300)
    items = []
    for item in reply.get('items') or ():
        if not isinstance(item, dict) or item.get('kind') not in kinds:
            continue
        rotation = int(_number(item.get('rotation'), 0, 359)) // 90 * 90
        items.append({'kind': item['kind'], 'x': _number(item.get('x'), -MAX_OFFSET, MAX_OFFSET),
                      'z': _number(item.get('z'), -MAX_OFFSET, MAX_OFFSET), 'rotation': rotation})
        if len(items) >= MAX_ITEMS:
            break
    line = _text(reply.get('say'), MAX_SAY)
    if not items:
        return [], line, line or 'No furniture was picked.'
    return items, line, None


def new_sim_request(text, trait_names):
    return {'text': _text(text, 1000), 'traits': sorted(trait_names)}


def clean_new_sim(reply, trait_names):
    if not isinstance(reply, dict):
        return None, 'The answer could not be read.'
    if reply.get('error'):
        return None, _text(reply.get('error'), 300)
    first = _text(reply.get('first_name'), 30)
    last = _text(reply.get('last_name'), 30)
    if not first:
        return None, 'The new Sim had no name.'
    age = reply.get('age') if reply.get('age') in AGES else 'YOUNGADULT'
    gender = reply.get('gender') if reply.get('gender') in GENDERS else 'FEMALE'
    wanted = [t for t in (reply.get('traits') or ()) if t in trait_names]
    traits = list(dict.fromkeys(wanted))[:3]
    return {'first_name': first, 'last_name': last or first, 'age': age, 'gender': gender, 'traits': traits,
            'persona': _text(reply.get('persona'), 1500)}, None
