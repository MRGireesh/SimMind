"""The mod's own log: what it did, what the game refused, and every error.

Plain Python with no game imports, so the tests can check it. Three files go in a "logs" folder next to the
mod:

- events.txt   Everything the mod did, in order: talks, replies, acting, furnishing, new Sims, saving and loading.
- problems.txt Only warnings and errors. Each one comes with the 15 events before it, so it can be read alone.
- report.txt   A short health report: counts, every kind of problem with how often it happened, and a verdict.
               Rewritten when the game saves, and on demand from the menu or with the command simmind.report.

A log must never break the game, so nothing here raises.
"""
import collections
import os
import sys
import time
import traceback

VERSION = '?'
MAX_BYTES = 1000000         # a file past this size moves to <name>.old
CONTEXT = 15                # events kept with each problem

# Kinds of event. The report counts each one.
KINDS = ('session', 'link', 'talk', 'act', 'feel', 'build', 'sim', 'save', 'check', 'game', 'cost', 'info', 'life')


class Logbook(object):

    def __init__(self, folder=None, clock=None, writer=None):
        self.folder = folder
        self.clock = clock or (lambda: None)        # Sim minutes, when the game is running
        self.writer = writer                        # tests: a function(file name, text)
        self.recent = collections.deque(maxlen=200)
        self.counts = collections.Counter()
        self.problems = collections.OrderedDict()   # (level, kind, first words) -> [count, first, last]
        self.checks = collections.OrderedDict()     # name -> [passed, failed, last detail]
        self.acts = collections.Counter()           # played, fallback, refused, time limit
        self.started = time.strftime('%Y-%m-%d %H:%M:%S')
        self.header_written = False

    # ---- writing ---------------------------------------------------------------------------

    def _stamp(self):
        minutes = None
        try:
            minutes = self.clock()
        except Exception:
            pass
        sim_time = ''
        if minutes is not None:
            day, rest = divmod(int(minutes), 24 * 60)
            sim_time = ' [day {} {:02d}:{:02d}]'.format(day, rest // 60, rest % 60)
        return time.strftime('%H:%M:%S') + sim_time

    def _write(self, name, text):
        try:
            if self.writer is not None:
                self.writer(name, text)
                return
            if not self.folder:
                return
            os.makedirs(self.folder, exist_ok=True)
            path = os.path.join(self.folder, name)
            if os.path.exists(path) and os.path.getsize(path) > MAX_BYTES:
                os.replace(path, path + '.old')
            with open(path, 'a', encoding='utf-8') as f:
                f.write(text)
        except Exception:
            pass

    def _header(self):
        if self.header_written:
            return
        self.header_written = True
        line = '\n===== Sim Mind {} started {} (Python {}) =====\n'.format(
            VERSION, self.started, '.'.join(str(n) for n in sys.version_info[:3]))
        self._write('events.txt', line)
        self._write('problems.txt', line)

    def event(self, kind, text):
        try:
            self._header()
            kind = kind if kind in KINDS else 'info'
            self.counts[kind] += 1
            line = '{} {:<7} {}'.format(self._stamp(), kind.upper(), text)
            self.recent.append(line)
            self._write('events.txt', line + '\n')
        except Exception:
            pass

    def _problem(self, level, kind, text, details=''):
        try:
            self._header()
            self.counts[level] += 1
            key = (level, kind, ' '.join(str(text).split()[:6]))
            entry = self.problems.get(key)
            now = self._stamp()
            if entry is None:
                self.problems[key] = [1, now, now, str(text)]
            else:
                entry[0] += 1
                entry[2] = now
            line = '{} {:<7} {}'.format(now, level.upper(), text)
            before = list(self.recent)[-CONTEXT:]
            self.recent.append(line)
            self._write('events.txt', line + '\n' + (details + '\n' if details else ''))
            block = [line]
            if details:
                block.append(details.rstrip())
            if before:
                block.append('  What happened just before:')
                block.extend('    ' + b for b in before)
            self._write('problems.txt', '\n'.join(block) + '\n\n')
        except Exception:
            pass

    def warn(self, kind, text):
        self._problem('warning', kind, text)

    def error(self, where, exc=True):
        """Call inside an except block. Records the error with its traceback."""
        details = traceback.format_exc() if exc else ''
        if details.strip() == 'NoneType: None':
            details = ''
        self._problem('error', 'error', 'in ' + str(where), details)

    def check(self, name, ok, detail=''):
        """An expectation about the mod's own work, such as 'the reply arrived'."""
        try:
            entry = self.checks.setdefault(name, [0, 0, ''])
            entry[0 if ok else 1] += 1
            entry[2] = detail
            if ok:
                self.event('check', 'ok: {} {}'.format(name, detail).rstrip())
            else:
                self.warn('check', 'failed: {} {}'.format(name, detail).rstrip())
        except Exception:
            pass

    def act(self, outcome, text):
        """How one piece of acting went: played, fallback, refused or time limit."""
        self.acts[outcome] += 1
        if outcome in ('played', 'fallback'):
            self.event('act', text)
        else:
            self.warn('act', text)

    # ---- the report ------------------------------------------------------------------------

    def verdict(self):
        errors, warnings = self.counts['error'], self.counts['warning']
        failed = sum(entry[1] for entry in self.checks.values())
        if errors:
            return 'Errors: something in the mod broke. Please send problems.txt.'
        if failed or self.acts['refused'] or self.acts['time limit']:
            return 'Working, with problems: some replies or acting did not go as planned. See the list below.'
        if warnings:
            return 'Working, with warnings.'
        return 'Working: no problems recorded.'

    def report(self, extra=()):
        lines = ['SIM MIND HEALTH REPORT', 'Mod version {}, session started {}, written {}'.format(
            VERSION, self.started, time.strftime('%Y-%m-%d %H:%M:%S')), '', self.verdict(), '']
        lines.extend(extra)
        if extra:
            lines.append('')
        total = sum(self.acts.values())
        if total:
            lines.append('Acting: {} in all. {} played, {} played a fallback, {} refused, {} stopped by the time '
                         'limit.'.format(total, self.acts['played'], self.acts['fallback'], self.acts['refused'],
                                         self.acts['time limit']))
        if self.checks:
            lines.append('Checks:')
            for name, (passed, failed, detail) in self.checks.items():
                lines.append('  {}: {} ok, {} failed{}'.format(name, passed, failed,
                                                               ' (last: {})'.format(detail) if failed else ''))
        if self.problems:
            lines.append('Problems, most frequent first:')
            ranked = sorted(self.problems.items(), key=lambda item: -item[1][0])
            for (level, kind, _), (count, first, last, text) in ranked[:30]:
                lines.append('  {} x{} {}: {} (first {}, last {})'.format(level, count, kind, text[:160], first, last))
        counted = ', '.join('{} {}'.format(n, k) for k, n in self.counts.items() if k in KINDS)
        if counted:
            lines.append('Events: ' + counted)
        return '\n'.join(lines) + '\n'

    def write_report(self, extra=()):
        text = self.report(extra)
        try:
            if self.writer is not None:
                self.writer('report.txt', text)
            elif self.folder:
                os.makedirs(self.folder, exist_ok=True)
                with open(os.path.join(self.folder, 'report.txt'), 'w', encoding='utf-8') as f:
                    f.write(text)
        except Exception:
            pass
        return text

    def short(self):
        """A few lines for a notification in the game."""
        lines = [self.verdict()]
        total = sum(self.acts.values())
        if total:
            lines.append('Acting: {} played, {} refused.'.format(self.acts['played'] + self.acts['fallback'],
                                                                   self.acts['refused'] + self.acts['time limit']))
        if self.counts['error'] or self.counts['warning']:
            lines.append('{} errors, {} warnings.'.format(self.counts['error'], self.counts['warning']))
        return '\n'.join(lines)


BOOK = Logbook()


def event(kind, text):
    BOOK.event(kind, text)


def warn(kind, text):
    BOOK.warn(kind, text)


def error(where):
    BOOK.error(where)


def check(name, ok, detail=''):
    BOOK.check(name, ok, detail)


def act(outcome, text):
    BOOK.act(outcome, text)
