"""What Claude is told about a Sim: name, age, traits, mood, work, home and how two Sims get along.

Each fact is read on its own, so one that the game cannot give (a pack missing, a newer game version) is
left out instead of stopping the talk.
"""
import re

import services
import sims4.resources

FRIENDSHIP_TRACK = 16650
ROMANCE_TRACK = 16651
_PREFIXES = ('trait_', 'mood_', 'career_', 'buff_', 'relbit_', 'rel_bit_', 'romantic-', 'friendship-', 'family-')


def tidy(name):
    """trait_Romantic -> Romantic, 'relbit_Romantic-Married' -> Married, careers_Adult_Astronaut -> Adult Astronaut."""
    text = str(name or '')
    for prefix in _PREFIXES:
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
    text = re.sub(r'^(trait|mood|careers?|buff|relbit|ltr|shortterm|romantic|friendship|family|has|is)[_-]', '',
                  text, flags=re.I)
    text = re.sub(r'[_-]+', ' ', text)
    text = re.sub(r'([a-z])([A-Z])', r'\1 \2', text)
    return ' '.join(text.split())


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


def _name(sim_info):
    return '{} {}'.format(sim_info.first_name, sim_info.last_name).strip()


def _traits(sim_info):
    names = []
    for trait in _try(lambda: sim_info.trait_tracker.equipped_traits, ()):
        if _try(lambda: trait.is_personality_trait, True) is False:
            continue
        label = tidy(trait.__name__)
        if label and label not in names:
            names.append(label)
    return names[:12]


def _mood(sim_info):
    mood = _try(sim_info.get_mood)
    if mood is None:
        sim = _try(sim_info.get_sim_instance)
        mood = _try(sim.get_mood) if sim is not None else None
    return tidy(getattr(mood, '__name__', '')) or 'Fine'


def _career(sim_info):
    for career in _try(lambda: sim_info.career_tracker.careers.values(), ()):
        title = tidy(type(career).__name__)
        level = _try(lambda: career.user_level)
        return '{} (level {})'.format(title, level) if level else title
    return ''


def describe(sim_info):
    """A plain dict, safe to send as JSON."""
    if sim_info is None:
        return {'name': 'You', 'is_player': True}
    age = str(_try(lambda: sim_info.age.name, 'ADULT'))
    facts = {
        'id': str(sim_info.sim_id),
        'name': _name(sim_info),
        'first_name': sim_info.first_name,
        'age': age,
        'gender': str(_try(lambda: sim_info.gender.name, '')),
        'species': str(_try(lambda: sim_info.species.name, 'HUMAN')),
        'traits': _traits(sim_info),
        'mood': _mood(sim_info),
        'career': _career(sim_info),
        'household': str(_try(lambda: sim_info.household.name, '')),
        'pregnant': bool(_try(lambda: sim_info.is_pregnant, False)),
        'ghost': bool(_try(lambda: sim_info.is_ghost, False)),
    }
    members = _try(lambda: [_name(m) for m in sim_info.household.sim_info_gen() if m is not sim_info], [])
    if members:
        facts['lives_with'] = members[:8]
    return facts


def _track(kind):
    return _try(lambda: services.get_instance_manager(sims4.resources.Types.STATISTIC).get(kind))


def relationship(a, b):
    """How sim_info a feels about sim_info b, in words the game would show."""
    if a is None or b is None or a is b:
        return {}
    service = services.relationship_service()
    together = {}
    for key, track_id in (('friendship', FRIENDSHIP_TRACK), ('romance', ROMANCE_TRACK)):
        track = _track(track_id)
        if track is not None:
            score = _try(lambda: service.get_relationship_score(a.sim_id, b.sim_id, track))
            if score is not None:
                together[key] = int(score)
    bits = []
    for bit in _try(lambda: service.get_all_bits(a.sim_id, b.sim_id), ()):
        label = tidy(getattr(bit, '__name__', ''))
        if label and label not in bits:
            bits.append(label)
    if bits:
        together['bits'] = bits[:10]
    together['same_household'] = bool(_try(lambda: a.household_id == b.household_id, False))
    return together


def is_family(a, b):
    """True when the pair are blood family, so romance stays off between them."""
    if a is None or b is None:
        return False
    relatives = _try(lambda: set(a.genealogy.get_family_sim_ids_gen()))
    if relatives is not None:
        return b.sim_id in relatives
    words = ' '.join(relationship(a, b).get('bits', ())).lower()
    return any(word in words for word in ('parent', 'sibling', 'brother', 'sister', 'grand', 'cousin', 'aunt',
                                          'uncle', 'niece', 'nephew', 'offspring'))


def place_and_time():
    out = {}
    hour = _try(lambda: services.time_service().sim_now.hour())
    if hour is not None:
        out['hour'] = int(hour)
    day = _try(lambda: services.time_service().sim_now.day())
    if day is not None:
        out['weekday'] = ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday')[int(day) % 7]
    zone = _try(services.current_zone)
    lot_name = _try(lambda: zone.lot.get_lot_name()) if zone is not None else None
    if lot_name:
        out['lot'] = str(lot_name)
    return out


def can_talk(sim_info):
    return sim_info is not None and str(_try(lambda: sim_info.age.name, '')) in (
        'CHILD', 'TEEN', 'YOUNGADULT', 'ADULT', 'ELDER') and str(_try(lambda: sim_info.species.name, 'HUMAN')) == 'HUMAN'
