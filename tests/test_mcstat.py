"""Tests unitaires mcstat — logique pure uniquement (aucun accès réseau)."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("mcstat", ROOT / "mcstat.py")
mcstat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcstat)


class TestProtocol(unittest.TestCase):
    def test_varint_roundtrip(self):
        for v in (0, 1, 127, 128, 25565, 300000, 2147483647):
            buf = bytearray(mcstat.encode_varint(v))
            self.assertEqual(mcstat.read_varint(None, buf), v)
            self.assertEqual(len(buf), 0)  # tout consommé

    def test_varint_trop_long(self):
        with self.assertRaises(ValueError):
            mcstat.read_varint(None, bytearray(b"\xff" * 6))

    def test_make_packet(self):
        pkt = mcstat.make_packet(0x00, b"ab")
        # longueur du corps (1 byte id + 2 payload) en varint = 3
        self.assertEqual(pkt, b"\x03\x00ab")

    def test_strip_formatting(self):
        self.assertEqual(mcstat.strip_formatting("§aHello §lworld§r!"), "Hello world!")
        self.assertEqual(
            mcstat.strip_formatting({"text": "hi ", "extra": [{"text": "you"}]}),
            "hi you",
        )


class TestHealth(unittest.TestCase):
    def test_parfait(self):
        score, avg, jitter = mcstat.health([50, 50, 50], 0, 3)
        self.assertEqual(avg, 50)
        self.assertEqual(jitter, 0)
        self.assertGreater(score, 80)

    def test_vide(self):
        self.assertEqual(mcstat.health([], 3, 3), (0.0, 0.0, 0.0))

    def test_mauvais(self):
        score, _, _ = mcstat.health([400, 500], 2, 3)
        self.assertLess(score, 30)
        self.assertEqual(mcstat.health_label(score), "ÇA RAME")

    def test_labels(self):
        self.assertEqual(mcstat.health_label(90), "FLUIDE")
        self.assertEqual(mcstat.health_label(60), "CORRECT")
        self.assertEqual(mcstat.health_label(40), "LENT")
        self.assertEqual(mcstat.health_label(10), "ÇA RAME")


class TestHisto(unittest.TestCase):
    def test_fmt_dur(self):
        self.assertEqual(mcstat.fmt_dur(45), "45 s")
        self.assertEqual(mcstat.fmt_dur(600), "10 min")
        self.assertEqual(mcstat.fmt_dur(3700), "1h01")
        self.assertEqual(mcstat.fmt_dur(90000), "1j 1h")

    def test_sessions(self):
        evs = [(100, "join"), (200, "leave"), (300, "join"), (450, "leave")]
        self.assertEqual(mcstat.sessions_of(evs), [(100, 200), (300, 450)])

    def test_session_ouverte(self):
        evs = [(100, "join"), (200, "leave"), (300, "join")]
        self.assertEqual(mcstat.sessions_of(evs), [(100, 200), (300, None)])

    def test_join_sans_leave_clot_la_session(self):
        evs = [(100, "join"), (300, "join"), (400, "leave")]
        self.assertEqual(mcstat.sessions_of(evs), [(100, 300), (300, 400)])

    def test_leave_sans_join_ignore(self):
        self.assertEqual(mcstat.sessions_of([(50, "leave"), (100, "join")]),
                         [(100, None)])


class TestGenerationNoms(unittest.TestCase):
    def test_gen_name_unique_et_valide(self):
        taken = set()
        for _ in range(50):
            n = mcstat.gen_name(taken)
            taken.add(n)
            self.assertTrue(3 <= len(n) <= 16, n)
        self.assertEqual(len(taken), 50)

    def test_gen_password(self):
        for _ in range(20):
            pw = mcstat.gen_password()
            self.assertRegex(pw, r"^[a-z]+\d{2}$")


class TestEtatLocal(unittest.TestCase):
    """Fonctions qui touchent ~/.local/share/mcstat — redirigées vers un tmpdir."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self._saved = {k: getattr(mcstat, k)
                       for k in ("LOG_DIR", "LOG_FILE", "STATE_FILE",
                                 "BOTS_FILE", "TAGS_FILE", "CONFIG_FILE")}
        mcstat.LOG_DIR = d
        mcstat.LOG_FILE = d / "players.jsonl"
        mcstat.STATE_FILE = d / "state.json"
        mcstat.BOTS_FILE = d / "bots.json"
        mcstat.TAGS_FILE = d / "tags.json"
        mcstat.CONFIG_FILE = d / "config.json"

    def tearDown(self):
        for k, v in self._saved.items():
            setattr(mcstat, k, v)
        self.tmp.cleanup()

    def test_record_players_join_leave(self):
        self.assertEqual(sorted(mcstat.record_players(["a", "b"])),
                         [("join", "a"), ("join", "b")])
        self.assertEqual(sorted(mcstat.record_players(["b", "c"])),
                         [("join", "c"), ("leave", "a")])
        self.assertEqual(mcstat.record_players(["b", "c"]), [])  # rien de neuf

    def test_record_players_persiste_state(self):
        mcstat.record_players(["x"])
        self.assertEqual(json.loads(mcstat.STATE_FILE.read_text()), ["x"])
        lines = mcstat.LOG_FILE.read_text().splitlines()
        self.assertEqual(json.loads(lines[0])["event"], "join")

    def test_config_vide_puis_definie(self):
        self.assertEqual(mcstat.server_addr(),
                         (mcstat.DEFAULT_HOST, mcstat.DEFAULT_PORT))
        mcstat.CONFIG_FILE.write_text(json.dumps({"host": "10.0.0.5", "port": 1234}))
        self.assertEqual(mcstat.server_addr(), ("10.0.0.5", 1234))

    def test_load_events_lignes_invalides(self):
        mcstat.LOG_DIR.mkdir(parents=True, exist_ok=True)
        mcstat.LOG_FILE.write_text(
            '{"ts": 1, "event": "join", "name": "a"}\npas du json\n{}\n')
        per = mcstat.load_events()
        self.assertEqual(per, {"a": [(1, "join")]})

    def test_tags(self):
        mcstat.add_tag("pseudo", "admin")
        self.assertEqual(mcstat.load_tags(), {"pseudo": "admin"})


if __name__ == "__main__":
    unittest.main()
