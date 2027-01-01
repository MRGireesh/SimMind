"""Plays the action Claude chose, with the game's own socials. The game's rules still apply: a social the game
refuses (a kiss the relationship is not ready for) becomes a plain chat, never a forced animation."""
from interactions.aop import AffordanceObjectPair

from sim_mind import acting, game, logbook

CHAT = 13998                # the base game "chat" that starts a conversation
GATHER_TRIES = 12           # half Sim minutes to wait for the two Sims to stand together


def _first(ids):
    for tuning_id in ids:
        affordance = game.affordance(tuning_id)
        if affordance is not None:
            return affordance
    return None


def _push(actor, affordance, target, intent=False):
    if affordance is None:
        return None
    result = actor.push_super_affordance(affordance, target, game.context(actor, intent=intent))
    return result.interaction if result else None


def chat_between(actor, target):
    group = actor.get_main_group()
    if group is None or target not in group:
        return None
    for interaction in group.get_sis_registered_for_sim(actor) or ():
        if not interaction.is_finishing:
            return interaction
    return None


def _mix(actor, target, mixer, chat):
    pair = AffordanceObjectPair(mixer, target, chat.affordance, chat)
    context = game.context(actor)
    allowed = pair.test(context)
    if not allowed:
        return None, getattr(allowed, 'reason', 'refused')
    result = pair.interaction_factory(context)
    if not result:
        return None, 'could not be made'
    if not AffordanceObjectPair.execute_interaction(result.interaction):
        return None, 'did not start'
    return result.interaction, None


@game.guarded
def play(actor_id, target_id, action, intent=False):
    """actor plays action towards target (or alone). Logs what happened.
    intent=True when the Sim chose to do it (go over and kiss someone), so it starts like a click and ends the chat
    or sit in the way; False for the gesture that goes with their words."""
    actor = game.sim(actor_id)
    if actor is None or action is None:
        return
    ids = acting.ids_for(action)
    if acting.is_alone(action):
        played = _push(actor, _first(ids), actor, intent)
        logbook.act('played' if played else 'refused', '{} {}'.format(action, 'played' if played else 'refused'))
        return
    target = game.sim(target_id)
    if target is None or target is actor:
        return
    mixer = _first(ids)
    if mixer is None:
        logbook.act('refused', '{}: not in this game'.format(action))
        return
    if mixer.is_super:
        played = _push(actor, mixer, target, intent)
        logbook.act('played' if played else 'refused', action)
        return
    _gather(actor_id, target_id, action, mixer, 0, intent)


def _gather(actor_id, target_id, action, mixer, tries, intent=False):
    actor, target = game.sim(actor_id), game.sim(target_id)
    if actor is None or target is None:
        return
    chat = chat_between(actor, target)
    if chat is None:
        if tries == 0:
            _push(actor, game.affordance(CHAT), target, intent)
        if tries < GATHER_TRIES:
            game.later(0.5, lambda: _gather(actor_id, target_id, action, mixer, tries + 1, intent))
        else:
            logbook.act('refused', '{}: the two Sims never got into one conversation'.format(action))
        return
    interaction, why = _mix(actor, target, mixer, chat)
    if interaction is not None:
        logbook.act('played', action)
        return
    if action != 'talk':
        talk = _first(acting.SOCIALS['talk'])
        if talk is not None and _mix(actor, target, talk, chat)[0] is not None:
            logbook.act('fallback', '{} refused by the game ({}), they chat instead'.format(action, why))
            return
    logbook.act('refused', '{}: {}'.format(action, why))
