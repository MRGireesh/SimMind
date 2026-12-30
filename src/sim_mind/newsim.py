"""Making a new Sim from a description ("a grumpy retired chef who lives next door"). Claude picks a name, age,
gender, up to three traits from the ones in your game, and a personality. The Sim gets a household of their
own (a new, unplayed one), arrives next to your Sim, and Claude plays them when you talk."""
import services
import sims4.resources
from sims.sim_info_types import Age, Gender, Species
from sims.sim_spawner import SimCreator, SimSpawner

from sim_mind import facts, game, logbook, protocol, talk, ui

_TRAITS = {}


def trait_names():
    """Personality traits a new Sim can have, by tidy name, for this game and its packs."""
    if not _TRAITS:
        manager = services.get_instance_manager(sims4.resources.Types.TRAIT)
        for trait in manager.types.values():
            try:
                if not trait.is_personality_trait:
                    continue
                name = facts.tidy(trait.__name__)
            except Exception:
                continue
            if name and name not in _TRAITS:
                _TRAITS[name] = trait
    return set(_TRAITS)


@game.guarded
def start(sim_info):
    def done(text):
        if text:
            request(sim_info.sim_id, text)
    ui.type_text('Make a new Sim', 'Describe the Sim you want, for example "a grumpy retired chef who lives '
                 'next door". Claude picks the name, age, traits and personality. They arrive next to {}.'
                 .format(sim_info.first_name), 'A grumpy retired chef...', done, portrait=sim_info, button='Make')


@game.guarded
def request(near_sim_id, text):
    names = trait_names()
    logbook.event('sim', 'new Sim asked: {} ({} traits to choose from)'.format(text[:120], len(names)))
    game.LINK.send('/newsim', protocol.new_sim_request(text, names),
                   lambda reply, error: _answered(near_sim_id, reply, error))
    return 'Asking Claude for a new Sim...'


@game.guarded
def _answered(near_sim_id, reply, error):
    plan, problem = protocol.clean_new_sim(reply, trait_names()) if error is None else (None, error)
    if problem:
        logbook.warn('sim', 'no new Sim: ' + problem)
        ui.card('Sim Mind', problem)
        return
    creator = SimCreator(gender=getattr(Gender, plan['gender']), age=getattr(Age, plan['age']),
                         species=Species.HUMAN, first_name=plan['first_name'], last_name=plan['last_name'],
                         traits=[_TRAITS[t] for t in plan['traits'] if t in _TRAITS])
    infos, household = SimSpawner.create_sim_infos((creator,), household=None, generate_deterministic_sim=True,
                                                   creation_source='Sim Mind')
    new_info = infos[0]
    if plan['persona']:
        game.MEMORY.set_persona(new_info.sim_id, plan['persona'], name=facts.describe(new_info)['name'])
    near = game.sim(near_sim_id)
    if near is not None:
        SimSpawner.spawn_sim(new_info, sim_position=near.position)
    logbook.event('sim', 'made {} {} ({} {}, traits: {})'.format(
        plan['first_name'], plan['last_name'], plan['age'], plan['gender'], ', '.join(plan['traits']) or 'none'))
    logbook.check('new Sim made', True, plan['first_name'])
    text = '{} {} is here.'.format(plan['first_name'], plan['last_name'])
    if plan['traits']:
        text += ' Traits: {}.'.format(', '.join(plan['traits']))
    if plan['persona']:
        text += '\n\n' + plan['persona'][:300]
    text += '\n\nClick them and choose "Sim Mind: Talk with Claude" to meet them.'
    ui.card('A new Sim', text, portrait=new_info)
    if near is None:
        talk.start(new_info, game.info(near_sim_id))
