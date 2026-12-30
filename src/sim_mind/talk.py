"""Talking with a Sim that Claude plays. You type what your Sim says; Claude answers as the other Sim, in their
voice, and the Sim acts it out with a social that fits. The talk goes on until you press Cancel."""
from sim_mind import acting, acting_live, facts, game, logbook, protocol, settings, ui

PLAYER = 'You'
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
def say(target_id, speaker_id, text, keep_talking=True):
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
    payload = protocol.chat_request(me, facts.describe(speaker), text, game.MEMORY.persona(target_id),
                                    game.MEMORY.recent(target_id), allowed)
    who = speaker.first_name if speaker is not None else PLAYER
    game.MEMORY.add(target_id, who, text, name=me['name'])
    logbook.event('talk', '{} to {}: {}'.format(who, me['name'], text[:120]))
    if speaker is not None:
        # The talk starts now, not when the answer comes: your Sim says the line and turns to chat.
        ui.card(speaker.first_name, text, portrait=speaker, speech=True)
        acting_live.play(speaker_id, target_id, 'talk')
    turn = _Turn(target_id, speaker_id, allowed, keep_talking)
    game.LINK.stream('/chat/stream', payload, turn.event)
    return 'Sent. {} is answering...'.format(target.first_name)


class _Turn(object):
    """One answer as it arrives: the action starts as soon as Claude picks it, and each sentence shows the moment
    it is written, so the Sim talks back while Claude is still writing."""

    def __init__(self, target_id, speaker_id, allowed, keep_talking):
        self.target_id, self.speaker_id, self.allowed = target_id, speaker_id, allowed
        self.keep_talking = keep_talking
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
            if action is not None:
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
        if not self.acted and action is not None:
            acting_live.play(self.target_id, self.speaker_id, action)
        said = line or ' '.join(self.lines)
        logbook.check('reply arrived', True, '{} {}'.format(target.first_name, action or ''))
        logbook.event('talk', '{} answers: {} [{}] in {:.1f}s'.format(target.first_name, said[:120],
                                                                      action or 'no action',
                                                                      game.real_seconds() - self.started))
        if said:
            game.MEMORY.add(self.target_id, target.first_name, said)
        if event.get('cost'):
            logbook.event('cost', str(event['cost'])[:120])
        if self.keep_talking and settings.keep_talking():
            game.later(0.2, lambda: start(target, game.info(self.speaker_id), said or '...'))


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
