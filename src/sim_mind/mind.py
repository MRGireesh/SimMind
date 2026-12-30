"""Claude as a Sim's own mind. Switched on from the Sim's menu, it chooses what the Sim does next, by itself:
it looks at their needs, mood, traits, goal and the people around, and picks the best of what the game offers
right now. Nobody has to talk to the Sim first.

The player stays in charge: anything you click for the Sim comes first, and Claude only chooses again once the
Sim is done with what it chose last. Claude's choices go through the game's own tests, like any click.
"""
import services
from interactions.aop import AffordanceObjectPair
from interactions.context import InteractionContext

from sim_mind import acting, acting_live, facts, game, logbook, mind_plan, settings, ui

try:
    from interactions.base.picker_interaction import PickerSuperInteraction
except Exception:       # an older or newer game: picker interactions are then told apart by name only
    PickerSuperInteraction = None
try:
    from interactions.base.immediate_interaction import ImmediateSuperInteraction
except Exception:
    ImmediateSuperInteraction = None

LOOK_EVERY = 1.0            # Sim minutes between two looks at who needs a choice
NEAR = 25.0                 # metres: objects and Sims further away are not offered
MAX_OBJECTS = 60
SCAN_SECONDS = 0.25         # how long one look at the objects may take, so the game never stutters
AFTER_SOCIAL = 25           # real seconds a social is given before the next choice
STUCK = 15 * 60             # real seconds after which a chosen interaction is no longer waited for
MOTIVE_IDS = {'bladder': 16652, 'energy': 16654, 'fun': 16655, 'hunger': 16656, 'hygiene': 16657, 'social': 16658}

_waiting = set()            # Sims whose choice is on its way
_last = {}                  # sim id -> real seconds of the last choice
_chosen = {}                # sim id -> the interaction Claude chose, while it runs
_rest = {}                  # sim id -> real seconds before which no new choice is made
_heard = {}                 # sim id -> what other Sims did to them lately
_loop = [0]                 # counts loops, so an old loop stops when a new one starts
_problem = [0.0]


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
        for sim_id in settings.mind_sims():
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


def _distance(a, b):
    return _try(lambda: (a.position - b.position).magnitude(), 9999.0)


def _offered_by_menu(affordance):
    if ImmediateSuperInteraction is not None and _try(lambda: issubclass(affordance, ImmediateSuperInteraction)):
        return False
    if PickerSuperInteraction is not None and _try(lambda: issubclass(affordance, PickerSuperInteraction)):
        return False            # these open a window to pick from, which nobody would answer
    if not _try(lambda: affordance.allow_user_directed, True):
        return False
    return mind_plan.usable(affordance.__name__) and 'picker' not in affordance.__name__.lower()


def _objects(sim, context, choices, deeds):
    started = game.real_seconds()
    near = []
    for thing in _try(lambda: list(services.object_manager().valid_objects()), []):
        if _try(lambda: thing.is_sim, True) or not _try(lambda: thing.is_on_active_lot(), True):
            continue
        distance = _distance(sim, thing)
        if distance <= NEAR:
            near.append((distance, thing))
    near.sort(key=lambda pair: pair[0])
    seen = set()
    for distance, thing in near[:MAX_OBJECTS]:
        thing_name = _try(lambda: type(thing).__name__, 'object')
        if not mind_plan.usable(thing_name):
            continue
        for affordance in _try(lambda: list(thing.super_affordances(context)), []):
            if game.real_seconds() - started > SCAN_SECONDS or len(choices) >= mind_plan.MAX_CHOICES - 30:
                return
            if not _offered_by_menu(affordance):
                continue
            what = mind_plan.label(thing_name, affordance.__name__)
            if what in seen:
                continue
            if not _try(lambda: bool(AffordanceObjectPair(affordance, thing, affordance, None).test(context)), False):
                continue
            seen.add(what)
            key = 'o{}'.format(len(deeds))
            choices.append({'id': key, 'what': '{} ({} m away)'.format(what, int(distance))})
            deeds[key] = ('object', affordance, _try(lambda: thing.id), what)


def _people(sim, me_info, choices, deeds):
    people = []
    nearby = []
    for other in _try(lambda: list(services.sim_info_manager().instanced_sims_gen()), []):
        if other is sim or not facts.can_talk(_try(lambda: other.sim_info)):
            continue
        distance = _distance(sim, other)
        if distance <= NEAR:
            nearby.append((distance, other))
    nearby.sort(key=lambda pair: pair[0])
    for distance, other in nearby[:5]:
        info = other.sim_info
        together = facts.relationship(me_info, info)
        person = {'name': '{} {}'.format(info.first_name, info.last_name).strip(), 'age': str(info.age.name),
                  'metres_away': int(distance), 'mood': facts.describe(info).get('mood', ''), 'with_you': together}
        people.append(person)
        family = facts.is_family(me_info, info)
        for action in mind_plan.social_actions(str(me_info.age.name), str(info.age.name), family):
            key = 's{}'.format(len(deeds))
            what = 'With {}: {}'.format(info.first_name, action.replace('_', ' '))
            choices.append({'id': key, 'what': what})
            deeds[key] = ('social', action, info.sim_id, what)
    return people


def _alone(choices, deeds):
    for action in sorted(acting.ALONE):
        key = 'a{}'.format(len(deeds))
        choices.append({'id': key, 'what': 'Alone: ' + action})
        deeds[key] = ('alone', action, None, action)
    choices.append({'id': 'wait', 'what': 'Carry on with what you are doing for now'})
    deeds['wait'] = ('wait', None, None, 'to carry on')


# ---- choosing ----------------------------------------------------------------------------------

def _think(sim_id):
    sim = game.sim(int(sim_id))
    if sim is None or sim_id in _waiting:
        return
    if game.real_seconds() - _last.get(sim_id, -1e9) < settings.mind_every_seconds():
        return
    if _busy(sim_id, sim):
        return
    me_info = sim.sim_info
    context = game.context(sim)
    choices, deeds = [], {}
    people = _people(sim, me_info, choices, deeds)
    _objects(sim, context, choices, deeds)
    _alone(choices, deeds)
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
    me_info = sim.sim_info
    if error is None:
        choice, thought, line, goal, error = mind_plan.clean_mind(reply, set(deeds))
    if error:
        logbook.warn('act', 'mind of {}: {}'.format(me_info.first_name, error))
        if game.real_seconds() - _problem[0] > 300:     # tell the player, but not over and over
            _problem[0] = game.real_seconds()
            ui.card('Sim Mind', error)
        return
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
    if kind == 'object':
        thing = services.object_manager().get(target)
        if thing is None:
            return False
        result = _try(lambda: sim.push_super_affordance(what, thing, game.context(sim)))
        interaction = getattr(result, 'interaction', None) if result else None
        if interaction is None:
            return False
        _chosen[sim_id] = (interaction, now)
        return True
    if kind == 'social':
        acting_live.play(sim.sim_info.sim_id, target, what)
        _rest[sim_id] = now + AFTER_SOCIAL
        return True
    acting_live.play(sim.sim_info.sim_id, None, what)
    _rest[sim_id] = now + AFTER_SOCIAL
    return True
