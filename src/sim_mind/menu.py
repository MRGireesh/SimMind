"""The Sim Mind entries in the menu when you click a Sim."""
import services
import sims4.resources
from event_testing.results import TestResult
from interactions.base.immediate_interaction import ImmediateSuperInteraction
from sims4.localization import LocalizationHelperTuning
from sims4.utils import flexmethod

from sim_mind import acting, facts, game, settings

PREFIX = 'Sim Mind: '


class _Entry(ImmediateSuperInteraction):
    KEY = None

    @flexmethod
    def _get_name(cls, inst, *_, **__):
        return LocalizationHelperTuning.get_raw_text(PREFIX + acting.MENU[cls.KEY])

    @flexmethod
    def get_name(cls, inst, *_, **__):
        return LocalizationHelperTuning.get_raw_text(PREFIX + acting.MENU[cls.KEY])

    @classmethod
    def _test(cls, target, context, **kwargs):
        if target is None or not getattr(target, 'is_sim', False):
            return TestResult(False, 'Only on Sims.')
        if acting.MENU_ON[cls.KEY] == 'own' and not target.sim_info.is_selectable:
            return TestResult(False, 'Only on your own Sims.')
        if acting.MENU_ON[cls.KEY] != 'own' and not facts.can_talk(target.sim_info):
            return TestResult(False, 'Only Sims who can talk.')
        if acting.MENU_ON[cls.KEY] in ('household_is_on', 'household_is_off'):
            from sim_mind import household
            if household.is_on(target.sim_info) != (acting.MENU_ON[cls.KEY] == 'household_is_on'):
                return TestResult(False, 'Already switched.')
            if acting.MENU_ON[cls.KEY] == 'household_is_off' and not household.grown(
                    household.household_of(target.sim_info)):
                return TestResult(False, 'No grown-ups in this household.')
        if acting.MENU_ON[cls.KEY] == 'any_mind' and not settings.mind_sims():
            return TestResult(False, 'No Sim Minds.')
        if acting.MENU_ON[cls.KEY] in ('mind_is_on', 'mind_is_off'):
            on = str(target.sim_info.sim_id) in settings.mind_sims()
            if on != (acting.MENU_ON[cls.KEY] == 'mind_is_on'):
                return TestResult(False, 'Already switched.')
        return TestResult.TRUE

    def _run_interaction_gen(self, timeline):
        _run(self.KEY, self.target.sim_info, self.sim.sim_info if self.sim is not None else None)
        return True
        yield  # the game expects a generator


@game.guarded
def _run(key, target, actor):
    from sim_mind import furnish, help_window, mind, newsim, talk
    if key in ('mind_on', 'mind_off'):
        mind.switch(target, key == 'mind_on')
    elif key == 'talk':
        talk.start(target, actor)
    elif key == 'persona':
        talk.set_persona(target)
    elif key == 'furnish':
        furnish.start(target)
    elif key == 'new_sim':
        newsim.start(target)
    elif key == 'settings':
        help_window.show()
    elif key in ('household_on', 'household_off'):
        from sim_mind import household
        (household.give if key == 'household_on' else household.take)(target)
    elif key == 'track':
        from sim_mind import track
        track.show()
    elif key == 'stop_all':
        from sim_mind import household
        household.stop_all()


class TalkWithClaude(_Entry):
    KEY = 'talk'


class MindOn(_Entry):
    KEY = 'mind_on'


class MindOff(_Entry):
    KEY = 'mind_off'


class GivePersonality(_Entry):
    KEY = 'persona'


class FurnishHere(_Entry):
    KEY = 'furnish'


class MakeNewSim(_Entry):
    KEY = 'new_sim'


class SimMindStatus(_Entry):
    KEY = 'settings'


class HouseholdMindOn(_Entry):
    KEY = 'household_on'


class HouseholdMindOff(_Entry):
    KEY = 'household_off'


class TrackMinds(_Entry):
    KEY = 'track'


class StopAllMinds(_Entry):
    KEY = 'stop_all'


@game.guarded
def add_to_sims(manager):
    """Adds the entries to the Sim object, next to whatever other mods added."""
    entries = [game.affordance(acting.entry_id(key)) for key in acting.MENU]
    if None in entries:
        game.warn('game', 'the menu entries are missing: is SimMind.package installed next to SimMind.ts4script?')
        return
    key = sims4.resources.get_resource_key(acting.SIM_OBJECT, sims4.resources.Types.OBJECT)
    sim_class = manager.types.get(key)
    if sim_class is None:
        game.warn('game', 'the Sim object was not found')
        return
    current = tuple(sim_class._super_affordances)
    new = tuple(e for e in entries if e not in current)
    if new:
        sim_class._super_affordances = current + new
        game.log('version {} loaded, {} menu entries added'.format(game.VERSION, len(new)), 'session')


services.get_instance_manager(sims4.resources.Types.OBJECT).add_on_load_complete(add_to_sims)
