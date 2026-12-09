# Changelog

## [1.2.0] - 2026-12-09

- `mcstat doctor` : diagnostic d'installation (python3/node/npm/warp-cli,
  daemon + mineflayer + channels.json, données, joignabilité du serveur) —
  sortie ✓/~ /✗, exit 1 sur erreur
- `warp()` : erreurs propres si warp-cli absent ou démon arrêté (plus de traceback)

## [1.1.0] - 2026-12-09

- `mcstat create <pseudo> [mdp] [--stay]` : crée un compte bot via `/register`,
  attend la confirmation d'auth puis déconnecte (mdp généré si omis)
- `bot_daemon.js` expose le mode d'auth dans le status (`authed: registered|login`)

## [1.0.0] - 2026-12-09

Première version publiée.

### CLI (`mcstat.py`)
- Statut serveur via Server List Ping : joueurs, version, MOTD, latence/jitter/pertes, score de fluidité
- Mode watch TUI (`-w`), sortie `--json`, `--version`
- Serveur observé configurable et persisté : `mcstat server <ip>[:port]`, `reset` ; défaut `127.0.0.1:25565`
- Historique joueurs : sessions join→leave, temps de jeu cumulé, `histo <pseudo>`, `histo clear`
- Bots : `bot`, `bot stop`, `bots`, `run bot` (vagues), `msg`, `chat -f`, pilotage via socket unix
- `vpn` / `connect vpn` / `disconnect vpn` (Cloudflare WARP)
- Installable via `pip install .` (entry point `mcstat`) ou `install.sh` (lien dans `~/.local/bin`)

### Bots (`mc-bots/`)
- `bot_daemon.js` : daemon mineflayer par bot (chat relayé, commandes JSON)
- `nfclient.js` / `nfproto.js` : négociation réseau NeoForge 1.21.1 (serveurs moddés)
- `bots.js` : orchestrateur multi-bots avec comportement pseudo-humain
- `learn.js` / `learn2.js` : apprentissage itératif des canaux (`MC_HOST`/`MC_PORT` surchargeables)

### Projet
- Tests `unittest` (protocole, health, sessions, état local) + CI GitHub Actions (py 3.10–3.14, node --check)
- Licence MIT
