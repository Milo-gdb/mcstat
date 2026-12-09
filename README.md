# mcstat

CLI Python (zéro dépendance) pour surveiller un serveur Minecraft + lancer des bots
mineflayer qui gèrent la négociation réseau NeoForge 1.21.1.

## Installation

```bash
git clone git@github.com:Milo-gdb/mcstat.git   # ou https://github.com/Milo-gdb/mcstat.git
cd mcstat
./install.sh
```

`install.sh` vérifie `python3`/`node`/`npm`, fait `npm ci` dans `mc-bots/` et lie
`bin/mcstat` dans `~/.local/bin`. Le daemon de bots est localisé automatiquement
(`<repo>/mc-bots/bot_daemon.js`) ; sinon, `$MCSTAT_BOT_RUNNER` permet de le surcharger.

## Serveur observé

```bash
mcstat server                  # affiche le serveur configuré
mcstat server 1.2.3.4          # définit l'IP (port 25565)
mcstat server 1.2.3.4:25570    # IP + port
mcstat server reset            # retour au défaut intégré
```

Persisté dans `~/.local/share/mcstat/config.json` et aussi transmis aux bots.
Priorité : `--host`/`--port` > config > défaut intégré.

## Usage

```bash
mcstat                      # statut du serveur (en ligne, joueurs, ping, état)
mcstat -w                   # mode watch (TUI, refresh 5 s)
mcstat -w 30 --host IP --port 25565
mcstat --json               # sortie machine
mcstat histo                # historique : sessions, temps de jeu, en ligne
mcstat histo <pseudo>       # sessions détaillées d'un joueur
mcstat histo clear          # purge l'historique
mcstat bot <pseudo> [mdp]   # connecte un bot en jeu
mcstat bot stop [pseudo]    # déconnecte un/tous les bots
mcstat run bot <n> [délai]  # vague de n bots générés (défaut : 1 / 15 s)
mcstat bots                 # bots actifs + vague en cours
mcstat msg <texte>          # fait parler les bots
mcstat chat [-f]            # chat relayé par les bots
mcstat vpn|connect vpn|disconnect vpn   # Cloudflare WARP
```

Les états/logs sont dans `~/.local/share/mcstat/` (historique joueurs, tags,
registre bots, sockets, chats relayés, comptes).

## Contenu du repo

| Chemin | Rôle |
| --- | --- |
| `bin/mcstat` | CLI Python — status/ping/watch + pilotage des bots |
| `mc-bots/bot_daemon.js` | daemon mineflayer piloté par mcstat via socket unix |
| `mc-bots/nfclient.js`, `nfproto.js` | négociation réseau NeoForge (canaux appris) |
| `mc-bots/channels.json` + `extra/priority_channels.json` | canaux NeoForge appris — **requis** pour que les bots spawnent |
| `mc-bots/bots.js`, `config.json`, `players.json` | orchestrateur multi-bots autonome (comportement "humain") |
| `mc-bots/learn.js`, `learn2.js` | outils d'apprentissage des canaux NeoForge (dev) |
