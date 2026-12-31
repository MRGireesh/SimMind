"""What every Sim Mind is doing: who, where, their goal and their latest life events.

Opened with simmind.track or from a Sim's menu ("See what Sim Minds are doing").
"""
from sim_mind import doing as plans
from sim_mind import game, household, mind, settings, ui


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


def lines(events_each=3):
    """One short block for each Sim whose mind Claude runs, households first."""
    out = []
    listed = set()
    for household_id in settings.mind_households():
        home = household.household_by_id(household_id)
        if home is None:
            continue
        plan = game.MEMORY.plan(household_id)
        away = int(game.MEMORY.household_value(household_id, 'hours_away', 0) or 0)
        out.append('The {} household{}'.format(home.name, ' (plan: {})'.format(plan) if plan else ''))
        members = [info for info in household.grown(home) if str(info.sim_id) in settings.mind_sims()]
        for info in members:
            listed.add(str(info.sim_id))
            out.extend(_sim(info, events_each, away))
    for sim_id in settings.mind_sims():
        if sim_id in listed:
            continue
        info = game.info(int(sim_id))
        if info is not None:
            out.extend(_sim(info, events_each, None))
    return out


def _sim(info, events_each, away_hours):
    sim_id = str(info.sim_id)
    sim = _try(info.get_sim_instance)
    if sim is not None:
        doing = ', '.join(mind.doing(sim)) or 'nothing much'
        where = 'here, ' + doing
    elif away_hours is not None:
        where = 'off this lot, living off screen ({} Sim hours since the last update)'.format(away_hours)
    else:
        where = 'off this lot'
    out = ['- {}: {}'.format(info.first_name + ' ' + info.last_name, where)]
    goal = game.MEMORY.goal(sim_id)
    if goal:
        out.append('   goal: ' + goal)
    chosen = plans.describe(sim_id)
    if chosen and sim is not None:
        out.append('   doing what they chose: ' + chosen[:160])
    for event in game.MEMORY.events(sim_id, events_each):
        out.append('   life: ' + event)
    last = game.MEMORY.choices(sim_id, 1)
    if last and sim is not None:
        out.append('   last choice: ' + last[-1][:140])
    return out


def text():
    found = lines()
    if not found:
        return 'No Sim has Sim Mind now. Click a Sim and choose "Let Claude be their mind" or "Give Sim Mind to ' \
               'this household".'
    return '\n'.join(found)


@game.guarded
def show():
    ui.tell('Sim Minds', text() + '\n\nTo stop: "Stop Claude being their mind" on one Sim, "Take Sim Mind from '
            'this household" on a household, or "Stop all Sim Minds" (simmind.stopall) for everyone.')
