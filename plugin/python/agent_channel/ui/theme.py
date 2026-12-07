"""Design tokens, Qt5/Qt6 pya compatibility helpers, and stylesheets for Dock UI v3."""

from __future__ import annotations

import pya

CHAT_FONT_FAMILY = "Microsoft YaHei UI"
CHAT_FONT_QSS = "'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif"
CHAT_MONO_FACE = "Cascadia Code"

ROOT_QSS = """
QWidget#agentChannelRoot {
  background: #F7F6F2;
  color: #18181B;
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
  font-size: 14px;
}
QWidget#agentChannelRoot QLabel, QWidget#agentChannelRoot QPushButton,
QWidget#agentChannelRoot QPlainTextEdit, QWidget#agentChannelRoot QLineEdit,
QWidget#agentChannelRoot QMenu {
  font-family: 'Microsoft YaHei UI', 'Microsoft YaHei', 'Segoe UI', sans-serif;
}
QFrame#headerBar {
  background: #F7F6F2;
  border: none;
  border-bottom: 1px solid #E6E3DA;
}
QPushButton#statusPill {
  background: transparent;
  border: none;
  border-radius: 7px;
  padding: 3px 6px;
  color: #52525B;
  font-size: 12px;
  text-align: left;
}
QPushButton#statusPill:hover { background: #EAE7DF; }
QLabel#layoutBadge {
  color: #71717A;
  font-size: 12px;
  background: #ECEAE3;
  border-radius: 6px;
  padding: 2px 7px;
}
QPushButton#ghostBtn {
  background: transparent;
  border: 1px solid #DDD9CE;
  border-radius: 7px;
  padding: 3px 9px;
  color: #3F3F46;
  min-height: 24px;
  font-size: 12px;
}
QPushButton#ghostBtn:hover { background: #ECEAE3; }
QScrollArea#chatFeed {
  background: #F7F6F2;
  border: none;
}
QWidget#chatFeedInner {
  background: #F7F6F2;
}
QFrame#emptyState {
  background: #F7F6F2;
  border: none;
}
QLabel#emptyTitle {
  color: #18181B;
  font-size: 19px;
  font-weight: 600;
}
QLabel#emptyHint {
  color: #71717A;
  font-size: 13px;
}
QPushButton#chipBtn {
  background: #FFFFFF;
  border: 1px solid #E4E1D8;
  border-radius: 12px;
  padding: 6px 12px;
  color: #27272A;
  min-height: 30px;
  font-size: 13px;
}
QPushButton#chipBtn:hover { background: #F1EFE8; border-color: #D4CFC3; }
QFrame#composerBox {
  background: #FFFFFF;
  border: 1px solid #E2DFD6;
  border-radius: 14px;
}
QPlainTextEdit#composerInput, QLineEdit#composerInput {
  background: transparent;
  border: none;
  color: #18181B;
  font-size: 14px;
  padding: 6px 8px;
}
QPushButton#attachBtn {
  background: #F3F1EB;
  border: none;
  border-radius: 8px;
  min-width: 30px;
  max-width: 34px;
  min-height: 30px;
  max-height: 32px;
  color: #27272A;
  font-size: 18px;
  font-weight: 600;
}
QPushButton#attachBtn:hover { background: #E7E4DC; }
QPushButton#pillBtn {
  background: #F3F1EB;
  border: none;
  border-radius: 8px;
  padding: 4px 10px;
  min-height: 30px;
  max-height: 32px;
  color: #27272A;
  font-size: 12px;
  text-align: left;
}
QPushButton#pillBtn:hover { background: #E7E4DC; }
QPushButton#sendBtn {
  background: #2563EB;
  color: #FFFFFF;
  border: none;
  border-radius: 8px;
  padding: 5px 14px;
  font-weight: 600;
  min-height: 30px;
  max-height: 32px;
  min-width: 52px;
  font-size: 13px;
}
QPushButton#sendBtn:hover { background: #1D4ED8; }
QPushButton#stopBtn {
  background: #DC2626;
  color: #FFFFFF;
  border: none;
  border-radius: 8px;
  min-width: 32px;
  max-width: 32px;
  min-height: 30px;
  max-height: 32px;
  font-size: 14px;
  font-weight: 700;
}
QPushButton#stopBtn:hover { background: #B91C1C; }
QPushButton#selChip {
  background: #EFF6FF;
  border: 1px solid #BFDBFE;
  border-radius: 8px;
  padding: 2px 8px;
  color: #1D4ED8;
  font-size: 12px;
}
QPushButton#fileChip {
  background: #EEF2FF;
  border: 1px solid #C7D2FE;
  border-radius: 8px;
  padding: 2px 8px;
  color: #1E40AF;
  font-size: 12px;
}
QFrame#pickerPopup {
  background: #FFFFFF;
  border: 1px solid #DDD9CE;
  border-radius: 14px;
}
QLabel#pickerHeading {
  color: #8A8578;
  font-size: 11px;
  padding: 2px 4px 4px 4px;
}
QFrame#pickerSplit {
  background: #E6E3DA;
  border: none;
  max-width: 1px;
  min-width: 1px;
}
QPushButton#pickerRow, QPushButton#pickerEffort {
  background: transparent;
  border: none;
  border-radius: 8px;
  text-align: left;
  padding: 6px 10px;
  font-size: 13px;
  min-height: 30px;
  color: #18181B;
}
QPushButton#pickerRow:hover, QPushButton#pickerEffort:hover { background: #F5F4F0; }
QPushButton#pickerRow:checked, QPushButton#pickerEffort:checked { background: #EFF6FF; color: #1D4ED8; }
QPushButton#pickerChevron {
  background: transparent;
  border: none;
  color: #8A8578;
  font-size: 15px;
  min-width: 24px;
  max-width: 28px;
}
QPushButton#pickerAdd {
  background: transparent;
  border: none;
  border-radius: 8px;
  text-align: left;
  padding: 6px 10px;
  font-size: 12px;
  color: #52525B;
}
QPushButton#pickerAdd:hover { background: #F5F4F0; }
QFrame#permCard {
  background: #FFFBEB;
  border: 1px solid #FCD34D;
  border-radius: 12px;
}
QFrame#permCardDanger {
  background: #FEF2F2;
  border: 1px solid #FCA5A5;
  border-radius: 12px;
}
QFrame#askCard {
  background: #EFF6FF;
  border: 1px solid #93C5FD;
  border-radius: 12px;
}
QPushButton#allowBtn {
  background: #2563EB;
  color: #FFFFFF;
  border: none;
  border-radius: 7px;
  padding: 5px 12px;
  font-weight: 600;
  font-size: 12px;
}
QPushButton#allowBtn:hover { background: #1D4ED8; }
QPushButton#allowTurnBtn {
  background: #EFF6FF;
  color: #1D4ED8;
  border: 1px solid #BFDBFE;
  border-radius: 7px;
  padding: 5px 10px;
  font-weight: 600;
  font-size: 12px;
}
QPushButton#allowTurnBtn:hover { background: #DBEAFE; }
QPushButton#denyBtn {
  background: #FFFFFF;
  border: 1px solid #D4D4D8;
  border-radius: 7px;
  padding: 5px 10px;
  color: #3F3F46;
  font-size: 12px;
}
QPushButton#denyBtn:hover { background: #F4F4F5; }
QPushButton#askOptionBtn {
  background: #FFFFFF;
  border: 1px solid #BFDBFE;
  border-radius: 9px;
  padding: 7px 10px;
  text-align: left;
  color: #18181B;
  font-size: 13px;
}
QPushButton#askOptionBtn:hover { background: #DBEAFE; border-color: #60A5FA; }
"""


def qt_get(obj, name: str, default=None):
    val = getattr(obj, name, default)
    if callable(val):
        try:
            return val()
        except TypeError:
            return val
    return val


def qt_enum(cls, sub_name: str, attr: str, fallback=None):
    val = getattr(cls, attr, None)
    if val is not None:
        return val
    inner = getattr(cls, sub_name, None)
    if inner is not None and hasattr(inner, attr):
        return getattr(inner, attr)
    return fallback


def chat_qfont(px: int = 14):
    font = pya.QFont()
    try:
        font.setFamily(CHAT_FONT_FAMILY)
    except Exception:
        pass
    try:
        font.setPixelSize(int(px))
    except Exception:
        try:
            font.setPointSize(10)
        except Exception:
            pass
    strat = qt_enum(pya.QFont, "StyleStrategy", "PreferAntialias")
    if strat is not None:
        try:
            font.setStyleStrategy(strat)
        except Exception:
            pass
    hint = qt_enum(pya.QFont, "HintingPreference", "PreferNoHinting")
    if hint is not None:
        try:
            font.setHintingPreference(hint)
        except Exception:
            pass
    return font


def enable_radius(widget, css: str = "") -> None:
    attr = qt_enum(pya.Qt, "WidgetAttribute", "WA_StyledBackground")
    if attr is not None:
        try:
            widget.setAttribute(attr, True)
        except Exception:
            pass
    try:
        widget.setAutoFillBackground(False)
    except Exception:
        pass
    if css:
        try:
            widget.setStyleSheet(css)
        except Exception:
            pass


def plain_label(label, css: str = "", px: int = 14) -> None:
    no_frame = qt_enum(pya.QFrame, "Shape", "NoFrame", 0)
    try:
        label.setFrameShape(no_frame)
        label.setLineWidth(0)
    except Exception:
        pass
    try:
        label.setFont(chat_qfont(px))
    except Exception:
        pass
    if css:
        try:
            label.setStyleSheet(css)
        except Exception:
            pass


def set_rich_label(label, html: str, *, wrap: bool = True, selectable: bool = True, px: int = 14) -> None:
    fmt = qt_enum(pya.Qt, "TextFormat", "RichText")
    if fmt is not None:
        try:
            label.setTextFormat(fmt)
        except Exception:
            pass
    try:
        label.setWordWrap(bool(wrap))
    except Exception:
        pass
    if selectable:
        flag = qt_enum(pya.Qt, "TextInteractionFlag", "TextBrowserInteraction")
        if flag is not None:
            try:
                label.setTextInteractionFlags(flag)
            except Exception:
                pass
        try:
            label.setOpenExternalLinks(True)
        except Exception:
            pass
    wrapped = (
        "<div style=\"font-family:%s; font-size:%dpx; line-height:1.48; color:inherit;\">%s</div>"
        % (CHAT_FONT_QSS, int(px), html or "")
    )
    label.setText(wrapped)
