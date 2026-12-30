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

    def read_link(self):
        for folder in (shared_folder(), self.folder):
            try:
                with open(os.path.join(folder, LINK_FILE), encoding='utf-8') as f:
                    data = json.load(f)
                return int(data['port']), str(data['token'])
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None, None

    def call(self, path, payload, on_line=None):
        """(reply dict, None) or (None, a message for the player). Blocking: background thread only.
        With on_line, the answer is read one JSON line at a time and each goes to on_line as it arrives;
        then (None, None) means every line went out and the last one was 'done' or 'error'."""
        port, token = self.read_link()
        if port is None:
            return None, NO_LINK
        body = json.dumps(payload or {}).encode('utf-8')
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=TIMEOUT)
        try:
            connection.request('POST' if payload is not None else 'GET', path, body=body if payload is not None
                               else None, headers={'Content-Type': 'application/json', 'X-SimMind-Token': token})
            response = connection.getresponse()
            if on_line is not None and response.status == 200:
                return self._lines(response, on_line)
            data = response.read()
        except (ConnectionRefusedError, ConnectionResetError):
            self.log('link', 'companion not running ({})'.format(path))
            return None, NOT_RUNNING
        except (socket.timeout, TimeoutError):
            self.log('link', 'companion timed out ({})'.format(path))
            return None, TOO_SLOW
        except OSError as problem:
            self.log('link', 'companion unreachable ({}): {!r}'.format(path, problem))
            return None, NOT_RUNNING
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
