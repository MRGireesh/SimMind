"""Sim Mind companion app: the bridge between The Sims 4 and Claude.

The game's own Python cannot safely reach the internet, so this small program runs next to it on the same PC.
The game sends it what a Sim knows and what was said; it asks Claude and sends back the Sim's line and action.

It only listens on this PC (127.0.0.1) and only answers the game, which proves itself with a random token that
this program writes into the mod's folder at every start. Your Claude key stays here, never in the mod.

Needs Python 3.10 or newer and the official Claude library:  py -m pip install anthropic
Sign in once with:  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
Run:  py simmind_companion.py   (or double-click start_companion.bat)
"""
import datetime
import contextlib
import hmac
import importlib.util
import json
import re
import secrets
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / 'settings.json'
USAGE_FILE = HERE / 'usage.json'
LOG_FOLDER = HERE / 'logs'
LINK_FILE = 'companion_link.json'
VERSION = '0.2.0'

DEFAULT_SETTINGS = {
    'model': 'claude-opus-5-6',
    'daily_limit_usd': 1.00,
    'effort': 'low',
    'max_tokens': 3000,
    'port': 47901,
    'mods_folder': '',
    'api_key': '',
}
# US dollars per million tokens: input, output, cache read. Cache writes cost 1.25 times input.
# Read from platform.claude.com/docs/en/about-claude/pricing on 2026-12-30. Check there for today's prices.
PRICES = {
    'claude-opus-5-6': (4.00, 20.00, 0.20),
    'claude-opus-5-5': (4.00, 20.00, 0.20),
    'claude-sonnet-5-6': (2.00, 10.00, 0.10),
    'claude-haiku-5-5': (0.10, 0.50, 0.01),
}
NO_SERVER_FALLBACK = ('claude-haiku-',)
MAX_CONVERSATION = 40       # messages kept per Sim before a fresh start from the mod's memory lines

CHAT_SYSTEM = """You are playing a character in a game of The Sims 4. You are the Sim described in each message: \
speak only as them, in the first person, in their own voice, shaped by their traits, mood, age, job, home, \
personality notes and how they feel about the person talking to them. Stay in character the whole time.

Talk like a real person in a live conversation, the way this Sim would right now: answer what was just said, \
react with feeling, remember what was said before, and now and then ask something back or change the subject \
the way people do. Use contractions and the Sim's own way of speaking. Never sound like an assistant.

Keep every line short, the way people talk: one to three sentences, under 60 words. No stage directions, no \
asterisks, no emoji. Use everyday words that fit the Sim's age.

First pick one action from the list you are given that fits what your Sim does as they speak; it starts \
playing while you talk. Choose "none" when \
nothing fits. A romantic action only fits when the relationship already has romance in it or the moment clearly \
calls for it; the game refuses actions the relationship is not ready for, so a plain chat is often better.

Keep it suitable for a teen-rated game: no explicit sexual content, no graphic violence, no real-world hate. \
Children and teens are never part of romance. If the player steps out of the game and sincerely asks whether \
they are talking to an AI, say plainly that you are Claude playing this Sim, then carry on if they want."""

FURNISH_SYSTEM = """You furnish spaces in The Sims 4. The Sim stands at x=0, z=0; x and z are metres, from -4 \
to 4. Pick furniture kinds only from the list you are given, place each one at least 1.2 metres from the others, \
and face them sensibly: rotation 0, 90, 180 or 270 degrees. Use between 3 and 10 items that fit what the player \
asked for. When the household pays, keep it modest. "say" is one friendly sentence about the idea."""

NEW_SIM_SYSTEM = """You create new Sims for The Sims 4 from the player's description. Choose a fitting first \
and last name, an age, a gender, up to three traits from the list given (exact names), and a personality: two \
or three sentences on who they are, how they talk, what they want and one small secret, written so another \
writer could play them. Keep it suitable for a teen-rated game."""

_lock = threading.Lock()
_conversations = {}         # sim id -> list of messages, only ever appended to
_settings = {}
_client = None


# ---- small helpers ---------------------------------------------------------------------------

def log(text):
    line = '{} {}'.format(time.strftime('%Y-%m-%d %H:%M:%S'), text)
    print(line, flush=True)
    try:
        LOG_FOLDER.mkdir(exist_ok=True)
        path = LOG_FOLDER / 'companion.txt'
        if path.exists() and path.stat().st_size > 1000000:
            path.replace(LOG_FOLDER / 'companion.old.txt')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass


def load_settings():
    data = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            data.update(json.loads(SETTINGS_FILE.read_text(encoding='utf-8')))
        except ValueError:
            log('settings.json could not be read, so the defaults are used. Check its commas and quotes.')
    else:
        SETTINGS_FILE.write_text(json.dumps(DEFAULT_SETTINGS, indent=2), encoding='utf-8')
        log('made settings.json with the defaults')
    return data


def cost(model, usage):
    prices = PRICES.get(model)
    if prices is None:
        return 0.0
    price_in, price_out, price_read = prices
    tokens_in = getattr(usage, 'input_tokens', 0) or 0
    tokens_out = getattr(usage, 'output_tokens', 0) or 0
    read = getattr(usage, 'cache_read_input_tokens', 0) or 0
    written = getattr(usage, 'cache_creation_input_tokens', 0) or 0
    return (tokens_in * price_in + tokens_out * price_out + read * price_read + written * price_in * 1.25) / 1e6


def today():
    return datetime.date.today().isoformat()


def spent_today():
    try:
        data = json.loads(USAGE_FILE.read_text(encoding='utf-8'))
        return float(data.get(today(), 0.0))
    except (OSError, ValueError):
        return 0.0


def add_spending(amount):
    with _lock:
        try:
            data = json.loads(USAGE_FILE.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
        data[today()] = round(float(data.get(today(), 0.0)) + amount, 6)
        USAGE_FILE.write_text(json.dumps(data, indent=1), encoding='utf-8')


def find_mod_folders(setting):
    """Folders that hold SimMind.ts4script, so the game can find this program."""
    roots = []
    if setting:
        roots.append(Path(setting))
    home = Path.home()
    for documents in [home / 'Documents', home / 'OneDrive' / 'Documents'] + sorted(home.glob('OneDrive*/Documents')):
        roots.append(documents / 'Electronic Arts' / 'The Sims 4' / 'Mods')
    found = []
    for root in roots:
        if not root.is_dir():
            continue
        for script in list(root.glob('SimMind.ts4script')) + list(root.glob('*/SimMind.ts4script')) + \
                list(root.glob('*/*/SimMind.ts4script')):
            if script.parent not in found:
                found.append(script.parent)
    return found


# ---- Claude ----------------------------------------------------------------------------------

def client():
    global _client
    if _client is None:
        import anthropic
        key = (_settings.get('api_key') or '').strip()
        _client = anthropic.Anthropic(api_key=key) if key else anthropic.Anthropic()
    return _client


class Refused(Exception):
    pass


def _request(system, messages, schema):
    model = _settings['model']
    limit = float(_settings.get('daily_limit_usd') or 0)
    if limit and spent_today() >= limit:
        raise Refused('Today\'s Claude spending limit of ${:.2f} is reached. Raise "daily_limit_usd" in the '
                      'companion\'s settings.json to keep playing today.'.format(limit))
    request = dict(model=model, max_tokens=int(_settings['max_tokens']),
                   system=[{'type': 'text', 'text': system}], messages=messages,
                   cache_control={'type': 'ephemeral'},
                   output_config={'effort': _settings.get('effort') or 'low',
                                  'format': {'type': 'json_schema', 'schema': schema}})
    if not model.startswith(NO_SERVER_FALLBACK):
        request.update(betas=['server-side-fallback-2026-07-01'], fallbacks='default')
    return request


@contextlib.contextmanager
def _plain_errors(model):
    """Turns the library's errors into messages a player can act on."""
    import anthropic
    try:
        yield
    except anthropic.AuthenticationError:
        raise Refused('Claude did not accept the sign-in. Run "ant auth login" again, or check the key.')
    except anthropic.PermissionDeniedError:
        raise Refused('This Claude account cannot use {}. Try another model in settings.json.'.format(model))
    except anthropic.NotFoundError:
        raise Refused('The model "{}" was not found. Check "model" in settings.json.'.format(model))
    except anthropic.RateLimitError:
        raise Refused('Claude is busy right now. Wait a minute and try again.')
    except anthropic.BadRequestError as error:
        message = str(getattr(error, 'message', error))
        if 'credit' in message.lower() or 'billing' in message.lower():
            raise Refused('The Claude account has no API credit left. Add credit in the Claude Console.')
        raise Refused('Claude could not take this request: ' + message[:200])
    except anthropic.APIStatusError as error:
        raise Refused('Claude had a problem ({}). Try again in a moment.'.format(error.status_code))
    except anthropic.APIConnectionError:
        raise Refused('This PC could not reach Claude. Check the internet connection.')


def _settle(response, label, started):
    """Counts the cost and checks how the answer ended. Returns (stop reason, cost)."""
    spent = cost(response.model if response.model in PRICES else _settings['model'], response.usage)
    add_spending(spent)
    log('{} answered with {} in {:.1f}s ({} in, {} out, {} cached), about ${:.4f}'.format(
        label, response.stop_reason, time.time() - started, response.usage.input_tokens,
        response.usage.output_tokens, getattr(response.usage, 'cache_read_input_tokens', 0) or 0, spent))
    if response.stop_reason == 'refusal':
        raise Refused('Claude would not play that. Try saying it another way.')
    return response.stop_reason, spent


def _text_of(content):
    """All the answer's text. After a mid-answer fallback the answer goes on in a later text block."""
    return ''.join(b.text for b in content if b.type == 'text')


def _to_keep(content):
    """The answer as it goes back into the conversation. After a fallback, the thinking before the last
    fallback marker is left out, as the API asks; everything else stays exactly as it came."""
    blocks = list(content)
    marks = [i for i, b in enumerate(blocks) if b.type == 'fallback']
    if not marks:
        return blocks
    return [b for i, b in enumerate(blocks)
            if i >= marks[-1] or b.type not in ('thinking', 'redacted_thinking', 'tool_use')]


def ask_claude(system, messages, schema, label, on_text=None):
    """One request. Returns (parsed JSON, content blocks to keep, cost).
    With on_text, the answer streams and on_text(new text) is called as it arrives."""
    request = _request(system, messages, schema)
    for attempt in (1, 2):
        started, sent = time.time(), [0]
        with _plain_errors(request['model']):
            if on_text is None:
                response = client().beta.messages.create(**request)
            else:
                with client().beta.messages.stream(**request) as stream:
                    for event in stream:
                        if event.type == 'content_block_delta' and getattr(event.delta, 'type', '') == 'text_delta':
                            sent[0] += 1
                            on_text(event.delta.text)
                    response = stream.get_final_message()
        stop, spent = _settle(response, label, started)
        retry_ok = attempt == 1 and not sent[0]
        if stop == 'schema_enforcement_failed' and retry_ok:
            continue
        if stop != 'end_turn':
            raise Refused('Claude\'s answer was cut off ({}). Try again.'.format(stop))
        try:
            return json.loads(_text_of(response.content)), _to_keep(response.content), spent
        except ValueError:
            if retry_ok:
                continue
            raise Refused('Claude\'s answer could not be read. Try again.')
    raise Refused('Claude\'s answer could not be read. Try again.')


class SayStream(object):
    """Reads the answer's JSON as it streams and hands out the action as soon as it is known, then the words
    one sentence at a time. Only needs the start of the text, never the whole of it."""
    ACTION = re.compile(r'"action"\s*:\s*"((?:[^"\\]|\\.)*)"')
    SAY = re.compile(r'"say"\s*:\s*"')
    END = '.!?…'

    def __init__(self, actions):
        self.text, self.actions = '', actions
        self.action = None
        self.at = None          # where the words start in self.text
        self.done = False
        self.said = ''          # decoded words so far
        self.given = 0          # how much of self.said was handed out

    def feed(self, piece):
        """Returns a list of events: {'type': 'action', ...} and {'type': 'line', 'text': ...}."""
        self.text += piece
        events = []
        if self.action is None:
            found = self.ACTION.search(self.text)
            if found:
                self.action = found.group(1) if found.group(1) in self.actions else 'none'
                events.append({'type': 'action', 'action': self.action})
        if self.at is None:
            found = self.SAY.search(self.text)
            if found:
                self.at = found.end()
        if self.at is not None and not self.done:
            self._decode()
            events.extend(self._sentences(final=self.done))
        return events

    def _decode(self):
        out, i, raw = [], self.at, self.text
        while i < len(raw):
            c = raw[i]
            if c == '"':
                self.done = True
                break
            if c == '\\':
                if i + 1 >= len(raw):
                    break
                if raw[i + 1] == 'u':
                    if i + 6 > len(raw):
                        break
                    try:
                        out.append(chr(int(raw[i + 2:i + 6], 16)))
                    except ValueError:
                        pass
                    i += 6
                    continue
                out.append({'n': ' ', 't': ' ', 'r': '', '"': '"', '\\': '\\', '/': '/'}.get(raw[i + 1], ''))
                i += 2
                continue
            out.append(c)
            i += 1
        self.said += ''.join(out)
        self.at = i        # the next piece carries on from here, including a half-arrived escape

    def _sentences(self, final):
        events, rest = [], self.said[self.given:]
        cut = 0
        for i, c in enumerate(rest):
            if c in self.END and (i + 1 < len(rest) and rest[i + 1] == ' '):
                piece = rest[cut:i + 1].strip()
                if piece:
                    events.append({'type': 'line', 'text': piece})
                cut = i + 1
        if final and rest[cut:].strip():
            events.append({'type': 'line', 'text': rest[cut:].strip()})
            cut = len(rest)
        self.given += cut
        return events

    def leftover(self):
        """Anything said but not yet handed out, for the end of the answer."""
        rest = self.said[self.given:].strip()
        self.given = len(self.said)
        return [{'type': 'line', 'text': rest}] if rest else []


def _facts_text(sim, speaker):
    lines = ['You are {}.'.format(sim.get('name', 'a Sim')), 'About you: ' + json.dumps(
        {k: v for k, v in sim.items() if k not in ('id', 'with_them', 'now')}, ensure_ascii=False)]
    if sim.get('now'):
        lines.append('Where and when: ' + json.dumps(sim['now'], ensure_ascii=False))
    if speaker.get('is_player'):
        lines.append('The person talking to you is the player, speaking to you directly.')
    else:
        lines.append('Talking to you: ' + json.dumps({k: v for k, v in speaker.items() if k != 'id'},
                                                      ensure_ascii=False))
        if sim.get('with_them'):
            lines.append('How you get along with them (game values, -100 to 100): ' +
                         json.dumps(sim['with_them'], ensure_ascii=False))
    return '\n'.join(lines)


def chat(body, emit=None):
    """With emit, the action and each sentence are sent to the game as soon as they are written."""
    sim, speaker = body.get('sim') or {}, body.get('speaker') or {}
    actions = [a for a in body.get('actions') or ['none'] if isinstance(a, str)] or ['none']
    key = str(sim.get('id') or sim.get('name'))
    who = speaker.get('first_name') or 'The player'
    # The action comes first, so it can start playing while the words are still being written.
    schema = {'type': 'object', 'additionalProperties': False, 'required': ['action', 'say'],
              'properties': {'action': {'type': 'string', 'enum': actions}, 'say': {'type': 'string'}}}
    with _lock:
        history = _conversations.get(key)
        fresh = history is None or len(history) >= MAX_CONVERSATION
        if fresh:
            history = []
    parts = []
    if fresh:
        if body.get('persona'):
            parts.append('Who you are, as the player wrote it: ' + body['persona'])
        if body.get('memory'):
            parts.append('Your recent talks, oldest first:\n' + '\n'.join(str(m) for m in body['memory']))
    parts.append(_facts_text(sim, speaker))
    parts.append('Actions you can play now: ' + ', '.join(actions))
    parts.append('{} says to you: "{}"'.format(who, body.get('text', '')))
    messages = history + [{'role': 'user', 'content': '\n\n'.join(parts)}]
    reader = SayStream(actions) if emit else None
    on_text = (lambda piece: [emit(event) for event in reader.feed(piece)]) if emit else None
    answer, content, spent = ask_claude(CHAT_SYSTEM, messages, schema, 'chat with ' + sim.get('name', '?'),
                                        on_text=on_text)
    with _lock:
        _conversations[key] = messages + [{'role': 'assistant', 'content': content}]
    say, action = answer.get('say', ''), answer.get('action', 'none')
    if emit:
        if reader.action is None:
            emit({'type': 'action', 'action': action})
        for event in reader.leftover() if reader.said else [{'type': 'line', 'text': say}]:
            emit(event)
    return {'say': say, 'action': action, 'cost': 'about ${:.4f}'.format(spent)}


def furnish(body):
    kinds = [k for k in body.get('kinds') or [] if isinstance(k, str)]
    if not kinds:
        raise Refused('The game found no furniture in its catalog.')
    schema = {'type': 'object', 'additionalProperties': False, 'required': ['say', 'items'],
              'properties': {'say': {'type': 'string'}, 'items': {'type': 'array', 'items': {
                  'type': 'object', 'additionalProperties': False, 'required': ['kind', 'x', 'z', 'rotation'],
                  'properties': {'kind': {'type': 'string', 'enum': kinds}, 'x': {'type': 'number'},
                                 'z': {'type': 'number'}, 'rotation': {'type': 'integer', 'enum': [0, 90, 180, 270]}}}}}}
    money = 'It is free.' if body.get('free') else 'The household has §{} to spend.'.format(body.get('funds', 0))
    prompt = 'The player asks for: "{}"\n{}\nFurniture kinds you can use: {}'.format(
        body.get('text', ''), money, ', '.join(kinds))
    answer, _, spent = ask_claude(FURNISH_SYSTEM, [{'role': 'user', 'content': prompt}], schema, 'furnish')
    answer['cost'] = 'about ${:.4f}'.format(spent)
    return answer


def new_sim(body):
    traits = [t for t in body.get('traits') or [] if isinstance(t, str)]
    schema = {'type': 'object', 'additionalProperties': False,
              'required': ['first_name', 'last_name', 'age', 'gender', 'traits', 'persona'],
              'properties': {'first_name': {'type': 'string'}, 'last_name': {'type': 'string'},
                             'age': {'type': 'string', 'enum': ['CHILD', 'TEEN', 'YOUNGADULT', 'ADULT', 'ELDER']},
                             'gender': {'type': 'string', 'enum': ['MALE', 'FEMALE']},
                             'traits': {'type': 'array', 'items': {'type': 'string', 'enum': traits or ['None']}},
                             'persona': {'type': 'string'}}}
    prompt = 'The player wants: "{}"\nTraits you can choose from: {}'.format(body.get('text', ''), ', '.join(traits))
    answer, _, spent = ask_claude(NEW_SIM_SYSTEM, [{'role': 'user', 'content': prompt}], schema, 'new Sim')
    answer['cost'] = 'about ${:.4f}'.format(spent)
    return answer


ROUTES = {'/chat': chat, '/furnish': furnish, '/newsim': new_sim}


# ---- the little web server the game talks to -------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    token = ''

    def log_message(self, *_):
        pass                # requests are logged by ask_claude, without the token

    def _reply(self, status, data):
        body = json.dumps(data).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _allowed(self):
        given = self.headers.get('X-SimMind-Token', '')
        if not hmac.compare_digest(given.encode('utf-8'), self.token.encode('utf-8')):
            self._reply(401, {'error': 'wrong token'})
            return False
        return True

    def do_GET(self):
        if not self._allowed():
            return
        if self.path == '/health':
            self._reply(200, {'ok': True, 'version': VERSION, 'model': _settings['model'],
                              'spent_today': round(spent_today(), 4),
                              'daily_limit': float(_settings.get('daily_limit_usd') or 0)})
        else:
            self._reply(404, {'error': 'unknown'})

    def _stream_chat(self, body):
        """Sends one JSON line per event as Claude writes: action, then each sentence, then done."""
        self.send_response(200)
        self.send_header('Content-Type', 'application/x-ndjson')
        self.send_header('Connection', 'close')
        self.end_headers()

        def emit(event):
            self.wfile.write((json.dumps(event) + '\n').encode('utf-8'))
            self.wfile.flush()
        try:
            final = chat(body, emit)
            emit(dict(final, type='done'))
        except Refused as reason:
            log('not answered: {}'.format(reason))
            emit({'type': 'error', 'error': str(reason)})
        except (BrokenPipeError, ConnectionResetError):
            log('the game stopped listening before the answer was finished')
        except Exception:
            log('error:\n' + traceback.format_exc())
            emit({'type': 'error', 'error': 'The companion app hit an error. See logs\\companion.txt next to it.'})

    def do_POST(self):
        if not self._allowed():
            return
        if self.path == '/chat/stream':
            length = min(int(self.headers.get('Content-Length') or 0), 1000000)
            try:
                body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            except ValueError:
                self._reply(400, {'error': 'bad request'})
                return
            self._stream_chat(body)
            return
        route = ROUTES.get(self.path)
        if route is None:
            self._reply(404, {'error': 'unknown'})
            return
        try:
            length = min(int(self.headers.get('Content-Length') or 0), 1000000)
            body = json.loads(self.rfile.read(length).decode('utf-8') or '{}')
            self._reply(200, route(body))
        except Refused as reason:
            log('not answered: {}'.format(reason))
            self._reply(200, {'error': str(reason)})
        except Exception:
            log('error:\n' + traceback.format_exc())
            self._reply(200, {'error': 'The companion app hit an error. See logs\\companion.txt next to it.'})


def main():
    global _settings
    _settings = load_settings()
    if importlib.util.find_spec('anthropic') is None:
        print('\nThe Claude library is missing. Install it once with:\n    py -m pip install anthropic\n'
              'then start this again.')
        input('Press Enter to close.')
        return 1
    token = secrets.token_urlsafe(24)
    Handler.token = token
    port = int(_settings.get('port') or 47901)
    try:
        server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    except OSError:
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = server.server_address[1]
    folders = find_mod_folders(_settings.get('mods_folder'))
    for folder in folders:
        (folder / LINK_FILE).write_text(json.dumps({'port': port, 'token': token, 'version': VERSION}),
                                        encoding='utf-8')
    log('Sim Mind companion {} is running on this PC (port {}), model {}, daily limit ${:.2f}, spent today '
        '${:.2f}.'.format(VERSION, port, _settings['model'], float(_settings.get('daily_limit_usd') or 0),
                          spent_today()))
    if folders:
        log('Told the game where to find it: ' + ', '.join(str(f) for f in folders))
    else:
        log('Could not find Mods\\SimMind\\SimMind.ts4script. Put the full path of the folder that holds it in '
            '"mods_folder" in settings.json, then start this again.')
    log('Leave this window open while you play. Close it to stop.')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
