"""The whole path outside the game: the mod's link -> the companion app -> a fake Claude API on this machine.

Nothing here reaches the real Claude API or spends money. The fake API answers like the real one, records every
request, and lets the test check what the companion sends (the conversation must only ever grow at the end).
Needs the anthropic library for the companion part; the link part alone runs on Python 3.7 too.
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'src'))
sys.path.insert(0, os.path.join(HERE, '..', 'companion'))

# The shared link folder is an empty temp folder, so a real companion_link.json on this PC is never read.
SHARED = tempfile.mkdtemp(prefix='simmind_shared_')
os.environ['SIMMIND_LINK_FOLDER'] = os.path.join(SHARED, 'none_yet')

from sim_mind import link, mind_plan  # noqa: E402

HAS_SDK = importlib.util.find_spec('anthropic') is not None and sys.version_info >= (3, 9)
REQUESTS = []
ANSWERS = []
STREAMED = []


class FakeClaude(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        REQUESTS.append({'path': self.path, 'body': body, 'beta': self.headers.get('anthropic-beta', '')})
        answer, stop = ANSWERS.pop(0) if ANSWERS else ({'action': 'hug', 'say': 'Hello!'}, 'end_turn')
        if body.get('stream'):
            return self._stream(body, answer, stop)
        reply = {'id': 'msg_{}'.format(len(REQUESTS)), 'type': 'message', 'role': 'assistant',
                 'model': body['model'], 'stop_reason': stop, 'stop_sequence': None,
                 'content': [{'type': 'thinking', 'thinking': '', 'signature': 'sig{}'.format(len(REQUESTS))},
                             {'type': 'text', 'text': json.dumps(answer)}],
                 'usage': {'input_tokens': 2500, 'output_tokens': 600, 'cache_read_input_tokens': 0,
                           'cache_creation_input_tokens': 0}}
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


    def _stream(self, body, answer, stop):
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        n = len(REQUESTS)

        def send(kind, data):
            self.wfile.write('event: {}\ndata: {}\n\n'.format(kind, json.dumps(data)).encode())
            self.wfile.flush()
        send('message_start', {'type': 'message_start', 'message': {
            'id': 'msg_{}'.format(n), 'type': 'message', 'role': 'assistant', 'model': body['model'], 'content': [],
            'stop_reason': None, 'stop_sequence': None,
            'usage': {'input_tokens': 2500, 'output_tokens': 1, 'cache_read_input_tokens': 0,
                      'cache_creation_input_tokens': 0}}})
        send('content_block_start', {'type': 'content_block_start', 'index': 0,
                                     'content_block': {'type': 'thinking', 'thinking': '', 'signature': ''}})
        send('content_block_delta', {'type': 'content_block_delta', 'index': 0,
                                     'delta': {'type': 'signature_delta', 'signature': 'sig{}'.format(n)}})
        send('content_block_stop', {'type': 'content_block_stop', 'index': 0})
        send('content_block_start', {'type': 'content_block_start', 'index': 1,
                                     'content_block': {'type': 'text', 'text': ''}})
        text = json.dumps(answer)
        for i in range(0, len(text), 3):            # tiny pieces, cutting through escapes and words
            send('content_block_delta', {'type': 'content_block_delta', 'index': 1,
                                         'delta': {'type': 'text_delta', 'text': text[i:i + 3]}})
            STREAMED.append(time.time())
        send('content_block_stop', {'type': 'content_block_stop', 'index': 1})
        send('message_delta', {'type': 'message_delta', 'delta': {'stop_reason': stop, 'stop_sequence': None},
                               'usage': {'output_tokens': 600}})
        send('message_stop', {'type': 'message_stop'})


def serve(handler):
    server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def wait(the_link, box, seconds=20):
    end = time.time() + seconds
    while not box and time.time() < end:
        the_link.pump()
        time.sleep(0.02)
    return box[0] if box else None


class LinkAlone(unittest.TestCase):

    def test_no_link_file_and_nobody_listening(self):
        with tempfile.TemporaryDirectory() as folder:
            the_link = link.Link(folder)
            self.assertEqual(the_link.call('/chat', {}), (None, link.NO_LINK))
            with open(os.path.join(folder, link.LINK_FILE), 'w') as f:
                json.dump({'port': 1, 'token': 't'}, f)       # nothing listens on port 1
            logged = []
            the_link.log = lambda kind, text: logged.append(text)
            old_wait, link.RETRY_WAIT = link.RETRY_WAIT, 0.01
            try:
                error = the_link.call('/chat', {})[1]
            finally:
                link.RETRY_WAIT = old_wait
            self.assertTrue(error.startswith(link.NOT_RUNNING))
            self.assertIn('port 1', error)                    # says which port and file it tried, and the error
            self.assertIn(link.LINK_FILE, error)
            self.assertEqual(len(logged), link.TRIES)
            self.assertIn('No link file', link.Link(os.path.join(folder, 'empty')).check())

    def test_a_refused_try_rereads_the_link_file(self):
        class Ok(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"version": "x"}')
        server = serve(Ok)
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, link.LINK_FILE)
                with open(path, 'w') as f:
                    json.dump({'port': 1, 'token': 't'}, f)   # stale: the companion restarted on another port
                the_link = link.Link(folder)
                old_sleep = link.time.sleep

                def companion_restarts(_):
                    with open(path, 'w') as f:
                        json.dump({'port': server.server_address[1], 'token': 't'}, f)
                link.time.sleep = companion_restarts
                try:
                    self.assertEqual(the_link.call('/health', None), ({'version': 'x'}, None))
                finally:
                    link.time.sleep = old_sleep
                self.assertIn('Connected to the companion x', the_link.check())
        finally:
            server.shutdown()

    def test_pump_runs_callbacks_on_the_calling_thread(self):
        class Echo(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                ok = self.headers.get('X-SimMind-Token') == 'secret'
                self.send_response(200 if ok else 401)
                self.end_headers()
                self.wfile.write(body if ok else b'{}')
        server = serve(Echo)
        try:
            with tempfile.TemporaryDirectory() as folder:
                with open(os.path.join(folder, link.LINK_FILE), 'w') as f:
                    json.dump({'port': server.server_address[1], 'token': 'secret'}, f)
                the_link = link.Link(folder)
                box = []
                the_link.send('/chat', {'hello': 1}, lambda reply, error: box.append(
                    (reply, error, threading.current_thread() is threading.main_thread())))
                self.assertEqual(wait(the_link, box), ({'hello': 1}, None, True))
                with open(os.path.join(folder, link.LINK_FILE), 'w') as f:
                    json.dump({'port': server.server_address[1], 'token': 'wrong'}, f)
                self.assertEqual(the_link.call('/chat', {}), (None, link.WRONG_TOKEN))
        finally:
            server.shutdown()


@unittest.skipUnless(HAS_SDK, 'needs the anthropic library and Python 3.9+')
class Companion(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import anthropic
        import simmind_companion as companion
        cls.companion = companion
        cls.temp = tempfile.TemporaryDirectory()
        companion.USAGE_FILE = companion.Path(cls.temp.name) / 'usage.json'
        companion.LOG_FOLDER = companion.Path(cls.temp.name) / 'logs'
        cls.claude = serve(FakeClaude)
        companion._client = anthropic.Anthropic(api_key='test-key', max_retries=0,
                                                base_url='http://127.0.0.1:{}'.format(cls.claude.server_address[1]))
        companion._settings = dict(companion.DEFAULT_SETTINGS, backend='api')
        companion.Handler.token = 'tok'
        cls.server = serve(companion.Handler)
        with open(os.path.join(cls.temp.name, link.LINK_FILE), 'w') as f:
            json.dump({'port': cls.server.server_address[1], 'token': 'tok'}, f)
        cls.link = link.Link(cls.temp.name)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.claude.shutdown()
        cls.temp.cleanup()

    def setUp(self):
        del REQUESTS[:]
        del ANSWERS[:]
        self.companion._conversations.clear()
        self.companion._settings.update(daily_limit_usd=1.0, model='claude-opus-5-6')
        if self.companion.USAGE_FILE.exists():
            self.companion.USAGE_FILE.unlink()

    def ask(self, path, payload):
        box = []
        self.link.send(path, payload, lambda reply, error: box.append((reply, error)))
        return wait(self.link, box)

    def chat_payload(self, text):
        return {'sim': {'id': '42', 'name': 'Bea Bun', 'first_name': 'Bea', 'traits': ['Romantic'], 'mood': 'Happy',
                        'with_them': {'friendship': 40}},
                'speaker': {'id': '7', 'name': 'Max Bun', 'first_name': 'Max'}, 'text': text,
                'persona': 'A shy baker.', 'memory': ['Max: hi', 'Bea: hello'], 'actions': ['none', 'hug', 'talk']}

    def test_chat_keeps_one_growing_conversation(self):
        reply, error = self.ask('/chat', self.chat_payload('How was the bakery?'))
        self.assertIsNone(error)
        self.assertEqual((reply['say'], reply['action']), ('Hello!', 'hug'))
        reply, error = self.ask('/chat', self.chat_payload('Want to get dinner?'))
        self.assertIsNone(error)
        first, second = REQUESTS[0]['body'], REQUESTS[1]['body']
        self.assertEqual(first['model'], 'claude-opus-5-6')
        self.assertEqual(first['output_config']['effort'], 'low')
        self.assertEqual(first['output_config']['format']['schema']['properties']['action']['enum'],
                         ['none', 'hug', 'talk'])
        self.assertEqual(first['fallbacks'], 'default')
        self.assertIn('server-side-fallback-2026-07-01', REQUESTS[0]['beta'])
        self.assertNotIn('thinking', first)
        # Append-only: the second request starts with the whole first one, then Claude's full answer.
        self.assertEqual(second['messages'][0], first['messages'][0])
        self.assertEqual(second['messages'][1]['role'], 'assistant')
        self.assertEqual(second['messages'][1]['content'][0]['signature'], 'sig1')
        self.assertIn('A shy baker.', first['messages'][0]['content'])
        self.assertNotIn('A shy baker.', second['messages'][2]['content'])
        self.assertIn('Want to get dinner?', second['messages'][2]['content'])
        # 2,500 in and 600 out on Opus 5.6: $0.01 + $0.012
        self.assertAlmostEqual(self.companion.spent_today(), 0.044, places=4)

    def test_chat_offers_real_actions_and_returns_the_picked_ones(self):
        payload = self.chat_payload('Get ready, we are going out.')
        payload['choices'] = [{'id': 'c0', 'what': 'Yourself: change into your party clothes'},
                              {'id': 'o1', 'what': 'Mirror: admire self (2 m away)'}]
        ANSWERS.append(({'action': 'talk', 'do': ['c0', 'zz', 'c0'], 'say': "Give me a minute, I'll change.",
                         'friendship': 'better', 'romance': 'nonsense', 'feeling': 'playful'}, 'end_turn'))
        reply, error = self.ask('/chat', payload)
        self.assertIsNone(error)
        self.assertEqual(reply['do'], ['c0'])       # unknown ids and repeats are dropped
        self.assertEqual(reply['friendship'], 'better')
        self.assertNotIn('romance', reply)          # not one of the allowed changes
        self.assertEqual(reply['feeling'], 'playful')
        body = REQUESTS[0]['body']
        schema = body['output_config']['format']['schema']
        self.assertEqual(list(schema['properties']), ['action', 'do', 'say', 'friendship', 'romance', 'feeling'])
        self.assertEqual(schema['properties']['do']['items']['enum'], ['c0', 'o1'])
        self.assertIn('c0: Yourself: change into your party clothes', body['messages'][0]['content'])
        self.assertIn('Never say you are doing', body['system'][0]['text'] if isinstance(body['system'], list)
                      else body['system'])

    def test_a_sim_reacts_to_what_was_done_to_them(self):
        payload = self.chat_payload('passionate groping')
        payload['event'] = {'adult': True}
        reply, error = self.ask('/chat', payload)
        self.assertIsNone(error)
        text = REQUESTS[0]['body']['messages'][0]['content']
        self.assertIn('just did this to you, without saying a word: passionate groping', text)
        self.assertIn('never describe or name sexual acts', text)
        self.assertNotIn('says to you', text)

    def test_chat_without_choices_has_no_do(self):
        reply, error = self.ask('/chat', self.chat_payload('Hi'))
        self.assertIsNone(error)
        self.assertEqual(reply['do'], [])
        self.assertEqual(reply['feeling'], 'fine')
        schema = REQUESTS[0]['body']['output_config']['format']['schema']
        self.assertNotIn('do', schema['properties'])

    def stream(self, payload):
        events = []
        self.link.stream('/chat/stream', payload, lambda event, error: events.append((event, error)))
        end = time.time() + 20
        while time.time() < end and not (events and (events[-1][1] or events[-1][0].get('type') in
                                                       ('done', 'error'))):
            self.link.pump()
            time.sleep(0.01)
        return events

    def test_live_answer_comes_in_pieces(self):
        ANSWERS.append(({'action': 'hug', 'say': 'Oh, Max! I missed you. Did you \u2014 "really" \\ bake that?'},
                        'end_turn'))
        events = self.stream(self.chat_payload('I baked you a pie.'))
        kinds = [e['type'] for e, _ in events]
        self.assertEqual(kinds, ['action', 'line', 'line', 'line', 'done'])
        self.assertEqual(events[0][0]['action'], 'hug')
        self.assertEqual([e['text'] for e, _ in events if e['type'] == 'line'],
                         ['Oh, Max!', 'I missed you.', 'Did you \u2014 "really" \\ bake that?'])
        self.assertEqual(events[-1][0]['say'], 'Oh, Max! I missed you. Did you \u2014 "really" \\ bake that?')
        self.assertTrue(REQUESTS[0]['body']['stream'])
        self.assertEqual(REQUESTS[0]['body']['output_config']['format']['schema']['required'][:2], ['action', 'say'])
        # the conversation keeps the streamed answer whole, signature included
        kept = self.companion._conversations['42'][-1]['content']
        self.assertEqual([b.type for b in kept], ['thinking', 'text'])
        self.assertEqual(kept[0].signature, 'sig1')
        self.assertGreater(self.companion.spent_today(), 0)

    def test_live_answer_errors_reach_the_game(self):
        ANSWERS.append(({'action': 'none', 'say': ''}, 'refusal'))
        events = self.stream(self.chat_payload('Hi'))
        self.assertEqual(events[-1][0]['type'], 'error')
        self.assertIn('would not play', events[-1][0]['error'])
        self.companion._settings['daily_limit_usd'] = 0.0001
        self.companion.add_spending(1)
        events = self.stream(self.chat_payload('Hi'))
        self.assertIn('spending limit', events[-1][0]['error'])

    def test_haiku_has_no_server_fallback(self):
        self.companion._settings['model'] = 'claude-haiku-5-5'
        self.ask('/chat', self.chat_payload('Hi'))
        self.assertNotIn('fallbacks', REQUESTS[0]['body'])

    def test_refusal_and_cut_off_answers_become_messages(self):
        ANSWERS.append(({'say': '', 'action': 'none'}, 'refusal'))
        reply, error = self.ask('/chat', self.chat_payload('Hi'))
        self.assertIn('would not play', reply['error'])
        self.assertNotIn('42', self.companion._conversations)      # nothing kept from a refused turn
        ANSWERS.append(({'say': 'x', 'action': 'none'}, 'schema_enforcement_failed'))
        reply, _ = self.ask('/chat', self.chat_payload('Hi'))
        self.assertEqual(reply['say'], 'Hello!')                    # tried once more and got an answer
        self.assertEqual(len(REQUESTS), 3)

    def test_daily_limit(self):
        self.companion._settings['daily_limit_usd'] = 0.01
        self.ask('/chat', self.chat_payload('Hi'))
        reply, _ = self.ask('/chat', self.chat_payload('Hi again'))
        self.assertIn('spending limit', reply['error'])
        self.assertEqual(len(REQUESTS), 1)

    def test_furnish_and_new_sim(self):
        ANSWERS.append(({'say': 'A reading nook.', 'items': [{'kind': 'sofa', 'x': 1, 'z': 2, 'rotation': 90}]},
                        'end_turn'))
        reply, error = self.ask('/furnish', {'text': 'reading nook', 'kinds': ['sofa', 'rug'], 'funds': 5000,
                                             'free': False})
        self.assertIsNone(error)
        self.assertEqual(reply['items'][0]['kind'], 'sofa')
        schema = REQUESTS[0]['body']['output_config']['format']['schema']
        self.assertEqual(schema['properties']['items']['items']['properties']['kind']['enum'], ['sofa', 'rug'])
        ANSWERS.append(({'first_name': 'Gus', 'last_name': 'Grill', 'age': 'ELDER', 'gender': 'MALE',
                         'traits': ['Grumpy'], 'persona': 'Retired chef.'}, 'end_turn'))
        reply, error = self.ask('/newsim', {'text': 'grumpy chef', 'traits': ['Grumpy', 'Foodie']})
        self.assertEqual(reply['first_name'], 'Gus')

    def test_health_and_wrong_token(self):
        reply, error = self.link.call('/health', None)
        self.assertTrue(reply['ok'])
        self.assertEqual(reply['model'], 'claude-opus-5-6')
        bad = link.Link(self.temp.name)
        bad.find_link = lambda: (self.server.server_address[1], 'nope', 'test')
        self.assertEqual(bad.call('/chat', {}), (None, link.WRONG_TOKEN))

    def test_key_is_never_logged(self):
        self.ask('/chat', self.chat_payload('Hi'))
        text = (self.companion.LOG_FOLDER / 'companion.txt').read_text(encoding='utf-8')
        self.assertNotIn('test-key', text)
        self.assertNotIn('tok"', text)
        self.assertIn('about $', text)



    def test_mind_chooses_from_what_the_game_offers(self):
        ANSWERS.append(({'thought': 'I am starving.', 'choice': 'o1', 'say': '', 'goal': 'Get a snack'}, 'end_turn'))
        choices = [{'id': 'o0', 'what': 'Bed: sleep'}, {'id': 'o1', 'what': 'Fridge: grab snack'},
                   {'id': 'wait', 'what': 'Carry on'}]
        payload = mind_plan.mind_request({'name': 'Bea Bell', 'traits': ['Foodie']}, {'hunger': 12, 'energy': 80},
                                         ['watch tv'], [], choices, '', ['chose watch tv'], '', [])
        reply, error = self.link.call('/mind', payload)
        self.assertIsNone(error)
        self.assertEqual(mind_plan.clean_mind(reply, {'o0', 'o1', 'wait'})[:2], ('o1', 'I am starving.'))
        sent = REQUESTS[-1]['body']
        self.assertEqual(sent['model'], 'claude-haiku-5-5')       # the light model for everyday choices
        enum = sent['output_config']['format']['schema']['properties']['choice']['enum']
        self.assertEqual(enum, ['o0', 'o1', 'wait'])
        prompt = sent['messages'][0]['content']
        self.assertIn('hunger 12%', prompt)
        self.assertIn('o1: Fridge: grab snack', prompt)

    def test_household_thinks_together_in_one_call(self):
        ANSWERS.append(({'m0': {'thought': 'Shift soon.', 'choice': 'a1', 'say': '', 'goal': 'Get promoted'},
                         'm1': {'thought': 'Pip needs food.', 'choice': 'p2', 'say': '', 'goal': 'Care for Pip'},
                         'plan': 'Max works; Ana looks after Pip.'}, 'end_turn'))
        body = {'name': 'Bell', 'now': {'hour': 8}, 'plan': '', 'others': [{'name': 'Pip', 'age': 'TODDLER'}],
                'together': {'Max and Ana': {'romance': 60}},
                'members': [{'key': 'm0', 'name': 'Max', 'next_shift_starts_in_hours': 1.0,
                             'choices': [{'id': 'a1', 'what': 'Alone: get ready'}, {'id': 'wait', 'what': 'Carry on'}]},
                            {'key': 'm1', 'name': 'Ana',
                             'choices': [{'id': 'p2', 'what': 'With Pip: feed'}, {'id': 'wait', 'what': 'Carry on'}]}]}
        reply, error = self.link.call('/mind/household', body)
        self.assertIsNone(error)
        self.assertEqual(reply['m1']['choice'], 'p2')
        sent = REQUESTS[-1]['body']
        props = sent['output_config']['format']['schema']['properties']
        self.assertEqual(props['m0']['properties']['choice']['enum'], ['a1', 'wait'])
        self.assertEqual(props['m1']['properties']['choice']['enum'], ['p2', 'wait'])
        self.assertIn('plan', props)
        prompt = sent['messages'][0]['content']
        self.assertIn('next_shift_starts_in_hours', prompt)
        self.assertIn('p2: With Pip: feed', prompt)

    def test_offscreen_events_use_only_known_ids(self):
        ANSWERS.append(({'events': [{'type': 'friendship', 'who': 'm0', 'with': 'k0', 'change': 'better',
                                     'skill': '', 'feeling': 'fine', 'story': 'Max and Nia had lunch.'}],
                         'plan': 'Keep in touch with Nia.'}, 'end_turn'))
        body = {'name': 'Bell', 'hours': 24, 'members': [{'key': 'm0', 'name': 'Max', 'skills': {'Cooking': 3}}],
                'known': [{'key': 'k0', 'name': 'Nia', 'with': {'Max': {'friendship': 20}}}]}
        reply, error = self.link.call('/mind/offscreen', body)
        self.assertIsNone(error)
        self.assertEqual(reply['events'][0]['with'], 'k0')
        schema = REQUESTS[-1]['body']['output_config']['format']['schema']
        item = schema['properties']['events']['items']['properties']
        self.assertEqual(item['who']['enum'], ['m0'])
        self.assertEqual(item['with']['enum'], ['', 'm0', 'k0'])
        self.assertIn('pregnant', item['type']['enum'])
        self.assertIn('24 Sim hours', REQUESTS[-1]['body']['messages'][0]['content'])


@unittest.skipUnless(sys.version_info >= (3, 9) and os.name == 'posix', 'needs Python 3.9+ on Linux or Mac')
class ClaudeCodeBackend(unittest.TestCase):
    """The companion with a Claude Pro or Max plan: it runs the claude command, here a stand-in script."""

    @classmethod
    def setUpClass(cls):
        import simmind_companion as companion
        cls.companion = companion
        cls.temp = tempfile.TemporaryDirectory()
        folder = companion.Path(cls.temp.name)
        companion.USAGE_FILE = folder / 'usage.json'
        companion.LOG_FOLDER = folder / 'logs'
        cls.calls = folder / 'calls.jsonl'
        os.environ['FAKE_CLAUDE_LOG'] = str(cls.calls)
        fake = folder / 'claude'
        fake.write_text('#!/bin/sh\nexec "{}" "{}" "$@"\n'.format(sys.executable,
                                                                 os.path.join(HERE, 'fake_claude_code.py')))
        fake.chmod(0o755)
        cls.fake, cls.work = fake, folder / 'work'
        companion.Handler.token = 'tok'
        cls.server = serve(companion.Handler)
        with open(os.path.join(cls.temp.name, link.LINK_FILE), 'w') as f:
            json.dump({'port': cls.server.server_address[1], 'token': 'tok'}, f)
        cls.link = link.Link(cls.temp.name)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.temp.cleanup()
        for name in ('FAKE_CLAUDE', 'FAKE_CLAUDE_ANSWER', 'FAKE_CLAUDE_LOG'):
            os.environ.pop(name, None)

    def setUp(self):
        self.companion._conversations.clear()
        self.companion._settings = dict(self.companion.DEFAULT_SETTINGS, backend='claude_code',
                                        claude_code_path=str(self.fake))
        self.companion.WORK_FOLDER = self.work
        os.environ['FAKE_CLAUDE'] = 'ok'
        os.environ.pop('FAKE_CLAUDE_ANSWER', None)
        if self.calls.exists():
            self.calls.unlink()

    def runs(self):
        return [json.loads(line) for line in self.calls.read_text(encoding='utf-8').splitlines()]

    def stream(self, text, sim_id='42'):
        payload = Companion.chat_payload(None, text)
        payload['sim']['id'] = sim_id
        events = []
        self.link.stream('/chat/stream', payload, lambda event, error: events.append((event, error)))
        end = time.time() + 30
        while time.time() < end and not (events and (events[-1][1] or events[-1][0].get('type') in
                                                       ('done', 'error'))):
            self.link.pump()
            time.sleep(0.01)
        return events

    def test_claude_code_gets_the_real_actions_and_passes_back_do(self):
        payload = Companion.chat_payload(None, 'Join me for a drink?')
        payload['choices'] = [{'id': 'o3', 'what': 'Bar venue: make drink: wild berry juice (3 m from you)'},
                              {'id': 'o4', 'what': 'Chair dining: sit (8 m from you, 1 m from Max)'}]
        os.environ['FAKE_CLAUDE_ANSWER'] = json.dumps({'action': 'talk', 'do': ['o3', 'o4'], 'say': 'Love to.'})
        events = []
        self.link.stream('/chat/stream', payload, lambda event, error: events.append((event, error)))
        end = time.time() + 30
        while time.time() < end and not (events and events[-1][0] and events[-1][0].get('type') == 'done'):
            self.link.pump()
            time.sleep(0.01)
        self.assertEqual(events[-1][0]['do'], ['o3', 'o4'])
        run = self.runs()[0]
        schema = json.loads(run['argv'][run['argv'].index('--json-schema') + 1])
        self.assertEqual(schema['properties']['do']['items']['enum'], ['o3', 'o4'])
        self.assertIn('o4: Chair dining: sit (8 m from you, 1 m from Max)', run['prompt'])

    def test_live_answer_through_claude_code(self):
        events = self.stream('Hello!')
        self.assertEqual([e['type'] for e, _ in events], ['action', 'line', 'line', 'done'])
        self.assertEqual([e['text'] for e, _ in events if e['type'] == 'line'], ['Hi there.', 'How are you?'])
        run = self.runs()[0]
        argv = run['argv']
        self.assertEqual(argv[0], '-p')
        self.assertEqual(argv[argv.index('--tools') + 1], '')            # no tools at all
        self.assertIn('--no-session-persistence', argv)
        self.assertIn('--json-schema', argv)
        self.assertIn('Hello!', run['prompt'])
        self.assertEqual(run['cwd'], str(self.companion.WORK_FOLDER))
        self.assertEqual(self.companion.spent_today(), 0)                # the plan is not charged per answer

    def test_conversation_carries_on(self):
        self.stream('Hello!')
        self.stream('What did I just say?')
        second = self.runs()[1]['prompt']
        self.assertIn('Earlier in this conversation', second)
        self.assertIn('Hello!', second)
        self.assertIn('Hi there. How are you?', second)
        self.assertIn('What did I just say?', second)

    def test_structured_output_as_a_tool(self):
        os.environ['FAKE_CLAUDE'] = 'tool'
        events = self.stream('Hi')
        self.assertEqual(events[0][0], {'type': 'action', 'action': 'hug'})
        self.assertEqual(events[-1][0]['say'], 'Hi there. How are you?')

    def test_plan_problems_become_plain_messages(self):
        os.environ['FAKE_CLAUDE'] = 'error'
        self.assertIn('usage limit', self.stream('Hi')[-1][0]['error'])
        os.environ['FAKE_CLAUDE'] = 'crash'
        self.assertIn('not signed in', self.stream('Hi')[-1][0]['error'])

    def test_mind_through_claude_code(self):
        os.environ['FAKE_CLAUDE_ANSWER'] = json.dumps({'thought': 'Bed.', 'choice': 'o0', 'say': '', 'goal': 'Rest'})
        payload = mind_plan.mind_request({'name': 'Bea'}, {'energy': 5}, [], [], [{'id': 'o0', 'what': 'Bed: sleep'}],
                                         '', [], '', [])
        reply, error = self.link.call('/mind', payload)
        self.assertIsNone(error)
        self.assertEqual(reply['choice'], 'o0')
        argv = self.runs()[0]['argv']
        self.assertEqual(argv[argv.index('--model') + 1], 'haiku')

    def test_link_file_goes_outside_documents_and_the_game_reads_it(self):
        companion = self.companion
        with tempfile.TemporaryDirectory() as folder:
            shared = os.path.join(folder, 'AppData', 'SimMind')
            mods = companion.Path(folder) / 'Mods'
            mods.mkdir()
            old = os.environ['SIMMIND_LINK_FOLDER']
            os.environ['SIMMIND_LINK_FOLDER'] = shared
            try:
                companion._settings['mods_folder'] = str(mods)
                self.assertIn(str(mods), companion.where_to_copy())
                path = companion.tell_the_game(5, 'secret')
                self.assertEqual(str(path), os.path.join(shared, 'companion_link.json'))
                self.assertFalse((mods / 'companion_link.json').exists())      # nothing written near the mod
                self.assertEqual(link.Link(str(mods)).read_link(), (5, 'secret'))
                (mods / 'SimMind').mkdir()
                (mods / 'SimMind' / 'SimMind.ts4script').write_bytes(b'x')
                self.assertEqual(companion.find_mod_folders(str(mods)), [mods / 'SimMind'])
                self.assertFalse((mods / 'SimMind' / 'companion_link.json').exists())
                os.environ['SIMMIND_LINK_FOLDER'] = os.path.join(folder, 'blocked')
                open(os.path.join(folder, 'blocked'), 'w').close()                # a file where the folder should be
                self.assertIsNone(companion.tell_the_game(6, 't'))               # logged, no crash
            finally:
                os.environ['SIMMIND_LINK_FOLDER'] = old

    def test_furnish_and_status(self):
        os.environ['FAKE_CLAUDE_ANSWER'] = json.dumps({'say': 'Cozy.', 'items': [
            {'kind': 'sofa', 'x': 1, 'z': 1, 'rotation': 0}]})
        reply, error = self.link.call('/furnish', {'text': 'nook', 'kinds': ['sofa'], 'funds': 100, 'free': False})
        self.assertIsNone(error)
        self.assertEqual(reply['items'][0]['kind'], 'sofa')
        health, _ = self.link.call('/health', None)
        self.assertEqual(health['backend'], 'claude_code')
        self.assertIn('Claude plan', health['status_line'])


if __name__ == '__main__':
    unittest.main()
