"""Sims that Claude plays react by themselves when another Sim does something to them: a hug, a joke, an insult,
a kiss, or an interaction from another mod. Nobody has to type anything. Claude hears what was done, by whom,
and answers as the Sim would: with a feeling, a fitting social, a short line, and the relationship moving to match.

Only what a person or the game's own autonomy starts counts. What Sim Mind itself pushes never does, so two Sims
that Claude plays can't set each other off forever. Intimate interactions from other mods get a reaction in
feelings only, never anything explicit, and none at all when a child or teen is involved."""
from interactions.context import InteractionContext

from sim_mind import acting, game, logbook, mind_plan, settings

_seen = []                  # ids of interactions already handled, newest last
_quiet = {}                 # sim id -> real seconds before which that Sim does not react again
TALKED_WITHIN = 60 * 60     # real seconds: a Sim talked with this recently counts as played by Claude
_talked = {}                # sim id -> real seconds of their last talk
# Interactions that are only the frame of a talk, or too small to react to.
SKIP_WORDS = ('chat', 'socialize', 'social super', 'idle', 'listen', 'look at', 'react', 'wave', 'greet', 'pickup',
              'carry', 'route', 'stand', 'sit', 'watch')
ADULT_WORDS = ('woohoo', 'sex', 'grope', 'grop', 'strip', 'naked', 'nude', 'undress', 'fondle', 'masturb',
               'blowjob', 'handjob', 'oral', 'anal', 'intercourse', 'erotic', 'lap dance', 'boob', 'butt slap')
# Classes whose start event Sim Mind listens to. Their own versions call the base one, so an interaction can be
# seen twice; _seen stops that.
_CLASSES = (('interactions.base.interaction', 'Interaction'),
            ('interactions.social', 'SocialInteractionMixin'),
            ('interactions.social.social_mixer_interaction', 'SocialMixerInteraction'),
            ('interactions.social.social_super_interaction', 'SocialSuperInteraction'))


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


def quiet(*sim_ids):
    """A talk is going on between these Sims: what it pushes is not a new thing to react to."""
    now = game.real_seconds()
    for sim_id in sim_ids:
        if sim_id is not None:
            _talked[str(sim_id)] = now
            _quiet[str(sim_id)] = max(_quiet.get(str(sim_id), 0), now + 15)


def played_by_claude(sim_id):
    if str(sim_id) in settings.mind_sims():
        return True
    talked = _talked.get(str(sim_id))
    return talked is not None and game.real_seconds() - talked < TALKED_WITHIN


def is_adult_content(name, module=''):
    low = '{} {}'.format(name, module).lower()
    return 'wickedwhims' in low or any(word in low for word in ADULT_WORDS)


def _name(interaction):
    affordance = _try(lambda: interaction.affordance) or type(interaction)
    raw = _try(lambda: affordance.__name__, '')
    words = mind_plan.words(raw).split()
    while words and words[0] in ('ww', 'wickedwhims', 'wcc', 'mccc', 'basemental'):
        words = words[1:]           # mod prefixes mean nothing to the Sim
    return raw, _try(lambda: affordance.__module__, ''), ' '.join(words)


def worth_reacting(source, words):
    """Only what a person clicked or the game's autonomy chose, and not the small or framing interactions."""
    if source == game.USER_INTENT and source != InteractionContext.SOURCE_PIE_MENU:
        return False                # Sim Mind's own pushes
    if source not in (InteractionContext.SOURCE_PIE_MENU, InteractionContext.SOURCE_AUTONOMY):
        return False
    return bool(words) and not any(words == w or words.startswith(w + ' ') for w in SKIP_WORDS)


def on_start(interaction):
    """Called when any interaction starts. Cheap for every interaction that isn't aimed at a Sim Claude plays."""
    if not settings.react_on_their_own():
        return
    target = _try(lambda: interaction.target)
    actor = _try(lambda: interaction.sim)
    if target is None or actor is None or target is actor or not _try(lambda: target.is_sim, False):
        return
    target_id = _try(lambda: target.sim_info.sim_id)
    if target_id is None or not played_by_claude(target_id):
        return
    key = _try(lambda: interaction.id) or id(interaction)
    if key in _seen:
        return
    _seen.append(key)
    del _seen[:-200]
    raw, module, words = _name(interaction)
    source = _try(lambda: interaction.context.source)
    if not worth_reacting(source, words):
        return
    now = game.real_seconds()
    if now < _quiet.get(str(target_id), 0):
        logbook.event('feel', '{} did "{}" to {}: too soon after the last reaction'.format(
            actor.sim_info.first_name, words, target.sim_info.first_name))
        return
    adult = is_adult_content(raw, module)
    ages = (str(_try(lambda: actor.sim_info.age.name, '')), str(_try(lambda: target.sim_info.age.name, '')))
    if adult and any(age in acting.YOUNG for age in ages):
        logbook.warn('feel', 'left out a reaction to "{}": a child or teen is involved'.format(words))
        return
    _quiet[str(target_id)] = now + settings.react_every_seconds()
    logbook.event('feel', '{} did "{}" to {} ({}{}), asking for a reaction'.format(
        actor.sim_info.first_name, words, target.sim_info.first_name, raw, ', adult' if adult else ''))
    actor_id, them = actor.sim_info.sim_id, target_id
    from sim_mind import talk         # here, because talk uses this module too
    game.later(0.5, lambda: talk.say(them, actor_id, words, keep_talking=False, event={'adult': adult}))


def _wrap(original):
    def _trigger_interaction_start_event(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        try:
            on_start(self)
        except Exception:
            game.log_error('reaction')
        return result
    _trigger_interaction_start_event.sim_mind = True
    _trigger_interaction_start_event.__wrapped__ = original
    return _trigger_interaction_start_event


def install():
    """Listens to interactions starting. Safe to call more than once."""
    import importlib
    hooked = []
    for module_name, class_name in _CLASSES:
        cls = _try(lambda: getattr(importlib.import_module(module_name), class_name))
        original = _try(lambda: cls.__dict__.get('_trigger_interaction_start_event'))
        if original is None or getattr(original, 'sim_mind', False):
            continue
        cls._trigger_interaction_start_event = _wrap(original)
        hooked.append(class_name)
    logbook.event('feel', 'listening for what others do to Claude\'s Sims: {}'.format(', '.join(hooked) or 'none'))
    return hooked
