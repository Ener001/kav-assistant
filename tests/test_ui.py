"""The dashboard, the command box, the menu entries and picking the right app (nothing is shown on the screen)."""
import datetime as dt
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QPoint, QSettings
from PySide6.QtWidgets import QApplication

from kav.tools import desktop, load_builtin_tools
from kav.ui import dashboard, widgets

app = QApplication.instance() or QApplication([])


def numbers(n, empty=False):
    days = [{"date": (dt.date(2026, 3, 1) + dt.timedelta(days=i)).isoformat(), "cost": 0 if empty else i * 0.11,
             "requests": i, "actions": 0 if empty else (i * 7) % 23, "failed": 0} for i in range(n)]
    return {"days": days, "tools": [] if empty else [("open_application", 41), ("weather", 12)], "models": [],
            "problems": [] if empty else [{"ts": "2026-03-02T10:00:00", "tool": "click", "error": "x"}],
            **{k: sum(d[k] for d in days) for k in ("cost", "requests", "actions", "failed")}}


class Dashboard(unittest.TestCase):
    def test_draws_every_period_also_empty(self):
        for tr in (True, False):
            d = dashboard.Dashboard("Kav", tr)
            for n in (7, 30, 90):
                for empty in (True, False):
                    with mock.patch.object(dashboard.stats, "load", lambda _n, n=n, e=empty: numbers(n, e)):
                        d.show_days(n)
                    self.assertFalse(d.grab().isNull())
                    self.assertEqual(d.table.rowCount(), n)

    def test_axis_tops_are_round(self):
        for v, top in ((0, 1), (0.03, 0.05), (0.7, 1), (1, 1), (3.2, 5), (7, 10), (12, 20), (99, 100), (101, 200)):
            with self.subTest(v):
                self.assertAlmostEqual(dashboard.nice_top(v), top)


class CommandBox(unittest.TestCase):
    def test_right_click_and_place(self):
        from kav.ui import typebox
        store = QSettings("KavTests", "typebox")
        store.clear()
        self.addCleanup(store.clear)
        with mock.patch.object(typebox, "QSettings", lambda *_a: store):
            box = typebox.TypeBox(types.SimpleNamespace(trigger=lambda *_a: None))
            got = []
            box.menu_requested.connect(got.append)
            box.edit.customContextMenuRequested.emit(QPoint(5, 5))
            self.assertEqual(len(got), 1)
            store.setValue("typebox_pos", "60,70")
            self.assertTrue(typebox.TypeBox(types.SimpleNamespace(trigger=lambda *_a: None))._placed)
            store.setValue("typebox_pos", "90000,90000")                     # that screen is gone
            self.assertFalse(typebox.TypeBox(types.SimpleNamespace(trigger=lambda *_a: None))._placed)


    def test_any_length_and_lines(self):
        from PySide6.QtCore import QEvent, Qt
        from PySide6.QtGui import QKeyEvent

        from kav.ui import typebox
        sent = []
        store = QSettings("KavTests", "typebox2")
        store.clear()
        self.addCleanup(store.clear)
        with mock.patch.object(typebox, "QSettings", lambda *_a: store):
            box = typebox.TypeBox(types.SimpleNamespace(trigger=lambda *a: sent.append(a)))
        box.open()
        key = lambda k, m=Qt.NoModifier, t="": app.sendEvent(box.edit, QKeyEvent(QEvent.KeyPress, k, m, t))      # noqa: E731
        long = "\n".join(f"line {i} " + "x" * 90 for i in range(3000))                                        # ~300,000 characters
        small = box.height()
        box.edit.insertPlainText(long)
        self.assertGreater(box.height(), small)
        self.assertLess(box.height(), 400)                                                                     # then it scrolls
        key(Qt.Key_Return)
        self.assertEqual(sent, [("typed", long)])
        self.assertEqual((box.edit.text(), box.height()), ("", small))
        box.edit.insertPlainText("one")
        key(Qt.Key_Return, Qt.ShiftModifier, "\r")
        box.edit.insertPlainText("two")
        key(Qt.Key_Return)
        self.assertEqual(sent[-1], ("typed", "one\ntwo"))
        key(Qt.Key_Up)
        self.assertEqual(box.edit.text(), "one\ntwo")
        key(Qt.Key_Up), key(Qt.Key_Up)
        self.assertEqual(box.edit.text(), long)
        key(Qt.Key_Escape)
        self.assertFalse(box.isVisible())


class Apps(unittest.TestCase):
    def test_the_installed_app_wins_over_its_website(self):
        found = [{"Name": "Music", "AppID": "Chrome._crx_abc"}, {"Name": "music", "AppID": "C:\\Music\\Music.exe"},
                 {"Name": "Web", "AppID": "Chrome._crx_def"}]
        with mock.patch.object(desktop, "_get_start_apps", lambda: found):
            names = desktop.apps_by_name()
        self.assertEqual(names["music"]["AppID"], "C:\\Music\\Music.exe")
        self.assertIn("web", names)


class Paths(unittest.TestCase):
    """Explorer's "Copy as path" pasted as a widget."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="kav test "))                # with a space, like most real ones
        (self.dir / "İş notları.txt").write_text("x", encoding="utf-8")

    def test_what_is_pasted(self):
        self.assertEqual(widgets.split_paths('"C:\\a b\\x.exe"'), ["C:\\a b\\x.exe"])
        self.assertEqual(widgets.split_paths('"C:\\a.exe"\r\n"D:\\b c.lnk"'), ["C:\\a.exe", "D:\\b c.lnk"])
        self.assertEqual(widgets.split_paths('"C:\\a.exe" "D:\\b.lnk"'), ["C:\\a.exe", "D:\\b.lnk"])
        self.assertEqual(widgets.split_paths("WhatsApp"), ["WhatsApp"])
        for yes in ('"C:\\x"', "d:/games", "%APPDATA%\\x", "\\\\pc\\share", "file:///C:/x.txt"):
            self.assertTrue(widgets.is_path(yes), yes)
        for no in ("WhatsApp", "youtube.com", "https://a.b/c", "C: drive", ""):
            self.assertFalse(widgets.is_path(no), no)

    def test_file_folder_program_and_missing(self):
        f = self.dir / "İş notları.txt"
        self.assertEqual(widgets.find_app(f'"{f}"'), {"name": "İş notları", "target": str(f)})
        self.assertEqual(widgets.find_app(f.as_uri())["target"], str(f))
        self.assertEqual(widgets.find_app(str(self.dir))["name"], self.dir.name)
        self.assertEqual(widgets.find_app(r"%SystemRoot%\System32\notepad.exe")["target"].lower(),
                         os.path.expandvars(r"%SystemRoot%\System32\notepad.exe").lower())
        self.assertIsNone(widgets.find_app(str(self.dir / "gone.exe")))

    def test_opening(self):
        exe = str(self.dir / "game.exe")
        with mock.patch.object(desktop.os, "startfile") as start, mock.patch.object(desktop, "program_window", lambda _p: 0):
            desktop.open_or_show(exe)
            start.assert_called_once_with(exe, cwd=str(self.dir))
        gui = mock.Mock(IsIconic=lambda _h: True)
        with mock.patch.object(desktop.os, "startfile") as start, mock.patch.object(desktop, "program_window", lambda _p: 7), \
                mock.patch.object(desktop, "win32gui", gui):
            desktop.open_or_show(exe)
            start.assert_not_called()
            gui.SetForegroundWindow.assert_called_once_with(7)

    def test_by_voice_only_program_files_ask(self):
        risk = load_builtin_tools().tools["hud_widget"].risk
        self.assertEqual(risk({"action": "add", "kind": "app", "name": '"C:\\x\\a.exe"'}, None), "confirm")
        for name in ("Spotify", "youtube.com", "C:\\x\\notes.pdf"):
            self.assertEqual(risk({"action": "add", "kind": "app", "name": name}, None), "allow")


class Menu(unittest.TestCase):
    def test_entries(self):
        from kav.events import Bus
        from kav.ui.extras import Extras
        from kav.ui.menu import KavMenu
        told = []
        bus = Bus()
        bus.notify.connect(lambda _t, m: told.append(m))
        store = QSettings("KavTests", "extras")
        store.clear()
        self.addCleanup(store.clear)
        cfg = types.SimpleNamespace(assistant_name="Kav", get=lambda _k: {"check": False})
        orch = types.SimpleNamespace(services=types.SimpleNamespace(all={}), loop=None, set_offline_mode=lambda m: None)
        e = Extras(KavMenu("Kav"), orch, bus, cfg, store, lambda: None, False)
        texts = [a.text() for a in e.apps.actions()]
        self.assertIn("Connect Notion…", texts)
        orch.services.all["Notion"] = types.SimpleNamespace(name="Notion", error="", tools={}, spec={})
        e.fill_apps()
        texts = [a.text() for a in e.apps.actions()]
        self.assertIn("Notion: connected", texts)
        self.assertNotIn("Connect Notion…", texts)
        new = {"version": "9.0.0", "setup": None, "page": "https://example.com"}
        e.looked(new, "", quiet=True)
        e.looked(new, "", quiet=True)
        self.assertEqual(len(told), 1)                                       # each version is announced once
        e.looked(None, "ConnectError", quiet=True)
        self.assertEqual(len(told), 1)


if __name__ == "__main__":
    unittest.main()
