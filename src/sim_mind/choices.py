"""What a Sim could really do right now, and doing it. Used by the Sim's own mind and by talking with a Sim.

Each choice has a short id and plain words. Claude can only pick ids from this list, and whatever it picks goes
through the game's own tests, like a click from the pie menu, so it can never make a Sim do something the game
would not allow.
"""
import services

from sim_mind import acting, acting_live, facts, game, mind_plan

try:
    from interactions.base.picker_interaction import PickerSuperInteraction
except Exception:       # an older or newer game: picker interactions are then told apart by name only
    PickerSuperInteraction = None
try:
    from interactions.base.immediate_interaction import ImmediateSuperInteraction
except Exception:
    ImmediateSuperInteraction = None
try:
    from sims.outfits.outfit_enums import OutfitCategory
except Exception:
    OutfitCategory = None
try:
    from sims.self_interactions import ForceChangeToCurrentOutfit
except Exception:
    ForceChangeToCurrentOutfit = None

NEAR = 25.0                 # metres: objects and Sims further away are not offered
MAX_OBJECTS = 60
SCAN_SECONDS = 0.25         # how long one look at the objects may take, so the game never stutters
MAX_SELF = 20
TALK_SECONDS = 0.5          # a talk looks a little longer, once per message
TALK_CHOICES = 90


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


def distance(a, b):
    return _try(lambda: (a.position - b.position).magnitude(), 9999.0)


def offered_by_menu(affordance, allow_pickers=False):
    """allow_pickers: interactions that open a window are kept, for their submenu rows (see menu)."""
    if ImmediateSuperInteraction is not None and _try(lambda: issubclass(affordance, ImmediateSuperInteraction)):
        return False
    if not _try(lambda: affordance.allow_user_directed, True):
        return False
    if not mind_plan.usable(_try(lambda: affordance.__name__, '')):
        return False
    return allow_pickers or not _is_picker(affordance)


def _add(choices, deeds, prefix, what, deed):
    key = '{}{}'.format(prefix, len(deeds))
    choices.append({'id': key, 'what': what})
    deeds[key] = deed + (what,)
    return key


# ---- gathering -----------------------------------------------------------------------------------

class _Scan(object):
    """One look around, with a time limit so the game never stutters."""

    def __init__(self, budget, limit):
        self.started, self.budget, self.limit = game.real_seconds(), budget, limit

    def over(self, choices):
        return game.real_seconds() - self.started > self.budget or len(choices) >= self.limit


def _is_picker(affordance):
    if PickerSuperInteraction is not None and _try(lambda: issubclass(affordance, PickerSuperInteraction), False):
        return True
    return 'picker' in _try(lambda: affordance.__name__.lower(), '')


def _row_words(aop):
    """For a choice from a submenu (a drink, a recipe, a TV channel): the row's own words."""
    row = _try(lambda: aop.affordance.picker_row_data)
    tag = _try(lambda: row.tag) if row is not None else None
    if tag is None:
        return ''
    if isinstance(tag, type):
        return mind_plan.words(tag.__name__)
    return mind_plan.words(_try(lambda: tag.definition.name) or _try(lambda: type(tag).__name__, ''))


def menu(owner, context, scan, choices, on_choice, most=12):
    """Walks the pie menu of an object or a Sim, the way the game builds it for a click, submenus included.
    on_choice(affordance, aop, row_words) is called for each choice that passes the game's tests."""
    for affordance in _try(lambda: list(owner.super_affordances(context)), []):
        if scan.over(choices):
            return
        if not offered_by_menu(affordance, allow_pickers=True):
            continue
        picker = _is_picker(affordance)
        for aop in _try(lambda: list(affordance.potential_interactions(owner, context)), [])[:most]:
            row = _row_words(aop)
            if picker and not row:
                continue        # this one would open a window to choose from, which nobody would answer
            if not mind_plan.usable(row) and row:
                continue
            if _try(lambda: bool(aop.test(context)), False):
                on_choice(affordance, aop, row)
            if scan.over(choices):
                return


def _metres(far, speaker_far, speaker_name):
    if speaker_far is None:
        return '{} m away'.format(int(far))
    return '{} m from you, {} m from {}'.format(int(far), int(speaker_far), speaker_name)


def objects(sim, context, choices, deeds, limit=mind_plan.MAX_CHOICES - 30, speaker=None, budget=SCAN_SECONDS):
    """What the Sim can use around them (and around the Sim they talk to, so they can come and join them)."""
    scan = _Scan(budget, limit)
    near = []
    for thing in _try(lambda: list(services.object_manager().valid_objects()), []):
        if _try(lambda: thing.is_sim, True) or not _try(lambda: thing.is_on_active_lot(), True):
            continue
        far = distance(sim, thing)
        speaker_far = distance(speaker, thing) if speaker is not None else None
        closest = min(far, speaker_far) if speaker_far is not None else far
        if closest <= NEAR:
            near.append((closest, far, speaker_far, thing))
    near.sort(key=lambda item: item[0])
    seen = set()
    speaker_name = _try(lambda: speaker.sim_info.first_name, '') if speaker is not None else ''
    for _, far, speaker_far, thing in near[:MAX_OBJECTS]:
        thing_name = _try(lambda: type(thing).__name__, 'object')
        if not mind_plan.usable(thing_name):
            continue
        # The same thing to do is offered once near this Sim and once near the one they talk to.
        side = 'them' if speaker_far is not None and speaker_far < far else 'me'

        def add(affordance, aop, row, thing=thing, far=far, speaker_far=speaker_far, side=side):
            what = mind_plan.label(thing_name, affordance.__name__) + (': ' + row if row else '')
            if (what, side) in seen:
                return
            seen.add((what, side))
            _add(choices, deeds, 'o', '{} ({})'.format(what[:70], _metres(far, speaker_far, speaker_name)),
                 ('aop', aop, _try(lambda: thing.id)))
        menu(thing, context, scan, choices, add)
        if scan.over(choices):
            return


def close_tie(me_info, other_info):
    """Same household, or a partner: romance above half, or the game's own partner bit."""
    if _try(lambda: other_info.household_id == me_info.household_id, False):
        return True
    romance = _try(lambda: facts.relationship(me_info, other_info).get('romance'), None)
    return isinstance(romance, (int, float)) and romance >= 50


def people(sim, me_info, choices, deeds, skip=(), most=5, menus=False, context=None, budget=SCAN_SECONDS,
           family_with=(), care=False):
    """The Sims nearby, with how this Sim gets along with each, and what it may start with them: socials, and
    with menus=True also what the game offers on that Sim (join them, dance with them, and so on).
    skip: sim ids whose socials are left out, such as the Sim already being talked to.
    family_with: partners with whom family life (trying for a baby) may be chosen, from the household's mind.
    care: babies and toddlers of the home are included too, for what the game offers to look after them."""
    found, nearby = [], []
    for other in _try(lambda: list(services.sim_info_manager().instanced_sims_gen()), []):
        other_info = _try(lambda: other.sim_info)
        if other is sim or other_info is None:
            continue
        if not facts.can_talk(other_info) and not (care and _try(
                lambda: other_info.household_id == me_info.household_id, False)):
            continue
        far = distance(sim, other)
        tie = close_tie(me_info, other_info)
        if far <= NEAR or tie:
            nearby.append((0 if tie else 1, far, other))
    # Their partner and household come first, wherever they are on the lot, so "go kiss your husband" works
    # even in a busy place; then the nearest.
    nearby.sort(key=lambda item: (item[0], item[1]))
    nearby = [(far, other) for _, far, other in nearby]
    scan = _Scan(budget, len(choices) + 40)
    for far, other in nearby[:most]:
        info = other.sim_info
        together = facts.relationship(me_info, info)
        found.append({'name': '{} {}'.format(info.first_name, info.last_name).strip(), 'age': str(info.age.name),
                      'metres_away': int(far), 'mood': facts.describe(info).get('mood', ''), 'with_you': together})
        if info.sim_id not in skip and facts.can_talk(info):
            family = facts.is_family(me_info, info)
            for action in mind_plan.social_actions(str(me_info.age.name), str(info.age.name), family):
                _add(choices, deeds, 's', 'With {}: {}'.format(info.first_name, action.replace('_', ' ')),
                     ('social', action, info.sim_id))
        if menus and context is not None and not scan.over(choices):
            seen = set()
            romance_ok = bool(acting.ROMANTIC & set(acting.allowed_actions(
                str(me_info.age.name), str(info.age.name), facts.is_family(me_info, info))))

            def add(affordance, aop, row, info=info, seen=seen, romance_ok=romance_ok):
                what = 'With {}: {}'.format(info.first_name, mind_plan.words(affordance.__name__) or 'do something')
                what += (': ' + row) if row else ''
                if what not in seen and (romance_ok or not mind_plan.romantic(what)):
                    seen.add(what)
                    _add(choices, deeds, 'p', what[:80], ('aop', aop, info.sim_id))
            if info.sim_id in family_with and romance_ok:
                with mind_plan.allowing(mind_plan.FAMILY_LIFE):
                    menu(other, context, scan, choices, add, most=6)
            else:
                menu(other, context, scan, choices, add, most=6)
    return found


def alone(choices, deeds, wait=True):
    for action in sorted(acting.ALONE):
        _add(choices, deeds, 'a', 'Alone: ' + action, ('alone', action, None))
    if wait:
        choices.append({'id': 'wait', 'what': 'Carry on with what you are doing for now'})
        deeds['wait'] = ('wait', None, None, 'to carry on')


def _category_name(category):
    return str(_try(lambda: category.name, category) or '').upper()


def _outfit_aops(sim, context):
    """The game's own "Change outfit" choices on this Sim, by category name."""
    found = {}
    for affordance in _try(lambda: list(sim.super_affordances(context)), []):
        name = _try(lambda: affordance.__name__, '')
        if not mind_plan.about_clothes(name) or not offered_by_menu(affordance):
            continue
        category = _category_name(_try(lambda: affordance.outfit_change_category))
        if not mind_plan.outfit_words(category) or category in found:
            continue
        for aop in _try(lambda: list(affordance.potential_interactions(sim, context)), []):
            if _try(lambda: bool(aop.test(context)), False):
                found[category] = aop
                break
    return found


def outfits(sim, context, choices, deeds):
    """One choice for each kind of outfit the Sim has and is not wearing now."""
    info = sim.sim_info
    wearing = _category_name(_try(lambda: info.get_current_outfit()[0]))
    menu = _outfit_aops(sim, context)
    for category, words in mind_plan.OUTFITS:
        if category == wearing or OutfitCategory is None:
            continue
        kind = _try(lambda: getattr(OutfitCategory, category))
        if kind is None:
            continue
        if category not in menu and not _try(lambda: info.has_outfit_category(kind), False):
            continue
        _add(choices, deeds, 'c', 'Yourself: change into your ' + words, ('outfit', category, menu.get(category)))
    return wearing


def yourself(sim, context, choices, deeds, budget=SCAN_SECONDS):
    """What the Sim can do from their own menu: go home, practise a speech, call it a night, and so on."""
    seen = set()

    def add(affordance, aop, row):
        name = affordance.__name__
        if mind_plan.about_clothes(name) or len(seen) >= MAX_SELF:
            return              # clothes are offered once, by kind of outfit
        what = 'Yourself: ' + (mind_plan.words(name) or 'do something') + (': ' + row if row else '')
        if what not in seen:
            seen.add(what)
            _add(choices, deeds, 'y', what[:80], ('aop', aop, None))
    menu(sim, context, _Scan(budget, len(choices) + MAX_SELF), choices, add, most=6)


def for_talk(sim, speaker_id):
    """Everything a talking Sim could really do as they answer, read from the game's own menus the way a click
    would show them: change clothes, their own menu, what they can do with the Sims nearby (the one they talk to
    included), and the objects around them and around the Sim they talk to, submenus such as drinks included."""
    choices, deeds = [], {}
    if sim is None:
        return choices, deeds
    context = game.context(sim, last=True, intent=True)
    speaker = game.sim(speaker_id) if speaker_id is not None else None
    outfits(sim, context, choices, deeds)
    yourself(sim, context, choices, deeds, budget=TALK_SECONDS)
    people(sim, sim.sim_info, choices, deeds, skip=(speaker_id,), most=3, menus=True, context=context,
           budget=TALK_SECONDS)
    objects(sim, context, choices, deeds, limit=TALK_CHOICES, speaker=speaker, budget=TALK_SECONDS)
    return choices, deeds


# ---- doing ---------------------------------------------------------------------------------------

def _pushed(result):
    return getattr(result, 'interaction', None) if result else None


def _change_outfit(sim, category, aop, last):
    """(interaction or None, how). The game's own Change Outfit first; then a spin into the outfit; then a
    plain change with no animation, so the Sim does change whatever the game version."""
    if aop is not None:
        interaction = _pushed(_try(lambda: aop.test_and_execute(game.context(sim, last, intent=True))))
        if interaction is not None:
            return interaction, 'with the game\'s own Change Outfit'
    info = sim.sim_info
    kind = _try(lambda: getattr(OutfitCategory, category))
    if kind is None or not _try(lambda: info.can_switch_to_outfit((kind, 0)), False):
        return None, 'the Sim has no such outfit'
    if ForceChangeToCurrentOutfit is not None:
        def spin():
            info._set_current_outfit_without_distribution((kind, 0))
            info.set_outfit_dirty(kind)
            return sim.push_super_affordance(ForceChangeToCurrentOutfit, None, game.context(sim, last, intent=True))
        interaction = _pushed(_try(spin))
        if interaction is not None:
            return interaction, 'with a spin'
    if _try(lambda: info.set_current_outfit((kind, 0)) or True, False):
        return True, 'at once, without the spin'
    return None, 'the game would not change it'


def run(sim, deed, last=False):
    """Does one choice. Returns (interaction or True when it started, None when the game refused, how)."""
    kind, what, target = deed[0], deed[1], deed[2]
    if kind == 'object':
        thing = services.object_manager().get(target)
        if thing is None:
            return None, 'the object is gone'
        interaction = _pushed(_try(lambda: sim.push_super_affordance(what, thing, game.context(sim, last, intent=True))))
        return interaction, 'queued' if interaction is not None else 'refused by the game\'s tests'
    if kind == 'aop':
        interaction = _pushed(_try(lambda: what.test_and_execute(game.context(sim, last, intent=True))))
        return interaction, 'queued' if interaction is not None else 'refused by the game\'s tests'
    if kind == 'outfit':
        return _change_outfit(sim, what, target, last)
    if kind == 'stop':
        return True, 'stopped'
    if kind == 'social':
        acting_live.play(sim.sim_info.sim_id, target, what, intent=True)
        return True, 'played as a social'
    if kind == 'alone':
        acting_live.play(sim.sim_info.sim_id, None, what, intent=True)
        return True, 'played'
    return True, 'nothing to do'
