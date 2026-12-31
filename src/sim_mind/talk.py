"""Talking with a Sim that Claude plays. You type what your Sim says; Claude answers as the other Sim, in their
voice, acts it out with a social that fits, and really does what they say they will: the game lists what the Sim
can do right now (change clothes, use things around them, go home, do something with someone else), Claude picks
from that list, and the Sim does it right after speaking. The talk goes on until you press Cancel."""
from sim_mind import acting, acting_live, doing, facts, feelings, game, logbook, mind_plan, protocol, reactions
from sim_mind import settings, ui
from sim_mind import choices as offer

PLAYER = 'You'
DO_AFTER = 2.0             # Sim minutes after the last words before the Sim starts what they said they'd do
LAST_PAIR = [None, None]   # who was last talked to, and by whom: for simmind.say


def _first_name(sim_info):
    return sim_info.first_name if sim_info is not None else PLAYER


@game.guarded
def start(target_info, speaker_info=None, last_line=''):
    """Opens the text box. speaker_info None means the player talks to the Sim directly."""
    if not facts.can_talk(target_info):
        ui.tell('Sim Mind', 'Claude can only play Sims who can talk: children, teens and older.')
        return
    if speaker_info is target_info:
        speaker_info = None
    who, them = _first_name(speaker_info), target_info.first_name
    if last_line:
        body = '{}: "{}"\n\nWhat does {} say back? Press Cancel to end the talk.'.format(them, last_line, who)
    elif speaker_info is None:
        body = ('Type what you want to say to {0}. Claude answers as {0}, in character, and {0} acts it out.'
                .format(them))
    else:
        body = ('Type what {0} says to {1}. Claude answers as {1}, in character, and {1} acts it out.'
                .format(who, them))
    ui.type_text('Talk with ' + them, body, 'Say something...',
                 lambda text: _typed(target_info.sim_id, speaker_info.sim_id if speaker_info else None, text),
                 portrait=target_info)


def _typed(target_id, speaker_id, text):
    if not text:
        logbook.event('talk', 'talk ended')
        return
    say(target_id, speaker_id, text)


@game.guarded
def say(target_id, speaker_id, text, keep_talking=True, event=None):
    """event: {'adult': bool} when text says what the speaker just did, not what they said."""
    target, speaker = game.info(target_id), game.info(speaker_id)
    if target is None:
        return 'That Sim is not in the game.'
    LAST_PAIR[:] = [target_id, speaker_id]
    family = facts.is_family(target, speaker) if speaker is not None else False
    allowed = acting.allowed_actions(str(target.age.name), str(speaker.age.name) if speaker else 'ADULT',
                                     family)
    if speaker is None:
        allowed = tuple(a for a in allowed if a in acting.ALONE or a == 'none')
    me = facts.describe(target)
    me['with_them'] = facts.relationship(target, speaker)
    me['now'] = facts.place_and_time()
    sim = game.sim(target_id)
    choices, deeds = offer.for_talk(sim, speaker_id)
    if sim is None:
        me['not_here'] = True
    busy = doing.busy(target_id)
    if busy:
        # They are in the middle of something they chose: they talk while doing it, and can choose to stop.
        me['doing_now'] = doing.describe(target_id)
        choices.insert(0, {'id': 'stop', 'what': 'Stop what you are doing now ({})'.format(me['doing_now'][:60])})
        deeds['stop'] = ('stop', None, None, 'stop what they were doing')
    payload = protocol.chat_request(me, facts.describe(speaker), text, game.MEMORY.persona(target_id),
                                    game.MEMORY.recent(target_id), allowed, choices, event)
    who = speaker.first_name if speaker is not None else PLAYER
    reactions.quiet(target_id, speaker_id)
    if event is not None:
        game.MEMORY.add(target_id, who, '(did to {}: {})'.format(me['name'], text), name=me['name'])
        logbook.event('feel', '{} reacts to {}: {}'.format(me['name'], who, text[:120]))
    else:
        game.MEMORY.add(target_id, who, text, name=me['name'])
        logbook.event('talk', '{} to {}: {}'.format(who, me['name'], text[:120]))
    if speaker is not None and event is None:
        # The talk starts now, not when the answer comes: your Sim says the line and turns to chat.
        ui.card(speaker.first_name, text, portrait=speaker, speech=True)
        if busy:
            logbook.event('talk', '{} keeps doing "{}" while they talk'.format(me['name'], me['doing_now'][:80]))
        else:
            acting_live.play(speaker_id, target_id, 'talk')
    logbook.event('talk', '{} can do {} things now'.format(me['name'], len(choices)))
    turn = _Turn(target_id, speaker_id, allowed, keep_talking, deeds)
    game.LINK.stream('/chat/stream', payload, turn.event)
    return 'Sent. {} is answering...'.format(target.first_name)


class _Turn(object):
    """One answer as it arrives: the action starts as soon as Claude picks it, and each sentence shows the moment
    it is written, so the Sim talks back while Claude is still writing."""

    def __init__(self, target_id, speaker_id, allowed, keep_talking, deeds=None):
        self.target_id, self.speaker_id, self.allowed = target_id, speaker_id, allowed
        self.keep_talking, self.deeds = keep_talking, deeds or {}
        self.lines, self.acted, self.started = [], False, game.real_seconds()

    @game.guarded
    def event(self, event, error):
        target = game.info(self.target_id)
        if target is None:
            return
        kind = (event or {}).get('type') if error is None else 'error'
        if kind == 'error':
            problem = error or str(event.get('error') or 'Claude did not answer.')
            logbook.warn('talk', 'no answer: ' + problem)
            ui.card('Sim Mind', problem)
            return
        if kind == 'action' and not self.acted:
            self.acted = True
            action = acting.pick(str(event.get('action')), self.allowed)
            logbook.event('act', '{} starts: {} after {:.1f}s'.format(target.first_name, action or 'no action',
                                                                    game.real_seconds() - self.started))
            if action is not None and not doing.busy(self.target_id):
                acting_live.play(self.target_id, self.speaker_id, action)
        elif kind == 'line':
            line = protocol.tidy_line(event.get('text'))
            if line:
                if not self.lines:
                    logbook.event('talk', 'first words after {:.1f}s'.format(game.real_seconds() - self.started))
                self.lines.append(line)
                ui.card(target.first_name, line, portrait=target, speech=True)
        elif kind == 'done':
            self._finish(target, event)

    def _finish(self, target, event):
        line, action, problem = protocol.clean_chat(event, self.allowed)
        if problem and not self.lines:
            logbook.warn('talk', 'no answer: ' + problem)
            ui.card('Sim Mind', problem)
            return
        if not self.lines and line:           # nothing streamed: show the whole answer at once
            ui.card(target.first_name, line, portrait=target, speech=True)
        if not self.acted and action is not None and not doing.busy(self.target_id):
            acting_live.play(self.target_id, self.speaker_id, action)
        said = line or ' '.join(self.lines)
        picked = mind_plan.clean_do(event, set(self.deeds))
        changed = feelings.after_talk(target, game.info(self.speaker_id), event) or {}
        if changed:
            game.MEMORY.add(self.target_id, target.first_name, '(after this: {})'.format(
                ', '.join('{} {}'.format(k, '{:+d}'.format(v) if isinstance(v, int) else v)
                          for k, v in sorted(changed.items()))))
        if picked:
            game.later(DO_AFTER, lambda: self._do(picked))
        logbook.check('reply arrived', True, '{} {}'.format(target.first_name, action or ''))
        logbook.event('talk', '{} answers: {} [{}] in {:.1f}s'.format(target.first_name, said[:120],
                                                                      action or 'no action',
                                                                      game.real_seconds() - self.started))
        if said:
            game.MEMORY.add(self.target_id, target.first_name, said)
        if picked:
            logbook.event('talk', '{} will do: {}'.format(target.first_name,
                                                          '; '.join(self.deeds[key][-1] for key in picked)))
        if event.get('cost'):
            logbook.event('cost', str(event['cost'])[:120])
        if self.keep_talking and settings.keep_talking():
            game.later(0.2, lambda: start(target, game.info(self.speaker_id), said or '...'))


    @game.guarded
    def _do(self, picked):
        sim = game.sim(self.target_id)
        if sim is None:
            return
        target_id, first = self.target_id, sim.sim_info.first_name

        def result(words, started, how):
            game.MEMORY.add(target_id, first, ('(did: {})' if started is not None else
                                               '(tried but could not: {})').format(words))
            if started is None:
                ui.card('Sim Mind', '{} could not do this right now: {} ({}).'.format(
                    first, words.replace('Yourself: ', ''), how), portrait=sim.sim_info)
        doing.add(sim, picked, self.deeds, on_result=result)


@game.guarded
def set_persona(target_info):
    current = game.MEMORY.persona(target_info.sim_id)
    body = ('Describe who {} is: their backstory, how they talk, what they want, secrets. Claude plays them '
            'this way, together with their traits.'.format(target_info.first_name))
    if current:
        body += '\n\nNow: ' + current[:300]

    def done(text):
        if text:
            game.MEMORY.set_persona(target_info.sim_id, text, name=facts.describe(target_info)['name'])
            logbook.event('talk', 'personality set for {}'.format(target_info.first_name))
            ui.card('Sim Mind', '{} will play this way from now on.'.format(target_info.first_name),
                    portrait=target_info)
    ui.type_text('Who is ' + target_info.first_name + '?', body, 'A shy baker who secretly writes poetry...',
                 done, portrait=target_info, button='Save')
