"""Connects Sim Mind to the game: the steady heartbeat that delivers Claude's answers, loading, saving and the
cheat console commands."""
import functools

import alarms
import clock
import game_services
import services
import sims4.commands
import sims4.resources
from services.persistence_service import PersistenceService
from zone_spin_up_service import ZoneSpinUpService

from sim_mind import catalog, game, link, logbook, menu

_ALARM = []


def heartbeat():
    """Delivers finished answers and reads the catalog. Runs on the game thread, even while paused."""
    try:
        game.LINK.pump()
        catalog.CATALOG.tick()
    except Exception:
        logbook.error('heartbeat')


def _wrap_tick(original):
    @functools.wraps(original)
    def on_tick(*args, **kwargs):
        result = original(*args, **kwargs)
        heartbeat()
        return result
    on_tick.sim_mind = True
    return on_tick


if not getattr(game_services.on_tick, 'sim_mind', False):
    game_services.on_tick = _wrap_tick(game_services.on_tick)

try:
    from sim_mind import reactions
    reactions.install()
except Exception:
    logbook.error('reaction hooks')


def _start_alarm():
    """A second heartbeat in real seconds, in case the game ever calls its tick another way."""
    if _ALARM:
        return
    try:
        _ALARM.append(alarms.add_alarm_real_time(game.OWNER, clock.interval_in_real_seconds(0.5),
                                                 lambda _: heartbeat(), repeating=True))
    except Exception:
        logbook.error('heartbeat alarm')


def _wrap_save(original):
    @functools.wraps(original)
    def saving(self, *args, **kwargs):
        try:
            game.MEMORY.save()
            logbook.BOOK.write_report()
            logbook.event('save', 'memory and report saved')
        except Exception:
            logbook.error('saving')
        result = yield from original(self, *args, **kwargs)
        return result
    return saving


def _wrap_ready(original):
    @functools.wraps(original)
    def ready(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        try:
            menu.add_to_sims(services.get_instance_manager(sims4.resources.Types.OBJECT))
            del _ALARM[:]
            _start_alarm()
            from sim_mind import mind, settings
            if settings.mind_sims():
                mind.start()
            port, _, where = game.LINK.find_link()
            logbook.event('session', 'lot loaded; companion link file {}'.format(
                'found in {} (port {})'.format(where, port) if port else 'not found yet (looked in {} and {})'.format(
                    link.shared_folder(), game.LINK.folder)))
        except Exception:
            logbook.error('lot loaded')
        return result
    return ready


PersistenceService._fill_and_send_save_game_protobufs_gen = _wrap_save(
    PersistenceService._fill_and_send_save_game_protobufs_gen)
ZoneSpinUpService.on_loading_screen_animation_finished = _wrap_ready(
    ZoneSpinUpService.on_loading_screen_animation_finished)


# ---- cheat console -------------------------------------------------------------------------

def _command(name, function):
    @sims4.commands.Command('simmind.' + name, command_type=sims4.commands.CommandType.Live)
    def run(*words, _connection=None):
        try:
            answer = function(' '.join(str(w) for w in words).strip())
        except Exception as error:
            logbook.error('command ' + name)
            answer = 'Failed: {!r}'.format(error)
        sims4.commands.output(str(answer or 'Done.'), _connection)
        return True
    return run


def _active_info():
    sim = game.active_sim()
    return sim.sim_info if sim is not None else None


def _say(text):
    from sim_mind import talk
    if not text:
        return 'Type what to say after the command, for example: simmind.say How was your day?'
    target_id, speaker_id = talk.LAST_PAIR
    if target_id is None:
        return 'Talk with a Sim from the menu first, then simmind.say keeps talking with them.'
    return talk.say(target_id, speaker_id, text, keep_talking=False)


def _talk(_):
    from sim_mind import talk
    target_id, speaker_id = talk.LAST_PAIR
    if target_id is None:
        return 'Click a Sim and choose "Sim Mind: Talk with Claude" first.'
    talk.start(game.info(target_id), game.info(speaker_id))
    return 'Opened.'


def _furnish(text):
    from sim_mind import furnish
    me = _active_info()
    if me is None:
        return 'No active Sim.'
    if not text:
        furnish.start(me)
        return 'Opened.'
    return furnish.request(me.sim_id, text)


def _new_sim(text):
    from sim_mind import newsim
    me = _active_info()
    if me is None:
        return 'No active Sim.'
    if not text:
        newsim.start(me)
        return 'Opened.'
    return newsim.request(me.sim_id, text)


def _undo(_):
    from sim_mind import furnish
    return furnish.undo()


def _report(_):
    logbook.BOOK.write_report()
    return logbook.BOOK.short() + ' Full report: Mods\\SimMind\\logs\\report.txt'


def _status(_):
    from sim_mind import help_window
    help_window.show()
    return 'Opened.'


def _find(text):
    if not catalog.CATALOG.ready():
        catalog.CATALOG.when_ready(lambda index: None)
        return 'Reading the catalog first. Try again in a minute.'
    hits, total = catalog.CATALOG.index.find(text)
    lines = ['{} objects match "{}"'.format(total, text)]
    lines.extend('{} §{} {}'.format(r['id'], r['price'], ' '.join(sorted(r['words']))[:120]) for r in hits)
    kinds = catalog.CATALOG.index.counts()
    lines.append('Kinds: ' + ', '.join('{} {}'.format(k, n) for k, n in sorted(kinds.items())))
    return '\n'.join(lines)


def _mind(text):
    """simmind.mind on|off for the Sim you control now; simmind.mind alloff for everyone."""
    from sim_mind import mind, settings
    word = (text or 'on').lower()
    if word == 'alloff':
        for sim_id in settings.mind_sims():
            settings.set_mind(sim_id, False)
        return 'Claude is nobody\'s mind now.'
    me = _active_info()
    if me is None:
        return 'No active Sim.'
    mind.switch(me, word != 'off')
    return 'Claude is {} mind {}.'.format(me.first_name + '\'s', 'now' if word != 'off' else 'no longer')


def _check(_):
    """simmind.check: tries the companion right now and says exactly what happened (also in events.txt)."""
    answer = game.LINK.check()
    logbook.event('link', 'check: ' + answer)
    return answer


def _forget(_):
    from sim_mind import talk
    target_id = talk.LAST_PAIR[0]
    if target_id is None:
        return 'Nobody to forget.'
    game.MEMORY.forget(target_id)
    return 'They forgot your talks and their personality.'


_command('say', _say)
_command('talk', _talk)
_command('furnish', _furnish)
_command('newsim', _new_sim)
_command('undo', _undo)
_command('report', _report)
_command('status', _status)
_command('find', _find)
_command('forget', _forget)
_command('mind', _mind)
_command('check', _check)
