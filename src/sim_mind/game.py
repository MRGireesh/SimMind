"""Small, guarded helpers around the game. Nothing in here may ever raise into the game loop."""
import functools
import os
import time

import alarms
import clock
import services
import sims4.resources
from interactions.context import InteractionContext, QueueInsertStrategy
from interactions.priority import Priority

from sim_mind import logbook, settings
from sim_mind.link import Link
from sim_mind.memory import Memory

VERSION = '0.5.1'


class _Owner(object):
    """Alarms need an owner they can hold a weak reference to."""


OWNER = _Owner()


def mod_folder():
    path = os.path.abspath(os.path.realpath(__file__))
    marker = path.lower().find('.ts4script')
    if marker >= 0:
        return os.path.dirname(path[:marker])
    return os.path.dirname(os.path.dirname(path))


FOLDER = mod_folder()
LOG_FOLDER = os.path.join(FOLDER, 'logs')
logbook.VERSION = VERSION
logbook.BOOK.folder = LOG_FOLDER
LINK = Link(FOLDER, lambda kind, text: logbook.event(kind if kind in logbook.KINDS else 'link', text))
MEMORY = Memory(os.path.join(FOLDER, 'sim_mind_memory.json'))
settings.load(FOLDER)


def log(text, kind='info'):
    logbook.event(kind, text)


def log_error(where):
    logbook.error(where)


def warn(kind, text):
    logbook.warn(kind, text)


def guarded(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception:
            log_error(function.__name__)
            return None
    return wrapper


def later(minutes, function):
    """Run a function after some Sim minutes."""
    @guarded
    def fire(_):
        function()
    return alarms.add_alarm(OWNER, clock.interval_in_sim_minutes(max(minutes, 0.2)), fire)


def real_seconds():
    """Wall-clock seconds, for timing how fast answers come."""
    return time.monotonic()


def now_minutes():
    try:
        moment = services.time_service().sim_now
        return moment.absolute_ticks() / clock.interval_in_sim_minutes(1).in_ticks()
    except Exception:
        return None


def client():
    return services.client_manager().get_first_client()


def active_sim():
    c = client()
    return c.active_sim if c is not None else None


def info(sim_id):
    return services.sim_info_manager().get(sim_id) if sim_id else None


def sim(sim_id):
    sim_info = info(sim_id)
    return sim_info.get_sim_instance() if sim_info is not None else None


def tuning(kind, tuning_id):
    return services.get_instance_manager(kind).get(tuning_id)


def affordance(tuning_id):
    return tuning(sims4.resources.Types.INTERACTION, tuning_id)


USER_INTENT = getattr(InteractionContext, 'SOURCE_SCRIPT_WITH_USER_INTENT', InteractionContext.SOURCE_PIE_MENU)


def context(actor, last=False, intent=False):
    """last=True puts the interaction at the end of the Sim's queue, so several run one after another.
    intent=True pushes it the way a player's click does: the game then stops a chat, a sit or an idle that is in the
    way, as it does for a click. Without it, the game treats it as a background push that waits for those to end,
    which during a conversation can be forever."""
    return InteractionContext(actor, USER_INTENT if intent else InteractionContext.SOURCE_SCRIPT, Priority.High,
                              insert_strategy=QueueInsertStrategy.LAST if last else QueueInsertStrategy.NEXT)


logbook.BOOK.clock = now_minutes
