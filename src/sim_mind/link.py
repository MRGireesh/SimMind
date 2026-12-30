"""The line from the game to the companion app on the same PC. Plain Python with no game imports.

The game must never wait on the network, so every request runs on a background thread. Its answer waits in a
queue until the game's own thread picks it up with pump(), and only then does anything touch the game.

The companion app writes companion_link.json when it starts: the port it listens on and a random token. It
writes it to %LOCALAPPDATA%\\SimMind, never into Documents, because Windows security (Controlled folder access)
often stops other programs from writing there. The game only reads it. An older companion's copy in the mod's
own folder is still read as a fallback. Only programs that can read that file can talk to the companion, and it
only listens on this PC.
"""
import http.client
import json
import os
import queue
import socket
import threading
import time

LINK_FILE = 'companion_link.json'


def shared_folder():
    """Where the companion leaves companion_link.json: outside Documents, the same rule as in the companion."""
    chosen = os.environ.get('SIMMIND_LINK_FOLDER')
    if chosen:
        return chosen
    local = os.environ.get('LOCALAPPDATA')
    if local:
        return os.path.join(local, 'SimMind')
    return os.path.join(os.path.expanduser('~'), '.simmind')
TIMEOUT = 120               # seconds; Claude can take a while to think
MAX_WAITING = 6
WORKERS = 3             # answers fetched at once, so a talk never waits behind a Sim's own choice

NOT_RUNNING = ('The Sim Mind companion app is not running. Start it with start_companion.bat'
               ', leave its window open, then try again.')
NO_LINK = ('The companion app has not been started yet, so the game does not know where to find it. '
           'Start it with start_companion.bat, then try again.')
WRONG_TOKEN = 'The companion app did not accept the game. Close it, start it again, then try again.'
TOO_SLOW = 'Claude took too long to answer. Try again in a moment.'
TRIES = 3                   # a refused connection is tried again, reading the link file afresh each time
RETRY_WAIT = 1.0


def describe(problem):
    """A short, exact description of a socket error, with its Windows error number when there is one."""
    number = getattr(problem, 'winerror', None) or getattr(problem, 'errno', None)
    text = getattr(problem, 'strerror', None) or str(problem) or type(problem).__name__
    return '{}{}: {}'.format(type(problem).__name__, ' {}'.format(number) if number else '', text)


class Link(object):

    def __init__(self, folder, log=None):
        self.folder = folder
        self.log = log or (lambda kind, text: None)
        self.jobs = queue.Queue()
        self.done = queue.Queue()
        self.waiting = 0
        self.lock = threading.Lock()
        self.threads = []

    # ---- the game's side -------------------------------------------------------------------

    def send(self, path, payload, on_done):
        """on_done(reply, error) runs later on the game thread, from pump(). Never raises."""
        with self.lock:
            if self.waiting >= MAX_WAITING:
                self.done.put((on_done, None, 'Claude is still answering earlier messages. Wait a moment.'))
                return False
            self.waiting += 1
        self.jobs.put((path, payload, on_done, False))
        self._start()
        return True

    def stream(self, path, payload, on_event):
        """For answers that come in pieces. on_event(event, error) runs on the game thread for each piece as it
        arrives: event dicts with a 'type', ending with 'done' or 'error'; or (None, message) if the link failed.
        Never raises."""
        with self.lock:
            if self.waiting >= MAX_WAITING:
                self.done.put((on_event, None, 'Claude is still answering earlier messages. Wait a moment.'))
                return False
            self.waiting += 1
        self.jobs.put((path, payload, on_event, True))
        self._start()
        return True

    def pump(self, limit=10):
        """Runs finished callbacks. Call from the game thread only. Returns how many ran."""
        ran = 0
        while ran < limit:
            try:
                on_done, reply, error = self.done.get_nowait()
            except queue.Empty:
                break
            ran += 1
            try:
                on_done(reply, error)
            except Exception:
                self.log('error', 'a callback failed')
        return ran

    def busy(self):
        return self.waiting > 0

    # ---- the background thread -------------------------------------------------------------

    def _start(self):
        with self.lock:
            self.threads = [t for t in self.threads if t.is_alive()]
            if len(self.threads) >= min(WORKERS, max(1, self.waiting)):
                return
            thread = threading.Thread(target=self._work, name='SimMindLink', daemon=True)
            self.threads.append(thread)
        thread.start()

    def _work(self):
        while True:
            path, payload, on_done, streaming = self.jobs.get()
            try:
                if streaming:
                    reply, error = self.call(path, payload, lambda event: self.done.put((on_done, event, None)))
                    if reply is None and error is None:     # the pieces already went out
                        with self.lock:
                            self.waiting = max(0, self.waiting - 1)
                        continue
                else:
                    reply, error = self.call(path, payload)
            except Exception as problem:     # never let the thread die
                reply, error = None, 'Something went wrong: {!r}'.format(problem)
            with self.lock:
                self.waiting = max(0, self.waiting - 1)
            self.done.put((on_done, reply, error))

    def _lines(self, response, on_line):
        ended = False
        while True:
            line = response.readline()
            if not line:
                break
            try:
                event = json.loads(line.decode('utf-8'))
            except ValueError:
                continue
            if isinstance(event, dict):
                on_line(event)
                ended = event.get('type') in ('done', 'error')
                if ended:
                    break
        if ended:
            return None, None
        return None, 'The companion app stopped before the answer was finished. Try again.'

    def find_link(self):
        """(port, token, path of the file) from the newest link file, or (None, None, None)."""
        found = []
        for folder in (shared_folder(), self.folder):
            path = os.path.join(folder, LINK_FILE)
            try:
                with open(path, encoding='utf-8') as f:
                    data = json.load(f)
                found.append((os.path.getmtime(path), int(data['port']), str(data['token']), path))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        if not found:
            return None, None, None
        _, port, token, path = max(found)
        return port, token, path

    def read_link(self):
        port, token, _ = self.find_link()
        return port, token

    def check(self):
        """One plain line on whether the game can reach the companion, with the exact error if not. Blocking."""
        port, token, path = self.find_link()
        if port is None:
            return 'No link file found in {} or {}.'.format(shared_folder(), self.folder)
        reply, error = self.call('/health', None, timeout=5, tries=1)     # runs on the game's thread: keep it short
        if error:
            return 'Link file {} says port {}. {}'.format(path, port, error)
        return 'Connected to the companion {} on port {} (link file {}).'.format(reply.get('version', '?'), port, path)

    def call(self, path, payload, on_line=None, timeout=TIMEOUT, tries=TRIES):
        """(reply dict, None) or (None, a message for the player). Blocking: background thread only.
        With on_line, the answer is read one JSON line at a time and each goes to on_line as it arrives;
        then (None, None) means every line went out and the last one was 'done' or 'error'."""
        problem = None
        started = []
        if on_line is not None:
            user_on_line = on_line

            def on_line(event):
                started.append(True)
                user_on_line(event)
        for attempt in range(tries):
            port, token, where = self.find_link()
            if port is None:
                return None, NO_LINK
            try:
                return self._call_once(port, token, path, payload, on_line, timeout)
            except (ConnectionRefusedError, ConnectionResetError, ConnectionAbortedError) as refused:
                problem = refused
            except (socket.timeout, TimeoutError):
                self.log('link', 'companion timed out ({}, port {})'.format(path, port))
                return None, TOO_SLOW
            except OSError as other:
                problem = other
            if started:     # part of the answer already reached the game: asking again would repeat it
                self.log('link', 'the companion stopped mid-answer ({}): {}'.format(path, describe(problem)))
                return None, 'The companion app stopped before the answer was finished. Try again.'
            self.log('link', 'could not reach the companion ({}): port {} from {}, try {} of {}: {}'.format(
                path, port, where, attempt + 1, tries, describe(problem)))
            if attempt + 1 < tries:
                time.sleep(RETRY_WAIT)
        return None, '{} (The game read port {} from {} and got {}.)'.format(NOT_RUNNING, port, where,
                                                                             describe(problem))

    def _call_once(self, port, token, path, payload, on_line, timeout):
        """One request. Connection errors are raised for call() to retry; anything else becomes the answer."""
        body = json.dumps(payload or {}).encode('utf-8')
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
        try:
            connection.request('POST' if payload is not None else 'GET', path, body=body if payload is not None
                               else None, headers={'Content-Type': 'application/json', 'X-SimMind-Token': token})
            response = connection.getresponse()
            if on_line is not None and response.status == 200:
                return self._lines(response, on_line)
            data = response.read()
        finally:
            connection.close()
        if response.status == 401:
            return None, WRONG_TOKEN
        try:
            reply = json.loads(data.decode('utf-8'))
        except ValueError:
            return None, 'The companion app sent an answer the game could not read.'
        if response.status != 200:
            return None, str((reply or {}).get('error') or 'The companion app answered {}.'.format(response.status))
        return reply, None
