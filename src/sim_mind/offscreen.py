"""Life off screen: households with Sim Mind that you are not playing keep living their lives.

The game does not run Sims who are not on the lot, so every few Sim hours (offscreen_every_hours, 24 by default)
Claude tells what happened to each such household, and the mod makes it real through the game's own systems:
friendship and romance bars, skills, careers, moods, engagements, weddings and pregnancies. Every change is
checked first (romance only between grown-ups who are not family, a wedding only after an engagement, a baby
only for a grown-up couple), logged, and kept as a life event you can see with simmind.track.
"""
import services

from sim_mind import acting, facts, feelings, game, household, logbook, settings, ui

CHECK_EVERY = 60            # Sim minutes between two looks at the households
STEPS = {'much_worse': -12, 'worse': -5, 'same': 0, 'better': 5, 'much_better': 12}
ENGAGE_ROMANCE = 50         # romance needed for an engagement or a baby
KNOWN_EACH = 3              # other Sims each member knows best, offered for relationship events

_loop = [0]
_waiting = set()


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


def start():
    _loop[0] += 1
    mine = _loop[0]
    game.later(CHECK_EVERY, lambda: _tick(mine))


def _tick(mine):
    if mine != _loop[0]:
        return
    try:
        check()
    except Exception:
        game.log_error('off screen')
    game.later(CHECK_EVERY, lambda: _tick(mine))


def away(members):
    """True when none of the household's grown-ups is on the lot, so the game itself is not running them."""
    return bool(members) and all(_try(info.get_sim_instance) is None for info in members)


def check(force=False):
    """Counts the Sim hours each mind household has been away; when enough have passed, asks Claude what
    happened. force=True asks for every away household now (the simmind.offscreen command)."""
    if not settings.offscreen_on() and not force:
        return 0
    asked = 0
    for household_id in settings.mind_households():
        home = household.household_by_id(household_id)
        members = household.grown(home) if home is not None else []
        if not away(members):
            game.MEMORY.set_household_value(household_id, 'hours_away', 0)
            continue
        hours = int(game.MEMORY.household_value(household_id, 'hours_away', 0) or 0) + (0 if force else 1)
        game.MEMORY.set_household_value(household_id, 'hours_away', hours)
        if household_id in _waiting or (not force and hours < settings.offscreen_every_hours()):
            continue
        _ask(home, household_id, members, max(hours, 1))
        asked += 1
    return asked


# ---- asking ------------------------------------------------------------------------------------

def skills(sim_info, most=6):
    out = {}
    for skill in _try(lambda: list(sim_info.all_skills()), []):
        level = _try(skill.get_user_value)
        if level:
            out[facts.tidy(type(skill).__name__).replace('Skill ', '')] = int(level)
    return dict(sorted(out.items(), key=lambda pair: -pair[1])[:most])


def _known(members):
    """The Sims outside the household that each member gets along with most (or worst), by friendship."""
    inside = {info.sim_id for info in members}
    service = services.relationship_service()
    track = facts._track(facts.FRIENDSHIP_TRACK)
    found = {}
    for info in members:
        scored = []
        for other_id in _try(lambda: list(info.relationship_tracker.target_sim_gen()), []):
            if other_id in inside or other_id in found:
                continue
            other = _try(lambda: services.sim_info_manager().get(other_id))
            if other is None or not facts.can_talk(other):
                continue
            score = _try(lambda: service.get_relationship_score(info.sim_id, other_id, track), 0)
            scored.append((abs(score), other))
        for _, other in sorted(scored, key=lambda pair: -pair[0])[:KNOWN_EACH]:
            found[other.sim_id] = other
    return list(found.values())


def _ask(home, household_id, members, hours):
    keys, body_members = {}, []
    for number, info in enumerate(members):
        key = 'm{}'.format(number)
        keys[key] = info
        sim_id = str(info.sim_id)
        me = facts.describe(info)
        me.update(household.work(info))
        me.update({'key': key, 'skills': skills(info), 'goal': game.MEMORY.goal(sim_id),
                   'persona': game.MEMORY.persona(sim_id), 'events': game.MEMORY.events(sim_id, 6),
                   'recent': game.MEMORY.choices(sim_id, 3)})
        body_members.append(me)
    known = []
    for number, other in enumerate(_known(members)):
        key = 'k{}'.format(number)
        keys[key] = other
        known.append({'key': key, 'name': '{} {}'.format(other.first_name, other.last_name).strip(),
                      'age': str(_try(lambda: other.age.name, '')),
                      'with': {info.first_name: facts.relationship(info, other) for info in members}})
    body = {'name': home.name, 'hours': hours, 'now': facts.place_and_time(),
            'plan': game.MEMORY.plan(household_id), 'members': body_members, 'known': known,
            'together': household._together(members)}
    _waiting.add(household_id)
    logbook.event('life', 'asking what happened to the {} household in {} Sim hours'.format(home.name, hours))
    game.LINK.send('/mind/offscreen', body, lambda reply, error: _told(household_id, keys, reply, error))


@game.guarded
def _told(household_id, keys, reply, error):
    _waiting.discard(household_id)
    home = household.household_by_id(household_id)
    if home is None or household_id not in settings.mind_households():
        return
    if error is None and (not isinstance(reply, dict) or reply.get('error')):
        error = str((reply or {}).get('error') or 'The answer could not be read.')[:300] \
            if isinstance(reply, dict) else 'The answer could not be read.'
    if error:
        logbook.warn('life', 'off screen for the {} household: {}'.format(home.name, error))
        return
    game.MEMORY.set_household_value(household_id, 'hours_away', 0)
    happened = []
    for event in (reply.get('events') or [])[:6]:
        try:
            text = apply_event(event, keys)
        except Exception:
            game.log_error('off screen event')
            text = None
        if text:
            happened.append(text)
    plan = ' '.join(str(reply.get('plan') or '').split())[:400]
    if plan:
        game.MEMORY.set_plan(household_id, plan, name=home.name)
    if happened:
        game.MEMORY.save()
        ui.card('Sim Mind: the {} household'.format(home.name),
                'While you were away:\n' + '\n'.join('- ' + line for line in happened))
    logbook.event('life', 'the {} household: {} changes applied'.format(home.name, len(happened)))


# ---- making it real ----------------------------------------------------------------------------

def _story(event):
    return ' '.join(str(event.get('story') or '').split())[:200]


def _remember(text, *infos):
    for info in infos:
        if info is not None:
            game.MEMORY.add_event(str(info.sim_id), text, name=info.first_name)
    logbook.event('life', text)
    return text


def _romance_ok(a, b):
    return bool(acting.ROMANTIC & set(acting.allowed_actions(str(a.age.name), str(b.age.name),
                                                             facts.is_family(a, b))))


def _bit(name):
    try:
        from relationships.global_relationship_tuning import RelationshipGlobalTuning
        return getattr(RelationshipGlobalTuning, name, None)
    except Exception:
        return None


def _has(a, b, bit):
    return bit is not None and _try(lambda: services.relationship_service().has_bit(a.sim_id, b.sim_id, bit), False)


def _married_to_someone(info):
    return bool(_try(lambda: info.spouse_sim_id))


def apply_event(event, keys):
    """Makes one off-screen event real in the game. Returns the line to show, or None when it was refused."""
    if not isinstance(event, dict):
        return None
    kind = str(event.get('type') or '')
    who = keys.get(str(event.get('who') or ''))
    other = keys.get(str(event.get('with') or ''))
    story = _story(event)
    if who is None or not str(event.get('who')).startswith('m'):
        return None
    if kind in ('friendship', 'romance'):
        if other is None or other is who:
            return None
        if kind == 'romance' and not _romance_ok(who, other):
            logbook.warn('life', 'romance between {} and {} refused'.format(who.first_name, other.first_name))
            return None
        amount = STEPS.get(str(event.get('change')), 0)
        track = facts.FRIENDSHIP_TRACK if kind == 'friendship' else facts.ROMANCE_TRACK
        if not feelings._change(who, other, kind, track, amount):
            return None
        return _remember('{} ({} {:+d} with {})'.format(story or '{} and {} spent time'.format(
            who.first_name, other.first_name), kind, amount, other.first_name), who, other)
    if kind == 'skill':
        return _skill(who, str(event.get('skill') or ''), str(event.get('change')), story)
    if kind in ('promotion', 'demotion'):
        return _career(who, kind, story)
    if kind == 'mood':
        feeling = str(event.get('feeling') or 'fine')
        if _feel(who, feeling):
            return _remember('{} (feels {})'.format(story or who.first_name, feeling), who)
        return None
    if kind == 'engaged':
        return _engage(who, other, story)
    if kind == 'married':
        return _marry(who, other, story)
    if kind == 'pregnant':
        return _baby(who, other, story)
    if kind == 'note' and story:
        return _remember(story, who)
    return None


def _feel(info, feeling):
    buff = feelings._buff_for(feeling)
    return buff is not None and _try(lambda: info.add_buff_from_op(buff, None) or True, False)


def _skill(info, name, change, story):
    wanted = name.lower().replace('skill', '').strip()
    if not wanted:
        return None
    for skill in _try(lambda: list(info.all_skills()), []):
        label = facts.tidy(type(skill).__name__).lower()
        if wanted not in label and label.split()[-1:] != wanted.split()[-1:]:
            continue
        level = int(_try(skill.get_user_value, 0))
        top = int(_try(lambda: skill.max_level, 10))
        if level >= top:
            return None
        start = _try(lambda: skill.convert_from_user_value(level))
        end = _try(lambda: skill.convert_from_user_value(level + 1))
        now = _try(skill.get_value)
        if end is None or now is None:
            return None
        gain = (end - now) if change == 'much_better' else max((end - (start or now)) / 2.0, 1)
        if not _try(lambda: skill.add_value(gain) or True, False):
            return None
        after = int(_try(skill.get_user_value, level))
        return _remember('{} ({} skill {} -> {})'.format(story or '{} practised'.format(info.first_name),
                                                         facts.tidy(type(skill).__name__), level, after), info)
    logbook.warn('life', '{} has no {} skill yet'.format(info.first_name, name))
    return None


def _career(info, kind, story):
    tracker = _try(lambda: info.career_tracker)
    careers = _try(lambda: list(tracker.careers.values()), []) if tracker is not None else []
    if not careers:
        return None
    career = careers[0]
    before = _try(lambda: career.user_level)
    done = _try(lambda: (career.promote() if kind == 'promotion' else career.demote()) or True, False)
    after = _try(lambda: career.user_level)
    if not done or before == after:
        logbook.warn('life', 'the {} for {} did not change the job level'.format(kind, info.first_name))
        return None
    return _remember('{} ({} level {} -> {})'.format(story or '{} got a {}'.format(info.first_name, kind),
                                                     facts.tidy(type(career).__name__), before, after), info)


def _couple(a, b):
    """Grown-ups, not family, romance strong enough."""
    if a is None or b is None or a is b or not _romance_ok(a, b):
        return False
    return facts.relationship(a, b).get('romance', 0) >= ENGAGE_ROMANCE


def _engage(a, b, story):
    bit = _bit('ENGAGEMENT_RELATIONSHIP_BIT')
    if bit is None or not _couple(a, b) or _married_to_someone(a) or _married_to_someone(b) or _has(a, b, bit):
        logbook.warn('life', 'engagement refused')
        return None
    services.relationship_service().add_relationship_bit(a.sim_id, b.sim_id, bit)
    if not _has(a, b, bit):
        return None
    return _remember(story or '{} and {} got engaged'.format(a.first_name, b.first_name), a, b)


def _marry(a, b, story):
    engaged, married = _bit('ENGAGEMENT_RELATIONSHIP_BIT'), _bit('MARRIAGE_RELATIONSHIP_BIT')
    if married is None or not _couple(a, b) or not _has(a, b, engaged):
        logbook.warn('life', 'wedding refused: they need to be engaged first')
        return None
    service = services.relationship_service()
    _try(lambda: service.remove_relationship_bit(a.sim_id, b.sim_id, engaged))
    service.add_relationship_bit(a.sim_id, b.sim_id, married)
    if not _has(a, b, married):
        return None
    return _remember(story or '{} and {} got married'.format(a.first_name, b.first_name), a, b)


def _can_carry(info):
    names = ' '.join(_try(lambda: t.__name__, '') for t in
                     _try(lambda: list(info.trait_tracker.equipped_traits), [])).lower()
    if 'cannotbeimpregnated' in names:
        return False
    if 'canbeimpregnated' in names:
        return True
    return str(_try(lambda: info.gender.name, '')) == 'FEMALE'


def _baby(a, b, story):
    if not _couple(a, b) or any(str(x.age.name) not in ('YOUNGADULT', 'ADULT') for x in (a, b)):
        logbook.warn('life', 'pregnancy refused: only for a grown-up couple with strong romance')
        return None
    if _try(lambda: services.relationship_service().get_significant_other_relbit(a.sim_id, b.sim_id)) is None and \
            not _has(a, b, _bit('MARRIAGE_RELATIONSHIP_BIT')) and not _has(a, b, _bit('ENGAGEMENT_RELATIONSHIP_BIT')):
        logbook.warn('life', 'pregnancy refused: they are not partners')
        return None
    home = _try(lambda: a.household)
    if home is not None and _try(lambda: home.free_slot_count, 1) < 1:
        logbook.warn('life', 'pregnancy refused: the household is full')
        return None
    carrier, other = (a, b) if _can_carry(a) else (b, a) if _can_carry(b) else (None, None)
    tracker = _try(lambda: carrier.pregnancy_tracker) if carrier is not None else None
    if tracker is None or _try(lambda: tracker.is_pregnant, True) or not _try(lambda: tracker.is_pregnancy_supported,
                                                                              False):
        logbook.warn('life', 'pregnancy refused: neither of them can carry a baby now')
        return None
    from sims.pregnancy.pregnancy_enums import PregnancyOrigin
    tracker.start_pregnancy(carrier, other, pregnancy_origin=PregnancyOrigin.DEFAULT)
    if not _try(lambda: tracker.is_pregnant, False):
        return None
    return _remember(story or '{} and {} are expecting a baby'.format(carrier.first_name, other.first_name),
                     carrier, other)
