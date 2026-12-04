"""Типы X11-свойств: EWMH-атомы и cardinal-значения."""

from __future__ import annotations

import unittest
from unittest import mock

from ascii_wall import x11desk


def _fake_x() -> tuple[mock.MagicMock, dict[str, int]]:
    x = mock.MagicMock()
    x.dpy = 1
    atoms: dict[str, int] = {}

    def atom(name: str) -> int:
        return atoms.setdefault(name, 100 + len(atoms))

    x.atom.side_effect = atom
    return x, atoms


class X11SessionTests(unittest.TestCase):
    def test_session_type_and_display(self):
        with mock.patch.dict(x11desk.os.environ,
                             {"XDG_SESSION_TYPE": "x11"}, clear=True):
            self.assertTrue(x11desk._session_allows_x11())
        with mock.patch.dict(x11desk.os.environ,
                             {"XDG_SESSION_TYPE": "wayland",
                              "DISPLAY": ":0"}, clear=True):
            self.assertFalse(x11desk._session_allows_x11())
        with mock.patch.dict(x11desk.os.environ,
                             {"DISPLAY": ":0"}, clear=True):
            self.assertTrue(x11desk._session_allows_x11())
        with mock.patch.dict(x11desk.os.environ, {}, clear=True):
            self.assertFalse(x11desk._session_allows_x11())


class X11PropertyTypeTests(unittest.TestCase):
    def test_set_cardinal_uses_xa_cardinal(self):
        x, _atoms = _fake_x()
        with mock.patch.object(x11desk, "_get", return_value=x):
            x11desk._X11.set_cardinal(x, 42, "_NET_WM_DESKTOP",
                                      x11desk.ALL_DESKTOPS)
        args = x.x11.XChangeProperty.call_args.args
        self.assertEqual(args[3], x11desk.XA_CARDINAL)

    def test_covered_by_window_reads_atom_properties(self):
        x, atoms = _fake_x()
        atoms["_NET_WM_STATE_FULLSCREEN"] = 201
        atoms["_NET_WM_STATE_MAXIMIZED_VERT"] = 202
        atoms["_NET_WM_STATE_MAXIMIZED_HORZ"] = 203
        atoms["_NET_WM_WINDOW_TYPE_DESKTOP"] = 204
        atoms["_NET_WM_WINDOW_TYPE_NORMAL"] = 205
        x.x11.XDefaultRootWindow.return_value = 1
        seen: dict[str, int] = {}

        def fake_uint_list(xid: int, prop: str,
                           req_type: int = x11desk.XA_WINDOW,
                           max_items: int = 256) -> list[int]:
            seen[prop] = req_type
            if xid == 1 and prop == "_NET_CLIENT_LIST_STACKING":
                return [42]
            if xid == 42 and prop == "_NET_WM_WINDOW_TYPE":
                return [atoms["_NET_WM_WINDOW_TYPE_NORMAL"]]
            if xid == 42 and prop == "_NET_WM_STATE":
                return [atoms["_NET_WM_STATE_FULLSCREEN"]]
            return []

        with mock.patch.object(x11desk, "_get", return_value=x), \
                mock.patch.object(x11desk, "uint_list",
                                  side_effect=fake_uint_list):
            self.assertTrue(x11desk.covered_by_window(7))
        self.assertEqual(seen["_NET_WM_WINDOW_TYPE"], x11desk.XA_ATOM)
        self.assertEqual(seen["_NET_WM_STATE"], x11desk.XA_ATOM)


if __name__ == "__main__":
    unittest.main()
