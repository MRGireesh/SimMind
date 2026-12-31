"""Sim Mind for a whole household: every grown-up in it gets their own mind, and the household thinks together.

Switched on from any Sim's menu ("Give Sim Mind to this household"). Each young adult, adult and elder chooses
for themselves, but in one call to Claude for everyone who is free, so they can share the chores, look after the
children, go to work on time and decide big steps together, and so the Pro plan's limits last longer.

Family life (trying for a baby) is offered only between two grown-up partners of the household who are not
family and whose romance is strong, through the game's own menu, so the game's own tests and fade-to-black apply.
"""
import services

from sim_mind import acting
from sim_mind import choices as offer
from sim_mind import facts, game, logbook, mind, mind_plan, settings, ui

GROWN = ('YOUNGADULT', 'ADULT', 'ELDER')
PARTNER_ROMANCE = 30        # the romance score from which two partners may choose family life
CHOICES_EACH = 60           # choices sent for each member, to keep one household call small
GAP = 20                    # real seconds between two calls of one household, so free members are batched

_waiting = set()            # household ids whose choices are on their way
_asked = {}                 # household id -> real seconds of the last call


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


def household_of(sim_info):
    return _try(lambda: sim_info.household)


def household_by_id(household_id):
    return _try(lambda: services.household_manager().get(int(household_id)))


def grown(household):
    return [info for info in _try(lambda: list(household.sim_info_gen()), [])
            if str(_try(lambda: info.age.name, '')) in GROWN and facts.can_talk(info)]


def is_on(sim_info):
    household = household_of(sim_info)
    return household is not None and str(household.id) in settings.mind_households()


# ---- switching ---------------------------------------------------------------------------------

@game.guarded
def give(sim_info):
    household = household_of(sim_info)
    if household is None:
        return
    members = grown(household)
    if not members:
        ui.card('Sim Mind', 'The {} household has no grown-ups for Claude to be the mind of.'.format(household.name))
        return
    settings.set_household(household.id, True)
    for info in members:
        settings.set_mind(info.sim_id, True)
    names = ', '.join(info.first_name for info in members)
    ui.card('Sim Mind', 'The {} household now lives on its own with Claude: {} each think for themselves, and they '
            'decide together. Anything you click for them still comes first. To stop, choose "Take Sim Mind from '
            'this household" on any of them, or type simmind.stopall.'.format(household.name, names),
            portrait=sim_info)
    logbook.event('act', 'household mind on for the {} household: {}'.format(household.name, names))
    mind.start()
    from sim_mind import offscreen
    offscreen.start()


@game.guarded
def take(sim_info):
    household = household_of(sim_info)
    if household is None:
        return
    settings.set_household(household.id, False)
    for info in grown(household):
        settings.set_mind(info.sim_id, False)
    _waiting.discard(str(household.id))
    ui.card('Sim Mind', 'The {} household is back to the game\'s own choices.'.format(household.name),
            portrait=sim_info)
    logbook.event('act', 'household mind off for the {} household'.format(household.name))


@game.guarded
def stop_all():
    count = len(settings.mind_sims())
    settings.stop_all()
    from sim_mind import doing
    doing.stop_all()
    _waiting.clear()
    ui.card('Sim Mind', 'Claude is no longer the mind of any Sim ({} switched off). Everyone is back to the game\'s '
            'own choices.'.format(count))
    logbook.event('act', 'all minds off ({} Sims)'.format(count))


# ---- thinking together -------------------------------------------------------------------------

def partners(a, b):
    """True when a and b may choose family life together: grown-ups, not family, and romance strong enough."""
    if a is b or not all(str(_try(lambda: x.age.name, '')) in GROWN for x in (a, b)):
        return False
    family = facts.is_family(a, b)
    if not acting.ROMANTIC & set(acting.allowed_actions(str(a.age.name), str(b.age.name), family)):
        return False
    return facts.relationship(a, b).get('romance', 0) >= PARTNER_ROMANCE


def work(sim_info):
    """Their job, level and when the next shift starts, so the mind plans around work."""
    tracker = _try(lambda: sim_info.career_tracker)
    careers = _try(lambda: list(tracker.careers.values()), []) if tracker is not None else []
    if not careers:
        return {}
    career = careers[0]
    out = {'job': facts.tidy(type(career).__name__)}
    level = _try(lambda: career.user_level)
    if level is not None:
        out['job_level'] = int(level)
    if _try(lambda: tracker.currently_at_work, False):
        out['at_work_now'] = True
    else:
        hours = _try(lambda: career.get_next_work_time()[0].in_hours())
        if hours is not None:
            out['next_shift_starts_in_hours'] = round(float(hours), 1)
    return out


def think_together():
    """Starts a household call where members are free. Returns the ids of every Sim a household thinks for, so
    the one-Sim loop leaves them alone."""
    covered = set()
    minds = set(settings.mind_sims())
    for household_id in settings.mind_households():
        household = household_by_id(household_id)
        if household is None:
            continue
        members = [info for info in grown(household) if str(info.sim_id) in minds]
        covered.update(str(info.sim_id) for info in members)
        on_lot = [info for info in members if _try(info.get_sim_instance) is not None]
        if not on_lot or household_id in _waiting or game.real_seconds() - _asked.get(household_id, -1e9) < GAP:
            continue
        free = [(info, sim) for info, sim in ((info, mind.free(str(info.sim_id), settings.household_every_seconds()))
                                              for info in on_lot) if sim is not None]
        if free:
            _think(household, household_id, free, on_lot)
    return covered


def _think(household, household_id, free, on_lot):
    now = game.real_seconds()
    budget = offer.SCAN_SECONDS / max(1, len(free))
    members, deeds_by = [], {}
    for number, (info, sim) in enumerate(free):
        key = 'm{}'.format(number)
        context = game.context(sim, intent=True)
        choices, deeds = [], {}
        family_with = {other.sim_id for other in on_lot if partners(info, other)}
        people = offer.people(sim, info, choices, deeds, menus=True, context=context, budget=budget,
                              family_with=family_with, care=True)
        offer.outfits(sim, context, choices, deeds)
        offer.yourself(sim, context, choices, deeds, budget=budget)
        offer.objects(sim, context, choices, deeds, budget=budget)
        offer.alone(choices, deeds)
        choices = _trim(choices)
        sim_id = str(info.sim_id)
        me = facts.describe(info)
        me.update(work(info))
        me.update({'key': key, 'choices': choices, 'needs': mind.needs(info), 'doing': mind.doing(sim),
                   'goal': game.MEMORY.goal(sim_id), 'recent': game.MEMORY.choices(sim_id, 6),
                   'persona': game.MEMORY.persona(sim_id), 'heard': mind.heard_lately(sim_id),
                   'events': game.MEMORY.events(sim_id, 4), 'people_near': people})
        members.append(me)
        deeds_by[key] = (sim_id, deeds)
        mind.asking(sim_id, now)
    body = {'name': household.name, 'now': facts.place_and_time(), 'plan': game.MEMORY.plan(household_id),
            'members': members, 'others': _others(household, {d[0] for d in deeds_by.values()}),
            'together': _together(grown(household))}
    _waiting.add(household_id)
    _asked[household_id] = now
    logbook.event('act', 'the {} household is choosing: {}'.format(
        household.name, ', '.join('{} from {} things'.format(m['name'], len(m['choices'])) for m in members)))
    game.LINK.send('/mind/household', body,
                   lambda reply, error: _chose(household_id, deeds_by, reply, error, now))


def _trim(choices):
    """Keeps the wait and alone choices, and as many others as fit, so one call stays small."""
    keep = [c for c in choices if c['id'] == 'wait' or c['id'].startswith('a')]
    rest = [c for c in choices if c not in keep]
    return [{'id': str(c['id']), 'what': str(c['what'])[:90]} for c in rest[:CHOICES_EACH - len(keep)] + keep]


def _others(household, choosing):
    out = []
    for info in _try(lambda: list(household.sim_info_gen()), []):
        if str(info.sim_id) in choosing:
            continue
        sim = _try(info.get_sim_instance)
        out.append({'name': info.first_name, 'age': str(_try(lambda: info.age.name, '')),
                    'here': sim is not None, 'doing': mind.doing(sim) if sim is not None else [],
                    'mood': facts.describe(info).get('mood', '')})
    return out


def _together(members):
    out = {}
    for i, a in enumerate(members):
        for b in members[i + 1:]:
            out['{} and {}'.format(a.first_name, b.first_name)] = facts.relationship(a, b)
    return out


@game.guarded
def _chose(household_id, deeds_by, reply, error, asked):
    _waiting.discard(household_id)
    for sim_id, _ in deeds_by.values():
        mind.answered(sim_id)
    household = household_by_id(household_id)
    if household is None or household_id not in settings.mind_households():
        return
    if error is None and not isinstance(reply, dict):
        error = 'The answer could not be read.'
    if error is None and reply.get('error'):
        error = str(reply['error'])[:300]
    if error:
        mind.problem('the {} household'.format(household.name), error)
        return
    plan = ' '.join(str(reply.get('plan') or '').split())[:400]
    if plan:
        game.MEMORY.set_plan(household_id, plan, name=household.name)
        logbook.event('act', 'the {} household plan: {}'.format(household.name, plan))
    for key, (sim_id, deeds) in deeds_by.items():
        sim = game.sim(int(sim_id))
        if sim is None or sim_id not in settings.mind_sims():
            continue
        choice, thought, line, goal, problem = mind_plan.clean_mind(reply.get(key), set(deeds))
        if problem:
            logbook.warn('act', 'mind of {}: {}'.format(sim.sim_info.first_name, problem))
            mind.again_soon(sim_id)
            continue
        mind.apply(sim, sim_id, deeds, choice, thought, line, goal, asked)
