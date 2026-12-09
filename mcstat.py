#!/usr/bin/env python3
"""mcstat — statut d'un serveur Minecraft (Server List Ping), sans dépendances."""

__version__ = "1.2.0"

import argparse
import json
import os
import random
import re
import socket
import struct
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 25565
PROTOCOL_VERSION = 47
PING_SCALE_MS = 250  # pleine échelle des barres de ping

LOG_DIR = Path.home() / ".local/share/mcstat"
LOG_FILE = LOG_DIR / "players.jsonl"
STATE_FILE = LOG_DIR / "state.json"
TAGS_FILE = LOG_DIR / "tags.json"  # pseudo -> rôle, ex. {"3440p": "admin"}
BOT_DIR = LOG_DIR / "bots"         # sockets + logs des bots
BOTS_FILE = LOG_DIR / "bots.json"  # registre pseudo -> {pid, started}
ACCOUNTS_FILE = LOG_DIR / "accounts.json"  # comptes créés : pseudo -> {pw, first_seen, last_seen}
CONFIG_FILE = LOG_DIR / "config.json"      # serveur observé : {"host": ..., "port": ...}


def load_config():
    try:
        return json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        return {}


def server_addr():
    """(host, port) effectifs : config.json > défauts intégrés."""
    cfg = load_config()
    return cfg.get("host") or DEFAULT_HOST, cfg.get("port") or DEFAULT_PORT


def _find_bot_runner():
    """Localise bot_daemon.js : $MCSTAT_BOT_RUNNER > repo > share > ~/development."""
    env = os.environ.get("MCSTAT_BOT_RUNNER")
    if env:
        return Path(env)
    here = Path(os.path.realpath(__file__)).parent
    for cand in (here / "mc-bots" / "bot_daemon.js",          # clone du repo
                 here.parent / "mc-bots" / "bot_daemon.js",   # ancien layout bin/
                 LOG_DIR / "mc-bots" / "bot_daemon.js",       # install pip
                 Path.home() / "development/mc-bots/bot_daemon.js"):
        if cand.exists():
            return cand
    return Path.home() / "development/mc-bots/bot_daemon.js"


BOT_RUNNER = _find_bot_runner()

# ---------------------------------------------------------------- ANSI / style

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"


def fg(r, g, b):
    return f"\033[38;2;{r};{g};{b}m"


C_GREEN = (80, 220, 120)
C_YELLOW = (240, 200, 80)
C_RED = (235, 85, 85)
C_CYAN = (95, 205, 250)
C_PURPLE = (175, 125, 250)
C_DIM = (105, 105, 120)

PARTIAL = " ▏▎▍▌▋▊▉█"
SPARK = "▁▂▃▄▅▆▇█"


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def heat(t):
    """0.0 → vert, 0.5 → jaune, 1.0 → rouge."""
    t = max(0.0, min(1.0, t))
    return lerp(C_GREEN, C_YELLOW, t * 2) if t < 0.5 else lerp(C_YELLOW, C_RED, (t - 0.5) * 2)


def bar(ratio, color=None, width=26):
    """Barre de progression avec blocs partiels et rail en ░."""
    ratio = max(0.0, min(1.0, ratio))
    color = color or heat(ratio)
    filled = ratio * width
    full = int(filled)
    idx = min(8, round((filled - full) * 8))
    partial = PARTIAL[idx] if idx and full < width else ""
    empty = width - full - len(partial)
    return f"{fg(*color)}{'█' * full}{partial}{fg(*C_DIM)}{'░' * empty}{RESET}"


def sparkline(values):
    """Historique de pings → ▁▂▃▄▅▆▇█ coloré par valeur (None = trou)."""
    out = []
    for v in values:
        if v is None:
            out.append(f"{fg(*C_DIM)} {RESET}")
        else:
            idx = min(7, int(v / PING_SCALE_MS * 7))
            out.append(f"{fg(*heat(v / PING_SCALE_MS))}{SPARK[idx]}{RESET}")
    return "".join(out)


# ---------------------------------------------------------------- protocole MC

def encode_varint(value):
    out = b""
    value &= 0xFFFFFFFF
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            out += bytes([b | 0x80])
        else:
            out += bytes([b])
            break
    return out


def read_varint(sock, buf):
    result = 0
    shift = 0
    while True:
        if not buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("connexion fermée par le serveur")
            buf += chunk
        b = buf.pop(0)
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result
        shift += 7
        if shift > 35:
            raise ValueError("VarInt trop long")


def recv_exact(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("connexion fermée par le serveur")
        data += chunk
    return data


def make_packet(packet_id, payload=b""):
    body = encode_varint(packet_id) + payload
    return encode_varint(len(body)) + body


def handshake_payload(host, port):
    addr = host.encode()
    return (
        encode_varint(PROTOCOL_VERSION)
        + encode_varint(len(addr))
        + addr
        + struct.pack(">H", port)
        + encode_varint(1)
    )


def query_status(host, port, timeout=5.0):
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    try:
        sock.sendall(make_packet(0x00, handshake_payload(host, port)) + make_packet(0x00))
        buf = bytearray()
        read_varint(sock, buf)
        packet_id = read_varint(sock, buf)
        if packet_id != 0x00:
            raise ValueError(f"réponse inattendue (packet id {packet_id})")
        json_len = read_varint(sock, buf)
        data = bytes(buf[:json_len])
        if len(data) < json_len:
            data += recv_exact(sock, json_len - len(data))
        return json.loads(data.decode("utf-8", "replace"))
    finally:
        sock.close()


def measure_ping(host, port, count=3, timeout=5.0):
    rtts, lost = [], 0
    for _ in range(count):
        try:
            sock = socket.create_connection((host, port), timeout=timeout)
            sock.settimeout(timeout)
            sock.sendall(make_packet(0x00, handshake_payload(host, port)) + make_packet(0x00))
            buf = bytearray()
            status_len = read_varint(sock, buf)
            while len(buf) < status_len:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionError("connexion fermée par le serveur")
                buf += chunk
            del buf[:status_len]

            payload = struct.pack(">q", int(time.time() * 1000))
            t0 = time.monotonic()
            sock.sendall(make_packet(0x01, payload))
            read_varint(sock, buf)
            read_varint(sock, buf)  # packet id
            while len(buf) < 8:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionError("connexion fermée par le serveur")
                buf += chunk
            rtts.append((time.monotonic() - t0) * 1000)
            sock.close()
        except (OSError, ValueError, ConnectionError):
            lost += 1
        time.sleep(0.1)
    return rtts, lost


def strip_formatting(text):
    if isinstance(text, dict):
        text = text.get("text", "") + "".join(
            e.get("text", "") if isinstance(e, dict) else str(e)
            for e in text.get("extra", [])
        )
    out, skip = [], False
    for ch in str(text):
        if ch == "§":
            skip = True
        elif skip:
            skip = False
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------- scoring lag

def health(rtts, lost, total):
    """Score 0-100 : 100 = parfait, 0 = injouable."""
    if not rtts:
        return 0.0, 0.0, 0.0
    avg = sum(rtts) / len(rtts)
    jitter = (max(rtts) - min(rtts)) if len(rtts) > 1 else 0.0
    score = 100 - min(avg / PING_SCALE_MS, 1) * 60 - min(jitter / 150, 1) * 15 - (lost / total) * 25
    return max(0.0, score), avg, jitter


def health_label(score):
    if score >= 80:
        return "FLUIDE"
    if score >= 55:
        return "CORRECT"
    if score >= 30:
        return "LENT"
    return "ÇA RAME"


# ---------------------------------------------------------------- historique joueurs

def load_tags():
    """Charge les rôles (pseudo -> tag) depuis tags.json."""
    try:
        return json.loads(TAGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def tagged(name, tags):
    """pseudo + badge éventuel, ex. '3440p ★ admin'."""
    tag = tags.get(name)
    return f"{name} {fg(*C_YELLOW)}★ {tag}{RESET}" if tag else name


# --------------------------------------------------------------- bots (mineflayer)

def load_bots():
    try:
        return json.loads(BOTS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_bots(bots):
    BOTS_FILE.write_text(json.dumps(bots, indent=1))


def add_tag(name, tag):
    tags = load_tags()
    if tags.get(name) != tag:
        tags[name] = tag
        TAGS_FILE.write_text(json.dumps(tags, indent=1, ensure_ascii=False))


def bot_sock_path(name):
    return BOT_DIR / f"{name}.sock"


def bot_status(name):
    try:
        return json.loads((BOT_DIR / f"{name}.status.json").read_text())
    except (OSError, ValueError):
        return {}


def bot_send(name, payload, timeout=3.0):
    """Envoie une commande JSON au bot via son socket unix. -> dict réponse."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(bot_sock_path(name)))
        s.sendall((json.dumps(payload) + "\n").encode())
        data = b""
        while not data.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode()) if data else {"ok": False, "err": "no reply"}
    finally:
        s.close()


def running_bots():
    """pseudo -> info, filtré aux processus vivants."""
    bots = load_bots()
    live = {}
    for name, info in bots.items():
        pid = info.get("pid")
        if pid and Path(f"/proc/{pid}").exists() and bot_sock_path(name).exists():
            live[name] = info
    if len(live) != len(bots):
        save_bots(live)
    return live


def load_accounts():
    try:
        return json.loads(ACCOUNTS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save_account(pseudo, password=None):
    """Enregistre le compte du bot (persiste après déconnexion)."""
    acc = load_accounts()
    now = int(time.time())
    e = acc.get(pseudo, {})
    e.setdefault("first_seen", now)
    e["last_seen"] = now
    if password:
        e["pw"] = password
    acc[pseudo] = e
    ACCOUNTS_FILE.write_text(json.dumps(acc, indent=1, ensure_ascii=False))


def spawn_bot(pseudo, password=None):
    """Lance un bot_daemon détaché + tag 'bot' + registre. -> Popen ou None."""
    if not BOT_RUNNER.exists():
        print(f"{fg(*C_RED)}runner introuvable : {BOT_RUNNER}{RESET}")
        return None
    BOT_DIR.mkdir(parents=True, exist_ok=True)
    for stale in (BOT_DIR / f"{pseudo}.status.json", BOT_DIR / f"{pseudo}.sock"):
        try:
            stale.unlink()
        except OSError:
            pass
    env = dict(os.environ)
    env["MCSTAT_BOTDIR"] = str(BOT_DIR)
    h, p = server_addr()
    env["MC_HOST"] = os.environ.get("MC_HOST", h)
    env["MC_PORT"] = os.environ.get("MC_PORT", str(p))
    if password:
        env["MC_BOT_PASSWORD"] = password
    proc = subprocess.Popen(
        ["node", str(BOT_RUNNER), pseudo],
        env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    )
    bots = load_bots()
    bots[pseudo] = {"pid": proc.pid, "started": int(time.time())}
    if password:
        bots[pseudo]["pw"] = password
    save_bots(bots)
    add_tag(pseudo, "bot")
    save_account(pseudo, password)
    return proc


def stop_bot(pseudo):
    """Demande quit au bot et attend la fin du process (best effort, 8 s max)."""
    try:
        bot_send(pseudo, {"cmd": "quit"})
    except OSError:
        pass
    pid = load_bots().get(pseudo, {}).get("pid")
    t0 = time.monotonic()
    while time.monotonic() - t0 < 8:
        if pid:
            try:
                os.waitpid(pid, os.WNOHANG)  # récolte si c'est notre enfant
            except OSError:
                pass
        if not (pid and Path(f"/proc/{pid}").exists()) \
                and not bot_sock_path(pseudo).exists():
            break
        time.sleep(0.3)
    bots = load_bots()
    bots.pop(pseudo, None)
    save_bots(bots)


def connect_bot(pseudo, password):
    """Une connexion : spawn du daemon + attente du spawn (75 s max). -> code retour."""
    proc = spawn_bot(pseudo, password)
    if proc is None:
        return 1
    print(f"{fg(*C_CYAN)}{pseudo}{RESET} connexion en cours (pid {proc.pid})…", flush=True)
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        st = bot_status(pseudo).get("state")
        if st == "spawned":
            print(f"{fg(*C_GREEN)}● {pseudo}{RESET} en jeu — chat relayé dans {BOT_DIR}/{pseudo}.chat.jsonl")
            return 0
        if st in ("kicked", "error", "offline"):
            st2 = bot_status(pseudo)
            print(f"{fg(*C_RED)}✗ {pseudo} : {st} — {st2.get('reason', '')}{RESET}")
            bots = load_bots()
            bots.pop(pseudo, None)
            save_bots(bots)
            return 1
        time.sleep(1.5)
    print(f"{fg(*C_RED)}timeout — {pseudo} n'a pas spawné en 75 s{RESET}")
    return 1


def cmd_bot(args_cmd):
    if not args_cmd:
        print(f"{fg(*C_RED)}usage : mcstat bot <pseudo> [mdp] [n] | mcstat bot stop [pseudo]{RESET}")
        return 2
    if args_cmd[0] == "stop":
        live = running_bots()
        targets = [args_cmd[1]] if len(args_cmd) > 1 else list(live)
        if not targets:
            print(f"{fg(*C_DIM)}aucun bot actif{RESET}")
            return 0
        for name in targets:
            if name not in live:
                print(f"{fg(*C_RED)}{name} : bot inconnu{RESET}")
                continue
            try:
                bot_send(name, {"cmd": "quit"})
                print(f"{fg(*C_YELLOW)}- {name}{RESET} déconnexion demandée")
            except OSError as e:
                print(f"{fg(*C_RED)}{name} : {e}{RESET}")
        bots = load_bots()
        for name in targets:
            bots.pop(name, None)
        save_bots(bots)
        return 0

    pseudo = args_cmd[0]
    password = args_cmd[1] if len(args_cmd) > 1 else None
    try:
        count = int(args_cmd[2]) if len(args_cmd) > 2 else 1
    except ValueError:
        print(f"{fg(*C_RED)}nombre invalide : {args_cmd[2]}{RESET}")
        return 2
    if not 1 <= count <= 100:
        print(f"{fg(*C_RED)}nombre hors limites (1-100){RESET}")
        return 2
    fails = 0
    for i in range(count):
        if pseudo in running_bots():
            if count == 1:
                print(f"{fg(*C_YELLOW)}{pseudo} est déjà connecté{RESET}")
                return 0
            stop_bot(pseudo)  # on déconnecte pour refaire la même connexion
            time.sleep(1)
        if count > 1:
            print(f"{fg(*C_DIM)}— connexion {i + 1}/{count} —{RESET}")
        if connect_bot(pseudo, password) != 0:
            fails += 1
            if i + 1 < count:
                time.sleep(2)  # petite pause avant de retenter
    if count > 1:
        ok = count - fails
        c = C_GREEN if fails == 0 else C_YELLOW
        print(f"{fg(*c)}{ok}/{count} connexions réussies{RESET}")
    return 1 if fails == count else 0


def cmd_create(args_cmd):
    """mcstat create <pseudo> [mdp] [--stay] — crée un compte (/register) puis quitte."""
    stay = "--stay" in args_cmd
    args_cmd = [a for a in args_cmd if a != "--stay"]
    if not args_cmd:
        print(f"{fg(*C_RED)}usage : mcstat create <pseudo> [mdp] [--stay]{RESET}")
        return 2
    pseudo = args_cmd[0]
    password = args_cmd[1] if len(args_cmd) > 1 else gen_password()
    if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", pseudo):
        print(f"{fg(*C_RED)}pseudo invalide : {pseudo} (3-16 chars, lettres/chiffres/_){RESET}")
        return 2
    if pseudo in running_bots():
        print(f"{fg(*C_YELLOW)}{pseudo} est déjà connecté — compte existant{RESET}")
        return 1
    if connect_bot(pseudo, password) != 0:
        return 1
    # le daemon gère /register ou /login selon la demande du serveur
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        st = bot_status(pseudo)
        authed, state = st.get("authed"), st.get("state")
        if authed:
            kind = (f"{fg(*C_GREEN)}compte créé{RESET}" if authed == "registered"
                    else f"{fg(*C_YELLOW)}compte existant, connecté{RESET}")
            print(f"{kind} — {BOLD}{pseudo}{RESET}  mdp : {fg(*C_CYAN)}{password}{RESET}")
            if stay:
                print(f"{fg(*C_DIM)}{pseudo} reste en jeu{RESET}")
            else:
                stop_bot(pseudo)
                print(f"{fg(*C_DIM)}{pseudo} déconnecté{RESET}")
            return 0
        if state in ("kicked", "error", "offline"):
            print(f"{fg(*C_RED)}✗ {pseudo} : {state} — {st.get('reason', '')}{RESET}")
            return 1
        time.sleep(1)
    print(f"{fg(*C_YELLOW)}pas de confirmation d'auth en 30 s{RESET} "
          f"{fg(*C_DIM)}(serveur sans plugin d'auth ?){RESET}")
    if not stay:
        stop_bot(pseudo)
    return 1


def cmd_msg(args_cmd):
    live = running_bots()
    if not live:
        print(f"{fg(*C_RED)}aucun bot actif — lance d'abord : mcstat bot <pseudo>{RESET}")
        return 1
    if not args_cmd:
        print(f"{fg(*C_RED)}usage : mcstat msg <texte> | mcstat msg <pseudo> <texte>{RESET}")
        return 2
    # si le 1er arg est un pseudo de bot connu, on cible ce bot
    if args_cmd[0] in live and len(args_cmd) > 1:
        targets, text = [args_cmd[0]], " ".join(args_cmd[1:])
    else:
        targets, text = list(live), " ".join(args_cmd)
    if not text:
        print(f"{fg(*C_RED)}message vide{RESET}")
        return 2
    for name in targets:
        try:
            r = bot_send(name, {"cmd": "chat", "text": text})
            if r.get("ok"):
                print(f"{fg(*C_GREEN)}{name} >{RESET} {text}")
            else:
                print(f"{fg(*C_RED)}{name} : {r.get('err', 'erreur')}{RESET}")
        except OSError as e:
            print(f"{fg(*C_RED)}{name} : {e}{RESET}")
    return 0


def fmt_chat(e, bot_name=None):
    """Ligne de chat formatée (partagée entre `mcstat chat` et le mode -w)."""
    st = time.strftime("%H:%M:%S", time.localtime(e["ts"] / 1000))
    k, u, t = e.get("kind"), e.get("user"), e.get("text", "")
    who = f"{fg(*C_DIM)}{bot_name}|{RESET}" if bot_name else ""
    if k == "chat":
        return f"{fg(*C_DIM)}{st}{RESET} {who}<{BOLD}{u}{RESET}> {t}"
    if k == "whisper":
        return f"{fg(*C_PURPLE)}{st} {who}[mp] {u} : {t}{RESET}"
    if k in ("join", "leave"):
        c = C_GREEN if k == "join" else C_RED
        return f"{fg(*c)}{st} {who}{'+' if k == 'join' else '-'} {u}{RESET}"
    return f"{fg(*C_DIM)}{st} {who}[serveur] {t}{RESET}"


def recent_chat(limit=8):
    """Dernières lignes de chat de tous les bots actifs, triées par ts."""
    out = []
    for name in running_bots():
        f = BOT_DIR / f"{name}.chat.jsonl"
        if not f.exists():
            continue
        try:
            for line in f.read_text(encoding="utf-8").splitlines()[-limit * 3:]:
                try:
                    e = json.loads(line)
                    e["_bot"] = name
                    out.append(e)
                except ValueError:
                    continue
        except OSError:
            continue
    out.sort(key=lambda e: e.get("ts", 0))
    return out[-limit:]


def cmd_chat(args_cmd):
    """Affiche le chat relayé par les bots. -f pour suivre en direct."""
    follow = "-f" in args_cmd
    names = [a for a in args_cmd if a != "-f"] or list(running_bots())
    files = [BOT_DIR / f"{n}.chat.jsonl" for n in names]
    files = [f for f in files if f.exists()]
    if not files:
        print(f"{fg(*C_DIM)}aucun log de chat — lance un bot : mcstat bot <pseudo>{RESET}")
        return 0

    def fmt(e):
        return fmt_chat(e)

    def lines():
        out = []
        for f in files:
            try:
                for line in f.read_text(encoding="utf-8").splitlines():
                    out.append(json.loads(line))
            except (OSError, ValueError):
                continue
        out.sort(key=lambda e: e.get("ts", 0))
        return out

    for e in lines()[-30:]:
        print(fmt(e))
    if follow:
        print(f"{fg(*C_DIM)}— suivi du chat, Ctrl+C pour quitter —{RESET}")
        pos = {f: f.stat().st_size for f in files}
        try:
            while True:
                for f in files:
                    try:
                        size = f.stat().st_size
                        if size < pos[f]:
                            pos[f] = 0
                        if size > pos[f]:
                            with open(f, "r", encoding="utf-8") as fh:
                                fh.seek(pos[f])
                                for line in fh:
                                    try:
                                        print(fmt(json.loads(line)))
                                    except ValueError:
                                        pass
                            pos[f] = size
                    except OSError:
                        continue
                sys.stdout.flush()
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    return 0


# --------------------------------------------------------------- vague de bots

NAME_PARTS = [
    "alex", "hugo", "leo", "nathan", "louis", "jules", "arthur", "theo", "maxime",
    "enzo", "lucas", "gabin", "mathis", "timeo", "raphael", "antoine", "adam",
    "ethan", "noah", "sacha", "clara", "emma", "lea", "chloe", "manon", "lina",
    "jade", "louise", "zoe", "sarah", "camille", "evan", "noe", "milan", "nino",
    "eliott", "mael", "axel", "kylian", "rayan", "ilyes", "victor", "simon",
    "titouan", "baptiste", "corentin", "quentin", "valentin", "clement",
]
NAME_STYLES = [
    "{n}{d}", "{n}_{d}", "{n}{y}", "xX{n}Xx{d}", "{n}Du{d2}", "Le{n}{d}",
    "{n}Gaming{d}", "{n}_FR{d}", "Itz{n}{d}", "{n}{d}MC",
]
PASS_WORDS = ["dragon", "pomme", "soleil", "nuage", "pirate", "ninja", "cactus",
              "cookie", "banane", "tigre", "fusil", "glace", "volcan", "robot",
              "manga", "pizza", "tacos", "lune", "etoile", "sable"]


def gen_name(taken):
    """Pseudo réaliste de type joueur MC (3-16 chars), unique parmi `taken`."""
    for _ in range(500):
        n = random.choice(NAME_PARTS).capitalize()
        if random.random() < 0.35:
            n = n.lower()
        name = random.choice(NAME_STYLES).format(
            n=n, d=random.randint(2, 99), d2=random.randint(1, 99),
            y=random.choice([2010, 2011, 2012, 2008, 2009, 2007]))
        if 3 <= len(name) <= 16 and name not in taken:
            return name
    return f"Guest{random.randint(1000, 9999)}"


def gen_password():
    return random.choice(PASS_WORDS) + str(random.randint(10, 99))


def wave_status():
    try:
        return json.loads((BOT_DIR / "wave.json").read_text())
    except (OSError, ValueError):
        return {}


def cmd_run(args_cmd):
    # mcstat run bot <n> [délai]   — ou _wave <n> <délai> (worker interne)
    if args_cmd and args_cmd[0] == "_wave":
        n, delay = int(args_cmd[1]), float(args_cmd[2])
        taken = set(load_tags()) | set(load_bots())
        for i in range(n):
            name = gen_name(taken)
            taken.add(name)
            pw = gen_password()
            spawn_bot(name, pw)
            (BOT_DIR / "wave.json").write_text(json.dumps(
                {"total": n, "launched": i + 1, "delay": delay,
                 "running": i + 1 < n, "ts": int(time.time())}))
            if i + 1 < n:
                time.sleep(delay)
        return 0
    if len(args_cmd) < 2 or args_cmd[0] != "bot":
        print(f"{fg(*C_RED)}usage : mcstat run bot <nombre> [délai s — défaut 15]{RESET}")
        return 2
    try:
        n = int(args_cmd[1])
    except ValueError:
        print(f"{fg(*C_RED)}nombre invalide : {args_cmd[1]}{RESET}")
        return 2
    if not 1 <= n <= 100:
        print(f"{fg(*C_RED)}nombre hors limites (1-100){RESET}")
        return 2
    delay = float(args_cmd[2]) if len(args_cmd) > 2 else 15.0
    w = wave_status()
    if w.get("running"):
        print(f"{fg(*C_YELLOW)}vague déjà en cours : {w['launched']}/{w['total']}{RESET}")
        return 1
    import shutil
    self_path = shutil.which("mcstat") or os.path.abspath(sys.argv[0])
    subprocess.Popen(
        [sys.executable, self_path, "run", "_wave", str(n), str(delay)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True,
    )
    print(f"{fg(*C_CYAN)}🌊 vague de {n} bots lancée{RESET} "
          f"(1 bot / {delay:g}s — suivi : mcstat bots)")
    return 0


# --------------------------------------------------------------- vpn (cloudflare warp)

def warp(args_extra):
    try:
        r = subprocess.run(["warp-cli", "--accept-tos", *args_extra],
                           capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        return "warp-cli introuvable (installe Cloudflare WARP)", 127
    except subprocess.TimeoutExpired:
        return "warp-cli ne répond pas (démon warp-svc arrêté ?)", 124
    return (r.stdout + r.stderr).strip(), r.returncode


def cmd_vpn(args_cmd):
    """mcstat vpn | connect vpn | disconnect vpn — pilote Cloudflare WARP."""
    action = args_cmd[0] if args_cmd else "status"
    if action in ("vpn", "status"):
        action = "status"
    if action not in ("connect", "disconnect", "status"):
        print(f"{fg(*C_RED)}usage : mcstat vpn | connect vpn | disconnect vpn{RESET}")
        return 2
    out, code = warp([action])
    if action == "status":
        connected = "Connected" in out
        if code == 0 and connected:
            ip = subprocess.run(["curl", "-s", "--max-time", "8", "https://api.ipify.org"],
                                capture_output=True, text=True).stdout.strip()
            print(f"{fg(*C_GREEN)}● VPN actif{RESET} (Cloudflare WARP) — IP publique : {fg(*C_CYAN)}{ip}{RESET}")
        else:
            ip = subprocess.run(["curl", "-s", "--max-time", "8", "https://api.ipify.org"],
                                capture_output=True, text=True).stdout.strip()
            print(f"{fg(*C_DIM)}○ VPN inactif — IP publique : {ip}{RESET}")
            if code != 0:
                print(f"{fg(*C_DIM)}{out}{RESET}")
        return 0
    if code == 0:
        c = C_GREEN if action == "connect" else C_DIM
        print(f"{fg(*c)}{'● VPN activé — les bots sortiront en IP Cloudflare' if action == 'connect' else '○ VPN coupé — retour à ton IP réelle'}{RESET}")
        return 0
    print(f"{fg(*C_RED)}warp-cli : {out}{RESET}")
    return 1


def cmd_histo(args_cmd):
    """mcstat histo [pseudo] | clear — historique des joueurs."""
    if args_cmd and args_cmd[0] == "clear":
        for f in (LOG_FILE, STATE_FILE):
            try:
                f.unlink()
            except OSError:
                pass
        print(f"{fg(*C_DIM)}historique effacé ({LOG_FILE}, {STATE_FILE}){RESET}")
        return 0
    print_histo(args_cmd[0] if args_cmd else None)
    return 0


def cmd_doctor(_args):
    """mcstat doctor — vérifie l'installation : dépendances, daemon, config, serveur."""
    import shutil
    checks = []

    def add(label, level, hint=""):
        checks.append((label, level, hint))

    add("python3", "ok" if sys.version_info >= (3, 9) else "fail",
        sys.version.split()[0] + " (>= 3.9)")
    add("node", "ok" if shutil.which("node") else "fail", "requis pour les bots")
    add("npm", "ok" if shutil.which("npm") else "fail", "requis pour les bots")
    add("warp-cli", "ok" if shutil.which("warp-cli") else "warn", "optionnel — mcstat vpn")
    add("bot_daemon.js", "ok" if BOT_RUNNER.exists() else "fail", str(BOT_RUNNER))
    add("mineflayer", "ok" if (BOT_RUNNER.parent / "node_modules" / "mineflayer").exists()
        else "fail", "cd mc-bots && npm ci")
    add("channels.json", "ok" if (BOT_RUNNER.parent / "channels.json").exists()
        else "warn", "requis pour serveurs NeoForge (learn2.js)")
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        t = LOG_DIR / ".write_test"
        t.write_text("x")
        t.unlink()
        add("répertoire de données", "ok", str(LOG_DIR))
    except OSError as e:
        add("répertoire de données", "fail", str(e))
    h, p = server_addr()
    try:
        socket.create_connection((h, p), timeout=4).close()
        add(f"serveur {h}:{p}", "ok", "joignable")
    except OSError as e:
        add(f"serveur {h}:{p}", "warn", str(e))

    marks = {"ok": (C_GREEN, "✓"), "warn": (C_YELLOW, "~"), "fail": (C_RED, "✗")}
    for label, level, hint in checks:
        c, m = marks[level]
        print(f"  {fg(*c)}{m}{RESET} {label:<30}{fg(*C_DIM)}{hint}{RESET}")
    fails = sum(1 for _, l, _ in checks if l == "fail")
    warns = sum(1 for _, l, _ in checks if l == "warn")
    c = C_RED if fails else (C_YELLOW if warns else C_GREEN)
    msg = "tout est OK" if not fails and not warns else f"{fails} erreur(s), {warns} avertissement(s)"
    print(f"\n{fg(*c)}{msg}{RESET}")
    return 1 if fails else 0


def cmd_server(args_cmd):
    """mcstat server — affiche ; mcstat server <ip>[:port] — définit ; reset — défaut."""
    if not args_cmd:
        h, p = server_addr()
        src = f"config {CONFIG_FILE}" if load_config().get("host") else "défaut intégré"
        print(f"{fg(*C_CYAN)}{h}:{p}{RESET}  {fg(*C_DIM)}({src}){RESET}")
        return 0
    if args_cmd[0] == "reset":
        try:
            CONFIG_FILE.unlink()
        except OSError:
            pass
        print(f"{fg(*C_DIM)}config effacée — retour au défaut {DEFAULT_HOST}:{DEFAULT_PORT}{RESET}")
        return 0
    host = args_cmd[0]
    port = DEFAULT_PORT
    if ":" in host:
        host, _, ps = host.partition(":")
        if ps:
            args_cmd = [args_cmd[0], ps]
    if len(args_cmd) > 1:
        try:
            port = int(args_cmd[1])
        except ValueError:
            print(f"{fg(*C_RED)}port invalide : {args_cmd[1]}{RESET}")
            return 2
    if not host or not 1 <= port <= 65535:
        print(f"{fg(*C_RED)}usage : mcstat server <ip>[:port] | mcstat server reset{RESET}")
        return 2
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps({"host": host, "port": port}, indent=1))
    print(f"{fg(*C_GREEN)}serveur défini : {host}:{port}{RESET}  {fg(*C_DIM)}({CONFIG_FILE}){RESET}")
    return 0


def cmd_bots():
    live = running_bots()
    w = wave_status()
    if w.get("running"):
        print(f"{fg(*C_CYAN)}🌊 vague en cours : {w['launched']}/{w['total']} lancés{RESET}\n")
    if not live:
        print(f"{fg(*C_DIM)}aucun bot actif{RESET}")
        return 0
    print(f"{fg(*C_PURPLE)}🤖 {BOLD}Bots mcstat{RESET}\n")
    for name, info in live.items():
        st = bot_status(name).get("state", "?")
        since = time.strftime("%H:%M", time.localtime(info.get("started", 0)))
        c = C_GREEN if st == "spawned" else C_YELLOW
        print(f"  {BOLD}{name:<20}{RESET} {fg(*c)}{st}{RESET}  {fg(*C_DIM)}depuis {since} · pid {info.get('pid')}{RESET}")
    return 0


def record_players(names):
    """Compare les pseudos vus à l'état précédent, logge les join/leave.
    Retourne [(event, name)] ; names=None (serveur down) = tout le monde part."""
    try:
        prev = set(json.loads(STATE_FILE.read_text()))
    except (OSError, ValueError):
        prev = set()
    cur = set(names or [])
    events = [("join", n) for n in sorted(cur - prev)] + \
             [("leave", n) for n in sorted(prev - cur)]
    if events:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        ts = int(time.time())
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            for ev, n in events:
                f.write(json.dumps({"ts": ts, "event": ev, "name": n}, ensure_ascii=False) + "\n")
        STATE_FILE.write_text(json.dumps(sorted(cur)))
    return events


def fmt_dur(sec):
    """Durée lisible : 45 s, 12 min, 1h24, 2j 5h."""
    sec = int(sec)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min"
    if sec < 86400:
        return f"{sec // 3600}h{sec % 3600 // 60:02d}"
    return f"{sec // 86400}j {sec % 86400 // 3600}h"


def load_events():
    """pseudo -> [(ts, 'join'|'leave')] triés ; ignore les lignes invalides."""
    per = {}
    if not LOG_FILE.exists():
        return per
    try:
        lines = LOG_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return per
    for line in lines:
        try:
            e = json.loads(line)
            per.setdefault(e["name"], []).append((e["ts"], e["event"]))
        except (ValueError, KeyError, TypeError):
            continue
    for evs in per.values():
        evs.sort()
    return per


def sessions_of(events):
    """[(début, fin|None)] — fin None = session ouverte (dernier event = join)."""
    out, open_ts = [], None
    for ts, ev in events:
        if ev == "join":
            if open_ts is not None:
                out.append((open_ts, ts))  # join sans leave : on clot la session
            open_ts = ts
        elif ev == "leave" and open_ts is not None:
            out.append((open_ts, ts))
            open_ts = None
    if open_ts is not None:
        out.append((open_ts, None))
    return out


def online_players():
    try:
        return set(json.loads(STATE_FILE.read_text()))
    except (OSError, ValueError):
        return set()


def print_histo(name=None):
    """mcstat histo [pseudo] — résumé global ou détail des sessions d'un joueur."""
    per = load_events()
    if not per:
        print(f"{fg(*C_DIM)}Aucun historique — lance d'abord 'mcstat' ou 'mcstat -w'.{RESET}")
        return
    online, tags, now = online_players(), load_tags(), int(time.time())

    if name:
        evs = per.get(name)
        if not evs:
            print(f"{fg(*C_RED)}{name} inconnu de l'historique{RESET}")
            return
        sess = sessions_of(evs)
        joins = sum(1 for _, e in evs if e == "join")
        total = sum((b or now) - a for a, b in sess)
        state = (f"{fg(*C_GREEN)}● en ligne{RESET}" if name in online
                 else f"{fg(*C_DIM)}○ hors ligne{RESET}")
        print(f"{fg(*C_PURPLE)}⛏  {BOLD}{name}{RESET}  {state}  "
              f"{fg(*C_DIM)}{joins} connexions · {fmt_dur(total)} de jeu{RESET}\n")
        for a, b in sess[-15:][::-1]:
            d0 = time.strftime("%d/%m %H:%M", time.localtime(a))
            if b is None:
                print(f"  {fg(*C_GREEN)}{d0} → en cours{RESET}  {fg(*C_DIM)}({fmt_dur(now - a)}){RESET}")
            else:
                d1 = time.strftime("%H:%M", time.localtime(b))
                print(f"  {fg(*C_DIM)}{d0} → {d1}{RESET}  {fg(*C_DIM)}({fmt_dur(b - a)}){RESET}")
        if len(sess) > 15:
            print(f"  {fg(*C_DIM)}… {len(sess) - 15} sessions plus anciennes{RESET}")
        return

    rows = []  # (name, joins, total_s, last_ts, session_ouverte, debut_session)
    for n, evs in per.items():
        sess = sessions_of(evs)
        total = sum((b or now) - a for a, b in sess)
        joins = sum(1 for _, e in evs if e == "join")
        open_s = sess[-1] if sess and sess[-1][1] is None else None
        rows.append((n, joins, total, evs[-1][0], open_s is not None and n in online,
                     open_s[0] if open_s else 0))
    rows.sort(key=lambda r: (not r[4], -r[3]))  # en ligne d'abord, puis dernier passage

    print(f"{fg(*C_PURPLE)}⛏  {BOLD}Historique des joueurs{RESET}  {fg(*C_DIM)}({LOG_FILE}){RESET}\n")
    for n, joins, total, last_ts, is_on, since in rows:
        if is_on:
            st = f"{fg(*C_GREEN)}● en ligne depuis {fmt_dur(now - since)}{RESET}"
        else:
            st = f"{fg(*C_DIM)}dernier passage {time.strftime('%d/%m %H:%M', time.localtime(last_ts))}{RESET}"
        badge = f" {fg(*C_YELLOW)}★ {tags[n]}{RESET}" if n in tags else ""
        print(f"  {BOLD}{n:<20}{RESET}{badge} {st}  "
              f"{fg(*C_DIM)}· {joins} connexion{'s' if joins > 1 else ''} · {fmt_dur(total)} de jeu{RESET}")

    accounts = load_accounts()
    if accounts:
        print(f"\n{fg(*C_PURPLE)}🔑 {BOLD}Comptes bots{RESET}  {fg(*C_DIM)}({ACCOUNTS_FILE}){RESET}\n")
        for name in sorted(accounts, key=lambda n: -accounts[n].get("last_seen", 0)):
            e = accounts[name]
            pw = e.get("pw", "?")
            last = time.strftime("%d/%m %H:%M", time.localtime(e.get("last_seen", 0)))
            state = f"{fg(*C_GREEN)}●{RESET}" if name in online else f"{fg(*C_DIM)}○{RESET}"
            print(f"  {state} {BOLD}{name:<20}{RESET} mdp : {fg(*C_CYAN)}{pw}{RESET}  "
                  f"{fg(*C_DIM)}dernier passage {last}{RESET}")


# ---------------------------------------------------------------- affichage

def render_offline(host, port, err):
    lines = [
        f"{fg(*C_PURPLE)}⛏  {BOLD}{host}:{port}{RESET}",
        f"{fg(*C_RED)}● {BOLD}HORS LIGNE{RESET}  {fg(*C_DIM)}{err}{RESET}",
        f"{'Ping':<10}{fg(*C_DIM)}{'─' * 26}{RESET}",
    ]
    return "\n".join(lines)


def render_status(host, port, status, rtts, lost, total, history=None):
    desc = strip_formatting(status.get("description", "")).strip()
    players = status.get("players", {})
    online = players.get("online", 0)
    maxp = players.get("max", 0)
    version = status.get("version", {}).get("name", "?")
    names = [p.get("name", "?") for p in (players.get("sample") or [])]
    tags = load_tags()

    score, avg, jitter = health(rtts, lost, total)

    lines = [
        f"{fg(*C_PURPLE)}⛏  {BOLD}{host}:{port}{RESET}   "
        f"{fg(*C_GREEN)}● {BOLD}EN LIGNE{RESET}  {fg(*C_DIM)}v{version}{RESET}",
    ]
    if desc:
        lines.append(f"{fg(*C_DIM)}{desc}{RESET}")
    lines.append("")

    ratio_players = (online / maxp) if maxp else 0
    lines.append(
        f"{'Joueurs':<10}{bar(ratio_players, C_CYAN)}  {BOLD}{online}{RESET}/{maxp}"
        + (f"   {', '.join(f'{fg(*C_CYAN)}{tagged(n, tags)}{RESET}' for n in names)}" if names else "")
    )

    if rtts:
        ratio_ping = min(avg / PING_SCALE_MS, 1.0)
        lines.append(
            f"{'Ping':<10}{bar(ratio_ping)}  {BOLD}{avg:.0f} ms{RESET}"
            f"   {fg(*C_DIM)}jitter {jitter:.0f} ms · pertes {lost}/{total}{RESET}"
        )
    else:
        lines.append(f"{'Ping':<10}{fg(*C_DIM)}{'─' * 26}{RESET}  {fg(*C_RED)}perdu{RESET}")

    lines.append(
        f"{'État':<10}{bar(score / 100, heat(1 - score / 100))}  "
        f"{fg(*heat(1 - score / 100))}{BOLD}{health_label(score)}{RESET}"
        f"  {fg(*C_DIM)}{score:.0f}/100{RESET}"
    )

    if history is not None and len(history):
        lines.append(f"{'Historique':<11}{sparkline(history)}")
    return "\n".join(lines)


def once(args, history=None):
    """Retourne (code_sortie, frame_à_afficher_ou_None, events)."""
    try:
        status = query_status(args.host, args.port, timeout=args.timeout)
    except (OSError, ValueError, ConnectionError, json.JSONDecodeError) as e:
        if history is not None:
            history.append(None)
        events = []  # erreur réseau : on ne touche pas à l'état (évite join/leave parasites)
        if args.json:
            print(json.dumps({"online": False, "error": str(e)}))
            return 1, None, events
        frame = render_offline(args.host, args.port, e)
        if history is not None and len(history):
            frame += f"\n{'Historique':<11}{sparkline(history)}"
        return 1, frame, events

    rtts, lost = measure_ping(args.host, args.port, count=args.pings, timeout=args.timeout)
    avg = sum(rtts) / len(rtts) if rtts else None
    if history is not None:
        history.append(avg)

    names = [p.get("name", "?") for p in (status.get("players", {}).get("sample") or [])]
    events = record_players(names)

    if args.json:
        players = status.get("players", {})
        score, _, _ = health(rtts, lost, args.pings)
        print(json.dumps({
            "online": True,
            "players_online": players.get("online"),
            "players_max": players.get("max"),
            "players": [p.get("name") for p in (players.get("sample") or [])],
            "version": status.get("version", {}).get("name"),
            "motd": strip_formatting(status.get("description", "")).strip(),
            "ping_ms_avg": round(avg, 1) if avg else None,
            "ping_loss": lost,
            "health": round(score),
            "lag": health_label(score),
        }, ensure_ascii=False))
        return 0, None, events
    return 0, render_status(args.host, args.port, status, rtts, lost, args.pings, history), events


def main():
    p = argparse.ArgumentParser(
        prog="mcstat",
        description="Statut d'un serveur Minecraft : en ligne, joueurs, latence.",
    )
    p.add_argument("--version", action="version", version=f"mcstat {__version__}")
    p.add_argument("--host", help="défaut : voir `mcstat server`")
    p.add_argument("--port", type=int, help="défaut : voir `mcstat server`")
    p.add_argument("-w", "--watch", type=float, nargs="?", const=5.0, metavar="SEC",
                   help="rafraîchit en boucle (défaut 5 s)")
    p.add_argument("-n", "--pings", type=int, default=3, help="nombre de pings (défaut 3)")
    p.add_argument("-t", "--timeout", type=float, default=5.0, help="timeout en s (défaut 5)")
    p.add_argument("--json", action="store_true", help="sortie JSON")
    p.add_argument("--histo", action="store_true",
                   help="affiche l'historique des joueurs vus et quitte")
    p.add_argument("cmd", nargs="*",
                   help="sous-commandes : bot, bots, create, msg, chat, run, histo, server, vpn, connect, disconnect, doctor")
    args = p.parse_args()
    h0, p0 = server_addr()
    args.host = args.host or h0
    args.port = args.port or p0

    if args.cmd:
        dispatch = {"bot": cmd_bot, "bots": lambda _: cmd_bots(),
                    "create": cmd_create,
                    "msg": cmd_msg, "chat": cmd_chat, "run": cmd_run,
                    "histo": cmd_histo,
                    "server": cmd_server,
                    "doctor": cmd_doctor,
                    "vpn": cmd_vpn,
                    "connect": lambda a: cmd_vpn(["connect"]) if a and a[0] == "vpn" else 2,
                    "disconnect": lambda a: cmd_vpn(["disconnect"]) if a and a[0] == "vpn" else 2}
        fn = dispatch.get(args.cmd[0])
        if fn is None:
            print(f"{fg(*C_RED)}commande inconnue : {args.cmd[0]}{RESET}  "
                  f"(bot, bots, create, msg, chat, run, histo, server, vpn, doctor)")
            sys.exit(2)
        sys.exit(fn(args.cmd[1:]))

    if args.histo:
        print_histo()
        sys.exit(0)

    if args.watch is None:
        code, frame, events = once(args)
        if frame:
            print(frame)
        for ev, n in events:
            c = C_GREEN if ev == "join" else C_RED
            sign = "+" if ev == "join" else "-"
            print(f"{fg(*c)}{sign} {n}{RESET}")
        sys.exit(code)

    history = deque(maxlen=48)
    feed = deque(maxlen=4)  # derniers events join/leave
    tui = not args.json
    if tui:
        sys.stdout.write("\033[?1049h\033[?25l")  # écran alternatif + curseur caché
        sys.stdout.flush()
    try:
        t_start = time.monotonic()
        while True:
            _, frame, events = once(args, history if tui else None)
            stamp = time.strftime("%H:%M:%S")
            for ev, n in events:
                feed.append((stamp, ev, n))
            if frame is not None:
                elapsed = int(time.monotonic() - t_start)
                h, rem = divmod(elapsed, 3600)
                dur = f"{h}:{rem // 60:02d}:{rem % 60:02d}" if h else f"{rem // 60:02d}:{rem % 60:02d}"
                ts = (f"{fg(*C_DIM)}{time.strftime('%H:%M:%S')}{RESET}   "
                      f"{fg(*C_CYAN)}⏱ watch {dur}{RESET}")
                foot = f"{fg(*C_DIM)}refresh {args.watch:g}s — Ctrl+C pour quitter{RESET}"
                if feed:
                    ev_lines = []
                    for st, ev, n in feed:
                        c = C_GREEN if ev == "join" else C_RED
                        sign = "+" if ev == "join" else "-"
                        ev_lines.append(f"{fg(*c)}{sign} {n}{RESET}  {fg(*C_DIM)}{st}{RESET}")
                    frame += "\n\n" + "\n".join(ev_lines)
                chat = recent_chat(6)
                if chat:
                    frame += "\n\n" + f"{fg(*C_PURPLE)}💬 chat{RESET}\n" + \
                        "\n".join(fmt_chat(e, e.get("_bot")) for e in chat)
                body = "\n".join(l + "\033[K" for l in (ts + "\n\n" + frame + "\n\n" + foot).split("\n"))
                sys.stdout.write("\033[H" + body + "\033[J")
                sys.stdout.flush()
            time.sleep(args.watch)
    except KeyboardInterrupt:
        pass
    finally:
        if tui:
            sys.stdout.write("\033[?25h\033[?1049l")  # restaure curseur + écran
            sys.stdout.flush()


if __name__ == "__main__":
    main()
