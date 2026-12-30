"""Status and help: is the companion app running, which Claude model it uses, what was spent today, and the
mod's own switches."""
from sim_mind import game, link, logbook, settings, ui

HELP = ('How to use Sim Mind\n'
        '- Click any Sim: "Sim Mind: Talk with Claude". Claude answers as that Sim and acts it out.\n'
        '- "Give this Sim a personality" tells Claude who they are.\n'
        '- Click your own Sim: "Furnish around here" or "Make a new Sim".\n'
        'Cheat console (Ctrl+Shift+C): simmind.say <text> talks to the Sim your Sim last talked with, '
        'simmind.undo takes back the last furnishing, simmind.report writes the health report, '
        'simmind.check tests the line to the companion app.')


@game.guarded
def show():
    def checked(reply, error):
        if error:
            status = error
        else:
            status = str(reply.get('status_line') or '') or (
                'The companion app is running. Model: {}. Spent today: about ${:.2f} of your ${:.2f} limit.'.format(
                    reply.get('model', '?'), float(reply.get('spent_today', 0)), float(reply.get('daily_limit', 0))))
        _window(status)
    if game.LINK.read_link()[0] is None:
        _window(link.NO_LINK)
    else:
        game.LINK.send('/health', None, checked)


def _window(status):
    options = [
        ('free', 'Furniture: {}'.format('free (press to make it cost money)' if settings.free_furniture()
                                        else 'household pays (press to make it free)')),
        ('keep', 'After each answer: {}'.format('keep talking (press to stop)' if settings.keep_talking()
                                                else 'stop (press to keep talking)')),
        ('report', 'Write the health report'),
        ('close', 'Close'),
    ]

    def picked(key):
        if key == 'free':
            settings.set_value('free_furniture', not settings.free_furniture())
            _window(status)
        elif key == 'keep':
            settings.set_value('keep_talking', not settings.keep_talking())
            _window(status)
        elif key == 'report':
            logbook.BOOK.write_report()
            ui.tell('Sim Mind health report', logbook.BOOK.short() + '\n\nThe full report is report.txt in the '
                    'logs folder inside Mods\\SimMind.')
    ui.ask('Sim Mind ' + game.VERSION, status + '\n\n' + HELP, options, picked)
