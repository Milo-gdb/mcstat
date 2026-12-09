const mineflayer = require('mineflayer');
const fs = require('fs');
const path = require('path');

const cfg = JSON.parse(fs.readFileSync(path.join(__dirname, 'config.json'), 'utf8'));

const rand = (min, max) => Math.floor(Math.random() * (max - min + 1)) + min;
const pick = (arr) => arr[Math.floor(Math.random() * arr.length)];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const range = (v) => Array.isArray(v) ? rand(v[0], v[1]) : v;

// --- Chargement des pseudos : .json / .csv / .txt ---
// JSON  : ["pseudo1", "pseudo2"] ou [{"name":"pseudo","password":"mdp"}]
// CSV   : pseudo[,password] par ligne, header optionnel
// TXT   : un pseudo par ligne
function loadPlayers(file) {
  const raw = fs.readFileSync(path.join(__dirname, file), 'utf8');
  const ext = path.extname(file).toLowerCase();
  if (ext === '.json') {
    return JSON.parse(raw).map((p) =>
      typeof p === 'string' ? { name: p } : { name: p.name || p.pseudo || p.username, password: p.password }
    );
  }
  const lines = raw.split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith('#'));
  return lines
    .filter((l, i) => !(ext === '.csv' && i === 0 && /name|pseudo|username/i.test(l)))
    .map((l) => {
      const [name, password] = l.split(ext === '.csv' ? /[;,]/ : /\s+/).map((s) => s && s.trim());
      return { name, password };
    })
    .filter((p) => p.name);
}

const players = loadPlayers(cfg.playersFile);
if (!players.length) {
  console.error('Aucun pseudo trouvé dans ' + cfg.playersFile);
  process.exit(1);
}
console.log(`${players.length} pseudos chargés, max ${cfg.maxConcurrent} bots simultanés.`);

const active = new Set();
let nextIndex = 0;
let finished = 0;
let launchTimer = null;

function log(name, msg) {
  console.log(`[${new Date().toLocaleTimeString()}] [${name}] ${msg}`);
}

function startWander(bot, name) {
  const dirs = ['forward', 'back', 'left', 'right'];
  const interval = setInterval(() => {
    if (!bot.entity) return;
    for (const d of dirs) bot.setControlState(d, false);
    const dir = pick(dirs);
    bot.setControlState(dir, true);
    bot.setControlState('jump', Math.random() < 0.3);
    if (Math.random() < 0.5) bot.setControlState('sprint', Math.random() < 0.5);
    const yaw = Math.random() * Math.PI * 2;
    const pitch = (Math.random() - 0.5) * 0.6;
    bot.look(yaw, pitch, false).catch(() => {});
    setTimeout(() => {
      if (bot.entity) {
        bot.setControlState(dir, false);
        bot.setControlState('jump', false);
        bot.setControlState('sprint', false);
      }
    }, rand(800, 3000));
  }, rand(4000, 8000));
  bot.once('end', () => clearInterval(interval));
}

function startChat(bot, name) {
  const send = () => {
    if (!bot.entity) return;
    bot.chat(pick(cfg.behavior.chatMessages));
    bot._chatTimer = setTimeout(send, range(cfg.behavior.chatIntervalMs));
  };
  bot._chatTimer = setTimeout(send, range(cfg.behavior.chatIntervalMs));
  bot.once('end', () => clearTimeout(bot._chatTimer));
}

function createBot(player) {
  const name = player.name;
  const password = player.password || cfg.auth.defaultPassword;
  const bot = mineflayer.createBot({
    host: cfg.host,
    port: cfg.port,
    username: name,
    auth: 'offline',
    version: cfg.version,
    brand: 'neoforge',
    checkTimeoutInterval: 60000,
  });
  require('./nfclient').attach(bot, { verbose: false });
  active.add(name);

  bot.once('login', () => log(name, 'connecté au serveur'));

  bot.once('spawn', async () => {
    log(name, 'spawn en jeu');
    if (cfg.auth.enabled) {
      await sleep(range(cfg.auth.delayMs));
      bot.chat(cfg.auth.registerCommand.replaceAll('{password}', password));
      log(name, `register envoyé (${cfg.auth.registerCommand.split(' ')[0]})`);
    }
    if (cfg.behavior.wander) startWander(bot, name);
    if (cfg.behavior.chat) startChat(bot, name);

    // Durée de session pseudo-humaine puis déconnexion
    const sessionMs = range(cfg.sessionDurationMin) * 60000;
    setTimeout(() => {
      log(name, 'fin de session, déconnexion');
      bot.quit();
    }, sessionMs);
  });

  // Serveurs avec auth : relogin si demandé
  bot.on('message', (msg) => {
    const text = msg.toString();
    if (cfg.auth.enabled && /\/login|connectez-vous|please log ?in/i.test(text) && !/\/register/i.test(text)) {
      bot.chat(cfg.auth.loginCommand.replaceAll('{password}', password));
      log(name, 'login envoyé');
    }
  });

  bot.on('kicked', (reason) => log(name, 'kické : ' + JSON.stringify(reason).slice(0, 200)));
  bot.on('error', (err) => log(name, 'erreur : ' + err.message));

  bot.once('end', () => {
    active.delete(name);
    finished++;
    log(name, `déconnecté (${finished}/${players.length} terminés, ${active.size} actifs)`);
    launchNext();
    if (finished >= players.length) {
      console.log('Tous les bots ont terminé.');
      process.exit(0);
    }
  });
}

function launchNext() {
  if (launchTimer || nextIndex >= players.length) return;
  if (active.size >= cfg.maxConcurrent) return; // réessayé quand un bot se déconnecte
  createBot(players[nextIndex++]);
  // délai entre connexions pour simuler des arrivées humaines
  launchTimer = setTimeout(() => {
    launchTimer = null;
    launchNext();
  }, range(cfg.joinDelayMs));
}

launchNext();
