"""The windows and cards the player sees: a text box to type in, speech cards and plain messages."""
from distributor.shared_messages import IconInfoData
from sims4.collections import AttributeDict
from sims4.localization import LocalizationHelperTuning
from ui.ui_dialog import UiDialog, UiDialogOk, UiDialogResponse
from ui.ui_dialog_generic import UiDialogTextInputOkCancel
from ui.ui_dialog_notification import UiDialogNotification

from sim_mind import game

BOX_NAME = 'sim_mind_text'
MAX_TYPED = 600
FIRST_RESPONSE = 52000


def raw(text):
    return LocalizationHelperTuning.get_raw_text(text)


def _fixed(text):
    localized = raw(text)
    return lambda *_, **__: localized


def _icon(sim_info):
    return IconInfoData(obj_instance=sim_info) if sim_info is not None else None


class _TextBox(object):
    """One text box in a dialog. The game only needs these few things from a tuned text input."""
    sort_order = 0
    min_length = None

    def __init__(self, hint):
        self.hint = hint

    def build_msg(self, dialog, msg, name, *_, **__):
        box = msg.text_input.add()
        box.text_input_name = name
        for field, value in (('max_length', MAX_TYPED), ('min_length', 1), ('check_profanity', False),
                             ('height', 60)):
            try:
                setattr(box, field, value)
            except Exception:
                pass
        try:
            box.default_text = dialog._build_localized_string_msg(raw(self.hint))
        except Exception:
            pass
        return box


def type_text(title, body, hint, done, portrait=None, button='Send'):
    """A window with a text box. Calls done(text) when sent, done(None) when cancelled. Never raises."""
    dialog = UiDialogTextInputOkCancel.TunableFactory().default(
        game.active_sim(), title=_fixed(title), text=_fixed(body), text_ok=_fixed(button),
        text_cancel=_fixed('Cancel'), text_inputs=AttributeDict({BOX_NAME: _TextBox(hint)}),
        is_special_dialog=False)

    @game.guarded
    def answered(shown):
        typed = (getattr(shown, 'text_input_responses', None) or {}).get(BOX_NAME)
        done(' '.join(typed.split()) if shown.accepted and typed and typed.strip() else None)

    dialog.add_listener(answered)
    dialog.show_dialog(icon_override=_icon(portrait))


def tell(title, body, portrait=None, done=None):
    dialog = UiDialogOk.TunableFactory().default(
        game.active_sim(), title=_fixed(title), text=_fixed(body), text_ok=_fixed('OK'), is_special_dialog=False)
    if done is not None:
        dialog.add_listener(lambda _: done())
    dialog.show_dialog(icon_override=_icon(portrait))


def ask(title, body, options, done, portrait=None):
    """Several buttons. Calls done(key), or done(None) if the window is closed."""
    dialog = UiDialog.TunableFactory().default(game.active_sim(), title=_fixed(title), text=_fixed(body))
    dialog.set_responses([
        UiDialogResponse(sort_order=index, dialog_response_id=FIRST_RESPONSE + index, text=_fixed(label),
                         ui_request=UiDialogResponse.UiDialogUiRequest.NO_REQUEST)
        for index, (_, label) in enumerate(options)])

    @game.guarded
    def answered(shown):
        index = (shown.response if shown.response is not None else -1) - FIRST_RESPONSE
        done(options[index][0] if 0 <= index < len(options) else None)

    dialog.add_listener(answered)
    dialog.show_dialog(icon_override=_icon(portrait))


def card(title, body, portrait=None, speech=False):
    """A card at the side of the screen that never stops the game."""
    kinds = UiDialogNotification.UiDialogNotificationVisualType
    dialog = UiDialogNotification.TunableFactory().default(
        None, title=_fixed(title), text=_fixed(body),
        visual_type=kinds.SPEECH if speech else kinds.INFORMATION,
        urgency=UiDialogNotification.UiDialogNotificationUrgency.DEFAULT,
        information_level=UiDialogNotification.UiDialogNotificationLevel.PLAYER,
        expand_behavior=UiDialogNotification.UiDialogNotificationExpandBehavior.FORCE_EXPAND)
    dialog.show_dialog(icon_override=_icon(portrait))
