"""Claude as a Sim's own mind. Switched on from the Sim's menu, it chooses what the Sim does next, by itself:
it looks at their needs, mood, traits, goal and the people around, and picks the best of what the game offers
right now. Nobody has to talk to the Sim first.

The player stays in charge: anything you click for the Sim comes first, and Claude only chooses again once the
Sim is done with what it chose last. Claude's choices go through the game's own tests, like any click.
"""
import services
from interactions.context import InteractionContext

from sim_mind import choices as offer
from sim_mind import doing as plans
from sim_mind import facts, game, logbook, mind_plan, settings, ui

LOOK_EVERY = 1.0            # Sim minutes between two looks at who needs a choice
AFTER_SOCIAL = 25           # real seconds a social is given before the next choice
STUCK = 15 * 60             # real seconds after which a chosen interaction is no longer waited for
MOTIVE_IDS = {'bladder': 16652, 'energy': 16654, 'fun': 16655, 'hunger': 16656, 'hygiene': 16657, 'social': 16658}

_waiting = set()            # Sims whose choice is on its way
_last = {}                  # sim id -> real seconds of the last choice
_chosen = {}                # sim id -> the interaction Claude chose, while it runs
_rest = {}                  # sim id -> real seconds before which no new choice is made
_heard = {}                 # sim id -> what other Sims did to them lately
_loop = [0]                 # counts loops, so an old loop stops when a new one starts
_problem = [-1e9]              # when the player was last told of a problem (the first one is always told)


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


# ---- switching ---------------------------------------------------------------------------------

@game.guarded
def switch(sim_info, on):
    settings.set_mind(sim_info.sim_id, on)
    if on:
        _last.pop(str(sim_info.sim_id), None)
        _rest.pop(str(sim_info.sim_id), None)
        ui.card('Sim Mind', '{} now thinks for themselves with Claude. They choose what to do whenever they are '
                'free. Anything you click for them still comes first.'.format(sim_info.first_name),
                portrait=sim_info)
        start()
    else:
        ui.card('Sim Mind', '{} is back to the game\'s own choices.'.format(sim_info.first_name), portrait=sim_info)
    logbook.event('act', 'mind {} for {}'.format('on' if on else 'off', sim_info.first_name))


def start():
    """Starts the look loop. Called when a lot loads and when a mind is switched on."""
    _loop[0] += 1
    mine = _loop[0]
    _waiting.clear()
    _chosen.clear()
    game.later(LOOK_EVERY, lambda: _look(mine))


def _look(mine):
    if mine != _loop[0]:
        return
    try:
        from sim_mind import household
        together = household.think_together()        # Sims whose household thinks as one
        for sim_id in settings.mind_sims():
            if sim_id not in together:
                _think(sim_id)
    except Exception:
        game.log_error('mind look')
    if settings.mind_sims():
        game.later(LOOK_EVERY, lambda: _look(mine))


def heard(target_id, text):
    """Something another Sim did or said to this Sim, so their mind can react to it."""
    _heard.setdefault(str(target_id), [])
    _heard[str(target_id)] = (_heard[str(target_id)] + [text])[-8:]


# ---- is the Sim free? --------------------------------------------------------------------------

def _clicked_by_player(interaction):
    if _try(lambda: interaction.is_finishing, False):
        return False
    clicked = _try(lambda: interaction.is_user_directed)
    if clicked is None:
        clicked = _try(lambda: interaction.context.source == InteractionContext.SOURCE_PIE_MENU, False)
    return bool(clicked)


def _busy(sim_id, sim):
    now = game.real_seconds()
    if now < _rest.get(sim_id, 0):
        return True
    for interaction in list(_try(lambda: list(sim.queue), [])) + list(_try(lambda: list(sim.si_state), [])):
        if _clicked_by_player(interaction):
            return True             # the player's own clicks always come first
    if plans.busy(sim_id):
        return True                 # still doing what they chose, or what they said in a talk
    chosen = _chosen.get(sim_id)
    if chosen is not None:
        interaction, since = chosen
        done = _try(lambda: interaction.is_finishing, True) or _try(lambda: interaction.has_been_canceled, False)
        if not done and now - since < STUCK:
            return True
        _chosen.pop(sim_id, None)
    return False


# ---- what the Sim could do ---------------------------------------------------------------------

def _needs(sim_info):
    out = {}
    tracker = _try(lambda: sim_info.commodity_tracker)
    for stat in _try(lambda: list(tracker), []) if tracker is not None else []:
        name = type(stat).__name__.lower()
        for motive in mind_plan.MOTIVES:
            if name == 'motive_' + motive:
                out[motive] = mind_plan.need_percent(_try(stat.get_value), _try(lambda: stat.min_value, -100),
                                                     _try(lambda: stat.max_value, 100))
    if not out:
        import sims4.resources
        manager = services.get_instance_manager(sims4.resources.Types.STATISTIC)
        for motive, tuning_id in MOTIVE_IDS.items():
            kind = _try(lambda: manager.get(tuning_id))
            stat = _try(lambda: sim_info.get_statistic(kind, add=False)) if kind is not None else None
            if stat is not None:
                out[motive] = mind_plan.need_percent(_try(stat.get_value), _try(lambda: stat.min_value, -100),
                                                     _try(lambda: stat.max_value, 100))
    return {k: v for k, v in out.items() if v is not None}


def _doing(sim):
    names = []
    for interaction in _try(lambda: list(sim.si_state), []):
        name = mind_plan.words(_try(lambda: interaction.affordance.__name__, ''))
        if name and name not in names and 'stand' not in name and 'posture' not in name:
            names.append(name)
    return names


# ---- choosing ----------------------------------------------------------------------------------

def free(sim_id, every):
    """The Sim if it is on the lot, not waiting for Claude, past its time, and not busy; otherwise None."""
    sim = game.sim(int(sim_id))
    if sim is None or sim_id in _waiting:
        return None
    if game.real_seconds() - _last.get(sim_id, -1e9) < every:
        return None
    if _busy(sim_id, sim) or at_work_time(sim.sim_info):
        return None
    return sim


def at_work_time(sim_info):
    """True during their shift when they are not at work yet: the game sends them, so the mind leaves it be."""
    tracker = _try(lambda: sim_info.career_tracker)
    if tracker is None or _try(lambda: tracker.currently_at_work, False):
        return False
    return bool(_try(lambda: tracker.currently_during_work_hours, False))


def _think(sim_id):
    sim = free(sim_id, settings.mind_every_seconds())
    if sim is None:
        return
    me_info = sim.sim_info
    context = game.context(sim, intent=True)
    choices, deeds = [], {}
    people = offer.people(sim, me_info, choices, deeds)
    offer.outfits(sim, context, choices, deeds)
    offer.yourself(sim, context, choices, deeds)
    offer.objects(sim, context, choices, deeds)
    offer.alone(choices, deeds)
    me = facts.describe(me_info)
    me['now'] = facts.place_and_time()
    payload = mind_plan.mind_request(me, _needs(me_info), _doing(sim), people, choices, game.MEMORY.goal(sim_id),
                                     game.MEMORY.choices(sim_id), game.MEMORY.persona(sim_id),
                                     _heard.pop(sim_id, []))
    _waiting.add(sim_id)
    _last[sim_id] = game.real_seconds()
    asked = game.real_seconds()
    logbook.event('act', '{} is choosing from {} things'.format(me_info.first_name, len(choices)))
    game.LINK.send('/mind', payload, lambda reply, error: _chose(sim_id, deeds, reply, error, asked))


@game.guarded
def _chose(sim_id, deeds, reply, error, asked):
    _waiting.discard(sim_id)
    sim = game.sim(int(sim_id))
    if sim is None or sim_id not in settings.mind_sims():
        return
    if error is None:
        choice, thought, line, goal, error = mind_plan.clean_mind(reply, set(deeds))
    if error:
        problem(sim.sim_info.first_name, error)
        return
    apply(sim, sim_id, deeds, choice, thought, line, goal, asked)


def problem(who, error):
    logbook.warn('act', 'mind of {}: {}'.format(who, error))
    if game.real_seconds() - _problem[0] > 300:     # tell the player, but not over and over
        _problem[0] = game.real_seconds()
        ui.card('Sim Mind', error)


def apply(sim, sim_id, deeds, choice, thought, line, goal, asked):
    """Does what the mind chose, shows it and remembers it. Used for one Sim and for a household."""
    me_info = sim.sim_info
    kind, what, target, summary = deeds[choice]
    took = game.real_seconds() - asked
    done = _do(sim, sim_id, kind, what, target)
    logbook.event('act', '{} chose {} ({}) in {:.1f}s{}'.format(me_info.first_name, summary,
                                                                'started' if done else 'refused by the game', took,
                                                                ': ' + thought if thought else ''))
    game.MEMORY.add_choice(sim_id, ('chose ' if done else 'tried, but could not: ') + summary +
                           (' (thinking: {})'.format(thought) if thought else '') +
                           (' and said: "{}"'.format(line) if line else ''), goal, name=me_info.first_name)
    if not done:
        _last[sim_id] = game.real_seconds() - settings.mind_every_seconds() + 10    # choose again soon
    if line and kind == 'social':
        ui.card(me_info.first_name, line, portrait=me_info, speech=True)
    elif thought and settings.show_thoughts() and kind != 'wait':
        ui.card(me_info.first_name + ' thinks', thought, portrait=me_info)
    if kind == 'social':
        heard(target, '{} chose "{}" with you{}'.format(me_info.first_name, what.replace('_', ' '),
                                                      ', saying "{}"'.format(line) if line else ''))
        if line:
            game.MEMORY.add(target, me_info.first_name, line)


def _do(sim, sim_id, kind, what, target):
    now = game.real_seconds()
    if kind == 'wait':
        _rest[sim_id] = now + settings.mind_every_seconds()
        return True
    started, how = offer.run(sim, (kind, what, target))
    words = what if isinstance(what, str) else _try(lambda: what.affordance.__name__, '') or kind
    logbook.event('act', '{} does "{}": {} ({})'.format(sim.sim_info.first_name, words,
                                                        'accepted by the game' if started is not None else 'refused',
                                                        how))
    if started is None:
        return False
    plans.follow(sim, started, words)
    if started is True:
        _rest[sim_id] = now + AFTER_SOCIAL
    else:
        _chosen[sim_id] = (started, now)
    return True


def asking(sim_id, now):
    _waiting.add(sim_id)
    _last[sim_id] = now


def answered(sim_id):
    _waiting.discard(sim_id)


def again_soon(sim_id, seconds=10):
    _last[sim_id] = game.real_seconds() - settings.mind_every_seconds() + seconds


def heard_lately(sim_id):
    return _heard.pop(sim_id, [])


def needs(sim_info):
    return _needs(sim_info)


def doing(sim):
    return _doing(sim)


def busy_with(sim_id, interaction):
    """Talking made the Sim start this interaction: their mind waits until it is done."""
    if interaction is True:
        _rest[str(sim_id)] = game.real_seconds() + AFTER_SOCIAL
    elif interaction is not None:
        _chosen[str(sim_id)] = (interaction, game.real_seconds())
