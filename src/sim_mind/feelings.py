"""What a talk changes in the game: the friendship and romance between the two Sims, and how the Sim Claude
plays feels afterwards. The socials the Sims play already do some of this the game's own way; this adds the
rest, in line with how the talk went, so a warm talk brings them closer and an argument pushes them apart."""
import services
import sims4.resources

from sim_mind import acting, facts, game, logbook, mind_plan

STEPS = {'much_worse': -8, 'worse': -3, 'same': 0, 'better': 3, 'much_better': 8}
EMOTIONS = ('fine', 'happy', 'confident', 'energized', 'flirty', 'focused', 'inspired', 'playful', 'sad', 'angry',
            'tense', 'embarrassed', 'uncomfortable', 'bored')
# A short moodlet from talking is looked for among buffs with one of these words in their name.
# The game's own names for some moods differ from the words players see.
MOOD_NAMES = {'tense': ('tense', 'stressed'), 'inspired': ('inspired', 'creative'), 'playful': ('playful', 'silly'),
              'focused': ('focused', 'focus'), 'energized': ('energized', 'energised')}
TALK_WORDS = ('conversation', 'convo', 'social', 'chat', 'talk')
_buffs = {}                 # emotion -> buff type found, or None


def _try(function, default=None):
    try:
        value = function()
        return default if value is None else value
    except Exception:
        return default


def step(word):
    return STEPS.get(str(word or 'same'), 0)


def _score(a, b, track):
    return _try(lambda: int(services.relationship_service().get_relationship_score(a.sim_id, b.sim_id, track)))


def _change(a, b, key, track_id, amount):
    track = facts._track(track_id)
    if track is None or not amount:
        return None
    before = _score(a, b, track)
    if _try(lambda: services.relationship_service().add_relationship_score(a.sim_id, b.sim_id, amount, track)
            or True, False) is False:
        logbook.warn('feel', '{} with {} could not change'.format(key, b.first_name))
        return None
    after = _score(a, b, track)
    logbook.event('feel', '{} and {}: {} {:+d} ({} -> {})'.format(a.first_name, b.first_name, key, amount,
                                                                   before, after))
    return amount


def _buff_for(emotion):
    if emotion in _buffs:
        return _buffs[emotion]
    found = None
    manager = _try(lambda: services.get_instance_manager(sims4.resources.Types.BUFF))
    candidates = []
    for buff in _try(lambda: list(manager.types.values()), []) if manager is not None else []:
        name = _try(lambda: buff.__name__, '')
        low = name.lower()
        mood = _try(lambda: buff.mood_type.__name__.lower(), '')
        if not mood.endswith(MOOD_NAMES.get(emotion, (emotion,))) or not any(word in low for word in TALK_WORDS):
            continue
        if not mind_plan.usable(name) or not _try(lambda: buff.visible, False):
            continue
        weight = _try(lambda: float(buff.mood_weight), 0.0)
        if 0 < weight <= 2:
            candidates.append((0 if 'conversation' in low else 1, weight, len(name), name, buff))
    if candidates:
        candidates.sort(key=lambda c: c[:4])
        found = candidates[0][4]
    _buffs[emotion] = found
    logbook.event('feel', 'moodlet for {}: {}'.format(emotion, candidates[0][3] if candidates else 'none found'))
    return found


def _feel(info, emotion):
    if emotion not in EMOTIONS or emotion == 'fine':
        return None
    buff = _buff_for(emotion)
    if buff is None:
        return None
    ok = _try(lambda: info.add_buff_from_op(buff, None) or True, False)
    logbook.event('feel', '{} feels {}: {}'.format(info.first_name, emotion,
                                                   buff.__name__ if ok else 'the game would not add it'))
    return emotion if ok else None


@game.guarded
def after_talk(target_info, speaker_info, answer):
    """answer: Claude's whole answer, with 'friendship', 'romance' and 'feeling'. Returns what changed."""
    changed = {}
    if not isinstance(answer, dict):
        return changed
    if speaker_info is not None and speaker_info is not target_info:
        amount = _change(target_info, speaker_info, 'friendship', facts.FRIENDSHIP_TRACK,
                         step(answer.get('friendship')))
        if amount:
            changed['friendship'] = amount
        family = facts.is_family(target_info, speaker_info)
        romance_ok = bool(acting.ROMANTIC & set(acting.allowed_actions(
            str(target_info.age.name), str(speaker_info.age.name), family)))
        if romance_ok:
            amount = _change(target_info, speaker_info, 'romance', facts.ROMANCE_TRACK, step(answer.get('romance')))
            if amount:
                changed['romance'] = amount
    feeling = _feel(target_info, str(answer.get('feeling') or 'fine'))
    if feeling:
        changed['feeling'] = feeling
    return changed
