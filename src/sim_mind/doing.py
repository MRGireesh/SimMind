"""Runs what a Sim chose to do, one thing after another, the way a player clicks them, and logs what became of each:
accepted or refused, running or still waiting, finished, or stopped by the game and why.

One thing at a time on purpose: pushed all at once, a later choice can end an earlier one, and a social can jump the
queue in front of everything else."""
from sim_mind import choices as offer
from sim_mind import game, logbook

CHECK_AFTER = 5.0           # Sim minutes after a push: is it running, or still waiting in the queue?
GIVE_UP_AFTER = 120.0       # Sim minutes: something that never ends is not allowed to hold up the rest
SOCIAL_TAKES = 3.0          # Sim minutes a social is given before the next choice starts
INSTANT_TAKES = 0.5         # Sim minutes after something that happens at once, like a quick outfit change

_plans = {}                 # sim id -> _Plan


def _try(function, default=None):
    try:
        return function()
    except Exception:
        return default


def _id(sim_id):
    return _try(lambda: int(sim_id), sim_id)


def _name(sim_id):
    info = game.info(_id(sim_id))
    return info.first_name if info is not None else 'The Sim'


class _Plan(object):
    def __init__(self, sim_id):
        self.sim_id = sim_id
        self.todo = []                  # [(deed, on_result)]
        self.current = None             # the interaction running now, or True for a social or an instant change
        self.words = ''
        self.turn = 0                   # counts pushes, so a late alarm for an earlier push does nothing
        self.stopping = None            # what Sim Mind itself is canceling now: logged by stop(), not twice

    def busy(self):
        if self.todo:
            return True
        if self.current is None:
            return False
        if self.current is True:
            return True
        return not _try(lambda: self.current.is_finishing, True)


def plan(sim_id):
    return _plans.get(str(sim_id))


def busy(sim_id):
    """True while a Sim is doing, or still has to do, something they chose."""
    found = plan(sim_id)
    return bool(found and found.busy())


def describe(sim_id):
    """What the Sim is doing for Sim Mind now and what is next, in words for Claude. '' when nothing."""
    found = plan(sim_id)
    if not found or not found.busy():
        return ''
    text = found.words or 'something'
    if found.todo:
        text += '; then ' + '; '.join(deed[-1] for deed, _ in found.todo)
    return text


def add(sim, picked, deeds, on_result=None, replace=True):
    """Queues the picked choices. replace=True: what was still waiting from earlier is dropped for these, the way
    a new decision replaces an old plan; what is running now goes on unless the choices include 'stop'.
    on_result(words, started, how) is called once for each choice, when the game took or refused it."""
    sim_id = str(sim.sim_info.sim_id)
    found = _plans.setdefault(sim_id, _Plan(sim_id))
    wanted = [deeds[key] for key in picked if key in deeds]
    if not wanted:
        return
    if wanted[0][0] == 'stop':
        stop(sim_id, 'they decided to stop')
        wanted = wanted[1:]
    if replace and found.todo:
        logbook.event('act', '{} drops what was next: {}'.format(_name(sim_id), '; '.join(d[-1] for d, _ in found.todo)))
        found.todo = []
    found.todo.extend((deed, on_result) for deed in wanted if deed[0] != 'stop')
    idle = found.current is None or (found.current is not True and _try(lambda: found.current.is_finishing, True))
    if idle:
        _next(sim_id)


def stop(sim_id, why):
    """Ends what the Sim is doing for Sim Mind and drops what was next."""
    found = plan(sim_id)
    if found is None:
        return
    found.todo = []
    current, found.current = found.current, None
    found.turn += 1
    if current is not None and current is not True and not _try(lambda: current.is_finishing, True):
        from interactions.interaction_finisher import FinishingType
        found.stopping = current
        kind = getattr(FinishingType, 'USER_CANCEL', None) or getattr(FinishingType, 'NATURAL')
        _try(lambda: current.cancel(kind, cancel_reason_msg='Sim Mind: ' + why))
        logbook.event('act', '{} stops "{}" ({})'.format(_name(sim_id), found.words, why))


def stop_all(why='Sim Mind was turned off'):
    for sim_id in list(_plans):
        stop(sim_id, why)
    _plans.clear()


@game.guarded
def _next(sim_id):
    found = plan(sim_id)
    sim = game.sim(_id(sim_id))
    if found is None:
        return
    found.current, found.turn = None, found.turn + 1
    if not found.todo:
        return
    if sim is None:
        logbook.event('act', '{} left the lot; dropped: {}'.format(
            _name(sim_id), '; '.join(d[-1] for d, _ in found.todo)))
        found.todo = []
        return
    deed, on_result = found.todo.pop(0)
    words = deed[-1]
    started, how = offer.run(sim, deed, last=True)
    ok = started is not None
    logbook.event('act', '{} does "{}": {} ({})'.format(sim.sim_info.first_name, words,
                                                        'accepted by the game' if ok else 'refused', how))
    logbook.check('action accepted', ok, words)
    if on_result is not None:
        _try(lambda: on_result(words, started, how))
    if not ok:
        game.later(0.2, lambda: _next(sim_id))
        return
    found.current, found.words = started, words
    turn = found.turn
    if started is True:
        wait = SOCIAL_TAKES if deed[0] in ('social', 'alone') else INSTANT_TAKES
        game.later(wait, lambda: _after_instant(sim_id, turn))
        return
    _watch(sim_id, started, words, turn)


def _after_instant(sim_id, turn):
    found = plan(sim_id)
    if found is not None and found.turn == turn:
        _next(sim_id)


def _watch(sim_id, interaction, words, turn):
    state = {'ended': False}

    def finished(_interaction=None):
        if state['ended']:
            return
        state['ended'] = True
        found = plan(sim_id)
        if found is not None and found.stopping is interaction:
            found.stopping = None
            return
        logbook.event('act', '{} "{}": {}'.format(_name(sim_id), words, ending(interaction)))
        if found is not None and found.turn == turn:
            game.later(0.2, lambda: _next(sim_id))

    if _try(lambda: interaction.register_on_finishing_callback(finished) or True, False) is False:
        game.later(SOCIAL_TAKES, lambda: finished())
        return

    def check():
        if state['ended'] or _try(lambda: plan(sim_id).turn, None) != turn:
            return
        if _try(lambda: interaction.running, False):
            logbook.event('act', '{} "{}": running'.format(_name(sim_id), words))
        else:
            logbook.event('act', '{} "{}": still waiting in the queue behind {}'.format(
                _name(sim_id), words, waiting_behind(sim_id) or 'nothing it can see'))

    def give_up():
        if state['ended'] or _try(lambda: plan(sim_id).turn, None) != turn:
            return
        logbook.warn('act', '{} "{}" has not ended after {} Sim minutes, so the next choice starts'.format(
            _name(sim_id), words, int(GIVE_UP_AFTER)))
        state['ended'] = True
        _next(sim_id)

    game.later(CHECK_AFTER, check)
    game.later(GIVE_UP_AFTER, give_up)


def ending(interaction):
    """How an interaction ended, in words for the log."""
    if _try(lambda: interaction.is_finishing_naturally, False):
        return 'done'
    if _try(lambda: interaction.has_been_user_canceled, False):
        return 'canceled by you (the X on the queue)'
    kind = _try(lambda: interaction.finishing_type.name, None) or str(_try(lambda: interaction.finishing_type, '?'))
    reason = _try(lambda: interaction.finisher_repr(), '') or ''
    if _try(lambda: interaction.transition_failed, False):
        return 'could not get there (route or posture failed; {})'.format(reason[:160] or kind)
    return 'stopped by the game: {} {}'.format(kind, reason[:160]).strip()


def waiting_behind(sim_id):
    """What the Sim is doing instead, from the game's own lists, for the log."""
    sim = game.sim(_id(sim_id))
    if sim is None:
        return ''
    names = []
    for si in _try(lambda: list(sim.si_state), []) or []:
        names.append(_try(lambda: si.affordance.__name__, '') or '')
    return ', '.join(n for n in names if n)[:160]


def follow(sim, started, words):
    """For one choice that the mind already pushed: log what becomes of it, and count the Sim as busy until then."""
    if started is None or started is True:
        return
    sim_id = str(sim.sim_info.sim_id)
    found = _plans.setdefault(sim_id, _Plan(sim_id))
    found.todo = []
    found.turn += 1
    found.current, found.words = started, words
    _watch(sim_id, started, words, found.turn)
