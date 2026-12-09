// Apprentissage NeoForge autonome : attend le port, apprend les canaux en iterations espacees
'use strict';
const fs = require('fs');
const path = require('path');
const net = require('net');
const mineflayer = require('mineflayer');
const { buildQueryResponse, parseSetupFailed, componentInfo } = require('./nfproto');

const HOST = process.env.MC_HOST || '146.59.139.188';
const PORT = parseInt(process.env.MC_PORT || '25565', 10);
const STATE_FILE = path.join(__dirname, 'channels.json');
const channels = fs.existsSync(STATE_FILE) ? JSON.parse(fs.readFileSync(STATE_FILE, 'utf8')) : {};
const save = () => fs.writeFileSync(STATE_FILE, JSON.stringify(channels, null, 1));
const log = (...a) => console.log(new Date().toISOString().slice(11, 19), ...a);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function portOpen() {
  return new Promise((resolve) => {
    const s = new net.Socket();
    s.setTimeout(5000);
    s.once('connect', () => { s.destroy(); resolve(true); });
    s.once('timeout', () => { s.destroy(); resolve(false); });
    s.once('error', () => { s.destroy(); resolve(false); });
    s.connect(PORT, HOST);
  });
}

async function iteration(n) {
  log(`--- iteration ${n}, ${Object.keys(channels).length} canaux connus`);
  return new Promise((resolve) => {
    const bot = mineflayer.createBot({
      host: HOST, port: PORT, username: 'TestBotDevin',
      auth: 'offline', version: '1.21.1', brand: 'neoforge',
    });
    let done = false;
    const finish = (result) => {
      if (done) return;
      done = true;
      save();
      try { bot._client.end(); } catch {}
      setTimeout(() => resolve(result), 1000);
    };
    const timer = setTimeout(() => { log('  muette'); finish('mute'); }, 25000);

    bot._client.on('packet', (data, meta) => {
      if (meta.name !== 'custom_payload') return;
      const ch = data.channel;
      if (ch === 'neoforge:register' && meta.state === 'configuration') {
        const list = Object.entries(channels).map(([id, c]) => ({ id, version: c.version, flow: c.flow, optional: true }));
        log('  query recue, reponse avec', list.length, 'canaux');
        bot._client.write('custom_payload', { channel: 'neoforge:register', data: buildQueryResponse(list) });
      } else if (ch === 'neoforge:modded_network_setup_failed') {
        const failures = parseSetupFailed(data.data);
        const byType = {};
        for (const f of failures) {
          const info = componentInfo(f.comp);
          const t = info.translate.replace('neoforge.network.negotiation.failure.', '');
          byType[t] = (byType[t] || 0) + 1;
          if (t === 'missing.server.client') {
            if (!channels[f.id]) channels[f.id] = { version: '', flow: null };
          } else if (t.startsWith('flow.')) {
            const flowName = String(info.args[0] || '').toUpperCase();
            if (channels[f.id]) channels[f.id].flow = flowName.includes('SERVERBOUND') ? 0 : 1;
          } else if (t === 'version.mismatch') {
            const mine = channels[f.id] ? channels[f.id].version : '';
            const other = info.args.map(String).find((a) => a !== mine && a !== '');
            if (channels[f.id] && other !== undefined) channels[f.id].version = other;
          } else if (t === 'missing.client.server') {
            delete channels[f.id];
          }
        }
        const nf = Object.values(channels).filter((c) => c.flow !== null).length;
        const nv = Object.values(channels).filter((c) => c.version).length;
        log('  echecs:', JSON.stringify(byType), '| flows appris:', nf, 'versions apprises:', nv);
        if (byType['version.mismatch']) {
          const samples = Object.entries(channels).filter(([, c]) => c.version).slice(0, 4);
          log('  ex versions:', JSON.stringify(samples));
        }
        save();
      } else if (ch === 'neoforge:network') {
        log('  *** NEGOCIATION REUSSIE ***');
        clearTimeout(timer);
        finish('ok');
      }
    });
    bot.once('spawn', () => { log('  *** SPAWN ***'); clearTimeout(timer); finish('spawn'); });
    bot.on('kicked', () => { clearTimeout(timer); finish('kick'); });
    bot.on('error', (e) => log('  err:', e.message));
  });
}

(async () => {
  log('attente du port...');
  while (!(await portOpen())) {
    log('port toujours filtre, nouvel essai dans 90s');
    await sleep(90000);
  }
  log('port OUVERT, demarrage des iterations');
  for (let i = 1; i <= 10; i++) {
    const result = await iteration(i);
    if (result === 'ok' || result === 'spawn') { log('termine:', result); process.exit(0); }
    log('prochaine iteration dans 60s');
    await sleep(60000);
  }
  log('iterations epuisees');
  process.exit(1);
})();
