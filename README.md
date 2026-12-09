# mcstat

![CI](https://github.com/Milo-gdb/mcstat/actions/workflows/ci.yml/badge.svg)

CLI Python **sans dépendances** pour surveiller un serveur Minecraft (Server List Ping)
et piloter une flotte de bots [mineflayer](https://github.com/PrismarineJS/mineflayer)
capables de passer la négociation réseau **NeoForge 1.21.1** (serveurs moddés).

## Fonctionnalités

- Statut en ligne : joueurs, version, MOTD, ping moyen / jitter / pertes, score de fluidité
- Mode watch TUI (`-w`) et sortie `--json` scriptable
- Serveur observé configurable et persisté (`mcstat server`), flag `--host`/`--port` en one-shot
- Historique des joueurs : sessions, temps de jeu cumulé, vue détaillée par pseudo
- Bots : connexion nommée, vagues de pseudos générés, relais de chat, messages à distance
- Gestion des serveurs moddés NeoForge (canaux appris dans `mc-bots/channels.json`)
- Intégration Cloudflare WARP (`mcstat vpn`) pour faire sortir les bots par une autre IP

## Installation

### Script (recommandé)

```bash
git clone https://github.com/Milo-gdb/mcstat.git
cd mcstat
./install.sh        # npm ci + lien ~/.local/bin/mcstat
mcstat server <ip>  # configure le serveur à observer
```

Prérequis : `python3` (≥ 3.9), `node` + `npm` (pour les bots). Le CLI seul (status/histo)
fonctionne sans node.

### pip

```bash
pip install .       # expose la commande `mcstat`
```

Dans ce cas le daemon de bots est cherché dans `~/.local/share/mcstat/mc-bots/`
(copier `mc-bots/` là-bas + `npm ci`) ou via `$MCSTAT_BOT_RUNNER`.

### Désinstallation

```bash
./uninstall.sh      # retire le lien ; conserve les données et le clone
```

## Serveur observé

```bash
mcstat server                  # affiche le serveur configuré et sa source
mcstat server 1.2.3.4          # définit l'IP (port 25565)
mcstat server 1.2.3.4:25570    # IP + port
mcstat server reset            # retour au défaut intégré (127.0.0.1:25565)
```

Persisté dans `~/.local/share/mcstat/config.json` et transmis aux bots.
Priorité : `--host`/`--port` > config > défaut intégré.

## Usage

```bash
mcstat                      # statut du serveur (en ligne, joueurs, ping, état)
mcstat -w                   # mode watch (TUI, refresh 5 s)
mcstat -w 30 --host IP --port 25565
mcstat --json               # sortie machine
mcstat --version

mcstat histo                # historique : sessions, temps de jeu, en ligne
mcstat histo <pseudo>       # sessions détaillées d'un joueur
mcstat histo clear          # purge l'historique

mcstat create <pseudo> [mdp]  # crée un compte (/register) puis déconnecte
mcstat create X mdp --stay  # …et le laisse en jeu
mcstat bot <pseudo> [mdp]   # connecte un bot en jeu
mcstat bot stop [pseudo]    # déconnecte un/tous les bots
mcstat run bot <n> [délai]  # vague de n bots générés (défaut : 1 / 15 s)
mcstat bots                 # bots actifs + vague en cours
mcstat msg <texte>          # fait parler les bots
mcstat chat [-f]            # chat relayé par les bots
mcstat vpn|connect vpn|disconnect vpn   # Cloudflare WARP
mcstat doctor               # diagnostic : deps, daemon, config, serveur
```

## Données

État et logs dans `~/.local/share/mcstat/` :

| Fichier | Contenu |
| --- | --- |
| `config.json` | serveur observé (`mcstat server`) |
| `players.jsonl` | événements join/leave (historique) |
| `state.json` | dernier roster connu |
| `tags.json` | rôles par pseudo (`★ admin`, `★ bot`…) |
| `bots.json`, `bots/` | registre, sockets, status et chats des bots |
| `accounts.json` | comptes créés par les bots |

## Structure du repo

| Chemin | Rôle |
| --- | --- |
| `mcstat.py` | CLI Python — status/ping/watch + pilotage des bots |
| `mc-bots/bot_daemon.js` | daemon mineflayer piloté par mcstat via socket unix |
| `mc-bots/nfclient.js`, `nfproto.js` | négociation réseau NeoForge (canaux appris) |
| `mc-bots/channels.json` + `extra/priority_channels.json` | canaux NeoForge — **requis** pour que les bots spawnent |
| `mc-bots/bots.js`, `config.json`, `players.json` | orchestrateur multi-bots autonome (comportement "humain") |
| `mc-bots/learn.js`, `learn2.js` | apprentissage des canaux NeoForge (dev ; `MC_HOST`/`MC_PORT`) |
| `tests/` | tests unitaires `unittest` |
| `install.sh`, `uninstall.sh` | installation / retrait |

## Développement

```bash
python -m unittest discover -s tests -v   # tests Python (logique pure, pas de réseau)
for f in mc-bots/*.js; do node --check "$f"; done   # syntaxe JS
```

CI : `.github/workflows/ci.yml` — Python 3.10→3.14 + vérification syntaxe Node.

## Licence

MIT — voir [LICENSE](LICENSE).
